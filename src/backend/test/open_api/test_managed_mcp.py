"""Managed connector: real transport, IAM mock and the exchange's SQLite employee directory."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from loguru import logger
from sqlmodel import select

from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import current_tenant_id
from bisheng.database.models.tenant import UserTenant
from bisheng.open_api.domain.context import get_current_open_api_principal
from bisheng.open_api.domain.repositories.credential_repository import CredentialRepository
from bisheng.open_api.domain.services.call_audit_service import open_api_call_audit_service
from bisheng.open_api.domain.services.personal_token_service import PersonalTokenService
from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService
from bisheng.open_mcp import server
from bisheng.open_mcp.auth import MCP_PATH, get_current_mcp_scope
from bisheng.open_mcp.registry import TOOL_DEFINITIONS
from bisheng.permission.application.identity import get_current_permission_actor
from test.open_api import test_qwenwork_exchange as exchange

employees = exchange.employees
sso = exchange.sso
SSO_TOKEN = exchange.SSO_TOKEN

HEADER = "X-Qwenwork-SSO-Token"
AUTH = {HEADER: SSO_TOKEN, "X-Bisheng-Scope-Limit": "knowledge:read"}
LIST = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}


@pytest.fixture
def managed(monkeypatch, employees, sso):
    conf = settings.open_api.qwenwork_sso
    assert conf.mcp_enabled is False
    monkeypatch.setattr(conf, "mcp_enabled", True)
    monkeypatch.setattr(settings.multi_tenant, "enabled", False)
    monkeypatch.setattr(settings.open_mcp, "transport_allowed_hosts", ["test"])
    monkeypatch.setattr("bisheng.utils.http_middleware._check_is_global_super", AsyncMock(return_value=False))
    monkeypatch.setattr("bisheng.permission.application.relation_api.is_tenant_admin", AsyncMock(return_value=False))
    monkeypatch.setattr(PersonalTokenService, "issue", AsyncMock(side_effect=AssertionError("no PAT issuance")))
    audits = []
    monkeypatch.setattr(open_api_call_audit_service, "enqueue", audits.append)
    runtime = server.create_open_mcp_runtime()

    @asynccontextmanager
    async def connection():
        async with (
            runtime.lifespan(),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=runtime.app),
                base_url="http://test",
                headers={"Accept": "application/json, text/event-stream"},
            ) as client,
        ):
            yield client, conf, audits
        PersonalTokenService.issue.assert_not_awaited()
        assert SSO_TOKEN not in repr(audits)

    return connection


async def test_discovery_and_call_honor_explicit_read_scope(managed, employees, monkeypatch):
    async with managed() as (client, _, audits):
        monkeypatch.setattr(
            TenantSettingService,
            "get_policy",
            AsyncMock(return_value=SimpleNamespace(enabled=True, write_enabled=True, data_scope="all")),
        )
        listed = await client.post(MCP_PATH, headers=AUTH, json=LIST)
        assert listed.status_code == 200
        assert listed.headers["cache-control"] == "no-store"
        expected = {d.name for d in TOOL_DEFINITIONS if d.allow_pat and d.scope == "knowledge:read" and "S" in d.modes}
        assert expected and {tool["name"] for tool in listed.json()["result"]["tools"]} == expected
        write = next(d.name for d in TOOL_DEFINITIONS if d.scope == "knowledge:write")
        denied = await client.post(
            MCP_PATH, headers=AUTH, json={**LIST, "method": "tools/call", "params": {"name": write}}
        )
        assert denied.json()["result"]["isError"] is True
        assert "PERMISSION_DENIED" in denied.text
        assert audits[-1].operator_id == employees["ids"]["alice"]
        assert not await CredentialRepository.list_by_subject(
            "natural_person", employees["ids"]["alice"], include_revoked=False
        )
        narrowed = await client.post(MCP_PATH, headers={**AUTH, "X-Bisheng-Scope-Limit": "knowledge:write"}, json=LIST)
        assert narrowed.status_code == 200
        expected_write = {
            d.name for d in TOOL_DEFINITIONS if d.allow_pat and d.scope == "knowledge:write" and "S" in d.modes
        }
        assert expected_write and {tool["name"] for tool in narrowed.json()["result"]["tools"]} == expected_write


@pytest.mark.parametrize(
    "headers",
    [
        [(HEADER, "")],
        [(HEADER, "a,b")],
        [(HEADER, "Bearer abc")],
        [(HEADER, "a"), (HEADER.lower(), "b")],
        [(HEADER, SSO_TOKEN), ("Authorization", "Bearer bs-pat-synthetic")],
        [(HEADER, SSO_TOKEN), ("Authorization", "")],
        [(HEADER, SSO_TOKEN), ("X-End-User", "bob")],
        [(HEADER, SSO_TOKEN), ("X-On-Behalf-Of", "2")],
        [(HEADER, "x" * 8193)],
    ],
)
async def test_invalid_headers_never_reach_iam(managed, sso, headers):
    async with managed() as (client, _, _):
        response = await client.post(
            MCP_PATH, headers=[*headers, ("X-Bisheng-Scope-Limit", "knowledge:read")], json=LIST
        )
        assert response.status_code == 401 and sso.calls == 0
        assert SSO_TOKEN not in response.text
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "field,value", [("enabled", False), ("mcp_enabled", False), ("user_source", ""), ("userinfo_url", "")]
)
async def test_closed_without_explicit_trust(managed, sso, monkeypatch, field, value):
    async with managed() as (client, conf, _):
        monkeypatch.setattr(conf, field, value)
        assert (await client.post(MCP_PATH, headers=AUTH, json=LIST)).status_code == 403
        assert sso.calls == 0


@pytest.mark.parametrize(
    "status,body,expected",
    [
        (401, {}, 401),
        (403, {}, 401),
        (302, {"sub": "E1001"}, 503),
        (500, {}, 503),
        (200, {}, 503),
        (200, {"sub": "E2002"}, 403),
        (200, {"sub": "E3003"}, 403),
        (200, {"sub": "E3003", "other": "E1001"}, 503),
        (200, {"sub": "E5005"}, 403),
        (200, {"sub": "E1001", "other": "E4004"}, 503),
        (200, {"sub": SSO_TOKEN}, 403),
    ],
)
async def test_iam_and_mapping_fail_closed(managed, sso, monkeypatch, status, body, expected):
    async with managed() as (client, conf, _):
        monkeypatch.setattr(conf, "user_id_field", "sub,other")
        sso.answers[SSO_TOKEN] = (status, body)
        logs = []
        sink = logger.add(logs.append)
        try:
            response = await client.post(MCP_PATH, headers=AUTH, json=LIST)
        finally:
            logger.remove(sink)
        assert response.status_code == expected
        assert SSO_TOKEN not in response.text + "".join(logs)


async def test_tool_executes_as_employee_without_exposing_headers(managed, employees, open_api_db, monkeypatch):
    from bisheng.knowledge.domain.services import knowledge_service as knowledge
    from bisheng.open_mcp import application

    alice = employees["ids"]["alice"]

    async def visible(actor, **kwargs):
        assert actor.subject_id == alice and actor.tenant_id == 1
        assert actor.data_scope == "personal_only"
        headers = httpx.Headers(get_current_mcp_scope()["headers"])
        assert HEADER not in headers and "cookie" not in headers
        return SimpleNamespace(object_ids=["17"])

    monkeypatch.setattr(
        TenantSettingService,
        "get_policy",
        AsyncMock(return_value=SimpleNamespace(enabled=True, write_enabled=True, data_scope="personal_only")),
    )
    monkeypatch.setattr(application, "get_async_db_session", open_api_db)
    monkeypatch.setattr(
        application, "get_open_api_operator_async", AsyncMock(return_value=SimpleNamespace(user_id=alice))
    )
    monkeypatch.setattr(
        knowledge, "get_f048_runtime", AsyncMock(return_value=SimpleNamespace(list_visible_objects=visible))
    )
    scan = AsyncMock(return_value=[SimpleNamespace(id=17)])
    check = AsyncMock(return_value={17: {"visible"}})
    monkeypatch.setattr(knowledge.KnowledgeDao, "aget_all_knowledge", scan)
    monkeypatch.setattr(knowledge.KnowledgeService.permission_service, "get_knowledge_action_map_async", check)
    async with managed() as (client, _, audits):
        response = await client.post(
            MCP_PATH,
            headers={**AUTH, "Cookie": "session=untrusted"},
            json={
                **LIST,
                "method": "tools/call",
                "params": {"name": "bisheng_knowledge_list", "arguments": {"type": 0}},
            },
        )
        assert response.json()["result"]["isError"] is False
        assert scan.await_args.kwargs["id_in"] == [17]
        assert check.await_args.args[1:] == ([17], ["use"])
        assert response.json()["result"]["structuredContent"]["data"] == []
        assert audits[-1].operator_id == employees["ids"]["alice"]
        assert audits[-1].audit_metadata["result"] == "success"


async def test_dependency_exception_never_leaks_credential(managed, monkeypatch):
    monkeypatch.setattr(
        exchange.QwenworkExchangeService, "resolve_employee", AsyncMock(side_effect=RuntimeError(SSO_TOKEN))
    )
    async with managed() as (client, _, _):
        logs = []
        sink = logger.add(logs.append)
        try:
            response = await client.post(MCP_PATH, headers=AUTH, json=LIST)
        finally:
            logger.remove(sink)
        assert response.status_code == 503
        assert SSO_TOKEN not in response.text + "".join(logs)


async def test_revocation_and_missing_header_do_not_reuse_identity(managed, sso):
    async with managed() as (client, _, _):
        assert (await client.post(MCP_PATH, headers=AUTH, json=LIST)).status_code == 200
        sso.answers[SSO_TOKEN] = (401, {})
        assert (await client.post(MCP_PATH, headers=AUTH, json=LIST)).status_code == 401
        assert (await client.post(MCP_PATH, json=LIST)).status_code == 401
        assert sso.calls == 2


async def test_disabled_tenant_marker_applies_even_in_single_tenant_mode(managed, fake_redis):
    from bisheng.tenant.domain.services.tenant_service import DISABLED_TENANT_KEY

    await fake_redis.aset(DISABLED_TENANT_KEY.format(1), True)
    async with managed() as (client, _, _):
        assert (await client.post(MCP_PATH, headers=AUTH, json=LIST)).status_code == 401


async def test_disabled_tenant_and_policy(managed, monkeypatch):
    async with managed() as (client, _, _):
        monkeypatch.setattr(settings.multi_tenant, "enabled", True)
        monkeypatch.setattr("bisheng.database.models.tenant.TenantDao.aget_by_id", AsyncMock(return_value=None))
        assert (await client.post(MCP_PATH, headers=AUTH, json=LIST)).status_code == 403
        monkeypatch.setattr(settings.multi_tenant, "enabled", False)
        monkeypatch.setattr(TenantSettingService, "get_policy", AsyncMock(return_value=SimpleNamespace(enabled=False)))
        assert (await client.post(MCP_PATH, headers=AUTH, json=LIST)).status_code == 403


async def test_concurrent_knowledge_lists_are_tenant_scoped(managed, sso, employees, open_api_db, monkeypatch):
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.core.database import tenant_filter
    from bisheng.database.models import tenant
    from bisheng.knowledge.domain.models import knowledge as libraries
    from bisheng.knowledge.domain.services import knowledge_service as knowledge
    from bisheng.open_api.domain.models import OpenApiTenantSetting
    from bisheng.open_mcp import application

    alice, carol = employees["ids"]["alice"], employees["ids"]["carol"]
    async with open_api_db() as session:
        engine = session.bind
        connection = await session.connection()
        await connection.run_sync(tenant.Tenant.__table__.create)
        await connection.run_sync(libraries.Knowledge.__table__.create)
        # Root resources can be shared with children. Use sibling tenants for the isolation check.
        session.add(tenant.Tenant(id=1, tenant_code="root", tenant_name="root"))
        for tid, uid in [(2, alice), (3, carol)]:
            binding = (await session.exec(select(UserTenant).where(UserTenant.user_id == uid))).one()
            binding.tenant_id = tid
            session.add(OpenApiTenantSetting(tenant_id=tid, pat_enabled=True))
            session.add(tenant.Tenant(id=tid, tenant_code=f"t{tid}", tenant_name=f"tenant-{tid}", parent_tenant_id=1))
            session.add(libraries.Knowledge(id=tid, tenant_id=tid, user_id=uid, name=f"private-{tid}", type=0))
        await session.commit()

    # Keep ORM listeners local to this test instead of changing every subsequent SQLModel session.
    class ScopedSession(tenant_filter.Session):
        pass

    if not tenant_filter._initialized:
        monkeypatch.setattr(tenant_filter, "Session", ScopedSession)
        monkeypatch.setattr(tenant_filter, "_initialized", False)
        monkeypatch.setattr(tenant_filter, "_tenant_aware_tables", set())
        tenant_filter.register_tenant_filter_events()

    def scoped_db():
        return AsyncSession(engine, sync_session_class=ScopedSession, expire_on_commit=False)

    async def operator():
        return SimpleNamespace(user_id=get_current_open_api_principal().effective_user_id)

    async def visible(actor, **kwargs):
        await asyncio.sleep(0)
        assert actor.tenant_id == current_tenant_id.get() == {alice: 2, carol: 3}[actor.subject_id]
        # Both IDs are candidates so only the actual tenant filter can separate the rows.
        return SimpleNamespace(object_ids=["2", "3"])

    monkeypatch.setattr(settings.multi_tenant, "enabled", True)
    monkeypatch.setattr(tenant, "get_async_db_session", scoped_db)
    monkeypatch.setattr(libraries, "get_async_db_session", scoped_db)
    monkeypatch.setattr(application, "get_async_db_session", scoped_db)
    monkeypatch.setattr(application, "get_open_api_operator_async", operator)
    monkeypatch.setattr(knowledge.UserDao, "get_user_by_ids", lambda ids: [])
    monkeypatch.setattr(
        knowledge, "get_f048_runtime", AsyncMock(return_value=SimpleNamespace(list_visible_objects=visible))
    )
    monkeypatch.setattr(
        knowledge.KnowledgeService.permission_service,
        "get_knowledge_action_map_async",
        AsyncMock(return_value={2: {"use"}, 3: {"use"}}),
    )
    sso.answers["synthetic-carol"] = (200, {"sub": "E4004"})
    call = {**LIST, "method": "tools/call", "params": {"name": "bisheng_knowledge_list", "arguments": {"type": 0}}}
    async with managed() as (client, _, audits):
        responses = await asyncio.gather(
            *(
                client.post(MCP_PATH, headers={**AUTH, HEADER: ticket}, json=call)
                for ticket in (SSO_TOKEN, "synthetic-carol")
            )
        )
        for response, own, other in zip(responses, (2, 3), (3, 2), strict=True):
            assert response.status_code == 200
            result = response.json()["result"]
            assert not result["isError"]
            assert [row["name"] for row in result["structuredContent"]["data"]] == [f"private-{own}"]
            assert f"private-{other}" not in response.text
        assert sorted((a.operator_tenant_id, a.operator_id) for a in audits) == [(2, alice), (3, carol)]


async def test_concurrent_users_keep_their_own_tenant_and_actor(managed, sso, employees, open_api_db, monkeypatch):
    async with managed() as (client, _, _):
        carol = employees["ids"]["carol"]
        async with open_api_db() as session:
            binding = (await session.exec(select(UserTenant).where(UserTenant.user_id == carol))).one()
            binding.tenant_id = 2
            await session.commit()
        sso.answers["synthetic-carol"] = (200, {"sub": "E4004"})
        monkeypatch.setattr(
            TenantSettingService,
            "get_policy",
            AsyncMock(return_value=SimpleNamespace(enabled=True, write_enabled=True, data_scope="all")),
        )

        async def observe(scope, receive, send):
            await asyncio.sleep(0)
            principal = get_current_open_api_principal()
            actor = get_current_permission_actor()
            assert principal.actor_id == actor.subject_id == principal.effective_user_id
            assert current_tenant_id.get() == principal.tenant_id == actor.tenant_id
            assert HEADER.lower() not in httpx.Headers(get_current_mcp_scope()["headers"])
            from starlette.responses import JSONResponse

            await JSONResponse([principal.actor_id, principal.tenant_id])(scope, receive, send)

        monkeypatch.setattr(client._transport.app, "app", observe)
        before = current_tenant_id.get()
        responses = await asyncio.gather(
            *(
                client.post(MCP_PATH, headers={**AUTH, HEADER: token}, json=LIST)
                for token in (SSO_TOKEN, "synthetic-carol")
            )
        )
        assert [r.json() for r in responses] == [[employees["ids"]["alice"], 1], [carol, 2]]
        assert current_tenant_id.get() == before and get_current_open_api_principal() is None
        assert get_current_permission_actor() is None and get_current_mcp_scope() is None
