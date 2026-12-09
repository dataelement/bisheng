"""F027 AC-05: org sync config create/update/delete each leave one row, never credentials."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.api.services.audit_log import AuditLogService
from bisheng.org_sync.api.endpoints import sync_config as endpoint
from bisheng.org_sync.domain.models.org_sync import OrgSyncConfig
from bisheng.org_sync.domain.schemas.org_sync_schema import OrgSyncConfigUpdate

ADMIN = SimpleNamespace(user_id=1, user_name="admin", tenant_id=1)


def _config(**kw):
    return OrgSyncConfig(
        id=4,
        tenant_id=1,
        provider="feishu",
        config_name="HR",
        auth_type="api_key",
        auth_config="enc",
        create_user=1,
        **kw,
    )


@pytest.fixture
def rows(monkeypatch):
    calls = []
    monkeypatch.setattr(AuditLogService, "record", lambda **kw: calls.append(kw))
    monkeypatch.setattr(endpoint, "_config_to_read", lambda c: {})
    monkeypatch.setattr(endpoint, "encrypt_auth_config", lambda d: "enc")
    monkeypatch.setattr(endpoint, "decrypt_auth_config", lambda s: {"app_secret": "old-secret"})
    monkeypatch.setattr(endpoint.OrgSyncConfigDao, "aget_by_id", AsyncMock(return_value=_config()))
    monkeypatch.setattr(endpoint.OrgSyncConfigDao, "aupdate", AsyncMock(side_effect=lambda c: c))
    return calls


async def test_create_writes_row(monkeypatch, rows):
    monkeypatch.setattr(
        endpoint.OrgSyncConfigDao, "acreate", AsyncMock(side_effect=lambda c: c.model_copy(update={"id": 4}))
    )
    data = SimpleNamespace(
        provider="feishu",
        config_name="HR",
        auth_type="api_key",
        auth_config={"app_secret": "s3cr3t"},
        sync_scope=None,
        schedule_type="manual",
        cron_expression=None,
    )
    await endpoint.create_config(data, login_user=ADMIN)
    assert [(r["event_type"], r["object_id"], r["object_name"]) for r in rows] == [("create_org_sync_conf", "4", "HR")]
    assert "s3cr3t" not in rows[0]["note"]


async def test_update_lists_field_names_only(rows):
    await endpoint.update_config(4, OrgSyncConfigUpdate(auth_config={"app_secret": "new-secret"}), login_user=ADMIN)
    assert len(rows) == 1
    assert rows[0]["event_type"] == "update_org_sync_conf"
    assert rows[0]["note"] == "来源=组织同步；项=auth_config；结果=成功"


async def test_delete_writes_row(rows):
    await endpoint.delete_config(4, login_user=ADMIN)
    assert [(r["event_type"], r["object_name"]) for r in rows] == [("delete_org_sync_conf", "HR")]


async def test_missing_config_writes_no_row(monkeypatch, rows):
    monkeypatch.setattr(endpoint.OrgSyncConfigDao, "aget_by_id", AsyncMock(return_value=None))
    await endpoint.delete_config(4, login_user=ADMIN)
    await endpoint.update_config(4, OrgSyncConfigUpdate(config_name="x"), login_user=ADMIN)
    assert rows == []
