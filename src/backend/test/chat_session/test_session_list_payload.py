"""Conversation lists must stay small.

The last message of one conversation can hold every tool result of a turn. Forty
rows that carried it reached 2.5 MB, and the sidebar never finished loading on a
slow connection.
"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.chat_session.domain.chat import ChatSessionService
from bisheng.database.models.session import MessageSessionDao
from bisheng.workstation.api.endpoints import apps

ROW_KEYS = {
    "name",
    "flow_name",
    "flow_description",
    "flow_id",
    "chat_id",
    "create_time",
    "update_time",
    "flow_type",
    "logo",
}


def _session():
    now = datetime(2026, 12, 25)
    return SimpleNamespace(
        chat_id="chat-1",
        flow_id="flow-1",
        flow_name="app",
        flow_type=15,
        name="title",
        flow_logo="",
        create_time=now,
        update_time=now,
    )


def test_chat_list_rows_carry_no_message(monkeypatch) -> None:
    monkeypatch.setattr(MessageSessionDao, "get_statement_results_sync", lambda *_args, **_kwargs: [_session()])

    rows = ChatSessionService.get_user_session_list(SimpleNamespace(user_id=1, tenant_id=1), 1, 40)

    assert [row.chat_id for row in rows] == ["chat-1"]
    assert set(rows[0].model_dump()) == ROW_KEYS


@pytest.mark.asyncio
async def test_app_conversation_rows_carry_no_message(monkeypatch) -> None:
    monkeypatch.setattr(MessageSessionDao, "get_statement_results", AsyncMock(return_value=[_session()]))
    monkeypatch.setattr(MessageSessionDao, "get_statement_count", AsyncMock(return_value=1))

    response = await apps.get_app_conversations(
        flow_id="flow-1", page=1, limit=100, login_user=SimpleNamespace(user_id=1, tenant_id=1)
    )

    assert response.data["total"] == 1
    assert set(response.data["list"][0].model_dump()) == ROW_KEYS
