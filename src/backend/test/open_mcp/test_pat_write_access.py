"""租户写开关关闭时，已经签发的带写权限令牌也立即失去写权限；开关只影响自然人令牌。"""

from types import SimpleNamespace

import pytest

from bisheng.common.errcode.open_api import OpenApiScopeMissingError
from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_api.domain.scopes import OpenApiScopeMarker
from bisheng.open_api.domain.services.access_context import open_api_access_context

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


def _service(write_enabled):
    async def get_policy(_tenant_id):
        return SimpleNamespace(enabled=True, data_scope="all_visible", write_enabled=write_enabled)

    return SimpleNamespace(get_policy=get_policy)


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
        scope=scope, modes=frozenset({"S", "D"}), session=False, pat_allowed=True, allow_personal_write=scope == WRITE,
    )


def _context(principal, marker, write_enabled):
    async def validate(_authorization):
        return principal

    return open_api_access_context(
        authorization="Bearer x",
        headers=[],
        marker=marker,
        on_behalf_of=None,
        end_user=None,
        credential_validator=validate,
        settings_obj=SimpleNamespace(open_api=SimpleNamespace(pat_enabled=True)),
        tenant_setting_service=_service(write_enabled),
    )


@pytest.mark.asyncio
async def test_a_write_call_is_refused_while_the_switch_is_off_even_for_a_token_that_has_write():
    with pytest.raises(OpenApiScopeMissingError):
        async with _context(_principal(), _marker(WRITE), write_enabled=False):
            pass


@pytest.mark.asyncio
async def test_a_write_call_goes_through_when_the_switch_is_on():
    async with _context(_principal(), _marker(WRITE), write_enabled=True) as active:
        assert active.has_scope(WRITE)


@pytest.mark.asyncio
async def test_the_switch_off_strips_write_from_the_principal_so_the_tool_list_hides_write_tools():
    from bisheng.open_mcp.registry import list_tools_for

    async with _context(_principal(), _marker(READ), write_enabled=False) as active:
        assert not active.has_scope(WRITE)
        names = {tool.name for tool in list_tools_for(active)}
    assert "bisheng_knowledge_recycle_trash" not in names
    assert "bisheng_knowledge_list" in names


@pytest.mark.asyncio
async def test_the_switch_does_not_touch_service_accounts():
    principal = _principal(actor_kind="service_account")
    async with _context(principal, _marker(WRITE), write_enabled=False) as active:
        assert active.has_scope(WRITE)


@pytest.mark.asyncio
async def test_a_policy_object_without_the_write_field_reads_as_off(monkeypatch):
    """老进程或老调用方构造的策略对象没有 write_enabled 字段，必须按关处理，不能按开。"""

    async def get_policy(_tenant_id):
        return SimpleNamespace(enabled=True, data_scope="all_visible")

    service = SimpleNamespace(get_policy=get_policy)

    async def validate(_authorization):
        return _principal()

    with pytest.raises(OpenApiScopeMissingError):
        async with open_api_access_context(
            authorization="Bearer x",
            headers=[],
            marker=_marker(WRITE),
            on_behalf_of=None,
            end_user=None,
            credential_validator=validate,
            settings_obj=SimpleNamespace(open_api=SimpleNamespace(pat_enabled=True)),
            tenant_setting_service=service,
        ):
            pass
