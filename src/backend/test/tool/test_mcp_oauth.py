"""Exercise outbound OAuth through the real management API and the executor-facing service.

覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09, AC-12,
AC-13, AC-14, AC-19, AC-20, AC-21, AC-22, AC-24, AC-25, AC-26, AC-27, AC-28, AC-29, AC-30
"""

import asyncio
import base64
import hashlib
import json
import secrets
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.assistant import Assistant, AssistantLink
from bisheng.database.models.flow import Flow
from bisheng.database.models.flow_version import FlowVersion
from bisheng.dsh.domain.models.tool_pricing import DshToolPricing
from bisheng.mcp_manage.manager import ClientManager
from bisheng.tool.domain.models import gpts_tools
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao, GptsToolsType
from bisheng.tool.domain.models.mcp_oauth import McpOAuthConnection, McpOAuthTransaction, McpOAuthVersion
from bisheng.tool.domain.repositories import creation_repository
from bisheng.tool.domain.services.mcp_oauth import (
    McpOAuthError,
    McpOAuthService,
    oauth_version,
    session_id_of,
    trusted_profile,
)
from bisheng.tool.domain.services.tool import ToolServices
from bisheng_langchain.utils.safe_http_errors import RequestTimeout, SafeHttpResponse
from test.platform_auth.test_platform_session import runtime as _signed_platform

signed_platform = _signed_platform

URL = "https://tickets.example/mcp"
ISSUER = "https://auth.example/org"
ROOT = "/api/v1/tool/mcp/oauth"
REDIRECT = f"https://work.example{ROOT}/callback"
TRUST = {
    "tenant_id": 1,
    "resource": URL,
    "issuer": ISSUER,
    "authorization_endpoint": ISSUER + "/auth",
    "token_endpoint": ISSUER + "/token",
    "identity_endpoint": "https://tickets.example/me",
    "revocation_endpoint": ISSUER + "/revoke",
    "enterprise": "example",
    "source": "hr",
}
BODY = {
    "name": "Tickets",
    "url": URL,
    "client_id": "client",
    "client_secret": "client-private-value",
    "scopes": ["read", "write"],
    "purpose": "View tickets",
}


def actor(uid):
    user = UserPayload(user_id=uid, user_role=[], tenant_id=1, is_global_super=True)
    user._runtime_credential_reference = {
        "kind": "platform_session",
        "user_id": uid,
        "tenant_id": 1,
        "session_id": f"{uid:032x}",
        "token_version": 0,
        "session_version": 1,
        "expires_at": "2099-01-01T00:00:00",
    }
    return user


def response(data, status=200, **headers):
    return SafeHttpResponse(status, {"Content-Type": "application/json", **headers}, json.dumps(data).encode())


