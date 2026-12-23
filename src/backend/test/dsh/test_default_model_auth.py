"""Default model endpoints behind the real middleware: browser sessions and Desktop tokens.

Covers AC-11, AC-12 of features/v3.2.0-alpha1/002-default-model.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi.responses import JSONResponse

from bisheng.common.errcode.platform_auth import PlatformAuthError
from bisheng.common.exceptions.auth import AuthJWTException
from bisheng.core.context import tenant as context
from bisheng.dsh.api.endpoints import default_model as endpoints
from bisheng.dsh.domain.services.default_model import resolve_default_model
from bisheng.user.domain.services.auth import LoginUser
from bisheng.utils.http_middleware import CustomMiddleware
from test.dsh.test_platform_consumers import desktop as desktop

PATH = "/api/v1/dsh/me/default-model"


@pytest.fixture
def app(desktop, monkeypatch):
    import bisheng.core.cache.redis_manager as redis_manager
    import bisheng.dsh.access_runtime as access_runtime
    import bisheng.user.domain.services.jwt_secret as jwt_secret

    monkeypatch.setattr(jwt_secret, "resolve_jwt_secret", lambda: "fixture-signing-key-long-enough-32")

    monkeypatch.setattr(
        redis_manager, "get_redis_client", AsyncMock(return_value=SimpleNamespace(aget=AsyncMock(return_value=None)))
    )

    # The identity is whatever the verified platform session says, not a fixed fixture user.
    async def init_login_user(*, user_id, tenant_id, **_):
        return SimpleNamespace(tenant_id=tenant_id, user_id=user_id, is_global_super=False)

    monkeypatch.setattr(LoginUser, "init_login_user", AsyncMock(side_effect=init_login_user))
    monkeypatch.setattr(access_runtime, "get_runtime", AsyncMock(return_value=desktop.runtime))
    model = SimpleNamespace(list_models=AsyncMock(return_value={"data": [{"id": "bisheng:7"}]}))
    monkeypatch.setattr(endpoints, "get_model_runtime", AsyncMock(return_value=SimpleNamespace(model=model)))
    seen = []

    async def read(user_id, *, desktop_ids):
        seen.append(("read", user_id, context.get_current_tenant_id(), sorted(context.get_visible_tenant_ids())))
        return resolve_default_model(None, None, None, set())

    async def save(user_id, body, *, desktop_ids):
        seen.append(("save", user_id, context.get_current_tenant_id(), body.mode))
        return resolve_default_model(body.mode, None, None, set())

    monkeypatch.setattr(endpoints, "read_default_model", read)
    monkeypatch.setattr(endpoints, "save_default_model", save)
    desktop.app.state.platform_auth_service = desktop.platform
    desktop.app.add_middleware(CustomMiddleware)

    @desktop.app.exception_handler(PlatformAuthError)
    async def platform_auth_error_handler(request, error):
        return JSONResponse(status_code=error.http_status, content=error.payload())

    @desktop.app.exception_handler(AuthJWTException)
    async def jwt_error_handler(request, error):  # main.py answers 401 the same way
        return JSONResponse(status_code=401, content={"detail": str(error)})

    desktop.app.include_router(endpoints.router, prefix="/api/v1")
    return SimpleNamespace(app=desktop.app, platform=desktop.platform, runtime=desktop.runtime, seen=seen)


def http(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://example.test")


def cookie(issued):
    sid = issued["session_id"]
    return {"Cookie": f"platform_session_hint={sid}; platform_access_{sid}={issued['access_token']}"}


@pytest.mark.parametrize("transport", ["cookie", "bearer"])
async def test_browser_session_reads_and_writes_its_own_setting(app, transport):
    issued = await app.platform.issue(7, 9, "bisheng-web")
    headers = cookie(issued) if transport == "cookie" else {"Authorization": "Bearer " + issued["access_token"]}
    async with http(app.app) as client:
        read = await client.get(PATH, headers=headers)
        assert read.status_code == 200 and read.json()["status_code"] == 200
        saved = await client.put(PATH, headers=headers, json={"mode": "last"})
        assert saved.json()["data"]["personal"]["mode"] == "last"
    # Tenant comes from the verified identity, with Root-shared models readable.
    assert app.seen == [("read", 7, 9, [1, 9]), ("save", 7, 9, "last")]
    endpoints.get_model_runtime.assert_not_awaited()


async def test_a_legacy_desktop_token_uses_its_own_session(app):
    issued = await app.runtime.sessions.exchange(
        (await app.runtime.identity.check("9", "7")), str(uuid4()), {"device_name": "Old Desktop"}
    )
    headers = {"Authorization": "Bearer " + issued["access_token"], "Cookie": "access_token_cookie=stale"}
    async with http(app.app) as client:
        assert (await client.get(PATH, headers=headers)).json()["status_code"] == 200
        await app.runtime.sessions.revoke(9, 7, issued["session_id"])
        revoked = await client.get(PATH, headers=headers)
    # This bare app renders the HTTPException itself; main.py wraps the same status and code in its envelope.
    assert revoked.status_code == 401 and revoked.json()["detail"]["code"] == "session_revoked"
    assert app.seen == [("read", 7, 9, [1, 9])]


async def test_conflicting_browser_credentials_are_refused_without_a_write(app):
    mine = await app.platform.issue(7, 9, "bisheng-web")
    other = await app.platform.issue(8, 9, "bisheng-web")
    headers = {**cookie(mine), "Authorization": "Bearer " + other["access_token"]}
    async with http(app.app) as client:
        response = await client.put(PATH, headers=headers, json={"mode": "last"})
    assert response.status_code != 200 or response.json().get("status_code") != 200
    assert app.seen == []


async def test_no_credential_and_a_revoked_session_are_refused(app):
    issued = await app.platform.issue(7, 9, "bisheng-web")
    async with http(app.app) as client:
        anonymous = await client.get(PATH)
        await app.platform.logout(issued["access_token"])
        revoked = await client.put(PATH, headers=cookie(issued), json={"mode": "last"})
    for response in (anonymous, revoked):
        assert response.status_code != 200 or response.json().get("status_code") != 200
    assert app.seen == []


async def test_the_body_cannot_name_another_user_or_tenant(app):
    issued = await app.platform.issue(7, 9, "bisheng-web")
    async with http(app.app) as client:
        for extra in ({"user_id": 8}, {"tenant_id": 10}):
            response = await client.put(PATH, headers=cookie(issued), json={"mode": "last", **extra})
            assert response.status_code == 422  # main.py reports the same rejection as status_code 422
    assert app.seen == []


async def test_each_browser_session_reaches_only_its_own_tenant_and_user(app):
    first = await app.platform.issue(7, 9, "bisheng-web")
    second = await app.platform.issue(8, 12, "bisheng-web")
    async with http(app.app) as client:
        await client.get(PATH, headers=cookie(first))
        await client.put(PATH, headers=cookie(second), json={"mode": "last"})
    assert app.seen == [("read", 7, 9, [1, 9]), ("save", 8, 12, "last")]


async def test_a_desktop_platform_session_uses_the_desktop_validator(app):
    issued = await app.platform.issue(7, 9, "bisheng-desktop")
    headers = {"Authorization": "Bearer " + issued["access_token"]}
    async with http(app.app) as client:
        assert (await client.get(PATH, headers=headers)).json()["status_code"] == 200
        assert (await client.put(PATH, headers=headers, json={"mode": "last"})).json()["status_code"] == 200
        await app.platform.logout(issued["access_token"])
        revoked = await client.get(PATH, headers=headers)
    # Desktop error contract (main.py wraps the same status and code in its envelope).
    assert revoked.status_code == 401 and revoked.json()["detail"]["code"] == "session_revoked"
    assert app.seen == [("read", 7, 9, [1, 9]), ("save", 7, 9, "last")]


async def test_desktop_reads_and_writes_use_the_desktop_list_while_browser_keeps_its_own_scope(app, monkeypatch):
    from bisheng.dsh.domain.services import default_model as service

    monkeypatch.setattr(endpoints, "read_default_model", service.read_default_model)
    monkeypatch.setattr(endpoints, "save_default_model", service.save_default_model)
    monkeypatch.setattr(service, "_read_personal", lambda _: ("model", 42, 3))
    monkeypatch.setattr(service, "_save_personal", lambda *args: 4)
    monkeypatch.setattr(service, "read_tenant_default_model_id", AsyncMock(return_value=7))
    monkeypatch.setattr(service, "_visible_models", AsyncMock(return_value={42: "Web only", 7: "Both"}))
    issued = await app.platform.issue(7, 9, "bisheng-desktop")
    browser = await app.platform.issue(7, 9, "bisheng-web")
    headers = {"Authorization": "Bearer " + issued["access_token"]}
    async with http(app.app) as client:
        read = (await client.get(PATH, headers=headers)).json()["data"]
        assert read["effective"] == {"source": "tenant", "model_id": 7}
        assert read["personal"]["unavailable"] is True and read["personal"]["model_id"] == 42
        web = (await client.get(PATH, headers=cookie(browser))).json()["data"]
        assert web["effective"] == {"source": "personal", "model_id": 42}
        saved = (await client.put(PATH, headers=headers, json={"mode": "model", "model_id": 7})).json()["data"]
        assert saved["effective"] == read["effective"] and saved["personal"]["version"] == 4
    assert endpoints.get_model_runtime.await_count == 2


async def test_an_expired_desktop_platform_session_reports_session_expired(app, desktop):
    from datetime import timedelta

    issued = await app.platform.issue(7, 9, "bisheng-desktop")
    desktop.clock[0] += timedelta(days=400)
    async with http(app.app) as client:
        response = await client.get(PATH, headers={"Authorization": "Bearer " + issued["access_token"]})
    assert response.status_code == 401 and response.json()["detail"]["code"] == "session_expired"
    assert app.seen == []
