"""One-use duplicate upload decisions for Open API and MCP calls."""

from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel

from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao
from bisheng.knowledge.domain.repositories.knowledge_space_recycle_repository import is_recycle_locked
from bisheng.knowledge.domain.services.upload_type_policy import require_upload_type
from bisheng.open_api.domain.context import get_current_open_api_principal
from bisheng.open_api.domain.models.api_credential import SUBJECT_KIND_NATURAL_PERSON


class UploadTarget(BaseModel):
    knowledge_id: int
    parent_id: int | None
    confirmation_token: str | None = None
    decision: str | None = None


def _record(row):
    return row.model_dump(include={"id", "knowledge_id", "file_name", "file_type", "file_level_path", "status"})


_TTL = 900


def _prefix(space_id, parent_id):
    principal = get_current_open_api_principal()
    if principal is None:
        raise HTTPException(401, "缺少上传身份")
    # Employees confirm with their regular token after the single-use ticket is consumed.
    # Service accounts remain scoped to the original credential.
    binding = "employee" if principal.actor_kind == SUBJECT_KIND_NATURAL_PERSON else principal.credential_id
    return (
        f"open:upload:{{{principal.tenant_id}:{binding}:"
        f"{principal.actor_id}:{principal.effective_user_id}:{space_id}:{parent_id or 0}}}:"
    )


def _expired():
    return HTTPException(409, "确认已失效或文件位置有变，请重新上传并确认。")


async def _current(service, space_id, file_id):
    row = await service._require_file_action(file_id, "rename", space_id=space_id)
    if await is_recycle_locked(row.tenant_id, space_id, file_id):
        raise _expired()
    return row


def _snapshot(row):
    return (row.file_name, row.file_level_path, row.md5, row.update_time)


async def request_confirmation(service, command, staged, incoming_name):
    row = await _current(service, command.knowledge_id, staged.id)
    if (row.file_name, row.md5, row.update_time) != (staged.file_name, staged.md5, staged.update_time):
        raise _expired()
    record = _record(row)
    record["already_exists"] = True
    record["upload_outcome"] = "confirmation_required"
    record["confirmation_token"] = uuid4().hex
    reason = "同名" if row.file_name == incoming_name else "相同内容的"
    location = staged.old_file_level_path or "根目录"
    record["confirmation_prompt"] = (
        f"在当前知识空间存在以下{reason}文件，请选择操作：{location} 中的「{row.file_name}」。"
        f"替换后原文件将更新为「{incoming_name}」并保存在本次上传目录，不保留原位置的副本。取消 / 替换"
    )
    prefix = _prefix(command.knowledge_id, command.parent_id)
    cache = await get_redis_client()
    await cache.aset(
        prefix + record["confirmation_token"],
        {
            "snapshot": _snapshot(row),
            "file": staged.model_dump(include={"id", "object_name", "file_level_path", "split_rule", "remark"}),
        },
        expiration=_TTL,
    )
    await cache.aset(prefix + f"move:{row.id}", record["confirmation_token"], expiration=_TTL)
    return record


async def resolve_confirmation(service, command):
    prefix = _prefix(command.knowledge_id, command.parent_id)
    cache = await get_redis_client()
    key = prefix + command.confirmation_token
    pending = await cache.aget(key)
    if not pending:
        raise _expired()
    staged = pending["file"]
    if await cache.aget(prefix + f"move:{staged['id']}") != command.confirmation_token:
        raise _expired()
    row = await _current(service, command.knowledge_id, staged["id"])
    if _snapshot(row) != pending["snapshot"]:
        raise _expired()
    await service._require_recycle_open_space(command.knowledge_id, command.parent_id)
    target = ""
    if command.parent_id:
        folder = await service._get_folder_for_action(command.knowledge_id, command.parent_id)
        target = f"{folder.file_level_path or ''}/{folder.id}"
    if target != staged["file_level_path"]:
        raise _expired()
    if command.decision == "replace":
        import json

        incoming_name = json.loads(staged.get("remark") or "{}").get("new_name") or staged["file_name"]
        require_upload_type(incoming_name)
    if not await cache.adelete(key):
        raise _expired()
    if command.decision == "replace":
        await service.retry_space_files(command.knowledge_id, {"file_objs": [staged]})
        row = await KnowledgeFileDao.query_by_id(staged["id"])
    record = _record(row)
    record["already_exists"] = True
    record["upload_outcome"] = "replaced" if command.decision == "replace" else "cancelled"
    return record


async def guard_pending_move(command):
    if command.target_space_id not in (None, command.knowledge_id):
        return
    prefix = _prefix(command.knowledge_id, command.target_folder_id)
    cache = await get_redis_client()
    tokens = await cache.amget([prefix + f"move:{item.id}" for item in command.items if item.type == "file"])
    if tokens and await cache.amget([prefix + token for token in tokens]):
        raise HTTPException(409, "上传冲突尚未确认，请先询问用户取消或替换，不能直接移动。")
