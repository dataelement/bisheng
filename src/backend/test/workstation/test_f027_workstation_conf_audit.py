"""F027 AC-03: each workstation config save leaves one audit row naming the item."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bisheng.api.services.audit_log import AuditLogService
from bisheng.workstation.api.endpoints import config as endpoint

ADMIN = SimpleNamespace(user_id=3, user_name="tenant-admin")
CASES = [
    ("update_daily_config", "update_daily_chat_config", "daily"),
    ("update_linsight_config", "update_linsight_config", "linsight"),
    ("update_subscription_config", "update_subscription_config", "subscription"),
    ("update_knowledge_space_config", "update_knowledge_space_config", "knowledge_space"),
]


@pytest.fixture
def rows(monkeypatch):
    calls = []
    monkeypatch.setattr(AuditLogService, "record", lambda **kw: calls.append(kw))
    return calls


@pytest.mark.parametrize(("handler", "service", "item"), CASES)
async def test_save_writes_row(monkeypatch, rows, handler, service, item):
    monkeypatch.setattr(endpoint.WorkStationService, service, AsyncMock(return_value={}))
    await getattr(endpoint, handler)(MagicMock(), data=MagicMock(), login_user=ADMIN)
    assert len(rows) == 1
    assert rows[0]["event_type"] == "update_workstation_conf"
    assert rows[0]["operator_id"] == 3
    assert f"项={item}" in rows[0]["note"]


async def test_failed_save_writes_no_row(monkeypatch, rows):
    monkeypatch.setattr(endpoint.WorkStationService, "update_daily_chat_config", AsyncMock(side_effect=ValueError()))
    with pytest.raises(ValueError):
        await endpoint.update_daily_config(MagicMock(), data=MagicMock(), login_user=ADMIN)
    assert rows == []