class Provider:
    """Cross-check every outbound address and credential. No public network or real secrets."""

    def __init__(self):
        self.user = actor(1)
        self.calls = []
        self.exchanges = []
        self.identity = {}
        self.catalog = [
            {"name": "read", "inputSchema": {"type": "object"}, "annotations": {"readOnlyHint": True}},
            {"name": "write", "inputSchema": {"type": "object"}},
            {"name": "hidden", "inputSchema": {"type": "object"}},
        ]
        self.challenges = {}
        self.responses = {}
        self.metadata = {
            "issuer": ISSUER,
            "authorization_endpoint": ISSUER + "/auth",
            "token_endpoint": ISSUER + "/token",
            "revocation_endpoint": ISSUER + "/revoke",
            "code_challenge_methods_supported": ["S256"],
            "response_types_supported": ["code"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic"],
            "authorization_response_iss_parameter_supported": True,
            "scopes_supported": ["read", "write"],
        }
        self.scope = "read"
        self.lifetime = 3600
        self.refresh_wait = None
        self.refresh_started = asyncio.Event()
        self.revoke_status = 200

    async def request(self, method, url, *, headers=None, data=None, **kw):
        headers = headers or {}
        if url == "https://tickets.example/.well-known/oauth-protected-resource/mcp":
            return response({"resource": URL, "authorization_servers": [ISSUER], "scopes_supported": ["read", "write"]})
        if url == "https://auth.example/.well-known/oauth-authorization-server/org":
            return response(self.metadata)
        if url == ISSUER + "/token":
            assert method == "POST" and data["resource"] == URL
            assert (
                headers["Authorization"]
                == "Basic " + base64.b64encode(("client:" + BODY["client_secret"]).encode()).decode()
            )
            if data["grant_type"] == "authorization_code":
                uid = int(data["code"])
                assert data["redirect_uri"] == REDIRECT
                challenge = (
                    base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest())
                    .decode()
                    .rstrip("=")
                )
                assert challenge in self.challenges
            else:
                assert data["grant_type"] == "refresh_token"
                uid = int(data["refresh_token"].split("-")[-1])
                self.refresh_started.set()
                if self.refresh_wait:
                    await self.refresh_wait.wait()
            self.exchanges.append(uid)
            if "token" in self.responses:
                return self.responses["token"]
            return response(
                {
                    "access_token": f"access-private-{uid}",
                    "refresh_token": f"refresh-private-{uid}",
                    "token_type": "Bearer",
                    "expires_in": self.lifetime,
                    "scope": self.scope,
                }
            )
        if url == ISSUER + "/revoke":
            assert data["token"].startswith("refresh-private-")
            return response({}, self.revoke_status)
        token = headers["Authorization"]
        assert token.startswith("Bearer access-private-")
        uid = int(token.split("-")[-1])
        if url == TRUST["identity_endpoint"]:
            return response(
                {"enterprise": "example", "employee_id": f"emp-{uid}", "sub": f"sub-{uid}", "active": True}
                | self.identity
            )
        assert url == URL and method == "POST"
        rpc = kw["json"]
        name = rpc["method"]
        if name == "initialize":
            result = {
                "protocolVersion": "2025-11-25",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "tickets", "version": "1"},
            }
            return response({"jsonrpc": "2.0", "id": rpc["id"], "result": result}, **{"Mcp-Session-Id": f"s-{uid}"})
        assert headers["Mcp-Session-Id"] == f"s-{uid}"
        if name == "notifications/initialized":
            return SafeHttpResponse(202, {}, b"")
        if name == "tools/list":
            result = {"tools": self.catalog}
        else:
            assert name == "tools/call"
            self.calls.append((uid, rpc["params"]["name"]))
            result = {"content": [{"type": "text", "text": f"ticket-{uid}"}]}
        if name in self.responses:
            item = self.responses[name]
            if isinstance(item, Exception):
                raise item
            return item
        return response({"jsonrpc": "2.0", "id": rpc["id"], "result": result})

    async def api(self, path, body=None, *, error=False):
        r = await self.client.request("GET" if body is None else "POST", ROOT + path, json=body)
        assert "private-" not in r.text and BODY["client_secret"] not in r.text
        if error:
            assert r.json()["status_code"] != 200
        else:
            assert r.json()["status_code"] == 200, r.text
            return r.json()["data"]

    async def finish(self, auth, *, expected=True, issuer=ISSUER, uid=None):
        args = dict(parse_qsl(urlsplit(auth["authorization_url"]).query))
        assert args["code_challenge_method"] == "S256" and args["resource"] == URL
        assert args["redirect_uri"] == REDIRECT
        self.challenges[args["code_challenge"]] = args["state"]
        r = await self.client.get(
            ROOT + "/callback", params={"state": args["state"], "iss": issuer, "code": uid or self.user.user_id}
        )
        if expected is not None:
            assert (r.status_code == 200) == expected
        assert "no-store" in r.headers["cache-control"]
        assert args["state"] not in r.text and "private-" not in r.text
        return r.status_code

    async def preview(self):
        v = await self.api("/drafts", BODY)
        path = "/drafts/" + v["id"]
        assert v["status"] == "draft" and v["has_secret"] and v["redirect_uri"] == REDIRECT
        v = await self.api(path + "/discover", {})
        assert v["issuer"] == ISSUER and v["status"] == "discovered"
        await self.finish(await self.api(path + "/preview", {}))
        assert (await self.api(path))["status"] == "verified"
        assert not self.calls
        return path

    async def publish(self):
        path = await self.preview()
        out = await self.publish_draft(path, ["read", "write"])
        self.gid = out["tool_type_id"]
        self.vid = path.split("/")[-1]
        return self.gid, self.vid

    async def publish_draft(self, path, tools, confirmed=True, *, error=False):
        revision = (await self.api(path))["revision"]
        return await self.api(
            path + "/publish", {"tools": tools, "confirmed": confirmed, "revision": revision}, error=error
        )

    async def connect(self, uid=2):
        self.user = actor(uid)
        service = McpOAuthService(uid)
        grant = await service.authorize(self.gid, self.vid, session_id_of(self.user), "operation")
        await self.finish(grant)
        return service


@pytest.fixture
async def upstream(monkeypatch, tmp_path):
    from bisheng.common.services.config_service import settings
    from bisheng.tool.api.tool import router
    from bisheng.tool.domain.repositories import mcp_oauth as repo
    from bisheng.tool.domain.services import mcp_oauth as service
    from bisheng.user.domain.models.user import UserDao

    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "test.db"))
    async with engine.begin() as conn:
        for model in (
            GptsToolsType,
            GptsTools,
            McpOAuthVersion,
            McpOAuthConnection,
            McpOAuthTransaction,
            DshToolPricing,
            Assistant,
            AssistantLink,
            Flow,
            FlowVersion,
        ):
            await conn.run_sync(model.__table__.create)

    @asynccontextmanager
    async def session():
        async with AsyncSession(engine, expire_on_commit=False) as db:
            yield db

    def person(uid):
        return SimpleNamespace(user_id=uid, source="hr", external_id=f"emp-{uid}", delete=0)

    async def records(ids):
        return {uid: (person(uid), "active", 1) for uid in ids}

    upstream = Provider()
    upstream.session = session
    for module in (gpts_tools, creation_repository, repo):
        monkeypatch.setattr(module, "get_async_db_session", session)
    monkeypatch.setattr(settings, "mcp_oauth", [TRUST.copy()])
    monkeypatch.setattr(settings.open_api, "public_base_url", "https://work.example")
    monkeypatch.setattr("bisheng_langchain.utils.safe_http.arequest", upstream.request)
    monkeypatch.setattr(service, "read_current_person_records", records)
    monkeypatch.setattr(service, "resolve_preview_person", AsyncMock(side_effect=actor))
    upstream.validate_session = AsyncMock()
    monkeypatch.setattr(
        "bisheng.user.platform_auth_runtime.platform_auth_service",
        lambda: SimpleNamespace(validate_reference=upstream.validate_session),
    )
    monkeypatch.setattr("bisheng.tool.domain.services.mcp_oauth_admin.require_business_action", AsyncMock())
    monkeypatch.setattr("bisheng.tool.domain.services.tool.require_business_action", AsyncMock())
    monkeypatch.setattr(
        UserDao,
        "aget_users_by_external_id",
        AsyncMock(side_effect=lambda employee_id: [person(int(employee_id.split("-")[-1]))]),
    )
    monkeypatch.setattr(UserPayload, "is_admin", lambda _: True)
    monkeypatch.setattr(ToolServices, "add_gpts_tools_hook", AsyncMock())
    monkeypatch.setattr("bisheng.role.domain.services.quota_service.QuotaService.check_quota", AsyncMock())
    monkeypatch.setattr(service, "require_business_action", AsyncMock())
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: upstream.user

    @app.exception_handler(BaseErrorCode)
    async def error_handler(req, exc):
        return JSONResponse(exc.to_dict())

    try:
        with tenant_execution_scope(1):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://untrusted-host.example"
            ) as client:
                upstream.client = client
                yield upstream
    finally:
        await engine.dispose()


