"""Materialise an approved viewer upload batch (F027).

Runs inside the approval outbox worker, so everything here must survive being
replayed: the batch row records per-file progress and a retry only replays the
items whose ``state`` is not ``done`` (design decision 12).

Two constraints shape the code:

* **The executor is the applicant, not the approver.** Approvers may be ordinary
  users, department admins or tenant admins with no ``upload_file`` in this
  space; picking the approver would make the outcome depend on who clicked
  first. Executing as the applicant also matches a normal upload, where the
  uploader owns the file (decision 11).
* **Only the permission *source* changes.** `ApprovedUploadEvidence` replaces
  the ``upload_file`` check alone; visibility, quota, duplicate handling,
  registration, object write, FGA projection and parse dispatch all still run in
  the existing pipeline (C4, decision 4).

A directory batch rebuilds its tree here rather than through
``upload_folder_items``: that call is all-or-nothing for a whole tree and cannot
report which files landed, which is exactly what a resumable execution needs.
"""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.knowledge.application import upload_approval_staging
from bisheng.knowledge.domain.models.knowledge_upload_approval import (
    KnowledgeUploadApproval,
    UploadApprovalItemState,
    UploadApprovalStatus,
)
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository

logger = logging.getLogger(__name__)


class UploadApprovalEvidenceMismatch(ValueError):
    """The batch does not describe the space/destination being written to."""


class UploadApprovalBatchMissing(LookupError):
    """No staging row for this approval instance."""


@dataclass(frozen=True, slots=True)
class ApprovedUploadEvidence:
    """Proof that one specific batch was approved, for one specific destination.

    Deliberately narrow: it names a space and a target folder. It is not a
    capability token and carries no action set, so it cannot widen into "this
    user may upload here".
    """

    tenant_id: int
    request_id: int
    instance_id: int
    space_id: int
    parent_id: int | None

    async def verify_target(self, *, space_id: int, parent_id: int | None) -> None:
        """Refuse any destination other than this batch's own space and subtree."""
        if int(space_id) != self.space_id:
            raise UploadApprovalEvidenceMismatch(
                f"batch {self.request_id} targets space {self.space_id}, not {space_id}"
            )
        if self.parent_id is None:
            # Root-target batch: every folder of the space is inside its subtree.
            return
        if parent_id == self.parent_id:
            return
        if parent_id is None:
            raise UploadApprovalEvidenceMismatch(
                f"batch {self.request_id} targets folder {self.parent_id}, not the space root"
            )
        # A descendant folder is allowed because the batch itself created it; an
        # unrelated folder is not. Ancestors are recorded in the folder's
        # ``file_level_path``, so no recursive walk is needed.
        from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao

        folder = await KnowledgeFileDao.query_by_id(int(parent_id))
        if folder is None or int(folder.knowledge_id) != self.space_id:
            raise UploadApprovalEvidenceMismatch(f"folder {parent_id} is not in space {self.space_id}")
        ancestors = {int(part) for part in str(folder.file_level_path or "").split("/") if part}
        if self.parent_id not in ancestors:
            raise UploadApprovalEvidenceMismatch(
                f"folder {parent_id} is outside the approved subtree of {self.parent_id}"
            )


async def execute_approved_upload(*, instance_id: int, payload_snapshot: dict) -> dict:
    """Replay the staged batch of an approved instance. Never leaves it half-closed."""
    tenant_id = (payload_snapshot or {}).get("tenant_id")
    if type(tenant_id) is not int or tenant_id <= 0:
        raise UploadApprovalEvidenceMismatch("approval payload carries no tenant")
    repository = UploadApprovalRepository()

    with tenant_execution_scope(int(tenant_id)):
        from bisheng.core.database import get_async_db_session
        from bisheng.permission.application.identity import set_current_permission_actor

        # A worker thread is reused across tasks; a leftover contextual actor
        # would make `_check_identity` compare the applicant against somebody
        # else's identity.
        set_current_permission_actor(None)

        async with get_async_db_session() as session:
            row = await repository.afind_by_instance(session, tenant_id=int(tenant_id), instance_id=int(instance_id))
            if row is None:
                raise UploadApprovalBatchMissing(f"no upload batch for approval instance {instance_id}")
            if row.status == UploadApprovalStatus.EXECUTED:
                # A redelivered outbox must not upload twice.
                return {"status": "executed", "request_id": int(row.id), "already_executed": True}
            moved = await repository.acas_status(
                session,
                tenant_id=int(tenant_id),
                request_id=int(row.id),
                expect=(UploadApprovalStatus.PENDING, UploadApprovalStatus.FAILED, UploadApprovalStatus.EXECUTING),
                to=UploadApprovalStatus.EXECUTING,
                error_summary=None,
            )
            await session.commit()
            if not moved:
                return {"status": row.status, "request_id": int(row.id), "skipped": True}

        try:
            result = await _execute_row(row, repository)
        except BaseException as error:
            await _mark_failed(repository, row, error)
            raise
        return result


