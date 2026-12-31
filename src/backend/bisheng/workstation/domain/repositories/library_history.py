"""Tenant-scoped durable inbox and keyset history reconciliation for the personal library."""

from collections import defaultdict
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from time import time

from loguru import logger
from sqlalchemy import case, event, inspect, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, load_only
from sqlmodel import col, select

from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.core.database.retry import retry_on_transient_db_conflict
from bisheng.database.models.flow import FlowType
from bisheng.database.models.message import ChatMessage
from bisheng.database.models.session import MessageSession, SensitiveStatus
from bisheng.database.models.tenant import Tenant
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion as Research
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryPending, LibrarySync

BOOTSTRAP_PAGE = 100
REPAIR_SECONDS = 300
OBJECT_RECHECK = timedelta(days=7)
SOURCES = {"answer": ChatMessage, "research": Research}


def _record(session, connection, tenant_id, user_id, kind, source_id):
    if not tenant_id or not user_id or not source_id:
        return
    pending = LibraryPending(tenant_id=tenant_id, user_id=user_id, source_kind=kind, source_id=str(source_id))
    try:
        # A rolling deployment may still be creating the projection tables. Never
        # let the auxiliary insert roll back a successful answer. Scans repair gaps.
        with connection.begin_nested():
            connection.execute(LibraryPending.__table__.insert().values(**pending.model_dump()))
        session.info.setdefault("library_pending", []).append((tenant_id, pending.id))
    except SQLAlchemyError as exc:
        logger.warning("Library notification deferred to reconciliation ({})", type(exc).__name__)


def _delivery(_mapper, connection, row):
    state = inspect(row)
    if isinstance(row, ChatMessage):
        if not row.is_bot or row.category != "agent_answer" or row.type != "end":
            return
        if not row.files and not state.attrs.files.history.deleted:
            return
        kind = "answer"
    else:
        if not row.output_result and not state.attrs.output_result.history.deleted:
            return
        kind = "research"
    _record(state.session, connection, row.tenant_id, row.user_id, kind, row.id)


def _changed(mapper, connection, row):
    fields = ("files", "extra", "sensitive_status") if isinstance(row, ChatMessage) else ("output_result", "status")
    if any(inspect(row).attrs[field].history.has_changes() for field in fields):
        _delivery(mapper, connection, row)


def _deleted(session):
    for tenant, user, chat_id in session.info.pop("deleted_owned_sessions", ()):
        _record(session, session.connection(), tenant, user, "deleted", chat_id)


def _committed(session):
    if not session.in_nested_transaction():
        for tenant_id, job_id in session.info.pop("library_pending", ()):
            if _wake:
                _wake(tenant_id, job_id)


def _ended(session, transaction):
    if transaction.parent is None:
        session.info.pop("library_pending", None)
        session.info.pop("deleted_owned_sessions", None)


_wake = None
_LISTENERS = [
    (model, name, _changed if name == "after_update" else _delivery)
    for model in SOURCES.values()
    for name in ("after_insert", "after_update", "after_delete")
]
_LISTENERS.extend(
    [
        (Session, "before_commit", _deleted),
        (Session, "after_commit", _committed),
        (Session, "after_transaction_end", _ended),
    ]
)


def register_deliveries(wake=None):
    global _wake
    _wake = wake
    for model, name, listener in _LISTENERS:
        if not event.contains(model, name, listener):
            event.listen(model, name, listener)


def _key(kind, value):
    return int(value) if kind == "answer" else value


