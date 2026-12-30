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
from bisheng.open_api.domain.services.call_audit_service import open_api_call_audit_service
from bisheng.open_api.domain.services.personal_token_service import PersonalTokenService
from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService
from bisheng.open_mcp import server
from bisheng.open_mcp.auth import MCP_PATH, WORKBUDDY_MCP_PATH, get_current_mcp_scope
from bisheng.permission.application.identity import get_current_permission_actor
from test.open_api import test_qwenwork_exchange as exchange

employees = exchange.employees
sso = exchange.sso
SSO_TOKEN = exchange.SSO_TOKEN

HEADER = "X-Qwenwork-SSO-Token"
LIMIT = "X-Bisheng-Scope-Limit"
AUTH = {HEADER: SSO_TOKEN, LIMIT: "knowledge:read knowledge:write"}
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
    audits = []
    monkeypatch.setattr(open_api_call_audit_service, "enqueue", audits.append)
    runtime = server.create_open_mcp_runtime()

    async def not_found(scope, receive, send):
        from starlette.responses import Response

        await Response(status_code=404)(scope, receive, send)

    dispatch = server.OpenMcpDispatchMiddleware(
        not_found, mcp_app=runtime.app, workbuddy_app=runtime.workbuddy_app
    )

    @asynccontextmanager
    async def connection(*, via_dispatch=False):
        async with (
            runtime.lifespan(),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=dispatch if via_dispatch else runtime.app),
                base_url="http://test",
                headers={"Accept": "application/json, text/event-stream"},
            ) as client,
        ):
            yield client, conf, audits
        assert SSO_TOKEN not in repr(audits)

    return connection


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
        response = await client.post(MCP_PATH, headers=[*headers, (LIMIT, "knowledge:read")], json=LIST)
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


