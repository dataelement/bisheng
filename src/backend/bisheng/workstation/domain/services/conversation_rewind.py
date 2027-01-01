"""Rewind a conversation to a user message for edit-and-resend."""

from __future__ import annotations

import json
from typing import Any

from loguru import logger

from bisheng.common.errcode.workstation import ConversationBusyError, ConversationMessageNotFoundError
from bisheng.database.models.message import ChatMessageDao
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersionDao
from bisheng.linsight.domain.services.checkpointer import make_checkpointer
from bisheng.workstation.domain.services.run_lease import STATUS_IDLE, RunLeaseService


async def _redis() -> Any:
    from bisheng.core.cache.redis_manager import get_redis_client

    return (await get_redis_client()).async_connection


def _checkpointer():
    return make_checkpointer()


def _session_version_ids(rows) -> list[str]:
    version_ids: list[str] = []
    for row in rows:
        try:
            extra = json.loads(row.extra or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        version_id = extra.get("linsight_session_version_id") if isinstance(extra, dict) else None
        if isinstance(version_id, str) and version_id and version_id not in version_ids:
            version_ids.append(version_id)
    return version_ids


async def rewind_to_user_message(conversation_id: str, message_id: int, user_id: int) -> dict:
    """Delete ``message_id`` and everything after it, then clear the agent thread.

    The checkpointer is cleared before rows are deleted: if deletion then fails,
    the remaining rows still give the next run its prior conversation summary.
    The deleted task versions are cleaned up afterwards; an orphan record is
    only hidden task detail and must not turn a completed rewind into an error.
    """
    target = await ChatMessageDao.aget_message_by_id(message_id)
    if (
        target is None
        or target.chat_id != conversation_id
        or target.is_bot
        or (target.user_id is not None and target.user_id != user_id)
    ):
        raise ConversationMessageNotFoundError()

    state = await RunLeaseService(await _redis()).get_state(conversation_id)
    if state.status != STATUS_IDLE:
        raise ConversationBusyError()

    await _checkpointer().adelete_thread(conversation_id)
    deleted = await ChatMessageDao.adelete_from_id_in_chat(message_id, conversation_id)
    version_ids = _session_version_ids(deleted)
    if version_ids:
        try:
            await LinsightSessionVersionDao.adelete_by_ids(version_ids)
        except Exception:
            logger.exception(
                "could not delete task versions {} after rewinding conversation={}", version_ids, conversation_id
            )
    logger.info("rewound conversation={} from message={} deleted={}", conversation_id, message_id, len(deleted))
    return {"conversation_id": conversation_id, "message_id": str(message_id), "deleted_count": len(deleted)}