@retry_on_transient_db_conflict()
async def scan_page(tenant_id, kind, limit=BOOTSTRAP_PAGE, *, matches=None):
    """Commit the high-water mark, cursor and durable work as a single unit."""
    model = SOURCES[kind]
    now = int(time())
    async with get_async_db_session() as db:
        # FOR UPDATE on an absent InnoDB key grants competing gap locks, then
        # both inserts deadlock. Probe first and let the PK elect the creator.
        identity = (tenant_id, kind)
        sync = await db.get(LibrarySync, identity)
        if sync is None:
            try:
                sync = LibrarySync(tenant_id=tenant_id, source_kind=kind)
                db.add(sync)
                await db.flush()
            except IntegrityError:
                # Duplicate-key checks retain shared record locks until ROLLBACK.
                # Release them before observing the winning cursor in a fresh
                # snapshot; upgrading the losing locks would itself deadlock.
                await db.rollback()
                if await db.get(LibrarySync, identity) is None:
                    raise
                return
        elif sync.next_at > now:
            return
        else:
            sync = await db.get(LibrarySync, identity, with_for_update=True, populate_existing=True)
            if sync.next_at > now:
                return
        # Legacy progress used (creation time, id). Restart that in-flight page series
        # rather than interpreting a time-ordered boundary as a primary-key boundary.
        if not sync.initial_done and sync.upper_at:
            sync.cursor_id = sync.upper_id = ""
            sync.upper_at = sync.cursor_at = None
        if sync.initial_done and matches is None:
            return
        stamp = datetime.fromtimestamp(now, UTC).replace(tzinfo=None)
        # After bootstrap the timestamps track the last completed and current physical audit.
        # Audit the projection itself to recover missed deletes even if the source row is gone.
        if not sync.upper_id and sync.initial_done and sync.upper_at and stamp - sync.upper_at >= OBJECT_RECHECK:
            sync.cursor_at = stamp
        if sync.cursor_at:
            key = LibraryChatItem.item_id
            stmt = select(key.label("id"), LibraryChatItem.user_id, LibraryChatItem.source_id).where(
                LibraryChatItem.tenant_id == tenant_id,
                LibraryChatItem.source_kind == kind,
            )
        else:
            key = model.id
            stmt = select(key, model.user_id).where(model.tenant_id == tenant_id, col(model.user_id).is_not(None))
            if kind == "answer":
                stmt = stmt.where(
                    ChatMessage.is_bot == True,  # noqa: E712
                    ChatMessage.category == "agent_answer",
                    ChatMessage.type == "end",
                )
            if not sync.initial_done:
                stmt = stmt.where(col(model.files if kind == "answer" else model.output_result).is_not(None))

        def boundary(value):
            return value if sync.cursor_at else _key(kind, value)

        if not sync.upper_id:
            top = (await db.exec(stmt.order_by(col(key).desc()).limit(1))).first()
            sync.scanned = 0
            if top:
                sync.upper_id = str(top.id)
        if sync.upper_id:
            stmt = stmt.where(key <= boundary(sync.upper_id))
        if sync.cursor_id:
            stmt = stmt.where(key > boundary(sync.cursor_id))
        page = (await db.exec(stmt.order_by(key).limit(limit + 1))).all()
        batch = page[:limit]
        ids = [row.source_id if sync.cursor_at else str(row.id) for row in batch]
        skip = set()
        if ids:
            skip.update(
                (
                    await db.exec(
                        select(LibraryPending.source_id).where(
                            LibraryPending.tenant_id == tenant_id,
                            LibraryPending.source_kind == kind,
                            col(LibraryPending.source_id).in_(ids),
                        )
                    )
                ).all()
            )
            if sync.initial_done and not sync.cursor_at:
                # Compare manifests in two set reads. Never restat unchanged objects on a routine repair.
                sources = await db.exec(_source_query(tenant_id, kind, ids))
                indexed = defaultdict(list)
                for item in await db.exec(
                    select(LibraryChatItem).where(
                        LibraryChatItem.tenant_id == tenant_id,
                        LibraryChatItem.source_kind == kind,
                        col(LibraryChatItem.source_id).in_(ids),
                    )
                ):
                    indexed[item.source_id].append(item)
                current = {str(source.id): source for source in sources}
                skip.update(ref for ref in ids if matches(current.get(ref), kind, indexed[ref]))
        for row, ref in zip(batch, ids, strict=True):
            if ref not in skip:
                db.add(LibraryPending(tenant_id=tenant_id, user_id=row.user_id, source_kind=kind, source_id=ref))
                skip.add(ref)
            sync.cursor_id = str(row.id)
            sync.scanned += 1
        more = len(page) > limit
        if not more:
            if not sync.initial_done or sync.cursor_at or not sync.upper_at:
                sync.upper_at = stamp
            sync.initial_done = True
            sync.cursor_at = None
            sync.cursor_id = sync.upper_id = ""
        if sync.initial_done:
            sync.next_at = now + (REPAIR_SECONDS if more else 6 * 3600)
        continue_backfill = not sync.initial_done
        await db.commit()
        return continue_backfill


