"""Approval scenario handler for a viewer's staged upload batch (F027).

The approval centre knows nothing about files. This handler is the seam:

* it renders the batch (space, target folder, file list) for the approver;
* it resolves approvers from the *space* roster — never from the applicant;
* on approval it hands the batch to the execution orchestrator, which is the
  only place allowed to materialise knowledge files;
* on every terminal exit other than approval it releases the staged bytes.

Two deliberate boundaries:

1. **Execution is injected, not imported.** The orchestrator belongs to the
   knowledge module and is heavy (MinIO, upload pipeline, FGA). Injecting it
   keeps this handler testable and keeps an import cycle from forming
   ``approval → knowledge → approval``.
2. **Cleanup is idempotent and per-instance.** A callback that arrives twice
   (Celery redelivery, an operator clicking cancel twice) must not delete a
   second time — the row is moved out of an *active* state first, and only the
   caller that won that move deletes.
"""

from __future__ import annotations

import logging

from bisheng.knowledge.domain.models.knowledge_upload_approval import ACTIVE_STATUSES, UploadApprovalStatus
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository

logger = logging.getLogger(__name__)

SCENARIO_CODE = "knowledge_space_upload_request"


async def _resolve_space_roles(space_id: int, req) -> tuple[list[int], list[int]]:
    """Direct owner/manager users of the space, through F048 grants.

    Reused from the join-approval handler on purpose: both scenarios ask the
    same question ("who currently owns / manages this space?"), and a second
    copy of the FGA query plus its DB fallback would drift from the first.
    """
    from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
        _resolve_space_permission_roles,
    )

    return await _resolve_space_permission_roles(space_id, req)


async def _execute_approved(instance_id: int, payload_snapshot: dict) -> dict:
    """Default executor: the knowledge-side orchestrator (Wave 3)."""
    from bisheng.knowledge.application.upload_approval_execution import execute_approved_upload

    return await execute_approved_upload(instance_id=instance_id, payload_snapshot=payload_snapshot)


async def _delete_staging(*, tenant_id: int, request_id: int, manifest) -> int:
    from bisheng.knowledge.application.upload_approval_staging import delete_batch

    return await delete_batch(tenant_id=tenant_id, request_id=request_id, manifest=manifest)


def _tenant_of(payload_snapshot: dict) -> int | None:
    value = (payload_snapshot or {}).get("tenant_id")
    if type(value) is int and value > 0:
        return value
    from bisheng.core.context.tenant import get_current_tenant_id

    return get_current_tenant_id()