async def _execute_row(row: KnowledgeUploadApproval, repository: UploadApprovalRepository) -> dict:
    from bisheng.approval.domain.models.approval_instance import ApprovalInstanceStatus
    from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
    from bisheng.approval.domain.services.approval_service import ApprovalService
    from bisheng.common.errcode.knowledge_space import SpaceNotFoundError
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao

    instance = await ApprovalInstanceRepository.get_instance(int(row.instance_id))
    # `execute_failed` must stay replayable (AC-19): the approval centre moves the
    # instance there when execution fails, so requiring `approved` here made every
    # retry refuse itself — the batch could never recover.
    _REPLAYABLE = (ApprovalInstanceStatus.APPROVED, ApprovalInstanceStatus.EXECUTE_FAILED)
    if instance is None or instance.status not in _REPLAYABLE:
        raise UploadApprovalEvidenceMismatch(
            f"approval instance {row.instance_id} is {getattr(instance, 'status', 'missing')}, not approved"
        )

    applicant = ApprovalService._build_system_login_user(
        user_id=int(row.applicant_user_id),
        user_name=row.applicant_user_name,
        tenant_id=int(row.tenant_id),
    )
    evidence = ApprovedUploadEvidence(
        tenant_id=int(row.tenant_id),
        request_id=int(row.id),
        instance_id=int(row.instance_id),
        space_id=int(row.space_id),
        parent_id=int(row.parent_id) if row.parent_id is not None else None,
    )
    service = _build_service(applicant, evidence)

    space = await KnowledgeDao.aquery_by_id(int(row.space_id))
    if space is None:
        raise SpaceNotFoundError()
    # The applicant must still be able to see the destination (AC-17 / AC-22).
    target_type = "folder" if row.parent_id is not None else "knowledge_space"
    target_id = int(row.parent_id) if row.parent_id is not None else int(row.space_id)
    await service._require_action(target_type, target_id, "visible")
    if row.parent_id is not None:
        await service._get_folder_for_action(int(row.space_id), int(row.parent_id))

    manifest = [dict(item) for item in (row.file_manifest or [])]
    pending = [item for item in manifest if item.get("state") != UploadApprovalItemState.DONE]
    if not pending:
        await _finish(repository, row, manifest)
        # A redelivered outbox finds every item already done; the applicant was
        # told the first time.
        return {"status": "executed", "request_id": int(row.id), "file_count": int(row.file_count)}

    admission = await _provider_admission(service, int(row.space_id))
    folder_ids: dict[str, int] = {}
    if admission is not None:
        folder_ids = await _prepare_provider_tree(service, row, pending)

    done: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="f027-upload-") as workspace:
        for item in pending:
            if admission is None:
                file_id = await _execute_item(
                    service=service,
                    evidence=evidence,
                    row=row,
                    item=item,
                    workspace=Path(workspace),
                )
            else:
                file_id = await _execute_provider_item(
                    service=service,
                    row=row,
                    item=item,
                    parent_id=_provider_parent_id(row, item, folder_ids),
                    admission=admission,
                    space=space,
                )
            async with _session() as session:
                await repository.amark_item(
                    session,
                    tenant_id=int(row.tenant_id),
                    request_id=int(row.id),
                    index=int(item["index"]),
                    state=UploadApprovalItemState.DONE,
                    file_id=file_id,
                )
                await session.commit()
            done.append({**item, "state": UploadApprovalItemState.DONE, "file_id": file_id})
    final_manifest = _merge(manifest, done)
    await _finish(repository, row, final_manifest)
    await _notify_ingested(row, len(final_manifest))
    return {
        "status": "executed",
        "request_id": int(row.id),
        "file_count": int(row.file_count),
        "executed_file_ids": [item.get("file_id") for item in final_manifest],
    }