@pytest.mark.parametrize(
    ("auth_method", "employee"), [("sso", "alice"), ("bearer", "alice"), ("workbuddy", "alice"), ("workbuddy", "carol")]
)
async def test_tool_executes_as_employee_without_exposing_headers(
    auth_method, employee, managed, employees, open_api_db, monkeypatch
):
    from bisheng.knowledge.domain.services import knowledge_service as knowledge
    from bisheng.open_mcp import application

    user_id = employees["ids"][employee]
    visible_id = {"alice": 17, "carol": 23}[employee]

    headers = {**AUTH, "Cookie": "session=untrusted"}
    path = MCP_PATH
    if auth_method == "bearer":
        issued = await PersonalTokenService.issue(
            tenant_id=1,
            user_id=user_id,
            purpose="mcp",
            operator=SimpleNamespace(user_id=user_id, tenant_id=1, user_name=employee),
        )
        headers = {"Authorization": "Bearer " + issued.plaintext}
    elif auth_method == "workbuddy":
        from pydantic import SecretStr

        from bisheng.open_api.domain.services import workbuddy_mcp_auth
        from bisheng.open_api.domain.services.workbuddy_mcp_token import WorkBuddyEmployeeIdentity
        from bisheng.user.domain.models import user as user_model

        conf = settings.open_mcp.workbuddy
        for key, value in {
            "enabled": True, "enterprise_id": "fixture", "client_id": "test-app",
            "client_secret": SecretStr("fixture"), "tenant_id": 1,
            "upload_origin": "https://workbuddy-gateway.example.test",
        }.items():
            monkeypatch.setattr(conf, key, value)
        alias = f"workbuddy-{employee}"
        async with open_api_db() as session:
            synced_user = await session.get(user_model.User, user_id)
            synced_user.source = "wecom"
            synced_user.external_id = alias
            session.add(synced_user)
            await session.commit()
        monkeypatch.setattr(user_model, "get_async_db_session", open_api_db)
        monkeypatch.setattr(
            workbuddy_mcp_auth, "introspect_employee",
            AsyncMock(return_value=WorkBuddyEmployeeIdentity("fixture", f"{employee}-sub")),
        )
        monkeypatch.setattr(
            workbuddy_mcp_auth, "get_employee_external_id",
            AsyncMock(return_value=alias),
        )
        path = WORKBUDDY_MCP_PATH
        headers = {"Authorization": "Bearer fixture-workbuddy", "Cookie": "session=untrusted"}
    headers["X-Bisheng-MCP-Auth-Method"] = "client-forged-value"

    async def visible(actor, **kwargs):
        assert actor.subject_id == user_id and actor.tenant_id == 1
        assert actor.data_scope == "personal_only"
        headers = httpx.Headers(get_current_mcp_scope()["headers"])
        assert HEADER not in headers and "cookie" not in headers
        if auth_method == "workbuddy":
            assert "authorization" not in headers
            assert get_current_mcp_scope()["managed_upload_origin"] == "https://workbuddy-gateway.example.test"
        return SimpleNamespace(object_ids=[str(visible_id)])

    monkeypatch.setattr(
        TenantSettingService,
        "get_policy",
        AsyncMock(return_value=SimpleNamespace(enabled=True, write_enabled=True, data_scope="personal_only")),
    )
    monkeypatch.setattr(application, "get_async_db_session", open_api_db)
    monkeypatch.setattr(
        application, "get_open_api_operator_async", AsyncMock(return_value=SimpleNamespace(user_id=user_id))
    )
    monkeypatch.setattr(
        knowledge, "get_f048_runtime", AsyncMock(return_value=SimpleNamespace(list_visible_objects=visible))
    )
    scan = AsyncMock(return_value=[SimpleNamespace(id=visible_id)])
    check = AsyncMock(return_value={visible_id: {"visible"}})
    monkeypatch.setattr(knowledge.KnowledgeDao, "aget_all_knowledge", scan)
    monkeypatch.setattr(knowledge.KnowledgeService.permission_service, "get_knowledge_action_map_async", check)
    async with managed(via_dispatch=auth_method == "workbuddy") as (client, _, audits):
        response = await client.post(
            path,
            headers=headers,
            json={
                **LIST,
                "method": "tools/call",
                "params": {"name": "bisheng_knowledge_list", "arguments": {"type": 0}},
            },
        )
        assert response.json()["result"]["isError"] is False
        assert scan.await_args.kwargs["id_in"] == [visible_id]
        assert check.await_args.args[1:] == ([visible_id], ["use"])
        assert response.json()["result"]["structuredContent"]["data"] == []
        assert audits[-1].operator_id == user_id
        assert audits[-1].audit_metadata["result"] == "success"
        assert audits[-1].audit_metadata["auth_method"] == auth_method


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