async def test_draft_trust_preview_and_publish_only_selected_tools(upstream):
    p = upstream
    await p.api("/drafts", BODY | {"url": URL + "?token=bad"}, error=True)
    for key in ("token_endpoint", "issuer", "authorization_endpoint"):
        v = await p.api("/drafts", BODY)
        path = "/drafts/" + v["id"]
        p.metadata[key] = "https://untrusted.example/"
        await p.api(path + "/discover", {}, error=True)
        assert (await p.api(path))["stage"] == "discover"
        p.metadata[key] = TRUST[key]
    path = await p.preview()
    for body in ({"tools": ["read"], "confirmed": False}, {"tools": ["missing"], "confirmed": True}):
        await p.publish_draft(path, **body, error=True)
    out = await p.publish_draft(path, ["read"])
    gid = out["tool_type_id"]
    group = await GptsToolsDao.aget_one_tool_type(gid)
    vid = oauth_version(group.openapi_schema)
    assert vid == path.split("/")[-1] and "private" not in group.openapi_schema
    assert [tool.name for tool in await GptsToolsDao.aget_list_by_type([gid])] == ["read"]
    assert not (await McpOAuthService(1).status(gid, vid))["connected"]
    with pytest.raises(BaseErrorCode):
        ClientManager.sync_connect_mcp_from_json(group.openapi_schema)
    # Pre-upgrade code ignores auth_mode and version_id and reads only mcpServers.
    legacy = {"mcpServers": json.loads(group.openapi_schema)["mcpServers"]}
    with pytest.raises(ValueError, match="not supported"):
        ClientManager.sync_connect_mcp_from_json(legacy)
    await ToolServices(login_user=p.user).refresh_mcp_tools(group, [])
    fork = await p.api("/drafts", {**BODY, "id": vid, "client_secret": ""})
    assert fork["id"] != vid and fork["has_secret"] and not fork["tools"]
    assert (await p.api(path))["status"] == "published"
    assert not p.calls
    with pytest.raises(McpOAuthError):
        trusted_profile(2, URL)


async def test_employee_binding_replay_session_and_safe_storage(upstream):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect(2)
    assert (await user.status(gid, vid))["authorization_id"] == "operation"
    p.user = actor(3)
    other = McpOAuthService(3)
    grant = await other.authorize(gid, vid, session_id_of(p.user), "other")
    await p.finish(grant, uid=2, expected=False)
    await p.finish(grant, expected=False)
    assert not (await other.status(gid, vid))["connected"]
    for key, value in [("enterprise", "different"), ("active", False), ("sub", "")]:
        p.identity = {key: value}
        await p.finish(await other.authorize(gid, vid, session_id_of(p.user), "other"), expected=False)
    p.identity = {}
    await p.finish(await other.authorize(gid, vid, "f" * 32, "other"), expected=False)
    await p.finish(await other.authorize(gid, vid, session_id_of(p.user), "other"), issuer="wrong", expected=False)
    grant = await other.authorize(gid, vid, session_id_of(p.user), "cancel")
    await other.cancel("cancel")
    await p.finish(grant, expected=False)
    other = await p.connect(3)
    for uid, service in [(2, user), (3, other)]:
        result = await service.invoke(gid, vid, 0, "read", {}, "first")
        assert f"ticket-{uid}" in result
    assert p.calls == [(2, "read"), (3, "read")]
    async with p.session() as db:
        for model in [McpOAuthConnection, McpOAuthVersion, McpOAuthTransaction]:
            for row in (await db.exec(select(model))).all():
                assert "private-" not in str(row.model_dump()) and "client-private" not in str(row.model_dump())
    with tenant_execution_scope(2), pytest.raises(McpOAuthError):
        await McpOAuthService(2).status(gid, vid)


