"""Route recycle work and sweep durable, per-tenant state."""

from datetime import timedelta

from loguru import logger
from sqlalchemy import exists, or_
from sqlmodel import col, select

from bisheng.core.context.tenant import bypass_tenant_filter, current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.database.models.tenant import Tenant
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    KnowledgeSpaceRecycleEntry as Entry,
    KnowledgeSpaceRecycleIndexState as IndexState,
    KnowledgeSpaceRecycleMember as Member,
    RecycleState,
)
from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as repo
from bisheng.worker._asyncio_utils import run_async_task
from bisheng.worker.main import bisheng_celery


@bisheng_celery.task(queue="knowledge_celery")
def process_space_recycle_entry(tenant_id: int, entry_id: int) -> None:
    from bisheng.knowledge.domain.services.knowledge_space_recycle_worker import process_entry

    token = current_tenant_id.set(tenant_id)
    try:
        run_async_task(lambda: process_entry(tenant_id, entry_id))
    finally:
        current_tenant_id.reset(token)


async def _tenant_ids() -> list[int]:
    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            return list((await session.exec(select(Tenant.id).where(Tenant.status == "active"))).all())


async def _scan_tenant(tenant_id: int, *, expiration: bool) -> tuple[list[int], bool]:
    from bisheng.knowledge.domain.services.knowledge_space_recycle_service import next_purge_day, utc_now

    token = current_tenant_id.set(tenant_id)
    try:
        async with get_async_db_session() as session:
            async with session.begin():
                now = utc_now()
                retry_ready = or_(col(Entry.next_attempt_at).is_(None), Entry.next_attempt_at <= now)
                base = select(Entry).where(Entry.tenant_id == tenant_id, retry_ready)
                if expiration:
                    query = base.where(
                        Entry.expire_at <= now,
                        or_(Entry.state == RecycleState.TRASHED, (Entry.state == RecycleState.PURGE_FAILED)
                            & (Entry.operation_source == "SYSTEM")),
                    ).order_by(col(Entry.expire_at), col(Entry.id)).limit(200)
                else:
                    pending_index = exists(
                        select(IndexState.resource_id).join(
                            Member, (Member.tenant_id == IndexState.tenant_id)
                            & (Member.resource_id == IndexState.resource_id),
                        ).where(Member.tenant_id == tenant_id, Member.entry_id == Entry.id,
                                IndexState.version != IndexState.applied_version)
                    ).correlate(Entry)
                    query = base.where(or_(
                        col(Entry.state).in_((RecycleState.DELETING, RecycleState.RESTORING, RecycleState.PURGING,
                                             RecycleState.SPACE_PURGING)),
                        (Entry.state == RecycleState.TRASHED) & pending_index,
                    )).order_by(col(Entry.next_attempt_at), col(Entry.id)).limit(200)
                entries = (await session.exec(query if expiration else query.with_for_update())).all()
                if expiration:
                    for space_id in sorted({entry.space_id for entry in entries}):
                        await repo.get_space(session, tenant_id, space_id, lock=True)
                ids = []
                for entry in entries:
                    if expiration:
                        entry = await session.get(Entry, entry.id, populate_existing=True, with_for_update=True)
                        if entry is None or entry.state not in (RecycleState.TRASHED, RecycleState.PURGE_FAILED):
                            continue
                        if entry.next_attempt_at is not None and entry.next_attempt_at > now:
                            continue
                        if await repo.restore_pending_ids(
                            session, tenant_id, entry.space_id, [entry.resource_id], lock=True,
                        ):
                            entry.next_attempt_at = next_purge_day(now)
                            continue
                        if await repo.space_is_deleting(session, tenant_id, entry.space_id):
                            entry.next_attempt_at = next_purge_day(now)
                            continue
                        entry.state = RecycleState.PURGING
                        entry.requested_by = 0
                        entry.requested_by_name = None
                        entry.audit_identity = None
                        entry.operation_source = "SYSTEM"
                        entry.operation_at = now
                    entry.next_attempt_at = now + timedelta(minutes=1)
                    session.add(entry)
                    ids.append(entry.id)
                return ids, len(entries) >= 200
    finally:
        current_tenant_id.reset(token)


def _dispatch_scan(expiration: bool) -> None:
    for tenant_id in run_async_task(_tenant_ids):
        try:
            ids, more = run_async_task(lambda: _scan_tenant(tenant_id, expiration=expiration))
            for entry_id in ids:
                process_space_recycle_entry.apply_async(args=[tenant_id, entry_id], headers={"tenant_id": tenant_id})
            if expiration and more:
                sweep_expired_space_recycle_for_tenant.apply_async(args=[tenant_id], headers={"tenant_id": tenant_id})
        except Exception:
            logger.exception("Recycle task sweep failed for tenant {}", tenant_id)


@bisheng_celery.task(queue="celery")
def sweep_pending_space_recycle() -> None:
    _dispatch_scan(False)


@bisheng_celery.task(queue="celery")
def sweep_expired_space_recycle() -> None:
    _dispatch_scan(True)


@bisheng_celery.task(queue="celery")
def sweep_expired_space_recycle_for_tenant(tenant_id: int) -> None:
    ids, more = run_async_task(lambda: _scan_tenant(tenant_id, expiration=True))
    for entry_id in ids:
        process_space_recycle_entry.apply_async(args=[tenant_id, entry_id], headers={"tenant_id": tenant_id})
    if more:
        sweep_expired_space_recycle_for_tenant.apply_async(args=[tenant_id], headers={"tenant_id": tenant_id})