async def _execute_provider_item(
    *,
    service,
    row: KnowledgeUploadApproval,
    item: dict,
    parent_id: int | None,
    admission,
    space,
) -> int:
    """Replay one staged item to the external provider through the normal port.

    ``request_key`` is derived from the batch and item index, so a retried
    execution resolves the same provider operation instead of uploading the
    bytes twice. The staged digest is sent as the checksum the client declared —
    staging already verified it, and the provider uses it as its receipt.
    """
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao

    file_name = str(item.get("name"))
    data = await upload_approval_staging.open_item(item)

    async def chunks():
        yield data

    item_result = await service.upload_application_factory().acreate_provider_file(
        knowledge=space if space is not None else await KnowledgeDao.aquery_by_id(int(row.space_id)),
        parent_id=parent_id,
        request_key=f"f027:{int(row.id)}:{int(item['index'])}",
        file_name=file_name,
        byte_count=len(data),
        checksum=str(item.get("sha256") or "").lower(),
        chunks=chunks(),
        port=admission.port,
        user_limit=admission.user_limit,
        tenant_limit=admission.tenant_limit,
    )
    return int(item_result.file_id)


async def _provider_admission(service, space_id: int):
    """Rebuild the provider port for this space right now, or None for native."""
    from bisheng.knowledge.application.provider_upload_v1 import upload_admission
    from bisheng.knowledge.application.provider_v1_runtime import resolve_space_route

    route = await resolve_space_route(int(space_id))
    if route is None:
        return None
    admission = await upload_admission(service, route)
    if admission is None:
        raise UploadApprovalEvidenceMismatch(f"external upload to space {space_id} is not usable right now")
    return admission


async def _prepare_provider_tree(service, row: KnowledgeUploadApproval, items: list[dict]) -> dict[str, int]:
    """Create (or reuse) the remote folder tree and return relative_dir → folder id."""
    from bisheng.knowledge.application.provider_folder_upload import (
        ProviderFolderPrepareRequest,
        prepare_folder_tree,
    )

    paths = [str(item.get("relative_path") or item.get("name")) for item in items]
    if all("/" not in path for path in paths):
        return {}
    response = await prepare_folder_tree(
        service,
        int(row.space_id),
        ProviderFolderPrepareRequest(
            parent_id=int(row.parent_id) if row.parent_id is not None else None,
            paths=paths,
        ),
    )
    return {folder.relative_dir: int(folder.folder_id) for folder in response.folders}


async def _execute_item(
    *,
    service,
    evidence: ApprovedUploadEvidence,
    row: KnowledgeUploadApproval,
    item: dict,
    workspace: Path,
) -> int:
    """Materialise one staged item and return its knowledge-file id."""
    parts = [
        part
        for part in str(item.get("relative_path") or item.get("name") or "").replace("\\", "/").split("/")
        if part and part not in (".", "..")
    ]
    file_name = parts[-1] if parts else str(item.get("name"))
    dir_parts = parts[:-1]

    parent_id = int(row.parent_id) if row.parent_id is not None else None
    if dir_parts:
        parent_id = await _resolve_folder_chain(service, row, parent_id, dir_parts)

    # ``file_download`` strips everything before the first "_" as a legacy md5
    # prefix, so the staged digest leads and the real name survives intact.
    digest = str(item.get("sha256") or "")[:16] or "staged"
    local_path = workspace / f"{digest}_{file_name}"
    await upload_approval_staging.download_to_path(item, str(local_path))

    responses = await service.add_file(
        knowledge_id=int(row.space_id),
        file_path=[str(local_path)],
        parent_id=parent_id,
        audit=True,
        _approved_upload=evidence,
    )
    if not responses:
        raise UploadApprovalEvidenceMismatch(f"item {item.get('index')} produced no knowledge file")
    return int(responses[-1].id)


def _provider_parent_id(row: KnowledgeUploadApproval, item: dict, folder_ids: dict[str, int]) -> int | None:
    """Where this file goes: the drop point, or the batch-created folder for its dir."""
    parts = [
        part
        for part in str(item.get("relative_path") or item.get("name") or "").replace("\\", "/").split("/")
        if part and part not in (".", "..")
    ]
    dir_parts = parts[:-1]
    if dir_parts:
        return folder_ids.get("/".join(dir_parts))
    return int(row.parent_id) if row.parent_id is not None else None