async def test_write_confirmation_challenge_and_ambiguous_result(upstream):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()

    async def reject(name, reason, confirmed=False):
        with pytest.raises(McpOAuthError) as error:
            await user.invoke(gid, vid, 0, name, {}, "call", confirmed=confirmed)
        assert error.value.reason == reason and "private" not in str(error.value)
        return error.value

    await reject("write", "confirm")
    await reject("hidden", "denied")
    assert not p.calls
    p.responses["tools/call"] = response({"error": "access-private-2"}, 403)
    await reject("read", "denied")
    assert (await user.status(gid, vid))["connected"]
    for scope, reason in (("all", "scope_limit"), ("write", "scope")):
        p.responses["tools/call"] = response(
            {}, 403, **{"WWW-Authenticate": f'Bearer error="insufficient_scope", scope="{scope}"'}
        )
        exc = await reject("read", reason)
        if reason == "scope":
            assert "write" in exc.scopes
        else:
            assert exc.code == 15046 and "administrator" in exc.message and not exc.scopes
    p.responses["tools/call"] = RequestTimeout()
    await reject("write", "unknown", True)
    assert p.calls.count((2, "write")) == 1
    p.responses["tools/call"] = response({}, 401)
    await reject("read", "reconnect")
    assert not (await user.status(gid, vid))["connected"]


async def test_disconnect_wins_race_with_refresh_and_late_callback(upstream):
    p = upstream
    gid, vid = await p.publish()
    p.lifetime = 1
    user = await p.connect()
    p.lifetime = 3600
    grant = await user.authorize(gid, vid, session_id_of(p.user), "second")
    p.refresh_wait = asyncio.Event()
    attempt = asyncio.create_task(user.invoke(gid, vid, 0, "read", {}, "call"))
    try:
        await asyncio.wait_for(p.refresh_started.wait(), 2)
        assert (await p.api("/connections"))[0]["tool_type_id"] == gid
        assert (await p.api(f"/connections/{gid}/disconnect", {}))["revoked"]
        await p.finish(grant, expected=False)
    finally:
        p.refresh_wait.set()
    with pytest.raises(McpOAuthError):
        await attempt
    state = await user.status(gid, vid)
    assert not state["connected"] and state["generation"] == 1 and not p.calls


async def test_missing_session_and_changed_target_or_employee_fail_closed(upstream, monkeypatch):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()
    with pytest.raises(McpOAuthError):
        session_id_of(UserPayload(user_id=2, user_role=[], is_global_super=False))
    p.identity = {"sub": "different"}
    with pytest.raises(McpOAuthError):
        await user.invoke(gid, vid, 0, "read", {}, "call")
    from bisheng.common.services.config_service import settings

    monkeypatch.setattr(settings, "mcp_oauth", [TRUST | {"token_endpoint": ISSUER + "/changed"}])
    with pytest.raises(McpOAuthError):
        await user.status(gid, vid)
    assert not p.calls


async def test_in_flight_signout_expiry_and_late_authorization_cannot_replace_grant(upstream):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()
    sid = session_id_of(p.user)
    with pytest.raises(McpOAuthError):
        await user.authorize(gid, vid, sid, "expired", expires_at=1)
    with pytest.raises(McpOAuthError):
        await user.authorize(gid, vid, sid, "wrong_generation", generation=9)
    stale = await user.authorize(gid, vid, sid, "stale")
    recent = await user.authorize(gid, vid, sid, "recent")
    await p.finish(stale, expected=False)
    p.validate_session.side_effect = McpOAuthError("identity")
    await p.finish(recent, expected=False)
    p.validate_session.side_effect = None
    p.identity = {"sub": "other"}
    await p.finish(await user.authorize(gid, vid, sid, "other"), expected=False)
    assert (await user.status(gid, vid))["authorization_id"] == "operation"
    p.identity = {}
    await p.finish(await user.authorize(gid, vid, sid, "increment", ["read", "write"]), expected=False)
    assert (await user.status(gid, vid))["authorization_id"] == "operation"
    p.scope = "read write"
    await p.finish(await user.authorize(gid, vid, sid, "increment", ["read", "write"]))
    current = await user.status(gid, vid)
    assert current["authorization_id"] == "increment" and current["scopes"] == ["read", "write"]
    assert not p.calls


async def test_check_application_rights_after_catalog_and_before_send(upstream):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()
    recheck = AsyncMock(side_effect=McpOAuthError("denied"))
    with pytest.raises(McpOAuthError):
        await user.invoke(gid, vid, 0, "read", {}, "lost-rights", before_send=recheck)
    recheck.assert_awaited_once_with()
    p.catalog[0]["inputSchema"]["properties"] = {"new": {"type": "string"}}
    with pytest.raises(McpOAuthError):
        await user.invoke(gid, vid, 0, "read", {}, "drift")
    assert not p.calls


async def test_only_one_refresh_for_two_simultaneous_queries(upstream):
    p = upstream
    gid, vid = await p.publish()
    p.lifetime = 1
    user = await p.connect()
    p.lifetime = 3600
    results = await asyncio.gather(*(user.invoke(gid, vid, 0, "read", {}, f"request-{i}") for i in range(2)))
    assert all("ticket-2" in r for r in results)
    assert p.exchanges == [1, 2, 2] and p.calls == [(2, "read"), (2, "read")]


async def test_refresh_outage_preserves_grant_invalid_grant_invalidates_generation(upstream):
    p = upstream
    gid, vid = await p.publish()
    p.lifetime = 1
    user = await p.connect()
    for status, why in ((503, "unavailable"), (400, "reconnect")):
        p.responses["token"] = response({"error": "invalid_grant"}, status)
        with pytest.raises(McpOAuthError) as err:
            await user.invoke(gid, vid, 0, "read", {}, "request")
        assert err.value.reason == why
        current = await user.status(gid, vid)
        assert current["connected"] is (status == 503)
    assert current["generation"] == 1 and not p.calls