@pytest.mark.parametrize("write", [True, False])
async def test_same_employee_both_credentials(managed, employees, open_api_db, monkeypatch, write):
    from bisheng.open_api.domain.models.open_api_tenant_setting import OpenApiTenantSetting
    from bisheng.open_mcp.registry import TOOL_DEFINITIONS

    alice = employees["ids"]["alice"]
    async with open_api_db() as session:
        policy = (await session.exec(select(OpenApiTenantSetting))).one()
        policy.pat_write_enabled = write
        await session.commit()
    issued = await PersonalTokenService.issue(
        tenant_id=1,
        user_id=alice,
        purpose="mcp",
        operator=SimpleNamespace(user_id=alice, tenant_id=1, user_name="alice"),
    )
    oauth = {"Authorization": "Bearer " + issued.plaintext}
    from bisheng.open_mcp import application

    async def rename(*, request, command):
        principal = get_current_open_api_principal()
        assert principal.actor_id == principal.effective_user_id == alice
        assert principal.tenant_id == 1
        assert get_current_permission_actor().subject_id == alice
        return {"status": "completed", "resource_id": command.resource_id}

    async def issue(request, *, knowledge_id, parent_id, file_size):
        principal = get_current_open_api_principal()
        assert principal.effective_user_id == get_current_permission_actor().subject_id == alice
        assert (principal.tenant_id, knowledge_id, parent_id, file_size) == (1, 7, None, 75000)
        return dict(
            token="synthetic-upload", ttl_seconds=600, upload_path="/api/v2/filelib/file/7", max_bytes=file_size
        )

    upload = AsyncMock(side_effect=issue)
    monkeypatch.setattr("bisheng.bootstrap.open_api_knowledge.issue_upload_token", upload)
    request_upload = {
        **LIST,
        "method": "tools/call",
        "params": {"name": "bisheng_knowledge_upload_token", "arguments": {"knowledge_id": 7, "file_size": 75000}},
    }
    adapter = AsyncMock(side_effect=rename)
    monkeypatch.setattr(application, "rename_space_resource", adapter)
    async with managed() as (client, _, audits):
        catalogs = []
        read_catalogs = []
        for headers in (oauth, AUTH):
            response = await client.post(MCP_PATH, headers=headers, json=LIST)
            assert response.status_code == 200, response.text
            catalog = response.json()["result"]["tools"]
            assert catalog
            catalogs.append(catalog)
            ticket = await client.post(MCP_PATH, headers=headers, json=request_upload)
            assert ("synthetic-upload" in ticket.text) == write
            assert ("PERMISSION_DENIED" in ticket.text) != write
            assert audits[-1].operator_id == alice
            for kind in ("file", "folder"):
                args = {
                    "knowledge_id": 7,
                    "resource_id": 11,
                    "resource_type": kind,
                    "expected_name": "old.pdf",
                    "name": "new.pdf",
                    "expected_parent_id": None,
                    "confirmed": True,
                }
                call = {
                    **LIST,
                    "method": "tools/call",
                    "params": {"name": "bisheng_knowledge_file_rename", "arguments": args},
                }
                result = (await client.post(MCP_PATH, headers=headers, json=call)).json()["result"]
                if write:
                    assert result["structuredContent"]["status"] == "completed"
                else:
                    assert "PERMISSION_DENIED" in str(result)
                assert audits[-1].operator_id == alice
            names = {t["name"] for t in catalog}
            writes = {d.name for d in TOOL_DEFINITIONS if d.scope == "knowledge:write" and d.allow_pat}
            assert writes and bool(names & writes) == write
            limited = await client.post(
                MCP_PATH, headers={**headers, "X-Bisheng-Scope-Limit": "knowledge:read"}, json=LIST
            )
            read_catalogs.append(limited.json()["result"]["tools"])
            assert read_catalogs[-1] and not writes.intersection(t["name"] for t in read_catalogs[-1])
            restored = await client.post(MCP_PATH, headers={**headers, LIMIT: AUTH[LIMIT]}, json=LIST)
            assert restored.json()["result"]["tools"] == catalog
            assert audits[-1].operator_id == alice
            for name in sorted(writes):
                denied = await client.post(
                    MCP_PATH,
                    headers={**headers, LIMIT: "knowledge:read"},
                    json={**LIST, "method": "tools/call", "params": {"name": name, "arguments": {}}},
                )
                assert "PERMISSION_DENIED" in denied.text, name
                assert audits[-1].operator_id == alice
        assert catalogs[0] == catalogs[1]
        assert read_catalogs[0] == read_catalogs[1]
        assert adapter.await_count == (4 if write else 0)
        if write:
            monkeypatch.setattr(
                TenantSettingService,
                "get_policy",
                AsyncMock(return_value=SimpleNamespace(enabled=True, write_enabled=False, data_scope="personal_only")),
            )
            for headers in (oauth, AUTH):
                revoked = await client.post(MCP_PATH, headers={**headers, LIMIT: AUTH[LIMIT]}, json=LIST)
                assert revoked.json()["result"]["tools"] == read_catalogs[0]
                denied = await client.post(MCP_PATH, headers=headers, json=request_upload)
                assert "PERMISSION_DENIED" in denied.text
                assert "synthetic-upload" not in denied.text
        assert upload.await_count == (2 if write else 0)


@pytest.mark.parametrize(
    "limits",
    [
        [],
        [""],
        ["  "],
        ["knowledge:read,knowledge:write"],
        ["unknown"],
        ["knowledge:read knowledge:read"],
        ["knowledge:read", "knowledge:write"],
        ["knowledge:read other"],
        ["knowledge:write", "knowledge:write"],
    ],
)
async def test_managed_scope_required_before_iam(managed, sso, limits):
    headers = [(HEADER, SSO_TOKEN)] + [(LIMIT, value) for value in limits]
    async with managed() as (client, _, _):
        response = await client.post(MCP_PATH, headers=headers, json=LIST)
        assert response.status_code == 401
        assert sso.calls == 0


