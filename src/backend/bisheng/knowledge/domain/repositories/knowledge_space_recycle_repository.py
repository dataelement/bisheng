"""Database queries shared by recycle actions, readers and workers."""

from collections.abc import Iterable

from sqlalchemy import case, delete, exists, func, or_
from sqlmodel import col, select

from bisheng.core.database import get_async_db_session
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFile
from bisheng.knowledge.domain.models.knowledge_space_file_change_request import (
    KnowledgeSpaceFileChangeRequest,
)
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    KnowledgeSpaceRecycleEntry as Entry,
    KnowledgeSpaceRecycleIndexState as IndexState,
    KnowledgeSpaceRecycleMember as Member,
    RecycleState,
)

SPACE_RESOURCE_TYPE = -1
MAX_PENDING_IDS = 500


def file_rows(tenant_id: int, space_id: int):
    return select(KnowledgeFile).where(KnowledgeFile.tenant_id == tenant_id, KnowledgeFile.knowledge_id == space_id)


def entry_size():
    """Older folder entries stored zero. Count only files in that deletion, never by path."""
    member_bytes = (
        select(func.sum(KnowledgeFile.file_size))
        .select_from(Member)
        .join(KnowledgeFile, col(KnowledgeFile.id) == col(Member.resource_id))
        .where(
            Member.tenant_id == Entry.tenant_id, Member.space_id == Entry.space_id, Member.entry_id == Entry.id,
            KnowledgeFile.tenant_id == Entry.tenant_id, KnowledgeFile.knowledge_id == Entry.space_id,
            Member.file_type == FileType.FILE.value,
        )
        .correlate(Entry)
        .scalar_subquery()
    )
    return case(
        ((Entry.file_type == FileType.DIR.value) & (Entry.file_size == 0), func.coalesce(member_bytes, 0)),
        else_=Entry.file_size,
    )


def entry_rows(tenant_id: int, space_id: int, *columns):
    return select(Entry, *columns).where(Entry.tenant_id == tenant_id, Entry.space_id == space_id)


async def get_space(session, tenant_id: int, space_id: int, *, lock: bool = False):
    query = select(Knowledge).where(
        Knowledge.id == space_id, Knowledge.tenant_id == tenant_id, Knowledge.type == KnowledgeTypeEnum.SPACE.value,
    )
    if lock:
        query = query.with_for_update()
    return (await session.exec(query)).first()


async def space_is_deleting(session, tenant_id: int, space_id: int) -> bool:
    query = select(Entry.id).where(
        Entry.tenant_id == tenant_id, Entry.space_id == space_id, Entry.state == RecycleState.SPACE_PURGING,
    ).limit(1)
    return (await session.exec(query)).first() is not None


def member_query(tenant_id: int, space_id: int, states: tuple[str, ...] = RecycleState.ACTIVE):
    return (
        select(Member.resource_id)
        .join(Entry, col(Entry.id) == col(Member.entry_id))
        .where(Member.tenant_id == tenant_id, Member.space_id == space_id,
               Entry.tenant_id == tenant_id, col(Entry.state).in_(states))
    )


async def folder_is_unavailable(session, tenant_id: int, space_id: int, folder_id: int, *, listing: bool) -> bool:
    # Queued deletions remain visible until trashed, but no longer accept writes.
    states = RecycleState.HIDDEN if listing else RecycleState.ACTIVE
    query = member_query(tenant_id, space_id, states).where(Member.resource_id == folder_id)
    return (await session.exec(query)).first() is not None


def hidden_file_predicate():
    """Use by SQL file lists and counts; queue-only entries remain in normal views."""
    return exists(
        select(Member.resource_id).join(Entry, col(Entry.id) == col(Member.entry_id)).where(
            Member.tenant_id == KnowledgeFile.tenant_id,
            Member.space_id == KnowledgeFile.knowledge_id,
            Member.resource_id == KnowledgeFile.id,
            Entry.tenant_id == Member.tenant_id,
            col(Entry.state).in_(RecycleState.HIDDEN),
        )
    ).correlate(KnowledgeFile)


