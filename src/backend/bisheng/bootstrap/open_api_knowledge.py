"""Dependency wiring shared by the knowledge and open API routers."""

from bisheng.approval.api.dependencies import get_approval_submission_port
from bisheng.knowledge.api.dependencies import (
    build_knowledge_space_file_change_service,
    build_knowledge_space_upload_stage_service,
    get_knowledge_document_repository,
    get_knowledge_document_version_repository,
    get_knowledge_file_repository,
)


async def request_open_recycle_mutations(
    owner, knowledge_id: int, selection: list[tuple[int, int | None]], *, restore: bool = False,
):
    from bisheng.knowledge.domain.services.knowledge_space_recycle_approval import request_recycle_mutations
    from bisheng.open_api.domain.context import get_current_open_api_principal

    changes = build_knowledge_space_file_change_service(owner, None, get_approval_submission_port())
    principal = get_current_open_api_principal()
    as_service = principal is not None and principal.actor_kind == "service_account" and principal.mode == "S"
    audit_identity = None
    if principal is not None and principal.actor_kind == "service_account":
        audit_identity = {
            "service_account_id": principal.actor_id,
            "service_account_name": principal.actor_name,
            "on_behalf_of_user_id": principal.on_behalf_of_user_id,
            "identity_mode": principal.mode,
        }
    request_path = getattr(getattr(owner.request, "url", None), "path", "")
    source = "API" if principal is not None or request_path.startswith("/api/v2/") else "GUI"
    return await request_recycle_mutations(
        owner, changes, knowledge_id, selection, restore=restore, supports_approval=not as_service,
        operation_source=source, audit_identity=audit_identity,
    )


async def open_recycle_results(owner, payload, *, restore: bool = False) -> dict:
    from bisheng.knowledge.domain.services.knowledge_space_recycle_approval import recycle_result_payload

    selection = ([(item_id, None) for item_id in payload.ids] if payload.ids is not None
                 else [(item.id, item.file_type) for item in payload.items])
    results = await request_open_recycle_mutations(owner, payload.knowledge_id, selection, restore=restore)
    return {"items": [
        recycle_result_payload(resource_id, result)
        for (resource_id, _), result in zip(selection, results, strict=True)
    ]}


async def legacy_delete_knowledge_files(request, operator, file_ids: list[int]) -> None:
    """Accept old file deletes through the same owner service across transports."""
    from fastapi import HTTPException
    from starlette.concurrency import run_in_threadpool

    from bisheng.common.errcode.http_error import NotFoundError
    from bisheng.common.errcode.knowledge_space import (
        SpaceFileChangeInvalidStateError,
        SpaceFileNotFoundError,
        SpacePermissionDeniedError,
    )
    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao, KnowledgeTypeEnum
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao
    from bisheng.knowledge.domain.schemas.knowledge_space_recycle_schema import RECYCLE_BATCH_LIMIT
    from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    rows = await KnowledgeFileDao.aget_file_by_ids(file_ids)
    if not rows:
        raise NotFoundError.http_exception()
    space = await KnowledgeDao.aquery_by_id(rows[0].knowledge_id)
    if space is None or any(row.knowledge_id != space.id for row in rows):
        raise NotFoundError.http_exception()
    if space.type != KnowledgeTypeEnum.SPACE.value:
        await run_in_threadpool(KnowledgeService.delete_knowledge_file, request, operator, file_ids)
        return

    if len(file_ids) > RECYCLE_BATCH_LIMIT:
        raise HTTPException(status_code=400, detail=f"A single batch supports at most {RECYCLE_BATCH_LIMIT} items")
    tenant_id = get_current_tenant_id()
    if (
        tenant_id is None or space.tenant_id != tenant_id or operator.tenant_id != tenant_id
        or {row.id for row in rows} != set(file_ids)
    ):
        raise NotFoundError.http_exception()
    owner = KnowledgeSpaceService(request=request, login_user=operator)
    results = await request_open_recycle_mutations(owner, space.id, [(item_id, None) for item_id in file_ids])
    if results and all(item.decision == "invalid" for item in results):
        result = results[0]
        if result.error_code == SpaceFileNotFoundError.Code:
            raise NotFoundError.http_exception()
        if result.error_code == SpacePermissionDeniedError.Code:
            raise SpacePermissionDeniedError(msg=result.error_message)
        raise SpaceFileChangeInvalidStateError(msg=result.error_message)


__all__ = [
    "build_knowledge_space_file_change_service",
    "build_knowledge_space_upload_stage_service",
    "get_approval_submission_port",
    "get_knowledge_document_repository",
    "get_knowledge_document_version_repository",
    "get_knowledge_file_repository",
    "legacy_delete_knowledge_files",
    "open_recycle_results",
    "request_open_recycle_mutations",
]