async def due_tenants(after=0):
    # System enumeration returns active IDs only. All business reads use tenant_execution_scope.
    now = int(time())
    pending = (
        select(LibraryPending.id).where(LibraryPending.tenant_id == Tenant.id, LibraryPending.next_at <= now).exists()
    )
    missing_or_due = [
        ~select(LibrarySync.tenant_id)
        .where(
            LibrarySync.tenant_id == Tenant.id,
            LibrarySync.source_kind == kind,
            LibrarySync.next_at > now,
        )
        .exists()
        for kind in SOURCES
    ]
    with bypass_tenant_filter():
        async with get_async_db_session() as db:
            return (
                await db.exec(
                    select(Tenant.id, case((pending, 1), else_=0))
                    .where(Tenant.status == "active", Tenant.id > after, or_(pending, *missing_or_due))
                    .order_by(Tenant.id)
                    .limit(100)
                )
            ).all()


async def state(user):
    async with get_async_db_session() as db:
        attempts = (
            await db.exec(
                select(LibraryPending.attempts)
                .where(LibraryPending.tenant_id == user.tenant_id, LibraryPending.user_id == user.user_id)
                .order_by(col(LibraryPending.attempts).desc())
                .limit(1)
            )
        ).first()
        if attempts is not None:
            return "partial" if attempts else "syncing"
        scans = (await db.exec(select(LibrarySync).where(LibrarySync.tenant_id == user.tenant_id))).all()
        return "complete" if {s.source_kind for s in scans if s.initial_done} == SOURCES.keys() else "syncing"


async def due(tenant_id, limit=80, job_id=None):
    async with get_async_db_session() as db:
        return (
            await db.exec(
                select(LibraryPending)
                .where(
                    LibraryPending.tenant_id == tenant_id,
                    LibraryPending.next_at <= int(time()),
                    LibraryPending.id == job_id if job_id else True,
                )
                .order_by(LibraryPending.next_at, LibraryPending.id)
                .limit(limit)
            )
        ).all()


def _source_query(tenant_id, kind, ids):
    model = SOURCES[kind]
    chat = model.chat_id if kind == "answer" else model.session_id
    columns = (
        (ChatMessage.files, ChatMessage.extra, ChatMessage.sensitive_status)
        if kind == "answer"
        else (Research.output_result, Research.status, Research.api_meta)
    )
    stmt = (
        select(model)
        .join(MessageSession, MessageSession.chat_id == chat)
        .where(
            model.tenant_id == tenant_id,
            MessageSession.tenant_id == tenant_id,
            MessageSession.user_id == model.user_id,
            col(MessageSession.api_subject_type).is_(None),
            MessageSession.is_delete == False,  # noqa: E712
            col(model.id).in_([_key(kind, value) for value in ids]),
            col(MessageSession.flow_type).in_((FlowType.WORKSTATION.value, FlowType.LINSIGHT.value)),
        )
        .options(load_only(model.id, model.tenant_id, model.user_id, model.create_time, chat, *columns))
    )
    if kind == "answer":
        stmt = stmt.where(
            ChatMessage.is_bot == True,  # noqa: E712
            ChatMessage.category == "agent_answer",
            ChatMessage.type == "end",
            # The session audit flag also covers later blocked prompts. Check this answer only.
            ChatMessage.sensitive_status == SensitiveStatus.PASS.value,
        )
    return stmt


