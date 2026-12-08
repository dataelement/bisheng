"""F027 AC-04: saving credit settings leaves one audit row."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.api.services.audit_log import AuditLogService
from bisheng.dsh.api.endpoints import credit_pricing as endpoint

ADMIN = SimpleNamespace(user_id=5, user_name="ops")
BODY = SimpleNamespace(currency="CNY", credit_value="0.01", usd_cny_rate="7.1", base_model_id=9)


@pytest.fixture
def rows(monkeypatch):
    calls = []
    monkeypatch.setattr(AuditLogService, "record", lambda **kw: calls.append(kw))
    monkeypatch.setattr(endpoint, "profile_scope", lambda _tenant: nullcontext())
    return calls


def _service():
    return SimpleNamespace(authorize=AsyncMock(return_value=(None, object())))


async def test_save_writes_row(monkeypatch, rows):
    monkeypatch.setattr(endpoint, "save_credit_settings", AsyncMock(return_value={"version": 2}))
    await endpoint.update_credit_settings(BODY, user=ADMIN, service=_service(), tenant_id=7)
    assert len(rows) == 1
    assert (rows[0]["event_type"], rows[0]["operator_id"]) == ("update_credit_settings", 5)
    assert "租户=7" in rows[0]["note"]


async def test_failed_save_writes_no_row(monkeypatch, rows):
    monkeypatch.setattr(endpoint, "save_credit_settings", AsyncMock(side_effect=RuntimeError("conflict")))
    with pytest.raises(RuntimeError):
        await endpoint.update_credit_settings(BODY, user=ADMIN, service=_service(), tenant_id=7)
    assert rows == []
