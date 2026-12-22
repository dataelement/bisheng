"""F027 AC-01/02: system settings and web config saves leave one audit row."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bisheng.api.services.audit_log import AuditLogService
from bisheng.api.v1 import endpoints
from bisheng.common.errcode.server import SystemConfigInvalidError
from bisheng.common.services.config_service import ConfigService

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


@pytest.mark.parametrize("value", ['"true"', "1", "null", "[]"])
def test_invalid_intranet_setting_is_not_persisted(value, rows):
    with pytest.raises(SystemConfigInvalidError):
        endpoints.save_config({"data": f"allow_intranet_import: {value}"}, admin_user=ADMIN)
    endpoints.ConfigDao.insert_config.assert_not_called()
    assert not rows


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("unrelated: 1", False),
        ("allow_intranet_import: 'true'", False),
        ("allow_intranet_import: false", False),
        ("allow_intranet_import: true", True),
    ],
)
async def test_import_setting_requires_explicit_boolean(monkeypatch, value, expected):
    monkeypatch.setattr(endpoints.ConfigDao, "aget_config", AsyncMock(return_value=SimpleNamespace(value=value)))
    assert await ConfigService.allow_intranet_import() is expected


async def test_upgrade_and_temporary_intranet_access(monkeypatch, rows):
    from pathlib import Path

    import yaml

    template = (Path(__file__).parents[2] / "bisheng/initdb_config.yaml").read_text()
    merged, added = ConfigService.merge_missing_config(template, "keep: 7\n")
    assert "allow_intranet_import" in added
    assert yaml.safe_load(merged)["allow_intranet_import"] is False
    stored = SimpleNamespace(value=merged)
    monkeypatch.setattr(endpoints.ConfigDao, "get_config", lambda key: stored)
    monkeypatch.setattr(endpoints.ConfigDao, "aget_config", AsyncMock(return_value=stored))
    for enabled in (True, False):
        data = f"keep: 7\nallow_intranet_import: {str(enabled).lower()}\n"
        endpoints.save_config({"data": data}, admin_user=ADMIN)
        assert stored.value == data
        assert await ConfigService.allow_intranet_import() is enabled
        upgraded, _ = ConfigService.merge_missing_config(template, data)
        assert yaml.safe_load(upgraded)["allow_intranet_import"] is enabled
    endpoints.ConfigDao.aget_config.side_effect = RuntimeError()
    assert await ConfigService.allow_intranet_import() is False
