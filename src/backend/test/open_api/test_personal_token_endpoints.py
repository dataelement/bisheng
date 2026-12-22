"""F2836: the MCP token slot at the HTTP boundary.

The Qwen Office connector asks the backend for a token on the employee's
behalf. It must land in its own slot: the token the employee signs for the AI
assistant stays valid, and each slot is revoked on its own.
"""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.database.models.tenant import UserTenant
from bisheng.open_api.api.endpoints.personal_token_self import mcp_router, router
from bisheng.open_api.domain.models.open_api_tenant_setting import OpenApiTenantSetting
from bisheng.open_api.domain.schemas.personal_token import PersonalTokenSettingUpdate
from bisheng.open_api.domain.services.personal_token_service import PersonalTokenService
from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService
from bisheng.user.domain.models.user import User


@pytest.fixture
async def token_client(open_api_db, fake_redis, monkeypatch):
    async with open_api_db() as session:
        user = User(user_name="holder", password="unused", delete=0)
        session.add(user)
        await session.flush()
        session.add(UserTenant(user_id=user.user_id, tenant_id=1, status="active", is_active=1))
        session.add(OpenApiTenantSetting(tenant_id=1, pat_enabled=True))
        await session.commit()

    async def not_admin(_user_id, _tenant_id):
        return False

    async def audit(**_kwargs):
        return None

    monkeypatch.setattr(PersonalTokenService, "_is_admin", not_admin)
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.personal_token_service.AuditLogDao.ainsert_v2",
        audit,
    )
    monkeypatch.setattr(
        "bisheng.open_api.domain.services.tenant_setting_service.settings.open_api.pat_enabled",
        True,
    )

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.include_router(mcp_router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: SimpleNamespace(user_id=1, tenant_id=1)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def _status(client, path):
    response = await client.get(path)
    assert response.status_code == 200
    return response.json()["data"]


async def test_each_slot_reports_only_its_own_token(token_client):
    """F2836: GET on either slot returns that slot's token, never the other's."""

    self_issued = await token_client.post("/api/v1/me/api-token")
    assert self_issued.status_code == 200
    mcp_issued = await token_client.post("/api/v1/me/mcp-token")
    assert mcp_issued.status_code == 200

    self_data = await _status(token_client, "/api/v1/me/api-token")
    mcp_data = await _status(token_client, "/api/v1/me/mcp-token")

    assert self_data["token"]["id"] == self_issued.json()["data"]["id"]
    assert mcp_data["token"]["id"] == mcp_issued.json()["data"]["id"]
    assert self_data["token"]["id"] != mcp_data["token"]["id"]


async def test_deleting_one_slot_keeps_the_other(token_client):
    """F2836: the employee revokes the MCP token without losing the self-signed one."""

    self_issued = await token_client.post("/api/v1/me/api-token")
    await token_client.post("/api/v1/me/mcp-token")

    revoked = await token_client.delete("/api/v1/me/mcp-token")
    assert revoked.status_code == 200
    assert revoked.json()["data"]["revoked"] == 1

    self_data = await _status(token_client, "/api/v1/me/api-token")
    mcp_data = await _status(token_client, "/api/v1/me/mcp-token")
    assert self_data["token"]["id"] == self_issued.json()["data"]["id"]
    assert mcp_data["token"] is None


async def test_mcp_token_plaintext_is_returned_once(token_client):
    """F2836: the MCP slot issues a normal PAT — one-time plaintext, masked afterwards."""

    issued = await token_client.post("/api/v1/me/mcp-token")
    data = issued.json()["data"]

    assert data["plaintext"].startswith("bs-pat-")
    assert data["subject_id"] == 1
    assert data["scopes"] == ["knowledge:read"]

    status = await _status(token_client, "/api/v1/me/mcp-token")
    assert status["token"]["key_mask"].startswith("bs-pat-")
    assert "plaintext" not in status["token"]


async def test_token_responses_are_not_cacheable(token_client):
    """F2836: a token body must not be kept by a proxy or the browser cache."""

    for path in ("/api/v1/me/api-token", "/api/v1/me/mcp-token"):
        issued = await token_client.post(path)
        assert issued.status_code == 200
        assert issued.headers.get("cache-control") == "no-store"

        status = await token_client.get(path)
        assert status.status_code == 200
        assert status.headers.get("cache-control") == "no-store"


async def test_scope_sync_is_authenticated_by_the_connector_token_not_the_session(token_client):
    """网关转发时手里没有登录态：这个接口只认请求头里的连接器令牌。"""
    issued = (await token_client.post("/api/v1/me/mcp-token")).json()["data"]
    assert issued["scopes"] == ["knowledge:read"]
    await TenantSettingService.update(
        1, PersonalTokenSettingUpdate(pat_enabled=True, pat_ttl_days=30, write_enabled=True)
    )

    token_client._transport.app.dependency_overrides.clear()  # 没有登录态
    synced = await token_client.post(
        "/api/v1/me/mcp-token/scopes", headers={"Authorization": f"Bearer {issued['plaintext']}"}
    )

    assert synced.status_code == 200
    assert synced.headers["cache-control"] == "no-store"
    body = synced.json()
    assert body["status_code"] == 200
    assert body["data"] == {"scopes": ["knowledge:read", "knowledge:write"], "changed": True}
    assert "plaintext" not in synced.text