async def open_move_results(owner, payload) -> dict:
    """Move files or folders through the same change pipeline as the web UI (approval, locks, audit)."""
    changes = build_knowledge_space_file_change_service(owner, None, get_approval_submission_port())
    items = [{"input_id": str(item.id), "id": item.id, "type": item.type} for item in payload.items]
    commands = await owner.build_file_change_commands(
        action="move",
        space_id=payload.knowledge_id,
        items=items,
        target_space_id=payload.target_space_id or payload.knowledge_id,
        target_folder_id=payload.target_folder_id,
    )
    results = await changes.request_changes(commands)
    out = []
    for item, result in zip(items, results, strict=True):
        row = {"resource_id": item["id"], "decision": result.decision}
        for key in ("approval_instance_id", "change_request_id", "error_code", "error_message"):
            value = getattr(result, key, None)
            if value is not None:
                row[key] = value
        out.append(row)
    return {"items": out}


async def attach_delete_status(space_id: int, page: dict) -> dict:
    """Add `delete_status` (pending | deleting | None) to every item of a knowledge-space file page."""
    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as recycle_repo

    rows = [row for row in (page.get("data") or []) if isinstance(row, dict) and row.get("id") is not None]
    statuses = await recycle_repo.delete_statuses(get_current_tenant_id(), space_id, [int(row["id"]) for row in rows])
    for row in rows:
        row["delete_status"] = statuses.get(int(row["id"]))
    return page


async def max_file_id() -> int:
    """Highest knowledge-file id right now; taken before an upload to tell a new file from an existing one."""
    from sqlalchemy import func
    from sqlmodel import select

    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile

    async with get_async_db_session() as session:
        return int((await session.exec(select(func.max(KnowledgeFile.id)))).first() or 0)


def mark_existing_upload(payload: dict, returned_id, max_id_before: int) -> dict:
    """Flag a space upload that returned an already existing file instead of creating a new one.

    The space upload path silently returns the existing record when the content hash matches. Callers
    (the expert suite) need to tell the employee where the file already is, so surface it explicitly.

    Ids are allocated in increasing order, so a file created by this request always has an id above the
    maximum taken before the request; a returned id at or below it is an existing file. Timestamps are not
    compared on purpose: the database host and the backend host may have different clocks.
    """
    try:
        already = int(returned_id) <= int(max_id_before)
    except (TypeError, ValueError):
        already = False
    payload["already_exists"] = already
    return payload


async def reject_name_conflict(returned_id, max_id_before: int, content_hash: str | None) -> None:
    """A same-name upload with different content must fail, like the web UI does.

    The space upload path returns the already existing record when the name matches, even if the new
    content differs, so the new content would be dropped without any signal. When the returned file is an
    existing one and its content hash differs from what was just uploaded, raise 18023 (name already
    exists) instead of reporting success.
    """
    try:
        existing = int(returned_id) <= int(max_id_before)
    except (TypeError, ValueError):
        return
    if not existing or not content_hash:
        return
    from bisheng.common.errcode.knowledge_space import SpaceFileNameDuplicateError
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao

    record = await KnowledgeFileDao.query_by_id(int(returned_id))
    # 历史文件的 md5 可能为空，没有内容哈希可比，只能放行（与旧行为一致）
    if record is not None and record.md5 and record.md5 != content_hash:
        raise SpaceFileNameDuplicateError()


async def issue_upload_token() -> dict:
    """Issue a 10-minute token so the assistant can upload one large file with curl.

    The file bytes then go straight to the REST upload endpoint instead of passing
    through the model as base64. The token lives in its own slot and cannot be used
    to issue another one.
    """
    from fastapi import HTTPException

    from bisheng.open_api.domain.context import get_current_open_api_principal
    from bisheng.open_api.domain.repositories.credential_repository import CredentialRepository
    from bisheng.open_api.domain.services.personal_token_service import (
        UPLOAD_TOKEN_NAME,
        UPLOAD_TOKEN_TTL_MINUTES,
        PersonalTokenService,
    )
    from bisheng.open_endpoints.domain.utils import get_open_api_operator_async

    principal = get_current_open_api_principal()
    if principal is None or principal.actor_kind != "natural_person":
        raise HTTPException(status_code=403, detail="Upload tokens are only issued to a personal token holder")
    if principal.credential_id:
        credential = await CredentialRepository.get(principal.credential_id)
        if credential is not None and credential.name == UPLOAD_TOKEN_NAME:
            raise HTTPException(status_code=403, detail="An upload token cannot issue another upload token")
    operator = await get_open_api_operator_async()
    issued = await PersonalTokenService.issue_upload(
        tenant_id=principal.tenant_id, user_id=principal.actor_id, operator=operator,
    )
    return {
        "token": issued.plaintext,
        "expires_at": issued.expires_at,
        "ttl_seconds": UPLOAD_TOKEN_TTL_MINUTES * 60,
        "upload_path": "/api/v2/filelib/file/{knowledge_id}",
    }