class KnowledgeSpaceUploadScenarioHandler:
    scenario_code = SCENARIO_CODE

    #: File lists longer than this are truncated in the approval detail. An
    #: approver reads the summary and the first screens; the full manifest
    #: stays on the staging row and is what execution actually replays.
    DETAIL_FILE_LIMIT = 200

    def __init__(
        self,
        *,
        session_factory=None,
        repository: UploadApprovalRepository | None = None,
        delete_staging=None,
        execute=None,
        resolve_space_roles=None,
    ):
        self._session_factory = session_factory
        self._repository = repository or UploadApprovalRepository()
        self._delete_staging = delete_staging or _delete_staging
        self._execute = execute or _execute_approved
        self._resolve_space_roles = resolve_space_roles or _resolve_space_roles

    # ── rendering ────────────────────────────────────────────────────────────

    async def build_title(self, req) -> str:
        payload = req.payload_snapshot or {}
        space_name = payload.get("space_name") or req.business_resource_id
        count = payload.get("file_count") or 0
        return f"{space_name} 上传申请（{count} 个文件）"  # noqa: RUF001

    async def build_detail(self, req) -> dict:
        payload = req.payload_snapshot or {}
        files = [dict(item) for item in (payload.get("files") or [])]
        return {
            # The approval detail renders from `detail_snapshot`, so anything the
            # panel needs to *act* on must be here — not only in the payload.
            # Missing `request_id` silently disabled the file preview link.
            "request_id": payload.get("request_id"),
            "space_id": payload.get("space_id"),
            "space_name": payload.get("space_name") or req.business_resource_id,
            "parent_id": payload.get("parent_id"),
            "parent_name": payload.get("parent_name") or "",
            "file_count": payload.get("file_count") or 0,
            "total_bytes": payload.get("total_bytes") or 0,
            "files": files[: self.DETAIL_FILE_LIMIT],
            "files_truncated": len(files) > self.DETAIL_FILE_LIMIT,
        }

    async def build_business_link(self, req) -> dict:
        payload = req.payload_snapshot or {}
        return {"space_id": payload.get("space_id"), "parent_id": payload.get("parent_id")}

    # ── approvers ────────────────────────────────────────────────────────────

    async def resolve_approvers(self, node_config: dict, req) -> list[int]:
        sources = node_config.get("sources") or []
        if not sources:
            flat = node_config.get("approver_user_ids") or node_config.get("user_ids") or []
            return [int(one) for one in flat]

        from bisheng.approval.domain.services.approver_resolver import resolve_approvers_from_sources

        space_source_types = {"knowledge_space_owner", "knowledge_space_manager", "space_admin"}
        owner_ids: list[int] = []
        manager_ids: list[int] = []
        if any(source.get("type") in space_source_types for source in sources):
            space_id = (req.payload_snapshot or {}).get("space_id") or req.business_resource_id
            if space_id:
                owner_ids, manager_ids = await self._resolve_space_roles(int(space_id), req)

        seen: set[int] = set()
        result: list[int] = []

        def add(user_id: int) -> None:
            if user_id not in seen:
                seen.add(user_id)
                result.append(user_id)

        for source in sources:
            source_type = source.get("type", "")
            if source_type == "knowledge_space_owner":
                for user_id in owner_ids:
                    add(user_id)
            elif source_type in ("knowledge_space_manager", "space_admin"):
                for user_id in manager_ids:
                    add(user_id)

        generic = [source for source in sources if source.get("type") not in space_source_types]
        if generic:
            for user_id in await resolve_approvers_from_sources(generic, req):
                add(user_id)

        return result

    # ── lifecycle ────────────────────────────────────────────────────────────

    async def on_approved(self, instance_id: int, payload_snapshot: dict) -> dict:
        return await self._execute(instance_id, payload_snapshot or {})

    async def on_rejected(self, instance_id: int, payload_snapshot: dict, reason: str | None) -> None:
        await self._close(instance_id, payload_snapshot, UploadApprovalStatus.REJECTED)

    async def on_withdrawn(self, instance_id: int, payload_snapshot: dict, reason: str | None) -> None:
        await self._close(instance_id, payload_snapshot, UploadApprovalStatus.WITHDRAWN)

    async def on_cancelled(self, instance_id: int, payload_snapshot: dict, reason: str | None) -> None:
        await self._close(instance_id, payload_snapshot, UploadApprovalStatus.CANCELLED)

    async def _close(self, instance_id: int, payload_snapshot: dict, status: str) -> None:
        tenant_id = _tenant_of(payload_snapshot)
        if tenant_id is None:
            logger.warning("upload approval: no tenant for instance=%s, refusing to touch staging", instance_id)
            return

        request_id: int | None = None
        manifest: list[dict] = []
        async with self._session() as session:
            row = await self._repository.afind_by_instance(session, tenant_id=int(tenant_id), instance_id=instance_id)
            if row is None:
                logger.warning("upload approval: no batch row for instance=%s (tenant=%s)", instance_id, tenant_id)
                return
            if row.status not in ACTIVE_STATUSES:
                # Already finished (executed deletes its own bytes) or already
                # closed by an earlier callback. Nothing may be deleted twice.
                logger.info("upload approval: instance=%s already %s, skipping cleanup", instance_id, row.status)
                return
            moved = await self._repository.acas_status(
                session,
                tenant_id=int(tenant_id),
                request_id=row.id,
                expect=ACTIVE_STATUSES,
                to=status,
            )
            await session.commit()
            if not moved:
                logger.info("upload approval: instance=%s lost the close race, skipping cleanup", instance_id)
                return
            request_id, manifest = int(row.id), list(row.file_manifest or [])

        try:
            await self._delete_staging(tenant_id=int(tenant_id), request_id=request_id, manifest=manifest)
        except Exception:
            logger.exception(
                "upload approval: staging cleanup failed tenant=%s request=%s status=%s",
                tenant_id,
                request_id,
                status,
            )

    def _session(self):
        if self._session_factory is not None:
            return self._session_factory()
        from bisheng.core.database import get_async_db_session

        return get_async_db_session()
