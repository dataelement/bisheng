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
