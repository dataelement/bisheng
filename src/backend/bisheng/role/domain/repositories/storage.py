"""Byte-accurate storage admission shared by Work reservations and space registration."""

from time import time

from sqlalchemy import case, func
from sqlmodel import select

from bisheng.common.errcode.tenant_quota import QuotaUsageUnavailableError, TenantStorageQuotaExceededError
from bisheng.core.context.tenant import bypass_tenant_filter, strict_tenant_filter
from bisheng.database.models.tenant import Tenant
from bisheng.dsh.domain.models.work_files import WorkTask, WorkVersion
from bisheng.knowledge.domain.models.knowledge_file import PORTAL_USER_UPLOAD_FILE_SOURCES, FileSource, KnowledgeFile

GB = 1024**3


def _scope(column, tenant_id):
    return column.in_(tenant_id) if isinstance(tenant_id, list) else column == tenant_id


def work_filters(tenant_id, now):
    expired = (
        select(WorkTask.task_id)
        .where(
            WorkTask.tenant_id == WorkVersion.tenant_id,
            WorkTask.user_id == WorkVersion.user_id,
            WorkTask.version_id == WorkVersion.version_id,
            WorkTask.action == "upload",
            WorkTask.state == "reserved",
            WorkTask.deadline <= now,
        )
        .correlate(WorkVersion)
        .exists()
    )
    return (
        _scope(WorkVersion.tenant_id, tenant_id),
        WorkVersion.state != "deleted",
        (WorkVersion.state != "reserved") | ~expired,
    )


def chat_bytes(tenant_id, user_id=None):
    """Count the original once per owner, including hidden deliveries still downloadable from chat."""
    from bisheng.workstation.domain.models.library import LibraryChatItem as Item

    key = func.coalesce(Item.storage_key, Item.identity_key)
    originals = select(func.max(Item.size).label("bytes_used")).where(
        _scope(Item.tenant_id, tenant_id), Item.availability == "ready"
    )
    if user_id is not None:
        originals = originals.where(Item.user_id == user_id)
    grouped = originals.group_by(Item.tenant_id, Item.user_id, key).subquery()
    return select(func.coalesce(func.sum(grouped.c.bytes_used), 0))


def storage_bytes(tenant_id, user_id=None, *, now=None, library_only=False):
    """Use scalar sums so no Work and knowledge join can multiply the byte count."""
    work = select(func.coalesce(func.sum(WorkVersion.size), 0)).where(
        *work_filters(tenant_id, int(time()) if now is None else now)
    )
    if user_id is not None:
        work = work.where(WorkVersion.user_id == user_id)
    library = work.scalar_subquery() + chat_bytes(tenant_id, user_id).scalar_subquery()
    if library_only:
        return select(library)
    knowledge = select(func.coalesce(func.sum(KnowledgeFile.file_size), 0)).where(
        _scope(KnowledgeFile.tenant_id, tenant_id),
        KnowledgeFile.file_type == 1,
        KnowledgeFile.file_source.in_(
            (*PORTAL_USER_UPLOAD_FILE_SOURCES, FileSource.CHANNEL.value, FileSource.WEB_LINK.value)
        ),
    )
    if user_id is not None:
        knowledge = knowledge.where(KnowledgeFile.user_id == user_id)
    return select(library + knowledge.scalar_subquery())


async def work_usage(db, tenant_id, user_id, now):
    """Return one row even when a tenant has millions of owners/versions."""
    owned = WorkVersion.user_id == user_id
    active = owned & WorkVersion.state.in_(("reserved", "writing"))
    stmt = select(
        func.sum(WorkVersion.size),
        func.sum(case((owned, WorkVersion.size), else_=0)),
        func.count(case((active, 1))),
    ).where(*work_filters(tenant_id, now))
    return tuple(int(n or 0) for n in (await db.execute(stmt)).one())


async def lock_storage(db, tenant_id):
    """Lock before the first snapshot read. A capped parent must also serialize sibling writes."""

    async def node(tid):
        stmt = select(Tenant.id, Tenant.parent_tenant_id, Tenant.quota_config).where(
            Tenant.id == tid, Tenant.status == "active"
        )
        row = (await db.execute(stmt.with_for_update())).one_or_none()
        if not row:
            raise QuotaUsageUnavailableError(usage_state="UNAVAILABLE")
        return row

    leaf = await node(tenant_id)
    chain = [leaf]
    if leaf.parent_tenant_id is not None:
        chain.append(await node(leaf.parent_tenant_id))
    return chain


async def check_storage(db, chain, user_id, personal_limit, size, now):
    """Return only a violated scope, never another member's or child's data."""
    with strict_tenant_filter():
        if personal_limit is not None:
            used = await db.scalar(storage_bytes(chain[0].id, user_id, now=now))
            if int(used) + size > personal_limit:
                return "personal_quota"
    for node in chain:
        limit = (node.quota_config or {}).get("storage_gb", -1)
        if limit == -1:
            continue
        if node.parent_tenant_id is None:
            # The only cross-tenant result is a sum over this root's active children.
            children = select(Tenant.id).where(Tenant.parent_tenant_id == node.id, Tenant.status == "active")
            with bypass_tenant_filter():
                members = [node.id, *(await db.execute(children)).scalars()]
                used = await db.scalar(storage_bytes(members, now=now))
        else:
            with strict_tenant_filter():
                used = await db.scalar(storage_bytes(node.id, now=now))
        if int(used) + size > round(limit * GB):
            raise TenantStorageQuotaExceededError(
                used_gb=round(int(used) / GB, 3),
                quota_gb=limit,
                tenant_id=node.id,
                reason="root_hardcap" if node.parent_tenant_id is None else "tenant_limit",
            )
    return None
