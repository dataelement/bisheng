"""AC-01, AC-08, AC-11, AC-19, AC-35, AC-37, AC-38: management HTTP policy."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from bisheng.common.errcode.telemetry import UsageQueryBudgetExceededError, UsageScopeDeniedError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.context.tenant import current_tenant_id, tenant_execution_scope
from bisheng.database.constants import AdminRole
from bisheng.dsh.api.endpoints import usage_analytics as endpoint

PATH = "/api/v1/dsh/usage-analytics/query"
QUERY = {
    "start_at": "2026-11-30T00:00:00+08:00",
    "end_at": "2026-12-01T00:00:00+08:00",
    "metrics": ["tokens", "absolute_active_seconds", "relative_active_seconds"],
}


@pytest.fixture
async def harness():
    app = FastAPI()
    app.include_router(endpoint.router, prefix="/api/v1")
    service = AsyncMock(
        return_value={
            "scope": {"tenant_id": 6},
            "totals": {"tokens": {"value": 1200, "availability": "complete", "unit": "tokens", "reasons": []}},
        }
    )
    app.dependency_overrides[endpoint.usage_read_scope] = lambda: TelemetryReadScope(6)
    app.dependency_overrides[endpoint.usage_query_service] = lambda: service
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        yield app, client, service


async def test_query_uses_verified_scope_and_standard_envelope(harness):
    _, client, service = harness
    response = await client.post(PATH, json=QUERY)
    assert response.status_code == 200
    assert response.json()["status_code"] == 200
    assert response.json()["data"]["totals"]["tokens"]["value"] == 1200
    scope, query = service.call_args.args
    assert scope.tenant_id == 6 and query.metrics == QUERY["metrics"]
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "change",
    [
        {"tenant_id": 1},
        {"group_by": "model"},
        {"end_at": "2026-11-30T00:00:00+08:00"},
        {"start_at": "2026-11-30T00:00:00"},
        {"start_at": "0001-01-01T00:00:00+08:00", "end_at": "0001-01-02T00:00:00+08:00"},
        {"start_at": "9999-12-31T00:00:00+08:00", "end_at": "9999-12-31T01:00:00+08:00"},
    ],
)
async def test_invalid_query_cannot_widen_scope(harness, change):
    _, client, service = harness
    response = await client.post(PATH, json={**QUERY, **change})
    assert response.status_code == 400 and response.json()["error"]["code"] == "usage_invalid_query"
    service.assert_not_called()


async def test_budget_failure_is_explicit(harness):
    _, client, service = harness
    service.side_effect = UsageQueryBudgetExceededError(msg="Maximum interval budget exceeded.")
    response = await client.post(PATH, json=QUERY)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "usage_query_budget_exceeded"
    assert "interval" in response.json()["error"]["message"]


async def test_period_budget_rejects_before_any_dependency_io(harness):
    from bisheng.telemetry_search.domain.services.usage_analytics import UsageAnalyticsService

    app, client, _ = harness
    forbidden_io = AsyncMock(side_effect=AssertionError("Budget must precede dependency reads"))
    domain = UsageAnalyticsService(object(), forbidden_io, forbidden_io)
    app.dependency_overrides[endpoint.usage_query_service] = lambda: domain.query
    response = await client.post(PATH, json={**QUERY, "start_at": "2020-01-01T00:00:00+08:00"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "usage_query_budget_exceeded"
    forbidden_io.assert_not_called()


@pytest.mark.parametrize("tenant_admin_ids", [{6}, set()], ids=["child-tenant-admin", "member"])
async def test_non_system_admin_cannot_query_usage(harness, monkeypatch, tenant_admin_ids):
    app, client, service = harness
    user = endpoint.UserPayload(user_id=42, tenant_id=6, user_role=[])
    monkeypatch.setattr(endpoint.UserPayload, "get_login_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        endpoint,
        "resolve_permission_actor",
        AsyncMock(
            return_value=SimpleNamespace(
                subject_type="user", data_scope=endpoint.DATA_SCOPE_ALL, tenant_admin_tenant_ids=tenant_admin_ids
            )
        ),
    )
    app.dependency_overrides.pop(endpoint.usage_read_scope)
    app.dependency_overrides[endpoint.AuthJwt] = object
    with tenant_execution_scope(6):
        response = await client.post(PATH, json=QUERY)
    assert response.status_code == 403 and "data" not in response.json()
    assert response.json()["error"]["type"] == "permission_error"
    assert response.json()["error"]["code"] == "usage_scope_denied"
    service.assert_not_called()


async def test_system_admin_with_narrow_data_scope_is_rejected(monkeypatch):
    user = endpoint.UserPayload(user_id=42, tenant_id=6, user_role=[], is_global_super=True)
    monkeypatch.setattr(endpoint.UserPayload, "get_login_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        endpoint,
        "resolve_permission_actor",
        AsyncMock(return_value=SimpleNamespace(subject_type="user", data_scope="personal", super_admin=True)),
    )
    with tenant_execution_scope(6), pytest.raises(UsageScopeDeniedError):
        await endpoint.usage_read_scope(object())


@pytest.mark.parametrize("global_super", [False, True], ids=["system-admin-role", "global-super-admin"])
async def test_statistics_http_allows_system_admin_in_the_selected_tenant(harness, monkeypatch, global_super):
    app, client, service = harness
    user = endpoint.UserPayload(
        user_id=42, tenant_id=1, user_role=[] if global_super else [AdminRole], is_global_super=global_super
    )
    monkeypatch.setattr(endpoint.UserPayload, "get_login_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        endpoint,
        "resolve_permission_actor",
        AsyncMock(return_value=SimpleNamespace(subject_type="user", data_scope=endpoint.DATA_SCOPE_ALL)),
    )
    app.dependency_overrides.pop(endpoint.usage_read_scope)
    app.dependency_overrides[endpoint.AuthJwt] = object
    with tenant_execution_scope(6):
        response = await client.post(PATH, json=QUERY)
    assert response.status_code == 200
    assert response.json()["data"]["scope"] == {"tenant_id": 6}
    assert service.call_args.args[0].tenant_id == 6


async def test_system_admin_uses_selected_tenant_and_requires_context(monkeypatch):
    user = endpoint.UserPayload(user_id=42, tenant_id=1, user_role=[], is_global_super=True)
    monkeypatch.setattr(endpoint.UserPayload, "get_login_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        endpoint,
        "resolve_permission_actor",
        AsyncMock(return_value=SimpleNamespace(subject_type="user", data_scope=endpoint.DATA_SCOPE_ALL)),
    )
    with tenant_execution_scope(6):
        assert (await endpoint.usage_read_scope(object())).tenant_id == 6
    token = current_tenant_id.set(None)
    try:
        with pytest.raises(UsageScopeDeniedError):
            await endpoint.usage_read_scope(object())
    finally:
        current_tenant_id.reset(token)
