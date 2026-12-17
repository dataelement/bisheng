"""租户级个人令牌写开关默认关闭，1130 的两个令牌位都受它控制。

对应需求：279.5.2（个人令牌是否开 knowledge:write，租户级开关，默认关）。
"""

from types import SimpleNamespace

import pytest

from bisheng.database.models.tenant import UserTenant
from bisheng.open_api.domain.models.open_api_tenant_setting import OpenApiTenantSetting
from bisheng.open_api.domain.schemas.personal_token import PersonalTokenSettingUpdate
from bisheng.open_api.domain.services import tenant_setting_service as tss
from bisheng.open_api.domain.services.credential_service import CredentialService
from bisheng.open_api.domain.services.personal_token_service import (
    TOKEN_PURPOSE_MCP,
    TOKEN_PURPOSE_SELF,
    PersonalTokenService,
)
from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService
from bisheng.user.domain.models.user import User

READ = "knowledge:read"
WRITE = "knowledge:write"


async def _seed(open_api_db, *, write_enabled):
    async with open_api_db() as session:
        user = User(user_name="holder", password="unused", delete=0)
        session.add(user)
        await session.flush()
        session.add(UserTenant(user_id=user.user_id, tenant_id=1, status="active", is_active=1))
        session.add(OpenApiTenantSetting(tenant_id=1, pat_enabled=True, pat_write_enabled=write_enabled))
        await session.commit()
        return user


@pytest.fixture
def _issue_env(monkeypatch):
    async def not_admin(_user_id, _tenant_id):
        return False

    async def audit(**_kwargs):
        return None

    monkeypatch.setattr(PersonalTokenService, "_is_admin", not_admin)
    monkeypatch.setattr("bisheng.open_api.domain.services.personal_token_service.AuditLogDao.ainsert_v2", audit)
    monkeypatch.setattr("bisheng.open_api.domain.services.tenant_setting_service.settings.open_api.pat_enabled", True)


# ── 开关本身 ──


async def test_write_switch_defaults_off_and_a_cache_without_the_key_reads_off(open_api_db, fake_redis):
    assert (await TenantSettingService.get_policy(1)).write_enabled is False

    # 滚动升级期间旧进程会把没有这个字段的缓存写回去，必须读成关，不能读成开
    fake_redis.values["oapi:tenant:1:pat"] = {"enabled": True, "ttl_days": 30}
    assert (await TenantSettingService.get_policy(1)).write_enabled is False


async def test_write_switch_round_trips_and_is_part_of_the_audited_fields(open_api_db, fake_redis):
    response = await TenantSettingService.update(
        1, PersonalTokenSettingUpdate(pat_enabled=True, pat_ttl_days=30, write_enabled=True)
    )

    assert response.pat_write_enabled is True
    assert (await TenantSettingService.get_policy(1)).write_enabled is True
    assert "pat_write_enabled" in tss._AUDITED_FIELDS


async def test_an_update_that_omits_the_switch_keeps_the_stored_value(open_api_db, fake_redis):
    await TenantSettingService.update(
        1, PersonalTokenSettingUpdate(pat_enabled=True, pat_ttl_days=30, write_enabled=True)
    )
    await TenantSettingService.update(1, PersonalTokenSettingUpdate(pat_enabled=True, pat_ttl_days=60))

    assert (await TenantSettingService.get_policy(1)).write_enabled is True


# ── 两个令牌位按同一租户开关签发 ──


async def test_mcp_slot_is_read_only_while_the_switch_is_off(open_api_db, fake_redis, _issue_env):
    holder = await _seed(open_api_db, write_enabled=False)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP
    )

    assert sorted(issued.scopes) == [READ]


async def test_mcp_slot_gets_write_when_the_switch_is_on(open_api_db, fake_redis, _issue_env):
    holder = await _seed(open_api_db, write_enabled=True)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP
    )

    assert sorted(issued.scopes) == [READ, WRITE]


async def test_self_signed_slot_gets_write_when_the_switch_is_on(open_api_db, fake_redis, _issue_env):
    holder = await _seed(open_api_db, write_enabled=True)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_SELF
    )

    assert sorted(issued.scopes) == [READ, WRITE]


# ── 校验：自然人令牌只允许 读 或 读加写，不允许别的组合 ──


MCP_NAME = "MCP access token"
SELF_NAME = "Personal access token"


