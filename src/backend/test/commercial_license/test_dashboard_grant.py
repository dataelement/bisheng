from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.commercial_license.domain.services.dashboard_grant import gateway_dashboard_allowed

NOW = datetime(2027, 1, 15, 12, tzinfo=UTC)


def row(**extra):
    return SimpleNamespace(
        source_status="active",
        checked_at=NOW,
        extra={
            "runtime": "gateway",
            "enforced": True,
            "source": "unified",
            "version": "pro",
            "expires_at": int(NOW.timestamp()) + 60,
            "published_at": int(NOW.timestamp()),
            **extra,
        },
    )


def test_independent_finite_pro_and_exclusive_expiry():
    assert gateway_dashboard_allowed(row(), required=True, now=NOW)
    assert not gateway_dashboard_allowed(row(expires_at=int(NOW.timestamp())), required=True, now=NOW)


def test_missing_bad_or_stale_status_is_denied_for_integrated_installation():
    assert not gateway_dashboard_allowed(None, required=True, now=NOW)
    assert not gateway_dashboard_allowed(row(enforced=False), required=True, now=NOW)
    assert not gateway_dashboard_allowed(row(expires_at=True), required=True, now=NOW)
    stale = row(published_at=int(NOW.timestamp()) - 360)
    assert not gateway_dashboard_allowed(stale, required=True, now=NOW)
    bad = row()
    bad.source_status = "invalid"
    assert not gateway_dashboard_allowed(bad, required=True, now=NOW)


def test_heartbeat_is_independent_of_database_wall_timezone():
    status = row()
    status.checked_at = NOW.replace(tzinfo=None) + timedelta(hours=8)
    assert gateway_dashboard_allowed(status, required=True, now=NOW)
    assert not gateway_dashboard_allowed(row(published_at=None), required=True, now=NOW)
    assert not gateway_dashboard_allowed(row(published_at=int(NOW.timestamp()) + 61), required=True, now=NOW)


def test_historical_installation_contract_and_permanent_dashboard():
    assert gateway_dashboard_allowed(None, required=False, now=NOW)
    assert gateway_dashboard_allowed(row(source="legacy", expires_at=None), required=True, now=NOW)
    assert not gateway_dashboard_allowed(row(source="unified", expires_at=None), required=True, now=NOW)


@pytest.mark.asyncio
async def test_commercial_denial_does_not_reach_resource_shortcuts(monkeypatch):
    from bisheng.telemetry_search.domain.services import dashboard as module

    monkeypatch.setattr(module, "is_commercial", lambda: True)
    grant = AsyncMock(return_value=False)
    permission = AsyncMock()
    monkeypatch.setattr(module, "dashboard_grant_active", grant)
    monkeypatch.setattr(module, "require_business_action", permission)
    actor = SimpleNamespace(user_id=17, is_global_super=False)
    service = module.DashboardService.model_construct(login_user=actor)
    resource = SimpleNamespace(id=4, dashboard_type="custom")
    with pytest.raises(module.UnAuthorizedError):
        await service._require_action(resource, "visible")
    permission.assert_not_awaited()
    with pytest.raises(module.UnAuthorizedError):
        await service.copy_dashboard(4, "copy")


@pytest.mark.asyncio
async def test_oss_dashboard_still_runs_existing_permission_check(monkeypatch):
    from bisheng.telemetry_search.domain.services import dashboard as module

    grant = AsyncMock(return_value=False)
    permission = AsyncMock()
    monkeypatch.setattr(module, "dashboard_grant_active", grant)
    monkeypatch.setattr(module, "require_business_action", permission)
    actor = SimpleNamespace(user_id=17, is_global_super=False)
    service = module.DashboardService.model_construct(login_user=actor)
    await service._require_action(
        SimpleNamespace(id=4, dashboard_type=module.DashboardType.PRESET_OSS.value), "visible"
    )
    grant.assert_not_awaited()
    permission.assert_awaited_once()
