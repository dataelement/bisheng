"""Model-audit mode changes require platform admission so global super admins retain instance scope."""

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from bisheng.admin.application import request_admission
from bisheng.common.request_scope import RequestScope, route_inventory
from bisheng.core.context.tenant import get_admin_scope_tenant_id
from bisheng.dsh.api.endpoints import model_audit_admin
from bisheng.dsh.api.router import router
from bisheng.dsh.domain.schemas.model_audit import AuditModeSnapshot
from bisheng.dsh.domain.services.model_audit_setting import DshModelAuditSettingService


class _FakeSettingRepository:
    def __init__(self, initial_mode: str = "OFF", version: int = 1):
        self.snapshot = AuditModeSnapshot(mode=initial_mode, version=version)

    def read(self) -> AuditModeSnapshot:
        return self.snapshot

    def change(self, command, *, actor_user_id: int, content_available: bool) -> AuditModeSnapshot:
        assert actor_user_id > 0
        self.snapshot = AuditModeSnapshot(mode=command.mode, version=self.snapshot.version + 1)
        return self.snapshot


def _build_app(monkeypatch, *, is_global_super: bool, tenant_id: int = 1):
    user = SimpleNamespace(user_id=1, tenant_id=tenant_id, is_global_super=is_global_super)
    monkeypatch.setattr(request_admission, "authenticate_browser", AsyncMock(return_value=user))
    monkeypatch.setattr(
        request_admission,
        "request_target",
        AsyncMock(return_value=SimpleNamespace(tenant_id=tenant_id, source="selected")),
    )

    repo = _FakeSettingRepository()

    @contextmanager
    def repository_scope():
        yield repo

    async def authorize_admin(actor_id: int, target_tenant_id: int | None):
        # Mirror bisheng.dsh.admin_runtime.authorize_admin's instance scope rule.
        instance = is_global_super and get_admin_scope_tenant_id() is None
        return {
            "user_id": str(actor_id),
            "tenant_id": str(tenant_id),
            "scope": "instance" if instance else "tenant",
        }, target_tenant_id

    modes = DshModelAuditSettingService(
        read_snapshot=AsyncMock(),
        timeout_seconds=1.0,
        authorize_admin=authorize_admin,
        repository_scope=repository_scope,
        content_readiness=lambda: True,
    )
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[model_audit_admin.audit_admin] = lambda: user
    app.dependency_overrides[model_audit_admin.get_audit_management] = lambda: SimpleNamespace(modes=modes)
    request_admission.install_request_admission(app)
    return app, repo


def test_change_mode_is_platform_scoped_while_reads_stay_tenant_scoped():
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.include_router(router, prefix="/api/v1")
    inventory = {(row["method"], row["path"]): row["scope"] for row in route_inventory(app.routes)}
    assert inventory[("PUT", "/api/v1/dsh/admin/model-audit/settings/{tenant_id}")] == str(RequestScope.PLATFORM)
    assert inventory[("GET", "/api/v1/dsh/admin/model-audit/settings")] == str(RequestScope.TENANT)
    assert inventory[("GET", "/api/v1/dsh/admin/model-audit/settings/departments")] == str(RequestScope.TENANT)

    metadata_path = Path(__file__).resolve().parents[3] / "frontend/packages/api-client/src/requestScopeRoutes.json"
    frontend_inventory = {
        (row["method"], row["path"]): row["scope"] for row in json.loads(metadata_path.read_text(encoding="utf-8"))
    }
    assert frontend_inventory[("PUT", "/api/v1/dsh/admin/model-audit/settings/{tenant_id}")] == "platform"
    assert frontend_inventory[("GET", "/api/v1/dsh/admin/model-audit/settings")] == "tenant"


@pytest.mark.parametrize("headers", [{"X-Management-Tenant": "1"}, {}])
async def test_global_super_admin_can_save_model_audit_mode(monkeypatch, headers):
    app, repo = _build_app(monkeypatch, is_global_super=True, tenant_id=1)
    payload = {
        "operation_id": "op-super-save-1",
        "expected_version": 1,
        "mode": "METADATA",
    }
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.put("/api/v1/dsh/admin/model-audit/settings/1", headers=headers, json=payload)

    assert response.status_code == 200
    assert response.json()["data"]["mode"] == "METADATA"
    assert response.json()["data"]["version"] == 2
    assert repo.snapshot.mode == "METADATA"


async def test_ordinary_tenant_admin_cannot_save_model_audit_mode(monkeypatch):
    app, repo = _build_app(monkeypatch, is_global_super=False, tenant_id=1)
    payload = {
        "operation_id": "op-tenant-denied-1",
        "expected_version": 1,
        "mode": "METADATA",
    }
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.put(
            "/api/v1/dsh/admin/model-audit/settings/1",
            headers={"X-Management-Tenant": "1"},
            json=payload,
        )

    assert response.status_code == 403
    assert response.json()["status_code"] == 19701
    assert repo.snapshot.mode == "OFF"


async def test_model_audit_read_endpoint_remains_tenant_scoped(monkeypatch):
    app, _repo = _build_app(monkeypatch, is_global_super=True, tenant_id=1)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        missing_header = await client.get("/api/v1/dsh/admin/model-audit/settings")
        with_header = await client.get("/api/v1/dsh/admin/model-audit/settings", headers={"X-Management-Tenant": "1"})

    assert missing_header.status_code == 400
    assert missing_header.json()["status_code"] == 19703
    assert with_header.status_code == 200
    assert with_header.json()["data"]["mode"] == "OFF"