async def test_static_mode_change_requires_confirmation_and_stops_old_account(upstream, monkeypatch):
    p = upstream
    gid, vid = await p.publish()
    admin = p.user
    user = await p.connect()
    p.user = admin
    row = await GptsToolsDao.aget_one_tool_type(gid)
    tools = await GptsToolsDao.aget_list_by_type([gid])
    payload = {
        "id": gid,
        "name": row.name,
        "is_preset": 2,
        "openapi_schema": row.openapi_schema,
        "server_host": row.server_host,
        "children": [item.model_dump(mode="json") for item in tools],
    }
    parse = AsyncMock()
    monkeypatch.setattr(ToolServices, "parse_mcp_schema", parse)
    monkeypatch.setattr(ToolServices, "update_tool_hook", AsyncMock())
    for extra in (
        {"confirm_auth_change": True},
        {"openapi_schema": json.dumps({"mcpServers": {"test": {"url": URL}}})},
    ):
        r = await p.client.put("/api/v1/tool", json=payload | extra)
        assert r.json()["status_code"] != 200
    parse.assert_not_awaited()
    payload.update(confirm_auth_change=True, openapi_schema=json.dumps({"mcpServers": {"test": {"url": URL}}}))
    for stale in ({}, {"expected_oauth_version": "superseded"}):
        r = await p.client.put("/api/v1/tool", json=payload | stale)
        assert r.json()["status_code"] != 200
    parse.assert_not_awaited()
    payload["expected_oauth_version"] = vid
    r = await p.client.put("/api/v1/tool", json=payload)
    assert r.json()["status_code"] == 200
    parse.assert_awaited_once()
    with pytest.raises(McpOAuthError):
        await user.invoke(gid, vid, 0, "read", {}, "moved")
    assert not p.calls


async def test_missing_trust_or_ambiguous_employee_prevents_authorization(upstream, monkeypatch):
    p = upstream
    with monkeypatch.context() as m:
        m.delenv("BS_SECRET_KEYS_FILE")
        await p.api("/drafts", BODY, error=True)
    await p.publish()
    from bisheng.user.domain.models.user import UserDao

    monkeypatch.setattr(
        UserDao,
        "aget_users_by_external_id",
        AsyncMock(return_value=[SimpleNamespace(user_id=i, source="hr", delete=0) for i in (1, 2)]),
    )
    with pytest.raises(McpOAuthError):
        await p.connect()
    assert p.exchanges == [1]


async def test_verified_replacement_and_retirement_are_atomic_and_tenant_scoped(upstream, monkeypatch):
    from bisheng.tool.domain.repositories.mcp_oauth import McpOAuthRepository

    p = upstream
    gid, vid = await p.publish()
    admin = p.user
    user = await p.connect()
    auth = await user.authorize(gid, vid, session_id_of(p.user), "late")
    p.user = admin
    monkeypatch.setattr(ToolServices, "update_tool_hook", AsyncMock())
    fork = await p.api("/drafts", dict(BODY, id=vid, client_secret=""))
    path = "/drafts/" + fork["id"]
    await p.finish(await p.api(path + "/preview", {}))
    original = McpOAuthRepository.promote

    async def fail_after_catalog(*args, **kwargs):
        await original(*args, **kwargs)
        raise McpOAuthError("unavailable")

    with monkeypatch.context() as m:
        m.setattr(McpOAuthRepository, "promote", fail_after_catalog)
        await p.publish_draft(path, ["read", "write"], error=True)
    assert (await user.status(gid, vid))["connected"]
    assert (await p.api(path))["status"] == "verified"
    await p.publish_draft(path, ["read", "write"])
    assert not (await user.status(gid, fork["id"]))["connected"]
    p.user = actor(2)
    await p.finish(auth, expected=False)
    with pytest.raises(McpOAuthError):
        await user.status(gid, vid)
    async with p.session() as db:
        retired = (await db.exec(select(McpOAuthConnection).where(McpOAuthConnection.version_id == vid))).one()
        assert retired.grant_cipher is None and retired.generation == 1


async def test_model_discovery_bootstraps_three_standalone_tables():
    from sqlalchemy import MetaData, create_engine

    from bisheng.core.database.alembic_helpers.online import create_missing_model_tables
    from bisheng.core.database.model_discovery import discover_sqlmodel_module_names
    from bisheng.core.database.tenant_filter import _discover_tenant_aware_tables

    assert "bisheng.tool.domain.models.mcp_oauth" in discover_sqlmodel_module_names()
    metadata = MetaData()
    for model in (McpOAuthConnection, McpOAuthVersion, McpOAuthTransaction):
        model.__table__.to_metadata(metadata)
    assert set(metadata.tables) <= _discover_tenant_aware_tables()
    with create_engine("sqlite://").begin() as db:
        assert set(create_missing_model_tables(db, metadata)) == set(metadata.tables)
        assert create_missing_model_tables(db, metadata) == ()


def test_callbacks_and_connections_are_personal_and_drafts_tenant_scoped():
    from bisheng.common.request_scope import route_inventory
    from bisheng.main import app

    routes = [r for r in route_inventory(app.routes) if r["path"].startswith(ROOT + "/")]
    assert len(routes) == 9
    for row in routes:
        assert row["scope"] == ("tenant" if "/drafts" in row["path"] else "personal")