@pytest.mark.parametrize(
    ("scopes", "name"),
    [([READ], SELF_NAME), ([READ], MCP_NAME), ([READ, WRITE], SELF_NAME), ([READ, WRITE], MCP_NAME), ([READ], None)],
)
async def test_personal_token_validation_accepts_write_for_managed_slots_when_enabled(
    open_api_db, fake_redis, scopes, name
):
    from datetime import datetime, timedelta

    await _seed(open_api_db, write_enabled=True)
    await CredentialService._validate_personal_token(
        scopes=scopes, expires_at=datetime.now() + timedelta(days=30), tenant_id=1, name=name
    )


@pytest.mark.parametrize(("name", "enabled"), [(SELF_NAME, False), (MCP_NAME, False), ("Anything else", True), (None, True)])
async def test_personal_token_validation_refuses_write_for_disabled_or_unknown_slots(open_api_db, fake_redis, name, enabled):
    from datetime import datetime, timedelta

    from bisheng.common.errcode.open_api import PersonalTokenScopeInvalidError

    await _seed(open_api_db, write_enabled=enabled)
    with pytest.raises(PersonalTokenScopeInvalidError):
        await CredentialService._validate_personal_token(
            scopes=[READ, WRITE], expires_at=datetime.now() + timedelta(days=30), tenant_id=1, name=name
        )


@pytest.mark.parametrize(
    "scopes",
    [[WRITE], [READ, "app:manage"], [READ, WRITE, "delegate"], []],
)
async def test_personal_token_validation_still_rejects_every_other_combination(open_api_db, fake_redis, scopes):
    from datetime import datetime, timedelta

    from bisheng.common.errcode.open_api import PersonalTokenScopeInvalidError

    with pytest.raises(PersonalTokenScopeInvalidError):
        await CredentialService._validate_personal_token(
            scopes=scopes, expires_at=datetime.now() + timedelta(days=30), tenant_id=1
        )


# ── 状态接口报告「现在签发会带哪些权限」，供网关判断已存令牌是否过期 ──


async def test_status_reports_read_only_issuable_scopes_while_the_switch_is_off(open_api_db, fake_redis, _issue_env):
    holder = await _seed(open_api_db, write_enabled=False)

    status = await PersonalTokenService.status(tenant_id=1, user_id=holder.user_id, purpose=TOKEN_PURPOSE_MCP)

    assert status.issuable_scopes == [READ]


async def test_status_reports_write_in_issuable_scopes_once_the_switch_is_on(open_api_db, fake_redis, _issue_env):
    holder = await _seed(open_api_db, write_enabled=False)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)
    issued = await PersonalTokenService.issue(
        tenant_id=1, user_id=holder.user_id, operator=operator, purpose=TOKEN_PURPOSE_MCP
    )
    await TenantSettingService.update(
        1, PersonalTokenSettingUpdate(pat_enabled=True, pat_ttl_days=30, write_enabled=True)
    )

    status = await PersonalTokenService.status(tenant_id=1, user_id=holder.user_id, purpose=TOKEN_PURPOSE_MCP)

    # 旧令牌仍是只读，状态里的 issuable_scopes 已经带写：两者不一致就是网关该换发的信号
    assert sorted(issued.scopes) == [READ]
    assert status.token is not None and sorted(status.token.scopes) == [READ]
    assert sorted(status.issuable_scopes) == [READ, WRITE]


async def test_status_reports_no_issuable_scopes_when_personal_tokens_are_disabled(
    open_api_db, fake_redis, monkeypatch, _issue_env
):
    holder = await _seed(open_api_db, write_enabled=True)
    monkeypatch.setattr("bisheng.open_api.domain.services.tenant_setting_service.settings.open_api.pat_enabled", False)

    status = await PersonalTokenService.status(tenant_id=1, user_id=holder.user_id, purpose=TOKEN_PURPOSE_MCP)

    assert status.enabled is False
    assert status.issuable_scopes == []


@pytest.mark.parametrize("write_enabled", [False, True])
@pytest.mark.parametrize("purpose", [TOKEN_PURPOSE_SELF, TOKEN_PURPOSE_MCP])
async def test_issuable_scopes_equal_what_issue_actually_signs(
    open_api_db, fake_redis, _issue_env, write_enabled, purpose
):
    """网关靠这条不变式判断是否换发：两者不等，网关会每次授权都重签。"""
    holder = await _seed(open_api_db, write_enabled=write_enabled)
    operator = SimpleNamespace(user_id=holder.user_id, tenant_id=1)

    status = await PersonalTokenService.status(tenant_id=1, user_id=holder.user_id, purpose=purpose)
    issued = await PersonalTokenService.issue(tenant_id=1, user_id=holder.user_id, operator=operator, purpose=purpose)

    assert sorted(status.issuable_scopes) == sorted(issued.scopes)
