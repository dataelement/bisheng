"""Bind recycle-bin mutations to the existing knowledge-space approval workflow."""

from dataclasses import replace
from datetime import UTC, datetime

from sqlmodel import col, select

from bisheng.common.errcode.knowledge_space import (
    SpaceFileChangeConflictError,
    SpaceFileChangeInvalidStateError,
    SpaceFileNotFoundError,
    SpacePermissionDeniedError,
)
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFileDao
from bisheng.knowledge.domain.models.knowledge_space_file_change_request import (
    KnowledgeSpaceFileChangeExecutionState,
    KnowledgeSpaceFileChangeRequest,
)
from bisheng.knowledge.domain.repositories.knowledge_space_file_change_request_repository import (
    KnowledgeSpaceFileChangeRequestRepository,
)
from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
    KnowledgeSpaceMutationRepository,
)
from bisheng.knowledge.domain.schemas.knowledge_space_recycle_schema import RECYCLE_BATCH_LIMIT
from bisheng.knowledge.domain.services.knowledge_space_file_change_service import FileChangeMutationResult


TRASH_EXECUTION_MODE = "trash_v1"
RESTORE_EXECUTION_MODE = "restore_v1"
RECYCLE_EXECUTION_MODES = frozenset({TRASH_EXECUTION_MODE, RESTORE_EXECUTION_MODE})


def recycle_mode(snapshot: dict | None) -> str | None:
    mode = (snapshot or {}).get("execution_mode")
    return mode if isinstance(mode, str) and mode in RECYCLE_EXECUTION_MODES else None


async def request_recycle_mutations(
    owner_service,
    change_service,
    space_id: int,
    selection: list[tuple[int, int | None]],
    *,
    restore: bool = False,
    supports_approval: bool = True,
    operation_source: str = "GUI",
    audit_identity: dict | None = None,
) -> list[FileChangeMutationResult]:
    """Preserve input order, approval boundaries and the original identity."""

    if len(selection) > RECYCLE_BATCH_LIMIT:
        raise ValueError(f"A single batch supports at most {RECYCLE_BATCH_LIMIT} items")
    rows = {
        int(row.id): row
        for row in await KnowledgeFileDao.aget_file_by_ids(list({item[0] for item in selection}))
        if int(row.knowledge_id) == space_id
    }
    command_action = "restore" if restore else "delete"
    mode = RESTORE_EXECUTION_MODE if restore else TRASH_EXECUTION_MODE
    results = []
    previous: dict[int, FileChangeMutationResult] = {}
    already_recycled: set[int] = set()
    if not restore:
        from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as recycle_repo

        already_recycled = await recycle_repo.locked_ids(get_current_tenant_id(), space_id, [item[0] for item in selection])
    for resource_id, requested_type in selection:
        row = rows.get(resource_id)
        if row is not None and resource_id in already_recycled:
            results.append(
                FileChangeMutationResult(
                    decision="invalid", error_code=SpaceFileChangeInvalidStateError.Code,
                    error_message="The item is already in the recycle bin or is being deleted",
                )
            )
            continue
        if row is None or (requested_type is not None and int(row.file_type) != requested_type):
            results.append(
                FileChangeMutationResult(
                    decision="invalid", error_code=SpaceFileNotFoundError.Code, error_message=SpaceFileNotFoundError.Msg,
                )
            )
            continue
        if resource_id not in previous:
            command = await owner_service.build_file_change_command(
                action=command_action,
                space_id=space_id,
                resource_id=resource_id,
                resource_type="folder" if int(row.file_type) == FileType.DIR.value else "file",
            )
            snapshot = dict(command.action_snapshot)
            snapshot.update(
                execution_mode=mode,
                recycle_expected_path=str(row.file_level_path or ""),
                recycle_source=operation_source,
            )
            if audit_identity:
                snapshot["recycle_audit_identity"] = audit_identity
            if restore:
                snapshot.update(target_display_path=snapshot.get("source_display_path"), file_size=int(row.file_size or 0))
            command = replace(command, action_snapshot=snapshot, supports_approval=supports_approval)
            (previous[resource_id],) = await change_service.request_changes([command])
        results.append(previous[resource_id])
    return results


def recycle_result_payload(resource_id: int, result: FileChangeMutationResult) -> dict:
    payload = dict(result.resource) if isinstance(result.resource, dict) else {}
    payload.update(resource_id=resource_id, decision=result.decision)
    for key in ("approval_instance_id", "change_request_id", "error_code", "error_message", "operation_id"):
        value = getattr(result, key)
        if value is not None:
            payload[key] = value
    if result.error_reason:
        payload["reason"] = result.error_reason
    return payload