@pytest.fixture
async def alice_pair(employees, open_api_db):
    from bisheng.open_api.domain.models import OpenApiTenantSetting

    async with open_api_db() as db:
        policy = (await db.exec(select(OpenApiTenantSetting))).one()
        policy.pat_write_enabled = True
        db.add(OpenApiTenantSetting(tenant_id=2, pat_enabled=True))
        await db.commit()
    alice = employees["ids"]["alice"]
    operator = SimpleNamespace(user_id=alice, tenant_id=1, user_name="alice")
    token = await PersonalTokenService.issue(tenant_id=1, user_id=alice, purpose="mcp", operator=operator)
    return (
        operator,
        {"Authorization": "Bearer " + token.plaintext, LIMIT: AUTH[LIMIT]},
        {
            **AUTH,
            "X-Bisheng-Upload-Origin": "https://gateway.example.test",
        },
    )


async def test_tenant_switch_with_warm_oauth_cache(managed, alice_pair, open_api_db, monkeypatch):
    operator, oauth, sso_headers = alice_pair
    monkeypatch.setattr(settings.open_api, "credential_cache_ttl_seconds", 3)
    from bisheng.open_api.domain.services.credential_validator import validate_bearer
    from starlette.responses import JSONResponse

    # Populate the same cache used by ordinary bearer requests before switching.
    await validate_bearer(oauth["Authorization"])

    async def observe(scope, receive, send):
        principal = get_current_open_api_principal()
        assert current_tenant_id.get() == get_current_permission_actor().tenant_id == principal.tenant_id
        await JSONResponse([principal.tenant_id, principal.actor_id])(scope, receive, send)

    async with managed() as (client, _, _):
        monkeypatch.setattr(client._transport.app, "app", observe)
        for auth in (oauth, sso_headers):
            assert (await client.post(MCP_PATH, headers=auth, json=LIST)).json() == [1, operator.user_id]
        async with open_api_db() as db:
            row = (await db.exec(select(UserTenant).where(UserTenant.user_id == operator.user_id))).one()
            row.tenant_id = 2
            await db.commit()
        assert (await client.post(MCP_PATH, headers=oauth, json=LIST)).status_code in (401, 403)
        assert (await client.post(MCP_PATH, headers=sso_headers, json=LIST)).json() == [2, operator.user_id]
        assert await PersonalTokenService.migrate_tenant(user_id=operator.user_id, tenant_id=2) == 1
        for auth in (oauth, sso_headers):
            assert (await client.post(MCP_PATH, headers=auth, json=LIST)).json() == [2, operator.user_id]


async def test_ticket_origin_only_on_managed_requests(managed, alice_pair, monkeypatch):
    _, oauth, sso_headers = alice_pair
    monkeypatch.setattr(
        "bisheng.bootstrap.open_api_knowledge.issue_upload_token",
        AsyncMock(
            return_value=dict(
                token="synthetic",
                ttl_seconds=600,
                max_bytes=75000,
                upload_path="/api/v2/filelib/file/5",
            )
        ),
    )
    async with managed() as (client, _, _):
        origin = "X-Bisheng-Upload-Origin"
        http_origin = "http://gateway.example.test:18088"
        for auth, expected in (
            (sso_headers, sso_headers[origin]),
            ({**AUTH, origin: http_origin}, http_origin),
            ({**oauth, origin: http_origin}, None),
            (AUTH, None),
            ({**AUTH, origin: "https://gateway.example.test/invalid"}, None),
            ({**AUTH, origin: "ftp://gateway.example.test"}, None),
            ({**AUTH, origin: "http://user@gateway.example.test"}, None),
            ({**AUTH, origin: "http://gateway.example.test:0"}, None),
            ({**AUTH, origin: "https://gateway.example.test:65536"}, None),
            ({**AUTH, origin: "http://gateway.example.test?x"}, None),
            ({**AUTH, origin: "http://gateway..example.test"}, None),
        ):
            response = await client.post(
                MCP_PATH,
                headers=auth,
                json={
                    **LIST,
                    "method": "tools/call",
                    "params": {
                        "name": "bisheng_knowledge_upload_token",
                        "arguments": {"knowledge_id": 5, "file_size": 75000},
                    },
                },
            )
            result = response.json()["result"]["structuredContent"]
            assert result.get("upload_origin") == expected