async def hidden_ids(tenant_id: int, space_ids: Iterable[int]) -> set[int]:
    ids: set[int] = set()
    async with get_async_db_session() as session:
        for space_id in set(space_ids):
            ids.update((await session.exec(member_query(tenant_id, space_id, RecycleState.HIDDEN))).all())
    return ids


async def pending_ids(tenant_id: int, space_id: int) -> list[int]:
    async with get_async_db_session() as session:
        query = select(IndexState.resource_id).where(
            IndexState.tenant_id == tenant_id,
            IndexState.space_id == space_id,
            or_(
                IndexState.version != IndexState.applied_version,
                col(IndexState.resource_id).in_(member_query(tenant_id, space_id, (RecycleState.RESTORING,))),
            ),
        ).order_by(col(IndexState.resource_id)).limit(MAX_PENDING_IDS + 1)
        return list((await session.exec(query)).all())


async def is_recycle_locked(tenant_id: int, space_id: int, resource_id: int) -> bool:
    return bool(await locked_ids(tenant_id, space_id, [resource_id]))


async def locked_ids(tenant_id: int, space_id: int, resource_ids: Iterable[int]) -> set[int]:
    ids = list(dict.fromkeys(resource_ids))
    if not ids:
        return set()
    async with get_async_db_session() as session:
        if await space_is_deleting(session, tenant_id, space_id):
            return set(ids)
        locked = set()
        for start in range(0, len(ids), MAX_PENDING_IDS):
            query = member_query(tenant_id, space_id).where(
                col(Member.resource_id).in_(ids[start : start + MAX_PENDING_IDS]),
            )
            locked.update((await session.exec(query)).all())
        return locked


async def move_overlaps_recycle(session, tenant_id: int, root: KnowledgeFile, *, cross_space: bool) -> bool:
    scope = member_query(tenant_id, root.knowledge_id)
    if not cross_space or root.file_type != FileType.DIR.value:
        scope = scope.where(Member.resource_id == root.id)
    else:
        prefix = f"{root.file_level_path or ''}/{root.id}"
        scope = scope.join(KnowledgeFile, col(KnowledgeFile.id) == col(Member.resource_id)).where(
            KnowledgeFile.tenant_id == tenant_id,
            or_(KnowledgeFile.id == root.id, KnowledgeFile.file_level_path == prefix,
                col(KnowledgeFile.file_level_path).startswith(f"{prefix}/")),
        )
    return (await session.exec(scope.limit(1))).first() is not None


async def load_entry(session, tenant_id: int, space_id: int, resource_id: int, *, lock: bool = False):
    query = entry_rows(tenant_id, space_id).join(Member, col(Member.entry_id) == col(Entry.id)).where(
        Entry.resource_id == resource_id, Member.resource_id == resource_id, Member.tenant_id == tenant_id,
        col(Entry.state).in_(RecycleState.ACTIVE),
    )
    return (await session.exec(query.with_for_update() if lock else query)).first()


def _restore_filters(tenant_id: int, space_id: int, ids: list[int]):
    record = KnowledgeSpaceFileChangeRequest
    return (
        record.tenant_id == tenant_id, record.space_id == space_id, col(record.resource_id).in_(ids),
        record.action == "restore", col(record.execution_state).in_(("not_started", "queued", "applying")),
    )


async def pending_restores(session, tenant_id: int, space_id: int, ids: list[int]):
    if not ids:
        return []
    record = KnowledgeSpaceFileChangeRequest
    query = select(
        record.resource_id, record.id, record.applicant_user_id, record.approval_instance_id, record.execution_state,
    ).where(*_restore_filters(tenant_id, space_id, ids))
    return (await session.exec(query)).all()


