from unittest.mock import AsyncMock

import httpx

from bisheng.common.services.config_service import settings
from bisheng.open_mcp import server


async def test_workbuddy_route_dispatch_is_independent_of_legacy_mcp(monkeypatch):
    legacy = AsyncMock()
    workbuddy = AsyncMock()
    other = AsyncMock()
    dispatch = server.OpenMcpDispatchMiddleware(other, mcp_app=legacy, workbuddy_app=workbuddy)
    scope = {"type": "http", "path": "/api/v2/mcp/workbuddy"}
    monkeypatch.setattr(settings.open_mcp.workbuddy, "enabled", False)
    await dispatch(scope, None, None)
    other.assert_awaited_once()
    workbuddy.assert_not_awaited()

    monkeypatch.setattr(settings.open_mcp.workbuddy, "enabled", True)
    await dispatch(scope, None, None)
    workbuddy.assert_awaited_once()
    legacy.assert_not_awaited()
    await dispatch({**scope, "path": "/api/v2/mcp"}, None, None)
    legacy.assert_awaited_once()


async def test_workbuddy_route_rejects_legacy_credential_inputs_before_verification(monkeypatch):
    runtime = server.create_open_mcp_runtime()
    assert runtime.workbuddy_app is not None
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=runtime.workbuddy_app), base_url="http://test"
    ) as client:
        response = await client.post(
            "/api/v2/mcp/workbuddy",
            headers={"Authorization": "Bearer fixture", "X-Qwenwork-SSO-Token": "fixture-sso"},
        )
    assert response.status_code == 401
    assert response.headers["cache-control"] == "no-store"
