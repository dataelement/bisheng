"""Desktop platform ticket -> browser cookies -> real Work MCP transport and SQL activity."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from starlette.responses import JSONResponse

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.exceptions.auth import AuthJWTException
from bisheng.dsh.api.endpoints.work import router as work_router
from bisheng.dsh.work_mcp import create_work_mcp_runtime, work_transport_security
from test.platform_auth.test_platform_api import app_for
from test.platform_auth.test_platform_session import runtime as _runtime

runtime = _runtime
MCP_PATH = "/api/v1/dsh/work/mcp"
MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "mcp-protocol-version": "2025-11-25",
    "origin": "https://platform.test",
}


@pytest.fixture
def work_app(runtime, monkeypatch):
    service, _, _ = runtime
    app = app_for(service)
    app.include_router(work_router, prefix="/api/v1")

    # Match main.create_app: absent credentials take the legacy JWT error path.
    @app.exception_handler(AuthJWTException)
    async def jwt_error(request, exc):
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    # Only external role/identity hydration is stubbed. Credential selection, signed
    # token verification, session checks and activity use the production dependency.
    user = UserPayload(user_id=7, user_name="test", tenant_id=9, user_role=[], token_version=0)
    assert not user.is_admin() and not user.is_global_super
    hydrate = AsyncMock(return_value=user)
    monkeypatch.setattr(UserPayload, "init_login_user", hydrate)
    monkeypatch.setattr(
        "bisheng.user.domain.services.jwt_secret.resolve_jwt_secret", lambda: "test-secret-not-production"
    )

    async def execute(name, arguments):
        if arguments.get("deny"):
            raise HTTPException(status_code=403, detail="Fixture tool permission denied")
        return {"echo": arguments["query"], "user_id": user.user_id, "tenant_id": user.tenant_id}

    provider = SimpleNamespace()
    provider.list_tools = AsyncMock(
        return_value=[
            {
                "name": "fixture_echo",
                "description": "Test-only tool provider",
                "inputSchema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}, "deny": {"type": "boolean"}},
                    "required": ["query"],
                },
            }
        ]
    )
    provider.call_tool = AsyncMock(side_effect=execute)

    def tool_provider(authenticated_user):
        assert authenticated_user is user
        assert not authenticated_user.is_admin()
        reference = authenticated_user._runtime_credential_reference
        assert reference["kind"] == "platform_session"
        assert (reference["user_id"], reference["tenant_id"]) == (7, 9)
        assert "access_token" not in reference and "refresh_token" not in reference
        return provider

    monkeypatch.setattr("bisheng.dsh.work_mcp.WorkCapabilitiesService", tool_provider)
    manager = create_work_mcp_runtime(work_transport_security("https://platform.test"))
    app.state.work_mcp_runtime = manager
    return app, manager, provider, hydrate


def activity_snapshot(service, sid):
    with service.repository_scope() as repo:
        row = repo.get(sid)
        return row.last_activity_at, row.expires_at


async def rpc(client, method, params=None, *, headers=None):
    return await client.post(
        MCP_PATH,
        headers={**MCP_HEADERS, **(headers or {})},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )


async def test_desktop_ticket_work_tools_call_renews_exact_family_and_logout_rejects(runtime, work_app):
    """Real SQL and SDK: discovery is passive, tool calls renew parent and child, logout stops execution."""
    service, clock, _ = runtime
    app, manager, provider, hydrate = work_app
    parent = await service.issue(7, 9, "bisheng-desktop")
    unrelated = await service.issue(7, 9, "bisheng-desktop")
    unrelated_before = activity_snapshot(service, unrelated["session_id"])
    async with (
        manager.run(),
        AsyncClient(transport=ASGITransport(app), base_url="https://platform.test") as host,
        AsyncClient(transport=ASGITransport(app), base_url="https://platform.test") as browser,
    ):
        issued = await host.post(
            "/api/v1/auth/web-session", headers={"Authorization": f"Bearer {parent['access_token']}"}
        )
        assert issued.status_code == 200
        ticket = issued.json()["data"]
        consumed = await browser.get(ticket["consume_url"])
        assert consumed.status_code == 303
        sid = ticket["session_id"]
        assert sid != parent["session_id"]
        assert browser.cookies.get("platform_session_hint") == sid
        access = browser.cookies.get(f"platform_access_{sid}")
        assert access and access != parent["access_token"]
        assert not any(
            c.name.startswith("platform_refresh_") or c.name == "access_token_cookie" for c in browser.cookies.jar
        )
        assert (await browser.get(ticket["consume_url"])).status_code == 401
        with service.repository_scope() as repo:
            child = repo.get(sid)
            assert child.parent_session_id == parent["session_id"]
            assert child.client_id == "bisheng-web"
            assert (child.user_id, child.tenant_id) == (7, 9)

        before_parent = activity_snapshot(service, parent["session_id"])
        before_child = activity_snapshot(service, sid)
        clock[0] += timedelta(days=1)
        initialized = await rpc(
            browser,
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "desktop-platform-regression", "version": "1"},
            },
        )
        assert initialized.status_code == 200, initialized.text
        assert initialized.json()["result"]["serverInfo"]["name"] == "bisheng-enterprise-work"
        listed = await rpc(browser, "tools/list")
        assert listed.status_code == 200, listed.text
        assert listed.json()["result"]["tools"][0]["name"] == "fixture_echo"
        assert activity_snapshot(service, parent["session_id"]) == before_parent
        assert activity_snapshot(service, sid) == before_child
        provider.call_tool.assert_not_awaited()

        result = await rpc(browser, "tools/call", {"name": "fixture_echo", "arguments": {"query": "hello"}})
        assert result.status_code == 200, result.text
        assert result.json()["result"]["structuredContent"]["result"] == {"echo": "hello", "user_id": 7, "tenant_id": 9}
        for family_sid in (parent["session_id"], sid):
            assert activity_snapshot(service, family_sid) == (clock[0], clock[0] + timedelta(days=90))
        hydrate.assert_awaited_with(user_id=7, user_name="test", tenant_id=9, token_version=0)

        # Admission failures occur after authenticated business activity.
        clock[0] += timedelta(days=1)
        denied_tool = await rpc(
            browser, "tools/call", {"name": "fixture_echo", "arguments": {"query": "hello", "deny": True}}
        )
        assert denied_tool.status_code == 200, denied_tool.text
        assert denied_tool.json()["result"]["isError"] is True
        assert activity_snapshot(service, sid)[0] == clock[0]
        assert activity_snapshot(service, parent["session_id"])[0] == clock[0]
        assert activity_snapshot(service, unrelated["session_id"]) == unrelated_before

        logged_out = await host.post(
            "/api/v1/auth/logout", headers={"Authorization": f"Bearer {parent['access_token']}"}
        )
        assert logged_out.status_code == 200
        calls_before = provider.call_tool.await_count
        hydration_before = hydrate.await_count
        child_before = activity_snapshot(service, sid)
        clock[0] += timedelta(seconds=1)
        rejected = await rpc(browser, "tools/call", {"name": "fixture_echo", "arguments": {"query": "after logout"}})
        assert rejected.status_code == 401, rejected.text
        assert rejected.json()["data"]["auth_reason"] == "session_revoked"
        assert provider.call_tool.await_count == calls_before
        assert hydrate.await_count == hydration_before
        assert activity_snapshot(service, sid) == child_before


@pytest.mark.parametrize("hint", [None, "invalid", "0" * 32])
async def test_work_cookie_requires_matching_hint(runtime, work_app, hint):
    """A host access cookie or a selector alone cannot select another session."""
    service, _, _ = runtime
    app, manager, provider, hydrate = work_app
    parent = await service.issue(7, 9, "bisheng-desktop")
    ticket = await service.create_ticket(parent["access_token"], "https://platform.test")
    async with manager.run(), AsyncClient(transport=ASGITransport(app), base_url="https://platform.test") as browser:
        assert (await browser.get(ticket["consume_url"])).status_code == 303
        sid = ticket["session_id"]
        cookie = f"platform_access_{sid}={browser.cookies.get(f'platform_access_{sid}')}"
        if hint is not None:
            cookie += f"; platform_session_hint={hint}"
        # Auth metadata uses the same selector as Work, and fails before hydration.
        state = await browser.get("/api/v1/auth/session", headers={"Cookie": cookie})
        assert state.status_code == 401
        response = await rpc(
            browser,
            "tools/call",
            {"name": "fixture_echo", "arguments": {"query": "unselected"}},
            headers={"Cookie": cookie},
        )
        assert response.status_code == 401, response.text
        provider.call_tool.assert_not_awaited()
        hydrate.assert_not_awaited()


@pytest.mark.parametrize("native_client", ["bisheng-mobile", "bisheng-desktop"])
async def test_work_native_and_view_reuse_a_single_session(runtime, work_app, native_client):
    service, _, _ = runtime
    app, manager, provider, _ = work_app
    login = await service.issue(7, 9, native_client)
    sid, token = login["session_id"], login["access_token"]
    host = {"Authorization": f"Bearer {token}"}
    view = {"Cookie": f"platform_session_hint={sid}; platform_access_{sid}={token}"}
    async with manager.run(), AsyncClient(transport=ASGITransport(app), base_url="https://platform.test") as client:
        for headers, mode in ((host, "native"), (view, "host")):
            data = (await client.get("/api/v1/auth/session", headers=headers)).json()["data"]
            assert data["session_id"] == sid and data["refresh_mode"] == mode
            result = await rpc(
                client, "tools/call", {"name": "fixture_echo", "arguments": {"query": "hello"}}, headers=headers
            )
            assert result.json()["result"]["structuredContent"]["result"] == {
                "echo": "hello",
                "user_id": 7,
                "tenant_id": 9,
            }
        with service.repository_scope() as repo:
            assert len(repo.sessions(7)) == 1
        logout = await client.post(
            "/api/v1/auth/logout",
            headers={**view, "Origin": "https://platform.test", "X-CSRF-Token": data["csrf_token"]},
        )
        assert logout.status_code == 200
        assert (await client.get("/api/v1/auth/session", headers=host)).status_code == 401
        assert provider.call_tool.await_count == 2