async def test_real_platform_browser_cookie_callback_and_revoked_session(upstream, signed_platform, monkeypatch):
    from bisheng.common.errcode.platform_auth import PlatformAuthError
    from bisheng.common.services.config_service import settings
    from bisheng.tool.api.tool import router
    from bisheng.tool.domain.services import mcp_oauth
    from bisheng.user.domain.services import jwt_secret

    service, _, _ = signed_platform
    issued = await service.issue(7, 9, "bisheng-web")
    sid = issued["session_id"]
    p = upstream
    p.user.tenant_id = 9
    p.user._runtime_credential_reference["tenant_id"] = 9

    async def records(ids):
        return {uid: (SimpleNamespace(source="hr", external_id=f"emp-{uid}"), "active", 9) for uid in ids}

    async def init_login(**kw):
        return UserPayload(user_id=kw["user_id"], user_role=[], tenant_id=kw["tenant_id"], is_global_super=False)

    monkeypatch.setattr(mcp_oauth, "read_current_person_records", records)
    monkeypatch.setattr(settings, "mcp_oauth", [TRUST | {"tenant_id": 9}])
    monkeypatch.setattr(
        mcp_oauth, "resolve_preview_person", AsyncMock(return_value=await init_login(user_id=7, tenant_id=9))
    )
    with tenant_execution_scope(9):
        gid, vid = await p.publish()
        monkeypatch.setattr("bisheng.user.platform_auth_runtime.platform_auth_service", lambda: service)
        monkeypatch.setattr(jwt_secret, "resolve_jwt_secret", lambda: "test-only-legacy-key")
        monkeypatch.setattr(UserPayload, "init_login_user", init_login)
        employee = McpOAuthService(7)
        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.state.platform_auth_service = service

        @app.exception_handler(PlatformAuthError)
        async def failed(req, exc):
            return JSONResponse(exc.payload(), status_code=exc.http_status, headers={"Cache-Control": "no-store"})

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://work.example"
        ) as browser:
            p.client = browser
            browser.cookies.set("platform_session_hint", sid)
            browser.cookies.set("platform_access_" + sid, issued["access_token"])
            await p.finish(await employee.authorize(gid, vid, sid, "employee"), uid=7)
            assert (await employee.status(gid, vid))["authorization_id"] == "employee"
            stale = await employee.authorize(gid, vid, sid, "logout")
            await service.logout(issued["access_token"])
            await p.finish(stale, uid=7, expected=False)
            assert p.exchanges == [1, 7] and not p.calls


async def test_management_impact_uses_only_current_tenant_and_visible_apps(upstream, monkeypatch):
    p = upstream
    gid, vid = await p.publish()
    tool = (await GptsToolsDao.aget_list_by_type([gid]))[0]
    async with p.session() as db:
        db.add_all(
            [
                Assistant(id="a", tenant_id=1, name="Help"),
                AssistantLink(assistant_id="a", tenant_id=1, tool_id=tool.id),
                Assistant(id="b", tenant_id=1, name="Private"),
                AssistantLink(assistant_id="b", tenant_id=1, tool_id=tool.id),
                Assistant(id="c", tenant_id=2, name="Other"),
                AssistantLink(assistant_id="c", tenant_id=2, tool_id=tool.id),
                Flow(
                    id="work",
                    tenant_id=1,
                    name="Work",
                    data={"nodes": [{"data": {"tool_key": tool.tool_key}}], "edges": []},
                ),
                Flow(
                    id="agent",
                    tenant_id=1,
                    name="Agent",
                    data={
                        "nodes": [{"data": {"params": [{"key": "tool_list", "value": [{"key": str(tool.id)}]}]}}],
                        "edges": [],
                    },
                ),
                Flow(
                    id="other", tenant_id=2, name="Foreign", data={"nodes": [{"tool_key": tool.tool_key}], "edges": []}
                ),
            ]
        )
        await db.commit()

    async def visible(user, *, resource_type, resource_ids, actions):
        assert actions == ("visible",)
        return {str(k): frozenset(actions) for k in resource_ids if k != "b"}

    monkeypatch.setattr("bisheng.tool.domain.services.mcp_oauth_admin.batch_check_business_actions", visible)
    assert sorted((await p.api("/drafts/" + vid))["affected_apps"]) == ["Agent", "Help", "Work"]


async def test_older_preview_cannot_confirm_a_newer_catalog(upstream):
    p = upstream
    path = await p.preview()
    revision = (await p.api(path))["revision"]
    await p.finish(await p.api(path + "/preview", {}))
    body = {"tools": ["read"], "confirmed": True}
    await p.api(path + "/publish", body | {"revision": revision}, error=True)
    response = await p.client.post(ROOT + path + "/publish", json=body)
    assert response.status_code == 422 and (await p.api(path))["status"] == "verified"


async def test_logged_out_during_preview_exposes_no_catalog(upstream):
    p = upstream
    path = await p.preview()
    auth = await p.api(path + "/preview", {})
    p.validate_session.side_effect = McpOAuthError("identity")
    await p.finish(auth, expected=False)
    draft = await p.api(path)
    assert draft["status"] == "failed" and not draft["account"] and not draft["tools"]