async def execute_recycle_approval(request: KnowledgeSpaceFileChangeRequest, mode: str) -> str:
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.database.models.tenant import UserTenantDao
    from bisheng.knowledge.domain.services.knowledge_space_recycle_service import KnowledgeSpaceRecycleService
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService
    from bisheng.user.domain.models.user import UserDao

    if request.execution_state != KnowledgeSpaceFileChangeExecutionState.QUEUED:
        return str(request.execution_state)
    tenant_id = int(request.tenant_id)
    request_id = int(request.id)
    space_id = int(request.space_id)
    resource_id = int(request.resource_id)
    user_id = int(request.applicant_user_id)
    snapshot = request.action_snapshot or {}
    expected_path = snapshot.get("recycle_expected_path")

    applicant = await UserDao.aget_user(user_id)
    membership = await UserTenantDao.aget_active_user_tenant(user_id)
    if applicant is None or applicant.delete or membership is None or int(membership.tenant_id) != tenant_id:
        raise SpacePermissionDeniedError()
    async with get_async_db_session() as session:
        file = await KnowledgeSpaceMutationRepository(session).get_formal_file(
            tenant_id=tenant_id, space_id=space_id, file_id=resource_id,
        )
        if file is None or (expected_path is not None and str(file.file_level_path or "") != expected_path):
            raise SpaceFileChangeConflictError(msg="The file location changed before the request was approved")

    actor = await UserPayload.init_login_user(user_id, applicant.user_name, tenant_id=tenant_id)
    recycle = KnowledgeSpaceRecycleService(
        KnowledgeSpaceService(request=None, login_user=actor), operation_source=snapshot.get("recycle_source", "GUI"),
        audit_identity=snapshot.get("recycle_audit_identity"),
    )
    if mode == RESTORE_EXECUTION_MODE:
        outcome = await recycle.restore(space_id, [resource_id], approval_request_id=request_id)
    else:
        outcome = await recycle.trash(
            space_id, [resource_id], approval_request_id=request_id, expected_path=expected_path,
        )
    result = outcome["items"][0]
    if result["decision"] != "queued":
        succeeded = result["decision"] == "direct"
        await finish_recycle_approval(request_id, succeeded=succeeded, error_message=result.get("error_message"))
        return "completed" if succeeded else "failed"

    async with get_async_db_session() as session, session.begin():
        repository = KnowledgeSpaceFileChangeRequestRepository(session)
        current = await repository.get_by_id(tenant_id=tenant_id, request_id=request_id, for_update=True)
        if current is not None and current.execution_state == KnowledgeSpaceFileChangeExecutionState.QUEUED:
            current.execution_state = KnowledgeSpaceFileChangeExecutionState.APPLYING
            await repository.save(current)
    return "dispatched"


async def finish_recycle_approval(
    request_id: int | None, *, succeeded: bool, error_message: str | None = None, session=None,
) -> None:
    """Record actual recycle completion in the associated F046 business request."""

    if request_id is None:
        return
    tenant_id = get_current_tenant_id()
    if tenant_id is None:
        raise RuntimeError("tenant context required to complete recycle approval")
    if session is None:
        async with get_async_db_session() as owned_session, owned_session.begin():
            await finish_recycle_approval(
                request_id, succeeded=succeeded, error_message=error_message, session=owned_session,
            )
        return
    repository = KnowledgeSpaceFileChangeRequestRepository(session)
    request = await repository.get_by_id(tenant_id=tenant_id, request_id=request_id, for_update=True)
    if request is None or recycle_mode(request.action_snapshot) is None:
        return
    if request.execution_state not in (
        KnowledgeSpaceFileChangeExecutionState.QUEUED,
        KnowledgeSpaceFileChangeExecutionState.APPLYING,
    ):
        return
    checkpoint = dict(request.execution_checkpoint or {})
    snapshot = dict(request.result_snapshot or {})
    if succeeded:
        request.execution_state = KnowledgeSpaceFileChangeExecutionState.APPLIED
        checkpoint.pop("failure_reason", None)
        snapshot["recycle_completed"] = True
    else:
        request.execution_state = KnowledgeSpaceFileChangeExecutionState.FAILED
        checkpoint["failure_reason"] = (error_message or "Recycle-bin change failed")[:1000]
    checkpoint["recycle_finished_at"] = datetime.now(UTC).isoformat()
    request.execution_checkpoint = checkpoint
    request.result_snapshot = snapshot
    await repository.save(request)


async def cancel_space_restore_requests(space_id: int, *, operator_id: int, operator_name: str) -> None:
    from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository

    tenant_id = get_current_tenant_id()
    if tenant_id is None:
        raise RuntimeError("tenant context required to cancel recycle approvals")
    row = KnowledgeSpaceFileChangeRequest
    async with get_async_db_session() as session:
        requests = (await session.exec(select(row).where(
            row.tenant_id == tenant_id, row.space_id == space_id, row.action == "restore",
            col(row.execution_state).in_(("not_started", "queued", "applying")),
        ))).all()
    for request in requests:
        reason = "The knowledge space was deleted."
        if request.execution_state == KnowledgeSpaceFileChangeExecutionState.NOT_STARTED:
            if request.approval_instance_id is not None:
                await ApprovalInstanceRepository.cancel_pending_instance(
                    instance_id=request.approval_instance_id, operator_user_id=operator_id,
                    operator_user_name=operator_name, reason=reason,
                )
        else:
            await finish_recycle_approval(request.id, succeeded=False, error_message=reason)