@pytest.mark.usefixtures("configured_upload_type_source")
@pytest.mark.parametrize("gateway_origin", ["https://gateway.example.test", "http://gateway.example.test:18088"])
async def test_same_employee_ticket_rotation_upload_and_confirmation(
    gateway_origin,
    managed,
    alice_pair,
    monkeypatch,
    fake_redis,
    tmp_path,
):
    """Real MCP, SQLite PAT rotation, multipart, ticket consumption and duplicate decisions.

    Filesystem replaces object storage; the space change port and Redis are local adapters.
    """
    from fastapi import FastAPI, Request
    from bisheng.common.errcode.open_api import OpenApiAuthError
    from bisheng.knowledge.domain.schemas.knowledge_space_schema import KnowledgeSpaceFileResponse
    from bisheng.open_api.domain.scopes import OpenApiScopeMarker, UPLOAD_ONCE_SCOPE
    from bisheng.open_api.domain.services import upload_confirmation as confirmation
    from bisheng.open_api.domain.services.access_context import open_api_access_context
    from bisheng.open_api.domain.services.credential_validator import validate_bearer
    from bisheng.open_endpoints.api.endpoints import filelib
    from bisheng.open_mcp import application
    from test.open_mcp.test_upload_ticket import FakeRedis

    operator, oauth, managed_headers = alice_pair
    managed_headers = {**managed_headers, "X-Bisheng-Upload-Origin": gateway_origin}
    ticket_store = FakeRedis()
    from importlib import import_module

    monkeypatch.setattr(
        import_module("bisheng.core.cache.redis_manager"), "get_redis_client", AsyncMock(return_value=ticket_store)
    )
    monkeypatch.setattr(confirmation, "get_redis_client", AsyncMock(return_value=fake_redis))
    monkeypatch.setattr(confirmation, "is_recycle_locked", AsyncMock(return_value=False))
    space = SimpleNamespace(id=5, type=3, tenant_id=1)
    row = KnowledgeSpaceFileResponse(id=8, knowledge_id=5, file_name="a.txt", file_level_path="", tenant_id=1)
    monkeypatch.setattr(confirmation.KnowledgeFileDao, "query_by_id", AsyncMock(return_value=row))
    monkeypatch.setattr(filelib.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=space))

    async def current():
        actor = get_current_open_api_principal()
        assert actor.effective_user_id == actor.actor_id == operator.user_id
        assert actor.tenant_id == current_tenant_id.get() == operator.tenant_id
        return operator

    for module in (application, filelib):
        monkeypatch.setattr(module, "get_open_api_operator_async", current)
    monkeypatch.setattr(import_module("bisheng.open_endpoints.domain.utils"), "get_open_api_operator_async", current)

    @asynccontextmanager
    async def repositories():
        yield SimpleNamespace(version=None, document=None, file=None)

    monkeypatch.setattr(application, "knowledge_repositories", repositories)
    from unittest.mock import Mock

    owner = AsyncMock()
    owner._ensure_space_async_task_tenant_consistency = Mock()
    owner._require_file_action.return_value = row
    monkeypatch.setattr(application, "_space_service", lambda *args: owner)
    monkeypatch.setattr(filelib, "_build_space_service", lambda *args: owner)
    original, staged = tmp_path / "a.txt", tmp_path / "incoming"
    stage_service = AsyncMock()
    stage_service.create_stage.return_value = SimpleNamespace(upload_id=19)
    monkeypatch.setattr(filelib, "build_knowledge_space_upload_stage_service", AsyncMock(return_value=stage_service))
    monkeypatch.setattr(filelib, "get_approval_submission_port", lambda: None)
    monkeypatch.setattr(filelib.KnowledgeService, "save_upload_file_original_name", AsyncMock(return_value="incoming"))
    monkeypatch.setattr(filelib, "max_file_id", AsyncMock(return_value=7))

    async def save(file, bucket, path):
        assert path == staged.name
        staged.write_bytes(await file.read())

    async def submit(command):
        if original.exists():
            resource = row.model_copy(
                update={
                    "old_file_level_path": "/",
                    "object_name": staged.name,
                    "remark": '{"new_name":"a.txt"}',
                }
            )
        else:
            original.write_bytes(staged.read_bytes())
            resource = row
        return SimpleNamespace(decision="direct", resource=resource, approval_instance_id=None, change_request_id=None)

    async def replace(space_id, submitted):
        assert submitted["file_objs"][0]["object_name"] == staged.name
        original.write_bytes(staged.read_bytes())

    owner.retry_space_files.side_effect = replace
    monkeypatch.setattr(filelib, "save_uploaded_file", save)
    monkeypatch.setattr(
        filelib, "build_knowledge_space_file_change_service", lambda *args: SimpleNamespace(request_change=submit)
    )
    files = FastAPI()
    marker = OpenApiScopeMarker(
        scope="knowledge:write",
        modes=frozenset({"S", "D"}),
        session=False,
        pat_allowed=True,
        allow_personal_write=True,
        also_scope=UPLOAD_ONCE_SCOPE,
    )

    @files.post("/api/v2/filelib/file/{knowledge_id}")
    async def receive(request: Request, knowledge_id: int):
        async with open_api_access_context(
            authorization=request.headers["authorization"],
            headers=request.headers.items(),
            marker=marker,
            on_behalf_of=None,
            end_user=None,
        ):
            form = await request.form()
            return await filelib.upload_file(
                request=request,
                knowledge_id=knowledge_id,
                file=form["file"],
                file_url=None,
                callback_url=None,
                parent_id=None,
                version_repo=None,
                doc_repo=None,
            )

    async with (
        managed() as (client, _, audits),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=files),
            base_url=gateway_origin,
        ) as http,
    ):

        async def invoke(auth, name, **args):
            response = await client.post(
                MCP_PATH,
                headers=auth,
                json={
                    **LIST,
                    "method": "tools/call",
                    "params": {"name": "bisheng_knowledge_" + name, "arguments": {"knowledge_id": 5, **args}},
                },
            )
            result = response.json()["result"]
            assert not result["isError"], result.get("content", [{}])[0].get("text", "")[:90]
            assert audits[-1].operator_id == operator.user_id
            return result["structuredContent"]

        async def ticket(auth):
            return await invoke(auth, "upload_token", file_size=80000)

        for first, second in ((oauth, managed_headers), (managed_headers, oauth)):
            previous = await ticket(first)
            latest = await ticket(second)
            with pytest.raises(OpenApiAuthError):
                await validate_bearer("Bearer " + previous["token"])
            assert (await validate_bearer("Bearer " + latest["token"])).actor_id == operator.user_id

        for auth in (oauth, managed_headers):
            folder = tmp_path / ("oauth" if auth == oauth else "sso")
            folder.mkdir()
            original = folder / "a.txt"
            for decision, byte in ((None, b"a"), ("cancel", b"b"), ("replace", b"c")):
                issued = await ticket(auth)
                assert issued.get("upload_origin") == auth.get("X-Bisheng-Upload-Origin")
                payload = byte * 80000
                bearer = "Bearer " + issued["token"]
                response = await http.post(
                    issued["upload_path"],
                    headers={"Authorization": bearer},
                    files={"file": ("a.txt", payload, "text/plain")},
                )
                assert response.status_code == 200 and staged.read_bytes() == payload
                with pytest.raises(OpenApiAuthError):
                    await validate_bearer(bearer)
                data = response.json()["data"]
                if decision:
                    assert data["upload_outcome"] == "confirmation_required"
                    assert original.read_bytes() == b"a" * 80000
                    resolved = await invoke(
                        auth, "file_upload", confirmation_token=data["confirmation_token"], decision=decision
                    )
                    assert resolved["upload_outcome"] == ("replaced" if decision == "replace" else "cancelled")
                assert original.read_bytes() == (payload if decision != "cancel" else b"a" * 80000)
        assert owner.retry_space_files.await_count == 2


