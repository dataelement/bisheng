"""覆盖 AC: AC-03, AC-05, AC-08, AC-39: trusted login events survive exempt request scopes."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from bisheng.common.schemas.telemetry.base_telemetry_schema import UserContext
from bisheng.common.services.telemetry.telemetry_service import BaseTelemetryService
from bisheng.core.context.tenant import bypass_tenant_filter, get_current_tenant_id, tenant_execution_scope


@pytest.mark.parametrize("tenant", [1, 6])
@pytest.mark.parametrize("entry", ["platform", "legacy"])
async def test_password_login_retains_its_verified_tenant_in_legacy_event(monkeypatch, tenant, entry):
    from bisheng.api.services.audit_log import AuditLogService
    from bisheng.user.domain.schemas.password_identity import PasswordLoginIdentity
    from bisheng.user.domain.services import user as user_module
    from bisheng.user.domain.services.auth import LoginUser

    class Provider:
        async def load(self, tid, uid):
            return UserContext(tenant_id=tid, user_id=uid, user_name="fixture")

    writer = BaseTelemetryService()
    writer._es_client = SimpleNamespace(index=AsyncMock())
    monkeypatch.setattr(writer, "_ensure_index", AsyncMock())
    monkeypatch.setattr(BaseTelemetryService, "_context_provider", Provider())
    monkeypatch.setattr(BaseTelemetryService, "_user_context_cache", {})
    monkeypatch.setattr(user_module, "telemetry_service", writer)
    monkeypatch.setattr(
        user_module,
        "settings",
        SimpleNamespace(
            platform_auth=SimpleNamespace(mobile_cutover_ready=False), multi_tenant=SimpleNamespace(enabled=True)
        ),
    )
    monkeypatch.setattr(LoginUser, "init_login_user", AsyncMock(return_value=SimpleNamespace(is_global_super=False)))
    monkeypatch.setattr(
        LoginUser, "user_entry_payload_for_read", AsyncMock(return_value={"default_entry": "/workspace"})
    )
    monkeypatch.setattr(LoginUser, "create_access_token", lambda **kwargs: "fixture-token")
    monkeypatch.setattr(LoginUser, "set_access_cookies", lambda *args, **kwargs: None)
    monkeypatch.setattr(AuditLogService, "user_login", lambda *args: None)
    identity = PasswordLoginIdentity(
        SimpleNamespace(user_id=42, user_name="fixture"),
        tenant,
        (),
        False,
        0,
        tenants_list=[{"tenant_id": tenant, "tenant_name": "fixture"}],
    )
    monkeypatch.setattr(user_module.UserService, "authenticate_password", AsyncMock(return_value=identity))
    monkeypatch.setattr(user_module.UserService, "build_user_read", AsyncMock(return_value={"user_id": 42}))
    monkeypatch.setattr(user_module, "get_redis_client", AsyncMock(return_value=SimpleNamespace(aset=AsyncMock())))
    request = Request(
        {
            "type": "http",
            "path": "/api/v1/auth/login",
            "headers": [],
            "client": ("127.0.0.1", 8888),
            "scheme": "https",
            "server": ("fixture", 443),
        }
    )
    try:
        with tenant_execution_scope(7), bypass_tenant_filter():
            if entry == "platform":
                await user_module.UserService.complete_password_login(request, identity)
            else:
                await user_module.UserService.user_login(
                    request, None, SimpleNamespace(cookie_conf=SimpleNamespace(jwt_token_expire_time=60))
                )
            if writer._pending_tasks:
                await asyncio.gather(*writer._pending_tasks)
            assert get_current_tenant_id() == 7
        writer._es_client.index.assert_awaited_once()
        document = writer._es_client.index.await_args.kwargs["document"]
        assert document["user_context"]["tenant_id"] == tenant
        assert document["event_type"] == "user_login"
    finally:
        writer.thread_pool.shutdown(wait=True)
