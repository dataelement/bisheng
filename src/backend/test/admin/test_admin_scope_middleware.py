"""Legacy direct integrations must use the same explicit-target contract."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from bisheng.admin.domain.services import tenant_scope as domain
from bisheng.common.middleware import admin_scope
from bisheng.core.context.tenant import get_admin_scope_tenant_id, get_is_management_api


@pytest.fixture
def legacy_client(monkeypatch):
    user = SimpleNamespace(is_super=True)
    monkeypatch.setattr(admin_scope, "_decode_jwt_subject", lambda _token: {"user_id": 191})
    monkeypatch.setattr(admin_scope, "_extract_http_access_token", lambda _request: "test-credential")

    async def is_super(_user_id, **_kwargs):
        return user.is_super

    monkeypatch.setattr(admin_scope, "_check_is_global_super", is_super)
    monkeypatch.setattr(domain, "settings", SimpleNamespace(multi_tenant=SimpleNamespace(enabled=True)))
    monkeypatch.setattr(domain.TenantScopeRepository, "own_tenant_ids", AsyncMock(return_value=(1,)))
    monkeypatch.setattr(domain.TenantScopeRepository, "status", AsyncMock(return_value="active"))
    app = FastAPI()
    app.add_middleware(admin_scope.AdminScopeMiddleware)

    async def echo():
        return {"tenant": get_admin_scope_tenant_id(), "management": get_is_management_api()}

    app.add_api_route("/api/v1/llm/workbench", echo)
    app.add_api_route("/api/v1/chat/completions", echo)
    with TestClient(app) as client:
        yield client, user


def test_legacy_integration_has_no_account_shared_selection(legacy_client):
    client, _ = legacy_client
    for target in [60, 65, 60]:
        response = client.get("/api/v1/llm/workbench", headers={"X-Management-Tenant": str(target)})
        assert response.json() == {"tenant": target, "management": True}
    assert client.get("/api/v1/llm/workbench").status_code == 400


def test_legacy_non_super_still_cannot_supply_foreign_target(legacy_client):
    client, user = legacy_client
    user.is_super = False
    assert client.get("/api/v1/llm/workbench", headers={"X-Management-Tenant": "60"}).status_code == 409
    assert client.get("/api/v1/llm/workbench").json()["tenant"] == 1


def test_independent_business_path_does_not_get_legacy_management_marker(legacy_client):
    client, _ = legacy_client
    assert client.get("/api/v1/chat/completions").json() == {"tenant": None, "management": False}


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/workflow/list",
        "/api/v1/apps",
        "/api/v1/assistant",
        "/api/v1/knowledge",
        "/api/v1/workstation/config/daily",
        "/api/v1/service-accounts/management-scope",
    ],
)
def test_legacy_management_path_boundaries(path):
    assert admin_scope._is_management_api_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/apps-internal/operations",
        "/api/v2/apps/deploy",
        "/api/v1/chat/completions",
        "/api/v1/approval/my-tasks",
    ],
)
def test_legacy_independent_path_boundaries(path):
    assert not admin_scope._is_management_api_path(path)