async def test_alternating_rename_keeps_employee_and_confirmation_snapshot(
    managed,
    alice_pair,
    monkeypatch,
    open_api_db,
    tmp_path,
):
    """Alternate principals through the real rename service, persisting resources on local disk."""
    from unittest.mock import Mock

    from bisheng.bootstrap import open_api_knowledge
    from bisheng.knowledge.domain.services import knowledge_space_rename_service as rename
    from bisheng.knowledge.domain.services.knowledge_space_file_change_service import FileChangeRequestCommand
    from bisheng.open_mcp import application

    operator, oauth, sso_headers = alice_pair
    resources = {11: tmp_path / "a.txt", 12: tmp_path / "folder"}
    resources[11].write_bytes(b"original")
    resources[12].mkdir()

    async def prepare(*, space_id, action, resource_id, resource_type, name):
        assert get_current_open_api_principal().actor_id == operator.user_id
        assert get_current_permission_actor().tenant_id == 1
        old = resources[resource_id].name
        return FileChangeRequestCommand(
            action=action,
            space_id=space_id,
            resource_id=resource_id,
            resource_type=resource_type,
            applicant_user_id=operator.user_id,
            applicant_user_name=operator.user_name,
            resource_name=old,
            action_snapshot={"old_name": old, "new_name": name, "source_path": ""},
        )

    async def submit(command):
        assert command.applicant_user_id == operator.user_id
        path = resources[command.resource_id]
        target = path.rename(path.with_name(command.action_snapshot["new_name"]))
        resources[command.resource_id] = target
        return SimpleNamespace(
            decision="direct",
            resource={
                "id": command.resource_id,
                "knowledge_id": 5,
                "file_type": int(target.is_file()),
                "file_name": target.name,
            },
        )

    def adapter(**kwargs):
        assert kwargs["login_user"].user_id == operator.user_id
        return rename.KnowledgeSpaceRenameService(
            **kwargs,
            session_factory=open_api_db,
            change_service_factory=lambda _: SimpleNamespace(request_change=submit),
        )

    owner = SimpleNamespace(build_file_change_command=prepare, authorize_file_change=AsyncMock())
    monkeypatch.setattr(rename, "KnowledgeSpaceService", Mock(return_value=owner))
    monkeypatch.setattr(
        rename.KnowledgeSpaceFileChangeRepository, "get_space", AsyncMock(return_value=SimpleNamespace(type=3))
    )
    monkeypatch.setattr(open_api_knowledge, "build_knowledge_space_rename_service", adapter)
    monkeypatch.setattr(application, "get_async_db_session", open_api_db)
    monkeypatch.setattr(application, "get_open_api_operator_async", AsyncMock(return_value=operator))
    async with managed() as (client, _, audits):
        for rid, kind, middle in ((11, "file", "b.txt"), (12, "folder", "changed")):
            start = resources[rid].name
            for auth, old, new, success in (
                (oauth, start, middle, True),
                (sso_headers, start, "stale", False),
                (sso_headers, middle, start, True),
                (oauth, middle, "stale", False),
            ):
                result = await client.post(
                    MCP_PATH,
                    headers=auth,
                    json={
                        **LIST,
                        "method": "tools/call",
                        "params": {
                            "name": "bisheng_knowledge_file_rename",
                            "arguments": {
                                "knowledge_id": 5,
                                "resource_id": rid,
                                "resource_type": kind,
                                "expected_name": old,
                                "name": new,
                                "expected_parent_id": None,
                                "confirmed": True,
                            },
                        },
                    },
                )
                output = result.json()["result"]
                assert output["isError"] is not success
                if success:
                    assert output["structuredContent"]["status"] == "completed"
                    assert resources[rid].name == new
                else:
                    assert not (tmp_path / "stale").exists()
                assert (audits[-1].operator_tenant_id, audits[-1].operator_id) == (1, operator.user_id)
            assert resources[rid].name == start
        assert resources[11].read_bytes() == b"original" and resources[12].is_dir()