async def test_registry_without_employee_mapping_allows_only_an_incomplete_draft(upstream, monkeypatch):
    from bisheng.common.services.config_service import settings

    p = upstream
    monkeypatch.setattr(settings, "mcp_oauth", [{"tenant_id": 1, "resource": URL}])
    draft = await p.api("/drafts", {"url": URL, "name": "Planning"})
    path = "/drafts/" + draft["id"]
    assert draft["redirect_uri"] == REDIRECT and draft["status"] == "draft"
    await p.api(path + "/discover", {}, error=True)
    await p.api(path + "/preview", {}, error=True)
    assert (await p.api(path))["name"] == "Planning" and not p.exchanges
    await p.publish_draft(path, ["read"], error=True)
    incomplete = await p.api("/drafts", BODY)
    await p.api("/drafts", {"url": "https://unlisted.example/mcp", "name": "Unknown"}, error=True)
    monkeypatch.setattr(settings, "mcp_oauth", [TRUST.copy()])
    discovered = await p.api(path + "/discover", {})
    assert discovered["issuer"] == ISSUER and discovered["enterprise"] == TRUST["enterprise"]
    rebound = await p.api("/drafts/" + incomplete["id"] + "/discover", {})
    assert not rebound["has_secret"]


async def test_remote_revoke_failure_and_callback_race_cannot_restore_old_generation(upstream):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()
    p.revoke_status = 503
    result = await p.api(f"/connections/{gid}/disconnect", {})
    assert not result["revoked"]
    state = await user.status(gid, vid)
    assert not state["connected"] and state["generation"] == 1
    grant = await user.authorize(gid, vid, session_id_of(p.user), "new", generation=1)
    responses = await asyncio.gather(*(p.finish(grant, expected=None) for _ in range(2)))
    assert sorted(responses) == [200, 400]
    # The order of the two receivers is immaterial. Only one exchange may reach the authorization server.
    assert p.exchanges == [1, 2, 2]
    assert (await user.status(gid, vid))["authorization_id"] == "new"
    with pytest.raises(McpOAuthError):
        await user.invoke(gid, vid, 0, "read", {}, "old")
    assert not p.calls


async def test_platform_session_failure_before_send_does_not_disconnect_grant(upstream):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()
    with pytest.raises(McpOAuthError):
        await user.invoke(
            gid, vid, 0, "read", {}, "aborted", before_send=AsyncMock(side_effect=McpOAuthError("identity"))
        )
    assert not p.calls and (await user.status(gid, vid))["connected"]


async def test_employee_mapping_revoked_before_renewal_sends_no_refresh(upstream, monkeypatch):
    from bisheng.tool.domain.services import mcp_oauth

    p = upstream
    gid, vid = await p.publish()
    p.lifetime = 1
    user = await p.connect()
    monkeypatch.setattr(mcp_oauth, "read_current_person_records", AsyncMock(return_value={}))
    with pytest.raises(McpOAuthError):
        await user.invoke(gid, vid, 0, "read", {}, "mapping-changed")
    assert p.exchanges == [1, 2] and not p.calls


async def test_secrets_echoed_in_results_never_reach_the_model(upstream):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()
    for secret in (BODY["client_secret"], "access-private-2", "refresh-private-2"):
        p.responses["tools/call"] = response(
            {"jsonrpc": "2.0", "id": 4, "result": {"content": [{"type": "text", "text": secret}]}}
        )
        with pytest.raises(McpOAuthError) as error:
            await user.invoke(gid, vid, 0, "read", {}, "redacted")
        assert secret not in str(error.value)


async def test_sse_framing_skips_notifications_and_accepts_the_matching_result(upstream):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()
    event = b'data: {"jsonrpc":"2.0","method":"notifications/message","params":{}}\n\ndata: {"jsonrpc":"2.0","id":4,"result":{"content":[{"type":"text","text":"Done"}]}}\n\n'
    p.responses["tools/call"] = SafeHttpResponse(200, {"content-type": "text/event-stream; charset=utf-8"}, event)
    assert "Done" in await user.invoke(gid, vid, 0, "read", {}, "stream")
    assert p.calls == [(2, "read")]


