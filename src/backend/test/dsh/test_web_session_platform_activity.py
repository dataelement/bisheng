"""Desktop cookie chat keeps the issuing device alive through real route admission."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import Depends, FastAPI, HTTPException

from bisheng.admin.application.request_admission import install_request_admission
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.request_scope import RequestScope, inherit_scope, request_scope
from bisheng.dsh.api.dependencies import get_runtime
from bisheng.dsh.api.endpoints import web_session as exchange_http
from bisheng.dsh.domain.services import web_session
from bisheng.dsh.domain.services.access import DshPrincipal, principal_scope
from bisheng.user.domain.models.user import UserDao
from bisheng.utils import http_middleware
from bisheng.workstation.api.endpoints import chat
from test.dsh.test_platform_consumers import desktop as desktop
from test.dsh.test_platform_consumers import legacy_login


@pytest.fixture
def cookie_chat(desktop, monkeypatch):
    runtime = desktop.runtime
    runtime.settings.web_session_cookie_name = "access_token_cookie"
    storage = {}

    async def store(key, value, **kwargs):
        storage[key] = value

    redis = SimpleNamespace(set=AsyncMock(side_effect=store), get=AsyncMock(side_effect=storage.get))
    monkeypatch.setattr(web_session, "session_store", AsyncMock(return_value=redis))
    monkeypatch.setattr("bisheng.dsh.access_runtime.get_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(
        "bisheng.user.domain.services.jwt_secret.resolve_jwt_secret", lambda: "isolated-desktop-cookie-test-signing-key"
    )
    monkeypatch.setattr(
        UserDao, "aget_user", AsyncMock(return_value=SimpleNamespace(user_name="alice", token_version=0, delete=0))
    )
    monkeypatch.setattr(
        UserPayload,
        "init_login_user",
        AsyncMock(side_effect=lambda **kwargs: UserPayload.model_construct(user_id=7, tenant_id=9, token_version=0)),
    )
    monkeypatch.setattr(http_middleware, "_validate_token_version", AsyncMock(return_value=True))
    monkeypatch.setattr(http_middleware, "_check_is_global_super", AsyncMock(return_value=False))
    business = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(chat, "stream_chat_completion", business)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(http_middleware.CustomMiddleware)
    app.dependency_overrides[get_runtime] = lambda: runtime
    inherit_scope(exchange_http.router, RequestScope.CREDENTIAL)
    inherit_scope(chat.router, RequestScope.TENANT)
    app.include_router(exchange_http.router, prefix="/api/v1")
    app.include_router(chat.router, prefix="/api/v1/workstation")

    @app.get("/api/v1/unit-info")
    @request_scope(RequestScope.IDENTITY)
    async def info(user=Depends(UserPayload.get_login_user)):
        return {"user_id": user.user_id}

    # Admission catches activity failures before FastAPI resolves the endpoint.
    # Omitting it hides the production 403 behind a different exception handler.
    install_request_admission(app)
    return SimpleNamespace(app=app, business=business)


async def issue(desktop, kind):
    if kind == "platform":
        return await desktop.platform.issue(7, 9, "bisheng-desktop")
    return await legacy_login(desktop)


async def last_activity(desktop, kind, issued):
    sid = issued["session_id"]
    if kind == "platform":
        return await desktop.platform.run(lambda repo: repo.get(sid).last_activity_at, read_only=True)
    with principal_scope(DshPrincipal(tenant_id="9", user_id="7", session_id=sid)):
        return await desktop.runtime.sessions.run(lambda repo: repo.get(sid).last_activity_at)


async def exchange_cookie(client, issued):
    response = await client.post(
        "/api/v1/dsh/web-session", headers={"Authorization": "Bearer " + issued["access_token"]}, json={}
    )
    assert response.status_code == 200, response.text
    cookie = response.json()
    client.cookies.set(cookie["cookie_name"], cookie["cookie"])


@pytest.mark.parametrize("kind", ["platform", "legacy"])
@pytest.mark.parametrize("business_status", [200, 403])
async def test_cookie_chat_renews_only_its_issuing_device(cookie_chat, desktop, kind, business_status):
    issued, other = await issue(desktop, kind), await issue(desktop, kind)
    start = desktop.clock[0]
    if business_status == 403:
        cookie_chat.business.side_effect = HTTPException(status_code=403, detail="Business permission denied")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(cookie_chat.app), base_url="https://platform.example"
    ) as client:
        await exchange_cookie(client, issued)
        desktop.clock[0] += timedelta(seconds=60)
        assert (await client.get("/api/v1/unit-info")).status_code == 200
        assert await last_activity(desktop, kind, issued) == start
        response = await client.post(
            "/api/v1/workstation/chat/completions",
            json={"clientTimestamp": "fixture", "model": "42", "text": "hello"},
        )
    assert response.status_code == business_status, response.text
    cookie_chat.business.assert_awaited_once()
    assert response.headers["X-Auth-Activity-Recorded"] == "1"
    assert await last_activity(desktop, kind, issued) == desktop.clock[0]
    assert await last_activity(desktop, kind, other) == start


@pytest.mark.parametrize("kind", ["platform", "legacy"])
async def test_revoked_desktop_cookie_never_renews_or_enters_chat(cookie_chat, desktop, kind):
    issued = await issue(desktop, kind)
    start = desktop.clock[0]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(cookie_chat.app), base_url="https://platform.example"
    ) as client:
        await exchange_cookie(client, issued)
        if kind == "platform":
            await desktop.platform.logout(issued["access_token"])
        else:
            await desktop.runtime.sessions.revoke(9, 7, issued["session_id"])
        desktop.clock[0] += timedelta(seconds=60)
        response = await client.post(
            "/api/v1/workstation/chat/completions",
            json={"clientTimestamp": "fixture", "model": "42", "text": "hello"},
        )
    assert response.status_code == 401, response.text
    cookie_chat.business.assert_not_awaited()
    assert await last_activity(desktop, kind, issued) == start
