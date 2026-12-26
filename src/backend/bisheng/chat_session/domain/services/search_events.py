"""Observe both sync and async ORM writes. Enqueue IDs only after outer commit."""

from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore

from loguru import logger
from sqlalchemy import event, inspect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlmodel import select

from bisheng.chat_session.domain.repositories.search_index import update_messages
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.message import ChatMessage as Message
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion as Version

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="chat-index")
_slots = BoundedSemaphore(256)
_PENDING = "conversation_index_changes"


def _index(tenant_id, chat_id, keys):
    try:
        with tenant_execution_scope(tenant_id):
            update_messages(tenant_id, chat_id, keys)
    except (SQLAlchemyError, ValueError, TypeError):
        # Periodic reconciliation retries against the committed source.
        logger.exception("Conversation indexing failed tenant={}", tenant_id)
    finally:
        _slots.release()


def _submit(tenant_id, chat_id, keys):
    if not _slots.acquire(blocking=False):
        logger.warning("Conversation indexing saturated, deferred to reconciliation tenant={}", tenant_id)
        return
    try:
        _pool.submit(_index, tenant_id, chat_id, keys)
    except RuntimeError:
        _slots.release()
        logger.exception("Conversation indexing deferred during shutdown tenant={}", tenant_id)


def _record(session, tenant, chat, key):
    if not tenant or not chat:
        return
    tx = session.get_nested_transaction() or session.get_transaction()
    changes = session.info.setdefault(_PENDING, {}).setdefault(tx, {})
    changes.setdefault((tenant, chat), set()).add(key)


def _flush(session, context):
    dirty = session.dirty
    for row in (*session.new, *dirty, *session.deleted):
        if isinstance(row, Message):
            fields = ("chat_id", "message", "category", "extra")
            chat, key = row.chat_id, str(row.id)
        elif isinstance(row, Version):
            fields = ("session_id", "question", "output_result")
            chat, key = row.session_id, None
        else:
            continue
        if row in dirty and not any(inspect(row).attrs[k].history.has_changes() for k in fields):
            continue
        _record(session, row.tenant_id, chat, key)


def _bulk(state):
    # DAO UPDATE/DELETE statements bypass mapper flush events. Capture IDs before deletion.
    if not (state.is_update or state.is_delete) or state.bind_mapper is not inspect(Message):
        return
    stmt = state.statement
    if stmt.whereclause is None or state.is_executemany:
        return
    rows = state.session.execute(select(Message.tenant_id, Message.chat_id, Message.id).where(stmt.whereclause))
    for tenant, chat, key in rows:
        _record(state.session, tenant, chat, str(key))


def _finish(session):
    nested = session.get_nested_transaction()
    pending = session.info.get(_PENDING, {})
    changes = pending.pop(nested or session.get_transaction(), {})
    if not pending:
        session.info.pop(_PENDING, None)
    if not changes:
        return
    if nested:
        parent = session.info.setdefault(_PENDING, {}).setdefault(nested.parent, {})
        for pair, keys in changes.items():
            parent.setdefault(pair, set()).update(keys)
        return
    for (tenant, chat), keys in changes.items():
        _submit(tenant, chat, [] if None in keys else sorted(keys))


def _discard(session, tx):
    pending = session.info.get(_PENDING, {})
    pending.pop(tx, None)
    if not pending:
        session.info.pop(_PENDING, None)


def register_search_events(target=Session):
    for name, fn in (
        ("after_flush", _flush),
        ("do_orm_execute", _bulk),
        ("after_commit", _finish),
        ("after_transaction_end", _discard),
    ):
        if not event.contains(target, name, fn):
            event.listen(target, name, fn)
