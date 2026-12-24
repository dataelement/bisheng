"""Chat originals participate in the space-copy flow without ever becoming Work objects."""

import re
from dataclasses import dataclass

from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.dsh.domain.repositories.work_files import WorkFiles
from bisheng.dsh.domain.schemas.work_files import Copy
from bisheng.dsh.domain.services.work_files import WorkFileService, digest, require
from bisheng.workstation.domain.repositories.library_copy import ChatCopyFiles
from bisheng.workstation.domain.services.library_history import resolve_chat_items

# The colon excludes these receipts from the F001 URL-key grammar.
_PREFIX = "chat:"


@dataclass(frozen=True)
class _Original:
    object_key: str
    filename: str


class _ChatCopy(WorkFileService):
    """Adapt only the source lookup and task namespace; retain the F001 registration and approval fences."""

    def operation(self, request_id):
        return _PREFIX + super().operation(request_id)[:59]

    async def current(self, rows, file_id, version_id=None):
        if not self.repo.registered:
            require(await self.repo.visible(rows), 404)
        return self.repo.item, self.original


def copy_result(receipt, prefix=""):
    status = receipt["status"]
    if receipt.get("pending_approval"):
        status = "approving"
    elif status in ("reconcile", "finalizing"):
        status = "copying"
    elif status == "expired":
        status = "failed"
    # Never return knowledge file ids, approval identifiers, paths or object keys.
    result = {"task_id": prefix + receipt["task_id"].removeprefix(_PREFIX), "status": status}
    # This is the status at registration, not a guarantee that indexing finished.
    if status == "committed" and receipt.get("processing_status") is not None:
        result["processing_status"] = receipt["processing_status"]
    return result


async def copy_chat_file(user, space, body, recheck):
    require((space.login_user.tenant_id, space.login_user.user_id) == (user.tenant_id, user.user_id), 403)
    item, key = await recheck()
    require((item.tenant_id, item.user_id) == (user.tenant_id, user.user_id), 404)
    require(item.revision == body.revision)
    require(key and item.name and not any(c in "/\\" or not c.isprintable() for c in item.name), 422)

    async def verify_source(session):
        verified = await resolve_chat_items(user, [item], lock_db=session)
        return verified.get(item.item_id) == key

    repo = ChatCopyFiles(user.tenant_id, user.user_id, item, verify_source)
    service = _ChatCopy(repo, await get_minio_storage(), tenant_limit=0)
    service.original = _Original(key, item.name)
    # Work version ids are 32 hex chars. Namespace the fingerprint, even for identical source ids.
    command = Copy(
        request_id=body.request_id,
        version_id="c_" + digest(item.identity_key, item.revision)[:30],
        space_id=body.space_id,
        parent_id=body.parent_id,
    )
    previous = space._upload_execution_guard

    async def guard():
        if previous:
            await previous()
        # Once registered, indexing the independent knowledge copy must survive hiding the source.
        if not repo.registered:
            current, current_key = await recheck()
            require((current.item_id, current.revision, current_key) == (item.item_id, item.revision, key))

    space._upload_execution_guard = guard
    try:
        return copy_result(await service.copy(item.item_id, command, space))
    finally:
        space._upload_execution_guard = previous


async def chat_copy_task(user, task_id):
    require(re.fullmatch("[0-9a-f]{59}", task_id), 404)
    service = WorkFileService(WorkFiles(user.tenant_id, user.user_id), None, tenant_limit=0)
    return copy_result(await service.task(_PREFIX + task_id))
