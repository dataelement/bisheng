"""F027 AC-01/02: system settings and web config saves leave one audit row."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from bisheng.api.services.audit_log import AuditLogService
from bisheng.api.v1 import endpoints
from bisheng.common.errcode.server import SystemConfigInvalidError

ADMIN = SimpleNamespace(user_id=1, user_name="admin")


@pytest.fixture
def rows(monkeypatch):
    calls = []
    monkeypatch.setattr(AuditLogService, "record", lambda **kw: calls.append(kw))
    monkeypatch.setattr(endpoints, "get_redis_client_sync", lambda: MagicMock())
    monkeypatch.setattr(endpoints.ConfigDao, "insert_config", MagicMock())
    return calls


def test_save_config_lists_changed_keys_without_values(monkeypatch, rows):
    stored = SimpleNamespace(value="llm:\n  api_key: old-secret\nkeep: 1\ngone: 2\n")
    monkeypatch.setattr(endpoints.ConfigDao, "get_config", lambda _key: stored)

    endpoints.save_config({"data": "llm:\n  api_key: new-secret\nkeep: 1\nadded: 3\n"}, admin_user=ADMIN)

    assert len(rows) == 1
    row = rows[0]
    assert (row["event_type"], row["operator_id"], row["operator_name"]) == ("update_system_settings", 1, "admin")
    assert row["note"] == "来源=系统管理；项=added,gone,llm；结果=成功"
    assert "secret" not in row["note"]


def test_save_config_invalid_yaml_writes_no_row(monkeypatch, rows):
    monkeypatch.setattr(endpoints.ConfigDao, "get_config", lambda _key: SimpleNamespace(value=""))
    with pytest.raises(SystemConfigInvalidError):
        endpoints.save_config({"data": "a: [unclosed"}, admin_user=ADMIN)
    assert rows == []


async def test_update_web_config_writes_row(monkeypatch, rows):
    monkeypatch.setattr(endpoints.ConfigDao, "get_config", lambda _key: None)
    await endpoints.update_web_config(MagicMock(), admin_user=ADMIN, value="{}")
    assert [(r["event_type"], r["operator_id"]) for r in rows] == [("update_web_config", 1)]
