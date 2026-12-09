"""AC-06/07/08/09/10/11/39: mounted dashboard routes honor management scope."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from bisheng.admin.application import request_admission
from bisheng.api.router import router
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.middleware import admin_scope
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.context.tenant import get_admin_scope_tenant_id, tenant_execution_scope
from bisheng.telemetry_search.domain.services.dashboard import DashboardService


@pytest.mark.parametrize("endpoint", ["component", "enum"])
@pytest.mark.parametrize("super_admin,selected,expected", [(True, 6, 6), (True, 1, 1), (False, 1, 6)])
def test_actual_dashboard_routes_use_selected_or_own_tenant(monkeypatch, endpoint, super_admin, selected, expected):
    # The real router supplies /telemetry/dashboard, rather than a test-only
    # route whose spelling could agree with an incorrect middleware prefix.
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.include_router(router)
    request_admission.install_request_admission(app)
    app.dependency_overrides[UserPayload.get_login_user] = lambda: UserPayload.model_construct(
        user_id=7, user_name="test", tenant_id=6
    )
    monkeypatch.setattr(
        request_admission,
        "authenticate_browser",
        AsyncMock(return_value=SimpleNamespace(user_id=7, tenant_id=6, is_global_super=super_admin)),
    )
    scope = AsyncMock(return_value=SimpleNamespace(tenant_id=selected, source="selected"))
    monkeypatch.setattr(request_admission, "request_target", scope)

    async def inspect_scope(self, *args):
        current = TelemetryReadScope.from_current()
        return {"tenant_id": current.tenant_id, "predicate": current.es_filter()}

    monkeypatch.setattr(DashboardService, "query_component_data", inspect_scope)
    monkeypatch.setattr(DashboardService, "get_dataset_field_enums", inspect_scope)
    with tenant_execution_scope(6), TestClient(app) as client:
        headers = {"X-Management-Tenant": str(selected)} if super_admin else {}
        if endpoint == "component":
            response = client.post(
                "/api/v1/telemetry/dashboard/component/query", json={"dashboard_id": 1}, headers=headers
            )
        else:
            response = client.get(
                "/api/v1/telemetry/dashboard/dataset/field/enums",
                params={"index_name": "mid_test", "field": "user_id"},
                headers=headers,
            )
        assert response.status_code == 200
        assert response.json()["data"] == {"tenant_id": expected, "predicate": TelemetryReadScope(expected).es_filter()}
        assert response.headers["X-Management-Tenant"] == str(expected)
        if super_admin:
            scope.assert_awaited_once()
        else:
            scope.assert_not_awaited()
        assert get_admin_scope_tenant_id() is None
    assert not admin_scope._is_management_api_path("/api/v1/telemetry/dashboard-internal/query")