async def test_switch_static_to_personal_and_back_keeps_references_without_old_secrets(upstream, monkeypatch):
    p = upstream
    static = {"mcpServers": {"old": {"url": URL, "headers": {"Authorization": "old-service-value"}}}}
    async with p.session() as db:
        db.add(
            GptsToolsType(
                id=54,
                tenant_id=1,
                user_id=1,
                name="Tickets",
                is_preset=2,
                server_host=URL,
                openapi_schema=json.dumps(static),
                api_key="old-" + secrets.token_hex(12),
            )
        )
        db.add(
            GptsTools(
                id=51,
                tenant_id=1,
                user_id=1,
                name="read",
                type=54,
                is_preset=2,
                tool_key="read_12345678",
                extra=json.dumps({"name": "read", "api_key": "old-child-value"}),
            )
        )
        await db.commit()
    monkeypatch.setattr(ToolServices, "update_tool_hook", AsyncMock())
    v = await p.api("/drafts", {"tool_type_id": 54, "name": "Tickets", "url": URL})
    path = "/drafts/" + v["id"]
    await p.api(path + "/discover", {})
    saved = await p.api("/drafts", BODY | {"id": v["id"]})
    assert saved["issuer"] == ISSUER
    await p.finish(await p.api(path + "/preview", {}))
    assert json.loads((await GptsToolsDao.aget_one_tool_type(54)).openapi_schema) == static
    await p.publish_draft(path, ["read"])
    group = await GptsToolsDao.aget_one_tool_type(54)
    child = (await GptsToolsDao.aget_list_by_type([54]))[0]
    assert oauth_version(group.openapi_schema) == v["id"] and child.id == 51 and child.tool_key == "read_12345678"
    assert "old-" not in str(group.model_dump()) + str(child.model_dump())
    admin = p.user
    p.gid, p.vid = 54, v["id"]
    user = await p.connect()
    p.user = admin
    from mcp.types import Tool

    static_client = SimpleNamespace(
        list_tools=AsyncMock(return_value=[Tool(name="read", inputSchema={"type": "object"})])
    )
    monkeypatch.setattr(ClientManager, "connect_mcp_from_json", AsyncMock(return_value=static_client))
    new_schema = json.dumps({"mcpServers": {"shared": {"url": URL, "type": "streamable"}}})
    replacement = await ToolServices.parse_mcp_schema(new_schema)
    payload = replacement.model_dump() | {
        "name": "Tickets",
        "id": 54,
        "confirm_auth_change": True,
        "expected_oauth_version": v["id"],
    }
    result = await p.client.put("/api/v1/tool", json=payload)
    assert result.json()["status_code"] == 200
    assert not oauth_version((await GptsToolsDao.aget_one_tool_type(54)).openapi_schema)
    stale = await p.client.put("/api/v1/tool", json=payload)
    assert stale.json()["status_code"] != 200
    assert (await GptsToolsDao.aget_list_by_type([54]))[0].id == 51
    with pytest.raises(McpOAuthError):
        await user.invoke(54, v["id"], 0, "read", {}, "gone")
    assert not p.calls


async def test_malformed_tool_schema_blocks_preview_and_publish(upstream):
    p = upstream
    p.catalog[0]["inputSchema"] = {"type": "object", "properties": ["oops"]}
    v = await p.api("/drafts", BODY)
    path = "/drafts/" + v["id"]
    await p.api(path + "/discover", {})
    await p.finish(await p.api(path + "/preview", {}), expected=False)
    draft = await p.api(path)
    assert draft["status"] == "failed" and draft["stage"] == "catalog" and not draft["tools"]
    await p.publish_draft(path, ["read"], error=True)
    assert not p.calls


async def test_deleted_service_invalidates_queued_grants_and_unfinished_callbacks(upstream):
    """AC-08/24/28. Deletion may race the last preparation step of a confirmed write."""
    p = upstream
    gid, vid = await p.publish()
    other = await p.connect(3)
    pending = await other.authorize(gid, vid, session_id_of(p.user), "another")
    user = await p.connect()

    async def remove():
        await GptsToolsDao.delete_tool_type(gid, tenant_id=1)

    with pytest.raises(McpOAuthError):
        await user.invoke(gid, vid, 0, "write", {}, "removed", confirmed=True, before_send=remove)
    assert not p.calls
    async with p.session() as db:
        version = await db.get(McpOAuthVersion, vid)
        assert version.status == "retired" and version.client_cipher is None
        assert not (await db.exec(select(McpOAuthTransaction))).all()
        connections = (await db.exec(select(McpOAuthConnection))).all()
        assert len(connections) == 2 and all(not row.grant_cipher and row.generation == 1 for row in connections)
    p.user = actor(3)
    await p.finish(pending, expected=False)


async def test_employee_mapping_lost_before_send_does_not_execute(upstream, monkeypatch):
    """AC-28. A fresh catalog does not authorize a person whose association was withdrawn."""
    from bisheng.tool.domain.services import mcp_oauth

    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()

    async def suspend():
        monkeypatch.setattr(mcp_oauth, "read_current_person_records", AsyncMock(return_value={}))

    with pytest.raises(McpOAuthError):
        await user.invoke(gid, vid, 0, "write", {}, "stopped", confirmed=True, before_send=suspend)
    assert not p.calls
    assert not (await user.repo.connection(vid)).grant_cipher


async def test_tool_permission_revoked_during_preparation_blocks_write(upstream, monkeypatch):
    p = upstream
    gid, vid = await p.publish()
    user = await p.connect()

    async def suspend():
        monkeypatch.setattr(
            "bisheng.tool.domain.services.mcp_oauth.require_business_action",
            AsyncMock(side_effect=McpOAuthError("denied")),
        )

    with pytest.raises(McpOAuthError):
        await user.invoke(gid, vid, 0, "write", {}, "blocked", confirmed=True, before_send=suspend)
    assert not p.calls


async def test_simultaneous_employee_queries_keep_separate_accounts(upstream):
    """AC-20. The authenticated subject, never the tool input, selects the connection."""
    p = upstream
    gid, vid = await p.publish()
    people = [await p.connect(uid) for uid in (2, 3)]
    results = await asyncio.gather(
        *(user.invoke(gid, vid, 0, "read", {"prompt": "use employee 2"}, f"op-{i}") for i, user in enumerate(people))
    )
    assert [json.loads(r)["content"][0]["text"] for r in results] == ["ticket-2", "ticket-3"]
    assert sorted(p.calls) == [(2, "read"), (3, "read")]