async def _read(db, user, kind, ids, *, lock=False):
    subject = SessionSubject.natural_person(tenant_id=user.tenant_id, user_id=user.user_id)
    stmt = _source_query(user.tenant_id, kind, ids).where(SOURCES[kind].user_id == user.user_id)
    stmt = subject.filter_statement(stmt)
    return (await db.exec(stmt.with_for_update().execution_options(populate_existing=True) if lock else stmt)).all()


async def read_sources(user, ids_by_kind, *, lock_db=None):
    async with nullcontext(lock_db) if lock_db is not None else get_async_db_session() as db:
        return {
            (kind, str(source.id)): source
            for kind, ids in ids_by_kind.items()
            if ids
            for source in await _read(db, user, kind, ids, lock=lock_db is not None)
        }


@retry_on_transient_db_conflict()
async def reconcile(job, snapshot, items, retry=None, retain=()):
    """Lock the source and validate its manifest again after object IO."""
    async with get_async_db_session() as db:
        # Every event for this source reads the latest manifest. Coalesce old
        # retries only after the new projection has passed the same revision check.
        signals = (
            await db.exec(
                select(LibraryPending)
                .where(
                    LibraryPending.tenant_id == job.tenant_id,
                    LibraryPending.user_id == job.user_id,
                    LibraryPending.source_kind == job.source_kind,
                    LibraryPending.source_id == job.source_id,
                )
                .order_by(LibraryPending.id)
                .with_for_update()
            )
        ).all()
        current = next((entry for entry in signals if entry.id == job.id), None)
        if not current or current.attempts != job.attempts:
            return
        stmt = select(LibraryChatItem).where(
            LibraryChatItem.tenant_id == job.tenant_id, LibraryChatItem.user_id == job.user_id
        )
        if job.source_kind == "deleted":
            owner = (
                await db.exec(
                    select(MessageSession)
                    .where(
                        MessageSession.tenant_id == job.tenant_id,
                        MessageSession.user_id == job.user_id,
                        MessageSession.chat_id == job.source_id,
                    )
                    .with_for_update()
                )
            ).first()
            if owner and not owner.is_delete:
                await db.delete(current)
                await db.commit()
                return
            stmt = stmt.where(LibraryChatItem.chat_id == job.source_id)
        else:
            sources = await _read(db, job, job.source_kind, [job.source_id], lock=True)
            if (sources[0].model_dump() if sources else None) != snapshot:
                return
            stmt = stmt.where(
                LibraryChatItem.source_kind == job.source_kind, LibraryChatItem.source_id == job.source_id
            )
        old = {row.identity_key: row for row in (await db.exec(stmt.with_for_update())).all()}
        # Hiding removes a listing, never the underlying chat object or its storage usage.
        # The independent tombstone is checked by list, download and copy on every access.
        for item in items:
            prior = old.pop(item.identity_key, None)
            if prior:
                prior.sqlmodel_update(item.model_dump(exclude={"item_id"}))
            else:
                db.add(item)
        for identity, row in old.items():
            if identity not in retain:
                await db.delete(row)
        for signal in signals:
            if signal.id != job.id:
                await db.delete(signal)
        if retry:
            _retry(current, retry)
        else:
            await db.delete(current)
        await db.commit()


def _retry(job, reason):
    job.attempts += 1
    job.next_at = int(time()) + min(86400, 30 * 2 ** min(job.attempts, 12))
    job.failure = reason


async def defer(job, reason):
    async with get_async_db_session() as db:
        current = (
            await db.exec(
                select(LibraryPending)
                .where(LibraryPending.tenant_id == job.tenant_id, LibraryPending.id == job.id)
                .with_for_update()
            )
        ).first()
        if current and current.attempts == job.attempts:
            _retry(current, reason)
            await db.commit()
