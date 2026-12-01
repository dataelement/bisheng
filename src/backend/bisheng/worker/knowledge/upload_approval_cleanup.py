"""Sweep abandoned upload-approval drafts (F027).

A batch is only *submitted* once every declared file has arrived; until then it
is a draft that a closed browser tab leaves behind forever. Those drafts are the
one part of this feature that may expire on its own — a submitted request is
explicitly kept until an approver decides or someone cancels it (AC-26), so this
scan filters on ``status='draft'`` alone and never touches a pending batch.

Interval is hourly: a draft costs object storage, but losing a slow upload
half-way through would be worse than an hour of extra bytes.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from loguru import logger

from bisheng.core.context.tenant import bypass_tenant_filter, tenant_execution_scope
from bisheng.core.database import get_async_db_session
from bisheng.knowledge.domain.models.knowledge_upload_approval import UploadApprovalStatus
from bisheng.knowledge.domain.repositories.upload_approval_repository import UploadApprovalRepository
from bisheng.worker._asyncio_utils import run_async_task
from bisheng.worker.information.reconcile import _active_tenant_ids
from bisheng.worker.main import bisheng_celery

#: How long an unfinished batch may sit before it is treated as abandoned.
DRAFT_TTL_HOURS = 24
BATCH_PER_TENANT = 100


def session_factory():
    """Indirection so tests can supply their own session."""
    return get_async_db_session()


async def purge_tenant(tenant_id: int, *, before: datetime, staging=None, limit: int = BATCH_PER_TENANT) -> int:
    """Discard this tenant's drafts created before ``before``; return the count."""
    from bisheng.knowledge.application import upload_approval_staging

    staging = staging or upload_approval_staging
    repository = UploadApprovalRepository()
    purged = 0
    with tenant_execution_scope(int(tenant_id)):
        async with session_factory()() as session:
            drafts = await repository.alist_expired_drafts(
                session, tenant_id=int(tenant_id), before=before, limit=limit
            )
            claimed: list[tuple[int, list]] = []
            for row in drafts:
                moved = await repository.acas_status(
                    session,
                    tenant_id=int(tenant_id),
                    request_id=int(row.id),
                    expect=UploadApprovalStatus.DRAFT,
                    to=UploadApprovalStatus.DISCARDED,
                )
                if moved:
                    claimed.append((int(row.id), list(row.file_manifest or [])))
            await session.commit()

        for request_id, manifest in claimed:
            try:
                await staging.delete_batch(tenant_id=int(tenant_id), request_id=request_id, manifest=manifest)
                purged += 1
            except Exception:
                logger.opt(exception=True).warning(
                    "upload approval: draft cleanup failed tenant={} request={}", tenant_id, request_id
                )
    return purged


async def scan() -> int:
    before = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=DRAFT_TTL_HOURS)
    with bypass_tenant_filter():
        tenants = await _active_tenant_ids()
    total = 0
    for tenant in tenants:
        total += await purge_tenant(tenant, before=before)
    return total


@bisheng_celery.task(queue="knowledge_celery")
def purge_expired_upload_drafts():
    return run_async_task(scan)
