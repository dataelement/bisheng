from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr

from bisheng.common.errcode.open_api import (
    OpenApiAuthDependencyUnavailableError,
    OpenApiCredentialInvalidError,
    WorkBuddyEmployeeUnboundError,
)
from bisheng.common.services.config_service import settings
from bisheng.core.config.open_platform import WorkBuddyMcpConf
from bisheng.open_api.domain.services import workbuddy_mcp_auth as auth
from bisheng.open_mcp import server
from bisheng.user.domain.models.user import UserDao


async def test_legacy_enabled_workbuddy_config_without_tenant_cannot_authenticate(monkeypatch):
    legacy = WorkBuddyMcpConf(
        enabled=True, enterprise_id="test-enterprise", client_id="app",
        client_secret="fixture", upload_origin="https://test.invalid",
    )
    assert legacy.tenant_id is None
    monkeypatch.setattr(settings.open_mcp, "workbuddy", legacy)
    lookup = AsyncMock()
    monkeypatch.setattr(UserDao, "aget_users_by_external_id", lookup)

    def unexpected_client(**kwargs):
        raise AssertionError("A missing tenant must block requests before contacting OneID")

    monkeypatch.setattr(auth.httpx, "AsyncClient", unexpected_client)
    with pytest.raises(OpenApiAuthDependencyUnavailableError):
        await auth.validate_workbuddy_mcp("Bearer fixture")
    lookup.assert_not_awaited()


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


@pytest.mark.parametrize("account, holder_tenant", [
    (None, 10),
    ({"source": "local", "external_id": "00123", "delete": 0}, 10),
    ({"source": "wecom", "external_id": "123", "delete": 0}, 10),
    ({"source": "wecom", "external_id": "00123", "delete": 1}, 10),
    ({"source": "wecom", "external_id": "00123", "delete": 0}, 11),
    ({"source": "wecom", "external_id": "00123", "delete": 0}, 10),
])
@pytest.mark.parametrize("userinfo_status, tenant_status", [(200, "active"), (200, "disabled"), (401, "active"), (503, "active")])
async def test_workbuddy_resolves_only_an_existing_wecom_employee_in_the_configured_tenant(
    monkeypatch, account, holder_tenant, userinfo_status, tenant_status,
):
    issuer = "https://oauth2.account.tencent.com/authz/oidc/v2/test-enterprise"
    now = int(auth.time.time())
    requests = []

    def oneid(request):
        requests.append((request.method, str(request.url)))
        if request.url.path.endswith("/introspect"):
            return httpx.Response(200, json={
                "active": True, "tid": "test-enterprise", "sub": "employee", "iss": issuer,
                "client_id": "app", "aud": ["app"], "exp": now + 60, "iat": now, "nbf": now,
            })
        assert request.headers["Authorization"] == "Bearer fixture"
        return httpx.Response(userinfo_status, json={"tid": "test-enterprise", "sub": "employee", "alias_id": "00123"})

    with_settings = SimpleNamespace(
        provider="tencent", write_enabled=False, enabled=True, enterprise_id="test-enterprise", client_id="app", client_secret=SecretStr("fixture"),
        upload_origin="https://test.invalid", tenant_id=10,
    )
    monkeypatch.setattr(auth, "settings", SimpleNamespace(
        open_mcp=SimpleNamespace(workbuddy=with_settings), multi_tenant=SimpleNamespace(enabled=True),
    ))
    client = httpx.AsyncClient(transport=httpx.MockTransport(oneid))
    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kwargs: client)
    lookup = AsyncMock(return_value=[SimpleNamespace(user_id=42, **account)] if account is not None else [])
    owner = AsyncMock(return_value=SimpleNamespace(user_id=42, user_name="employee", tenant_id=holder_tenant))
    monkeypatch.setattr(UserDao, "aget_users_by_external_id", lookup)
    monkeypatch.setattr(auth.OwnerRepository, "get_active_natural_person", owner)
    tenant = AsyncMock(return_value=SimpleNamespace(status=tenant_status))
    monkeypatch.setattr(auth.TenantDao, "aget_by_id", tenant)
    active_tenant = AsyncMock()
    monkeypatch.setattr(auth, "assert_tenant_active", active_tenant)

    exact_active_match = account == {"source": "wecom", "external_id": "00123", "delete": 0}
    if userinfo_status != 200:
        expected = OpenApiCredentialInvalidError if userinfo_status == 401 else OpenApiAuthDependencyUnavailableError
        with pytest.raises(expected):
            await auth.validate_workbuddy_mcp("Bearer fixture")
        lookup.assert_not_awaited()
        active_tenant.assert_not_awaited()
        assert requests == [("POST", f"{issuer}/introspect"), ("GET", f"{issuer}/userinfo")]
        return
    if exact_active_match and holder_tenant == 10 and tenant_status == "active":
        principal = await auth.validate_workbuddy_mcp("Bearer fixture")
        assert (principal.effective_user_id, principal.tenant_id) == (42, 10)
        active_tenant.assert_awaited_once_with(10)
    else:
        with pytest.raises(WorkBuddyEmployeeUnboundError):
            await auth.validate_workbuddy_mcp("Bearer fixture")
        active_tenant.assert_not_awaited()
    lookup.assert_awaited_once_with("00123")
    assert requests == [("POST", f"{issuer}/introspect"), ("GET", f"{issuer}/userinfo")]