async def restore_pending_ids(session, tenant_id: int, space_id: int, ids: list[int], *, lock: bool = False) -> set[int]:
    if not ids:
        return set()
    query = select(KnowledgeSpaceFileChangeRequest.resource_id).where(*_restore_filters(tenant_id, space_id, ids))
    return set((await session.exec(query.with_for_update() if lock else query)).all())


async def entry_members(session, entry: Entry) -> list[Member]:
    query = select(Member).where(Member.tenant_id == entry.tenant_id, Member.entry_id == entry.id)
    return list((await session.exec(query.order_by(col(Member.resource_id)))).all())


async def release_members(session, entry: Entry) -> None:
    await session.exec(delete(Member).where(Member.tenant_id == entry.tenant_id, Member.entry_id == entry.id))


async def descendants(session, tenant_id: int, root: KnowledgeFile) -> list[KnowledgeFile]:
    if root.file_type != FileType.DIR.value:
        return []
    prefix = f"{root.file_level_path or ''}/{root.id}"
    query = file_rows(tenant_id, root.knowledge_id).where(
        or_(KnowledgeFile.file_level_path == prefix, col(KnowledgeFile.file_level_path).startswith(f"{prefix}/"))
    ).order_by(col(KnowledgeFile.id))
    return list((await session.exec(query)).all())


async def set_index_goal(session, entry: Entry, *, hidden: bool) -> None:
    members = await entry_members(session, entry)
    file_ids = [member.resource_id for member in members if member.file_type == FileType.FILE.value]
    for offset in range(0, len(file_ids), 500):
        batch = file_ids[offset:offset + 500]
        query = select(IndexState).where(IndexState.tenant_id == entry.tenant_id,
                                         col(IndexState.resource_id).in_(batch)).order_by(col(IndexState.resource_id))
        existing = {row.resource_id: row for row in (await session.exec(query.with_for_update())).all()}
        for file_id in batch:
            state = existing.get(file_id)
            if state is None:
                state = IndexState(tenant_id=entry.tenant_id, space_id=entry.space_id, resource_id=file_id)
            state.space_id = entry.space_id
            state.version += 1
            state.desired_hidden = hidden
            session.add(state)


async def restore_name_conflicts(session, tenant_id: int, entry: Entry, parent: KnowledgeFile | None) -> bool:
    query = file_rows(tenant_id, entry.space_id).where(
        KnowledgeFile.file_name == entry.file_name,
        KnowledgeFile.id != entry.resource_id,
        ~hidden_file_predicate(),
    )
    if parent is None:
        query = query.where(or_(KnowledgeFile.file_level_path == "", KnowledgeFile.file_level_path.is_(None)))
    else:
        query = query.where(KnowledgeFile.file_level_path == f"{parent.file_level_path or ''}/{parent.id}")
    return (await session.exec(query.limit(1))).first() is not None


async def delete_statuses(tenant_id: int, space_id: int, resource_ids: Iterable[int]) -> dict[int, str]:
    """`deleting` while a delete is being applied, `pending` while a delete request awaits approval."""
    ids = list(dict.fromkeys(resource_ids))
    if not ids:
        return {}
    record = KnowledgeSpaceFileChangeRequest
    out: dict[int, str] = {}
    async with get_async_db_session() as session:
        for start in range(0, len(ids), MAX_PENDING_IDS):
            chunk = ids[start : start + MAX_PENDING_IDS]
            deleting = member_query(tenant_id, space_id, (RecycleState.DELETING,)).where(col(Member.resource_id).in_(chunk))
            for resource_id in (await session.exec(deleting)).all():
                out[int(resource_id)] = "deleting"
            pending = select(record.resource_id).where(
                record.tenant_id == tenant_id, record.space_id == space_id, col(record.resource_id).in_(chunk),
                record.action == "delete", record.execution_state == "not_started",
            )
            for resource_id in (await session.exec(pending)).all():
                out.setdefault(int(resource_id), "pending")
    return out
