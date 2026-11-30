from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.telemetry_search.domain.services import dashboard as service_module
from bisheng.telemetry_search.domain.services.dashboard import DashboardService


@pytest.mark.asyncio
async def test_expired_commercial_board_does_not_query_existing_data(monkeypatch):
    monkeypatch.setattr(service_module, "dashboard_grant_active", AsyncMock(return_value=False))
    permission = AsyncMock()
    monkeypatch.setattr(service_module, "require_business_action", permission)
    board = SimpleNamespace(id=1, dashboard_type="custom")
    with pytest.raises(UnAuthorizedError):
        await DashboardService()._require_action(board, "visible")
    permission.assert_not_awaited()


@pytest.mark.asyncio
async def test_oss_board_retains_existing_resource_authorization(monkeypatch):
    grant = AsyncMock(return_value=False)
    monkeypatch.setattr(service_module, "dashboard_grant_active", grant)
    permission = AsyncMock(side_effect=UnAuthorizedError())
    monkeypatch.setattr(service_module, "require_business_action", permission)
    board = SimpleNamespace(id=2, dashboard_type="preset_oss")
    with pytest.raises(UnAuthorizedError):
        await DashboardService()._require_action(board, "visible")
    permission.assert_awaited_once()
    grant.assert_not_awaited()


@pytest.mark.asyncio
async def test_active_license_still_requires_resource_permission(monkeypatch):
    monkeypatch.setattr(service_module, "dashboard_grant_active", AsyncMock(return_value=True))
    permission = AsyncMock(side_effect=UnAuthorizedError())
    monkeypatch.setattr(service_module, "require_business_action", permission)
    with pytest.raises(UnAuthorizedError):
        await DashboardService()._require_action(SimpleNamespace(id=3, dashboard_type="custom"), "edit")
    permission.assert_awaited_once()


@pytest.mark.asyncio
async def test_expired_license_cannot_copy_oss_into_custom_board(monkeypatch):
    monkeypatch.setattr(service_module, "dashboard_grant_active", AsyncMock(return_value=False))
    with pytest.raises(UnAuthorizedError):
        await DashboardService().copy_dashboard(1, "Copy")
