"""调用方可以用 X-Bisheng-Scope-Limit 把这次调用的权限收窄；它只能收窄，不能放大。

MCP OAuth 网关用它落实「连接器申请的范围与令牌实际权限取交集」：连接器只申请了只读时，
网关转发时带上这个头，毕昇按收窄后的权限过滤工具、拒绝写调用。
"""

from types import SimpleNamespace

import pytest

from bisheng.common.errcode.open_api import OpenApiScopeMissingError
from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_api.domain.scopes import OpenApiScopeMarker
from bisheng.open_api.domain.services.access_context import SCOPE_LIMIT_HEADER, open_api_access_context

READ = "knowledge:read"
WRITE = "knowledge:write"


def _principal(*, actor_kind="natural_person", scopes=frozenset({READ, WRITE})):
    person = actor_kind == "natural_person"
    return OpenApiPrincipal(
        credential_id=70,
        actor_kind=actor_kind,
        actor_id=24,
        actor_name="holder",
        tenant_id=9,
        resource_owner_user_id=24,
        scopes=scopes,
        authorization_subject_type="user" if person else "service_account",
        authorization_subject_id=24,
        effective_user_id=24 if person else None,
    )


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    async def resolve(value, **_kwargs):
        return value

    async def not_super(_user_id):
        return False

    async def not_admin(_user_id, _tenant_id):
        return False

    monkeypatch.setattr("bisheng.open_api.domain.services.access_context.resolve_request_identity", resolve)
    monkeypatch.setattr("bisheng.utils.http_middleware._check_is_global_super", not_super)
    monkeypatch.setattr("bisheng.permission.application.relation_api.is_tenant_admin", not_admin)


def _marker(scope):
    return OpenApiScopeMarker(
        scope=scope,
        modes=frozenset({"S", "D"}),
        session=False,
        pat_allowed=True,
        allow_personal_write=scope == WRITE,
    )


def _context(principal, marker, headers, connection_scope=None):
    async def validate(_authorization):
        return principal

    async def get_policy(_tenant_id):
        return SimpleNamespace(enabled=True, data_scope="all_visible", write_enabled=True)

    return open_api_access_context(
        authorization="Bearer x",
        headers=headers,
        marker=marker,
        on_behalf_of=None,
        end_user=None,
        connection_scope=connection_scope,
        credential_validator=validate,
        settings_obj=SimpleNamespace(open_api=SimpleNamespace(pat_enabled=True)),
        tenant_setting_service=SimpleNamespace(get_policy=get_policy),
    )


@pytest.mark.asyncio
async def test_a_read_only_limit_refuses_a_write_call_for_a_token_that_has_write():
    with pytest.raises(OpenApiScopeMissingError):
        async with _context(_principal(), _marker(WRITE), [(SCOPE_LIMIT_HEADER, READ)]):
            pass


@pytest.mark.asyncio
async def test_a_read_only_limit_hides_write_tools_and_is_visible_to_the_connection():
    from bisheng.open_mcp.registry import list_tools_for

    connection_scope = {}
    async with _context(_principal(), _marker(READ), [("x-bisheng-scope-limit", READ)], connection_scope) as active:
        assert not active.has_scope(WRITE)
        names = {tool.name for tool in list_tools_for(active)}
    assert "bisheng_knowledge_recycle_trash" not in names
    assert "bisheng_knowledge_list" in names
    assert not connection_scope["open_api_principal"].has_scope(WRITE)


@pytest.mark.asyncio
async def test_a_limit_that_covers_the_token_changes_nothing():
    async with _context(_principal(), _marker(WRITE), [(SCOPE_LIMIT_HEADER, f"{READ} {WRITE}")]) as active:
        assert active.has_scope(READ) and active.has_scope(WRITE)


@pytest.mark.asyncio
async def test_a_limit_can_never_add_a_scope_the_token_lacks():
    principal = _principal(scopes=frozenset({READ}))
    with pytest.raises(OpenApiScopeMissingError):
        async with _context(principal, _marker(WRITE), [(SCOPE_LIMIT_HEADER, f"{READ} {WRITE} admin:all")]):
            pass


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [[], [(SCOPE_LIMIT_HEADER, "")], [(SCOPE_LIMIT_HEADER, "   ")]])
async def test_no_header_or_a_blank_one_keeps_the_token_scopes(headers):
    async with _context(_principal(), _marker(WRITE), headers) as active:
        assert active.has_scope(WRITE)


@pytest.mark.asyncio
async def test_the_limit_also_narrows_a_service_account():
    principal = _principal(actor_kind="service_account")
    with pytest.raises(OpenApiScopeMissingError):
        async with _context(principal, _marker(WRITE), [(SCOPE_LIMIT_HEADER, READ)]):
            pass
