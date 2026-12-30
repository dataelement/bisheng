"""F002 AC-01/02/03/06/08: independent callers over a temporary loopback API."""

import secrets
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from bisheng.user.domain.schemas.password_identity import PasswordLoginIdentity
from bisheng.user.domain.services.user import UserService
from test.e2e.helpers.local_provider import local_http_server
from test.platform_auth.test_platform_api import app_for
from test.platform_auth.test_platform_session import runtime as _runtime
from test.platform_auth.test_platform_wiring import settings_env as _settings_env

runtime = _runtime
settings_env = _settings_env


def _data(response):
    response.raise_for_status()
    result = response.json()
    assert result["status_code"] == 200 and "status_message" in result
    return result["data"]


@pytest.mark.parametrize("multi", [True, False])
async def test_independent_clients_reuse_native_login_over_tcp(runtime, settings_env, monkeypatch, multi):
    service, _, _ = runtime
    service.allow_multi_login = multi
    app = app_for(service)
    types = ["bisheng-web", "bisheng-mobile", "bisheng-desktop"]
    app.state.platform_auth_settings.native_cookie_client_ids = types[1:]
    app.state.platform_auth_settings.public_origin = "https://platform.test"
    # Only the IdP and downstream profile data are stand-ins. SQL and session crypto are real.
    person = SimpleNamespace(user_id=7, user_name="e2e-native-session-user")
    identity = PasswordLoginIdentity(person, 9, (2,), False, 0)
    monkeypatch.setattr(UserService, "authenticate_password", AsyncMock(return_value=identity))
    monkeypatch.setattr(UserService, "complete_password_login", AsyncMock(return_value=({}, None)))
    body = {"user_name": person.user_name, "password": secrets.token_urlsafe(32)}
    origin = {"Origin": "https://platform.test"}
    url = "/api/v1/auth/session"
    with local_http_server(app) as endpoint:
        async with httpx.AsyncClient(base_url=endpoint, trust_env=False) as client:
            sessions = {}
            for kind in types:
                response = await client.post("/api/v1/auth/login", headers=origin, json={**body, "client_id": kind})
                login = _data(response)
                sid = login["session_id"]
                if kind == types[0]:
                    assert "access_token" not in login
                    access = response.cookies[f"platform_access_{sid}"]
                    client.cookies.clear()
                else:
                    assert not response.cookies
                    access = login["access_token"]
                    headers = {"Authorization": f"Bearer {access}", "X-Bisheng-Native-Cookie": "1"}
                    probe = _data(await client.get(url, headers=headers))
                    assert probe["client_id"] == kind and probe["native_cookie_v1"] is True
                    assert probe["session_id"] == sid and "access_token" not in probe
                sessions[kind] = (sid, {"Cookie": f"platform_session_hint={sid}; platform_access_{sid}={access}"})

            assert len({sid for sid, _ in sessions.values()}) == 3
            for kind, (sid, headers) in sessions.items():
                meta = _data(await client.get(url, headers=headers))
                assert meta["session_id"] == sid and meta["tenant"]["id"] == 9
                assert meta["refresh_mode"] == ("cookie" if kind == types[0] else "host")
            again = _data(await client.post("/api/v1/auth/login", json={**body, "client_id": types[1]}))
            old_mobile = await client.get(url, headers=sessions[types[1]][1])
            assert old_mobile.status_code == (200 if multi else 401)
            refreshed = _data(await client.post("/api/v1/auth/refresh", json={"refresh_token": again["refresh_token"]}))
            assert refreshed["session_id"] == again["session_id"]
            _data(await client.post("/api/v1/auth/logout", json={"refresh_token": refreshed["refresh_token"]}))
            for kind in (types[0], types[2]):
                sid, headers = sessions[kind]
                assert _data(await client.get(url, headers=headers))["session_id"] == sid


@pytest.mark.parametrize("kind", ["bisheng-mobile", "bisheng-desktop"])
async def test_original_web_cookie_after_native_rotation_and_web_logout(runtime, settings_env, kind):
    """No page bootstrap or child session. The original SPA keeps its startup CSRF proof."""
    service, clock, _ = runtime
    app = app_for(service)
    app.state.platform_auth_settings.public_origin = "https://platform.test"
    app.state.platform_auth_settings.native_cookie_client_ids = [kind]
    login = await service.issue(7, 9, kind)
    sid = login["session_id"]
    other = await service.issue(7, 9, "bisheng-web")
    url = "/api/v1/auth/session"

    def web(access):
        return {"Cookie": f"platform_session_hint={sid}; platform_access_{sid}={access}"}

    with local_http_server(app) as endpoint:
        async with httpx.AsyncClient(base_url=endpoint, trust_env=False) as client:
            page = _data(await client.get(url, headers=web(login["access_token"])))
            assert page["refresh_mode"] == "host" and page["auth_source"] == "platform"
            assert not {"refresh_token", "access_token", "native_cookie_v1"} & page.keys()
            clock[0] += timedelta(seconds=login["expires_in"] - 30)
            rotated = _data(await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]}))
            assert rotated["session_id"] == sid and rotated["refresh_mode"] == "native"
            clock[0] += timedelta(seconds=31)
            assert (await client.get(url, headers=web(login["access_token"]))).status_code == 401
            access = rotated["access_token"]
            updated = _data(await client.get(url, headers=web(access)))
            assert updated["session_id"] == sid and updated["refresh_mode"] == "host"
            # Original SDK clears the hint first, then passes the original explicit selector.
            headers = {
                "Cookie": f"platform_access_{sid}={access}",
                "Origin": "https://platform.test",
                "X-Platform-Session": sid,
            }
            assert (await client.post("/api/v1/auth/logout", headers=headers)).status_code == 403
            headers["X-CSRF-Token"] = page["csrf_token"]
            _data(await client.post("/api/v1/auth/logout", headers=headers))
            assert (await client.get(url, headers={"Authorization": f"Bearer {access}"})).status_code == 401
            assert (
                await client.post("/api/v1/auth/refresh", json={"refresh_token": rotated["refresh_token"]})
            ).status_code == 401
            assert (
                await client.post("/api/v1/auth/refresh", json={"refresh_token": other["refresh_token"]})
            ).status_code == 200
    with service.repository_scope() as repo:
        assert len(repo.sessions(7)) == 2
