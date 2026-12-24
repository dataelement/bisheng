"""Tenant-scoped durable inbox and keyset history reconciliation for the personal library."""

from contextlib import nullcontext
from time import time

from loguru import logger
from sqlalchemy import event, inspect, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, load_only
from sqlmodel import col, select

from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.core.database import get_async_db_session
from bisheng.core.database.retry import retry_on_transient_db_conflict
from bisheng.database.models.flow import FlowType
from bisheng.database.models.message import ChatMessage
from bisheng.database.models.session import MessageSession, SensitiveStatus
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion as Research
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryHidden, LibraryPending, LibrarySync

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
async def scan_page(tenant_id, kind, limit=30):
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
        stmt = select(model.id, model.user_id, model.create_time).where(
            model.tenant_id == tenant_id, col(model.user_id).is_not(None)
        )
        if kind == "answer":
            stmt = stmt.where(
                ChatMessage.is_bot == True,  # noqa: E712
                ChatMessage.category == "agent_answer",
                ChatMessage.type == "end",
                col(ChatMessage.files).is_not(None),
            )
        else:
            stmt = stmt.where(col(Research.output_result).is_not(None))
        if not sync.upper_at:
            top = (await db.exec(stmt.order_by(col(model.create_time).desc(), col(model.id).desc()).limit(1))).first()
            sync.scanned = 0
            if top:
                sync.upper_id, sync.upper_at = str(top.id), top.create_time
        if sync.upper_at:
            stmt = stmt.where(
                or_(
                    model.create_time < sync.upper_at,
                    (model.create_time == sync.upper_at) & (model.id <= _key(kind, sync.upper_id)),
                )
            )
        if sync.cursor_at:
            stmt = stmt.where(
                or_(
                    model.create_time > sync.cursor_at,
                    (model.create_time == sync.cursor_at) & (model.id > _key(kind, sync.cursor_id)),
                )
            )
        page = (await db.exec(stmt.order_by(model.create_time, model.id).limit(limit + 1))).all()
        pending = set(
            (
                await db.exec(
                    select(LibraryPending.source_id).where(
                        LibraryPending.tenant_id == tenant_id,
                        LibraryPending.source_kind == kind,
                        col(LibraryPending.source_id).in_([str(row.id) for row in page]),
                    )
                )
            ).all()
        )
        for row in page[:limit]:
            if str(row.id) not in pending:
                db.add(
                    LibraryPending(tenant_id=tenant_id, user_id=row.user_id, source_kind=kind, source_id=str(row.id))
                )
            sync.cursor_at, sync.cursor_id = row.create_time, str(row.id)
            sync.scanned += 1
        if len(page) <= limit:
            sync.initial_done = True
            sync.cursor_at = sync.upper_at = None
            sync.cursor_id = sync.upper_id = ""
            sync.next_at = now + 86400
        await db.commit()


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


async def _read(db, user, kind, ids, *, lock=False):
    model = SOURCES[kind]
    subject = SessionSubject.natural_person(tenant_id=user.tenant_id, user_id=user.user_id)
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
            model.tenant_id == user.tenant_id,
            model.user_id == user.user_id,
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
    stmt = subject.filter_statement(stmt)
    return (await db.exec(stmt.with_for_update() if lock else stmt)).all()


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
        hidden = set(
            (
                await db.exec(
                    select(LibraryHidden.identity_key)
                    .where(
                        LibraryHidden.tenant_id == job.tenant_id,
                        LibraryHidden.user_id == job.user_id,
                        col(LibraryHidden.identity_key).in_([row.identity_key for row in items]),
                    )
                    .with_for_update()
                )
            ).all()
        )
        for item in items:
            if item.identity_key in hidden:
                continue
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