@pytest.mark.parametrize("case", ["ok", "duplicate", "other_client", "other_audience", "write"])
async def test_captialpoc_connector_uses_application_audience_and_secret(monkeypatch, case):
    from urllib.parse import parse_qs

    conf = WorkBuddyMcpConf(
        enabled=True, provider="captialpoc", tenant_id=1, enterprise_id="123",
        client_id="cb_app", upload_origin="https://test.invalid", write_enabled=case == "write",
    )
    monkeypatch.setattr(settings.open_mcp, "workbuddy", conf)
    monkeypatch.setenv("WORKBUDDY_MCP_CLIENT_SECRET", "  fixture\n")
    issuer = "https://captialpoc.copilot.qq.com/eid/gw/oauth2/authz/oidc/v2/123"
    now = int(auth.time.time())

    def oneid(request):
        if request.method == "POST":
            assert str(request.url) == issuer + "/introspect"
            assert parse_qs(request.content.decode()) == {
                "client_id": ["cb_app"], "client_secret": ["fixture"], "token": ["ticket"],
            }
            return httpx.Response(200, json={
                "active": True, "tid": "123", "sub": "employee", "iss": issuer,
                "client_id": "other" if case == "other_client" else "codebuddy",
                "aud": ["cb_app", "other"] if case == "other_audience" else "cb_app",
                "exp": now + 60, "iat": now, "nbf": now,
            })
        assert str(request.url) == issuer + "/userinfo"
        assert request.headers["Authorization"] == "Bearer ticket"
        return httpx.Response(200, json={"tid": "123", "sub": "employee", "alias_id": "00123"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(oneid))
    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kwargs: client)
    users = [SimpleNamespace(user_id=1, source="local", external_id="00123", delete=0),
             SimpleNamespace(user_id=42, source="wecom", external_id="00123", delete=0)]
    if case == "duplicate":
        users.append(SimpleNamespace(user_id=43, source="wecom", external_id="00123", delete=0))
    lookup = AsyncMock(return_value=users)
    monkeypatch.setattr(UserDao, "aget_users_by_external_id", lookup)
    holder = SimpleNamespace(user_id=42, user_name="employee", tenant_id=1)
    owner = AsyncMock(return_value=holder)
    monkeypatch.setattr(auth.OwnerRepository, "get_active_natural_person", owner)
    monkeypatch.setattr(auth.TenantDao, "aget_by_id", AsyncMock(return_value=SimpleNamespace(status="active")))
    monkeypatch.setattr(auth, "assert_tenant_active", AsyncMock())
    if case in ("ok", "write"):
        principal = await auth.validate_workbuddy_mcp("Bearer ticket")
        owner.assert_awaited_once_with(42)
        assert principal.effective_user_id == 42
        assert ("knowledge:write" in principal.scopes) == (case == "write")
    else:
        with pytest.raises(WorkBuddyEmployeeUnboundError if case == "duplicate" else OpenApiCredentialInvalidError):
            await auth.validate_workbuddy_mcp("Bearer ticket")
        owner.assert_not_awaited()
