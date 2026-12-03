"""AC-06/07/08/09/10/11/39: mounted dashboard routes honor management scope."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from bisheng.admin.domain.services.tenant_scope import TenantScopeService
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.middleware import admin_scope
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.context.tenant import get_admin_scope_tenant_id, tenant_execution_scope
from bisheng.telemetry_search.api.router import router
from bisheng.telemetry_search.domain.services.dashboard import DashboardService


@pytest.mark.parametrize("endpoint", ["component", "enum"])
@pytest.mark.parametrize("super_admin,selected,expected", [(True, 6, 6), (True, 1, 1), (False, 1, 6)])
def test_actual_dashboard_routes_use_selected_or_own_tenant(monkeypatch, endpoint, super_admin, selected, expected):
    # The real router supplies /telemetry/dashboard, rather than a test-only
    # route whose spelling could agree with an incorrect middleware prefix.
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.add_middleware(admin_scope.AdminScopeMiddleware)
    app.dependency_overrides[UserPayload.get_login_user] = lambda: UserPayload.model_construct(
        user_id=7, user_name="test", tenant_id=6
    )
    monkeypatch.setattr(admin_scope, "_decode_jwt_subject", lambda _: {"user_id": 7, "tenant_id": 6})
    monkeypatch.setattr(admin_scope, "_check_is_global_super", AsyncMock(return_value=super_admin))
    scope = AsyncMock(
        return_value={"scope_tenant_id": selected if super_admin else 6, "source": "selected" if super_admin else "own"}
    )
    monkeypatch.setattr(TenantScopeService, "get_scope", scope)
    redis = SimpleNamespace(aexpire_key=AsyncMock())
    monkeypatch.setattr(admin_scope, "get_redis_client", AsyncMock(return_value=redis))

    async def inspect_scope(self, *args):
        current = TelemetryReadScope.from_current()
        return {"tenant_id": current.tenant_id, "predicate": current.es_filter()}

    monkeypatch.setattr(DashboardService, "query_component_data", inspect_scope)
    monkeypatch.setattr(DashboardService, "get_dataset_field_enums", inspect_scope)
    with tenant_execution_scope(6), TestClient(app) as client:
        client.cookies.set("access_token_cookie", "synthetic-jwt")
        if endpoint == "component":
            response = client.post("/api/v1/telemetry/dashboard/component/query", json={"dashboard_id": 1})
        else:
            response = client.get(
                "/api/v1/telemetry/dashboard/dataset/field/enums", params={"index_name": "mid_test", "field": "user_id"}
            )
        assert response.status_code == 200
        assert response.json()["data"] == {"tenant_id": expected, "predicate": TelemetryReadScope(expected).es_filter()}
        assert response.headers["X-Management-Tenant"] == str(expected)
        scope.assert_awaited_once_with(7, is_super=super_admin, for_write=False)
        assert get_admin_scope_tenant_id() is None
    assert not admin_scope._is_management_api_path("/api/v1/telemetry/dashboard-internal/query")