async def _resolve_folder_chain(service, row, parent_id: int | None, dir_parts: list[str]) -> int:
    """Walk (and create) the directory chain, reusing folders a retry already made."""
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
    from bisheng.knowledge.domain.models.knowledge_space_file import SpaceFileDao

    space = await KnowledgeDao.aquery_by_id(int(row.space_id))
    node_id = parent_id
    node_path = ""
    if parent_id is not None:
        node = await service._get_folder_for_action(int(row.space_id), int(parent_id))
        node_path = f"{node.file_level_path}/{node.id}"
    for name in dir_parts:
        existing = await SpaceFileDao.aget_folder_by_name(int(row.space_id), name, node_path)
        if existing is not None:
            node_id = int(existing.id)
            node_path = f"{existing.file_level_path}/{existing.id}"
            continue
        created = await service.upload_application_factory().acreate_folder(
            knowledge=space, parent_id=node_id, folder_name=name
        )
        node_id = int(created.id)
        node_path = f"{created.file_level_path}/{created.id}"
    return int(node_id)


def _build_service(applicant, evidence: ApprovedUploadEvidence):
    """A request-less service bound to the applicant, admitting through evidence."""
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    service = KnowledgeSpaceService(request=None, login_user=applicant)
    service.upload_application_factory = lambda: _approved_application(service, evidence)
    return service


def _approved_application(service, evidence: ApprovedUploadEvidence):
    from bisheng.core.database import get_async_db_session
    from bisheng.knowledge.application.space_upload import SpaceUploadApplication

    async def admit(parent_type, parent_id, action):
        if action != "upload_file":
            return await service._require_action(parent_type, parent_id, action)
        # C4: the business target is still verified — only the *action* that the
        # approval replaced is skipped.
        await service._require_action(parent_type, parent_id, "visible")
        await evidence.verify_target(
            space_id=evidence.space_id,
            parent_id=(int(parent_id) if parent_type == "folder" else None),
        )

    return SpaceUploadApplication(
        login_user=service.login_user,
        session_factory=get_async_db_session,
        admit_upload=admit,
        make_permission_record=service._new_file_permission_record,
        actor_provider=service._permission_actor,
    )


def _session():
    from bisheng.core.database import get_async_db_session

    return get_async_db_session()


def _merge(manifest: list[dict], done: list[dict]) -> list[dict]:
    by_index = {int(item["index"]): item for item in done}
    return [by_index.get(int(item["index"]), item) for item in manifest]


async def _finish(repository: UploadApprovalRepository, row: KnowledgeUploadApproval, manifest: list[dict]) -> None:
    async with _session() as session:
        await repository.acas_status(
            session,
            tenant_id=int(row.tenant_id),
            request_id=int(row.id),
            expect=UploadApprovalStatus.EXECUTING,
            to=UploadApprovalStatus.EXECUTED,
            file_manifest=manifest,
        )
        await session.commit()
    try:
        await upload_approval_staging.delete_batch(
            tenant_id=int(row.tenant_id), request_id=int(row.id), manifest=manifest
        )
    except Exception:
        logger.exception("upload approval: could not clear staging for executed batch %s", row.id)


async def _mark_failed(
    repository: UploadApprovalRepository, row: KnowledgeUploadApproval, error: BaseException
) -> None:
    summary = f"{type(error).__name__}: {error}"[:2000]
    try:
        async with _session() as session:
            await repository.acas_status(
                session,
                tenant_id=int(row.tenant_id),
                request_id=int(row.id),
                expect=UploadApprovalStatus.EXECUTING,
                to=UploadApprovalStatus.FAILED,
                error_summary=summary,
            )
            await session.commit()
    except Exception:
        logger.exception("upload approval: could not record execution failure for batch %s", row.id)


async def _notify_ingested(row: KnowledgeUploadApproval, file_count: int) -> None:
    """AC-16: tell the applicant their batch is in the space.

    Statement only — the approval centre already sent "approved". This one is
    about the *files*, which is what the applicant actually waited for, and it
    carries no action: the deep link opens the request detail where the file
    list is visible.
    """
    try:
        from bisheng.core.database import get_async_db_session
        from bisheng.message.api.dependencies import get_message_service
        from bisheng.message.domain.services.notification_content import build_notify_content

        async with get_async_db_session() as session:
            message_service = await get_message_service(session)
            await message_service.send_generic_notify(
                # The applicant is the actor of the batch; no "@someone" prefix is
                # wanted, so the actor is left out of the content.
                sender=int(row.applicant_user_id),
                receiver_user_ids=[int(row.applicant_user_id)],
                content_item_list=build_notify_content(
                    action_code="knowledge_space_upload_ingested",
                    target_name=f"{file_count} 个文件",
                    business_type="approval_instance_id",
                    business_id=int(row.instance_id) if row.instance_id is not None else int(row.id),
                    scenario_code="knowledge_space_upload_request",
                ),
                action_code="knowledge_space_upload_ingested",
            )
    except Exception:
        logger.exception("upload approval: ingested notification failed for batch %s", row.id)
