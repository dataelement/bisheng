"""F001 T015: read-only IAM checks (accounts, organization, permissions, approval).

Each check runs against in-memory fakes of the services it reads, covering the
pass, fail and disabled (feature off) paths. Smoke checks are in test_iam_smokes.py.
"""

from collections import Counter
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace

import pytest
import rsa

from bisheng.common.errcode.permission import PermissionServiceUnavailableError
from bisheng.selfcheck.domain.checks.iam import common
from bisheng.selfcheck.domain.checks.iam import probes as mod

KEY_PAIR = rsa.newkeys(2048)  # one pair for the module; generating one takes about a second


def ctx():
    return SimpleNamespace(run_id=7, run_no="20261210000000ab01", prefix="selfcheck_20261210000000ab01", bot=None)


async def run(fn):
    return await fn(ctx())


def status(outcome):
    return "pass" if outcome is None else outcome.status


def fake_settings(**over):
    base = {
        "platform_auth": SimpleNamespace(public_origin="https://ai.example.com", allowed_browser_origins=[]),
        "bs_client": SimpleNamespace(platform_public_url=None),
        "dsh": SimpleNamespace(platform_public_url=None),
        "open_api": SimpleNamespace(public_base_url="https://ai.example.com"),
        "multi_tenant": SimpleNamespace(enabled=False, default_tenant_code="default"),
        "sso_sync": SimpleNamespace(gateway_hmac_secret="s3cret"),
        "object_storage": SimpleNamespace(minio=SimpleNamespace(public_bucket="bisheng-public")),
        "pro": False,
        "db": {},
        "password": SimpleNamespace(password_valid_period=0, login_error_time_window=0, max_error_times=0),
        "multi_login": True,
    }
    base.update(over)
    s = SimpleNamespace(**base)

    async def aget_from_db(key):
        return s.db.get(key)

    async def get_password_conf():
        return s.password

    async def aget_system_login_method():
        return SimpleNamespace(allow_multi_login=s.multi_login, bisheng_pro=s.pro)

    s.aget_from_db = aget_from_db
    s.get_password_conf = get_password_conf
    s.aget_system_login_method = aget_system_login_method
    s.get_system_login_method = lambda: SimpleNamespace(bisheng_pro=s.pro)
    return s


def use_settings(monkeypatch, **over):
    s = fake_settings(**over)
    monkeypatch.setattr(mod, "settings", s)
    return s


def admin(monkeypatch, user_id=1):
    async def run_admin(_ctx):
        return SimpleNamespace(user_id=user_id, user_name="admin", tenant_id=1)

    monkeypatch.setattr(mod, "run_admin", run_admin)


class FakeRelations:
    def __init__(self, supers=("1",), down=False):
        self.supers, self.down = set(supers), down

    async def list_subject_ids(self, **kwargs):
        if self.down:
            raise PermissionServiceUnavailableError()
        return tuple(self.supers)

    async def check(self, *, subject, relation, resource):
        if self.down:
            raise PermissionServiceUnavailableError()
        return subject.subject_id in self.supers


def relations(monkeypatch, **kwargs):
    api = FakeRelations(**kwargs)

    async def get_api():
        return api

    monkeypatch.setattr(mod, "get_permission_relation_api", get_api)
    return api


# ---- IAM-001 failed tuple backlog ------------------------------------------


@pytest.mark.parametrize(
    ("counts", "expected"),
    [((0, 0, 0), "pass"), ((0, 0, 2), "pass"), ((1, 0, 0), "fail"), ((0, 3, 0), "fail")],
)
async def test_iam001_fails_on_dead_or_stale_pending(monkeypatch, counts, expected):
    async def backlog(stale_after):
        assert stale_after == timedelta(minutes=5)
        return counts

    monkeypatch.setattr(mod.IamRepository, "failed_tuple_backlog", backlog)
    outcome = await run(mod.failed_tuple_backlog)
    assert status(outcome) == expected
    if counts == (0, 0, 2):
        assert "正在自动重试" in outcome.reason


# ---- IAM-002 approval exceptions --------------------------------------------


async def test_iam002_lists_open_exceptions_by_type(monkeypatch):
    async def none():
        return Counter()

    monkeypatch.setattr(mod.IamRepository, "open_approval_exceptions", none)
    assert status(await run(mod.approval_exception_backlog)) == "pass"

    async def some():
        return Counter({"approver_empty": 2, "execute_failed": 1})

    monkeypatch.setattr(mod.IamRepository, "open_approval_exceptions", some)
    outcome = await run(mod.approval_exception_backlog)
    assert outcome.status == "fail"
    assert "3 条" in outcome.reason and "找不到审批人 2 条" in outcome.reason


# ---- IAM-003 super admin --------------------------------------------------


def users(monkeypatch, deleted=()):
    async def by_ids(ids):
        return [SimpleNamespace(user_id=i, user_name=f"u{i}", delete=1 if i in deleted else 0) for i in ids]

    monkeypatch.setattr(mod.UserDao, "aget_user_by_ids", by_ids)


async def test_iam003_passes_with_an_active_super_admin(monkeypatch):
    relations(monkeypatch, supers=("1", "5"))
    users(monkeypatch)
    outcome = await run(mod.super_admin_present)
    assert outcome.status == "pass" and "2 人" in outcome.reason and "u1、u5" in outcome.reason


async def test_iam003_notes_when_user_1_is_no_longer_super(monkeypatch):
    relations(monkeypatch, supers=("5",))
    users(monkeypatch)
    outcome = await run(mod.super_admin_present)
    assert (
        outcome.status == "pass" and "u5" in outcome.reason and "第一个注册的账号已不再是超级管理员" in outcome.reason
    )


async def test_iam003_fails_without_active_super_admin(monkeypatch):
    relations(monkeypatch, supers=("1",))
    users(monkeypatch, deleted=(1,))
    assert (await run(mod.super_admin_present)).status == "fail"


async def test_iam003_reports_openfga_down_in_plain_words(monkeypatch):
    relations(monkeypatch, down=True)
    outcome = await run(mod.super_admin_present)
    assert outcome.status == "fail" and outcome.reason == common.FGA_DOWN


# ---- IAM-004 login prerequisites -------------------------------------------


class FakeSyncRedis:
    def __init__(self, pair=None):
        self.store = {} if pair is None else {mod.RSA_KEY: pair}

    def get(self, key):
        return self.store.get(key)

    def setNx(self, key, value, expiration=None):
        self.store.setdefault(key, value)
        return True


class FakeRedis:
    def __init__(self, broken=False):
        self.store, self.broken = {}, broken

    async def aset(self, key, value, expiration=None):
        if not self.broken:
            self.store[key] = value

    async def aget(self, key):
        return self.store.get(key)

    async def adelete(self, key):
        self.store.pop(key, None)


def redis(monkeypatch, pair=KEY_PAIR, broken=False):
    sync, aio = FakeSyncRedis(pair), FakeRedis(broken)

    async def get_client():
        return aio

    monkeypatch.setattr(mod, "get_redis_client_sync", lambda: sync)
    monkeypatch.setattr(mod, "get_redis_client", get_client)
    return sync, aio


async def test_iam004_passes_and_leaves_no_captcha_behind(monkeypatch):
    use_settings(monkeypatch, db={"use_captcha": True})
    _, aio = redis(monkeypatch)
    outcome = await run(mod.login_prerequisites)
    assert outcome.status == "pass" and "验证码当前开启" in outcome.reason
    assert aio.store == {}


async def test_iam004_fails_on_a_broken_key_pair(monkeypatch):
    use_settings(monkeypatch)
    redis(monkeypatch, pair=("not", "a pair"))
    assert (await run(mod.login_prerequisites)).status == "fail"


async def test_iam004_fails_when_captcha_cannot_be_stored(monkeypatch):
    use_settings(monkeypatch)
    redis(monkeypatch, broken=True)
    outcome = await run(mod.login_prerequisites)
    assert outcome.status == "fail" and "验证码" in outcome.reason


# ---- IAM-005 browser origin ----------------------------------------------


async def test_iam005_passes_with_a_public_origin(monkeypatch):
    use_settings(
        monkeypatch,
        platform_auth=SimpleNamespace(
            public_origin="https://ai.example.com", allowed_browser_origins=["http://localhost:3001"]
        ),
    )
    outcome = await run(mod.browser_origin_config)
    assert outcome.status == "pass" and "只有本机地址" in outcome.reason


async def test_iam005_falls_back_to_bs_client_url(monkeypatch):
    use_settings(
        monkeypatch,
        platform_auth=SimpleNamespace(public_origin=None, allowed_browser_origins=[]),
        bs_client=SimpleNamespace(platform_public_url="https://bs.example.com"),
    )
    assert (await run(mod.browser_origin_config)).status == "pass"


@pytest.mark.parametrize("origin", [None, "http://localhost:3001", "https://ai.example.com/app"])
async def test_iam005_fails_when_missing_local_or_with_a_path(monkeypatch, origin):
    use_settings(monkeypatch, platform_auth=SimpleNamespace(public_origin=origin, allowed_browser_origins=[]))
    outcome = await run(mod.browser_origin_config)
    assert outcome.status == "fail" and "public_origin" in outcome.reason


# ---- IAM-006 approval scenarios ---------------------------------------------


def scenarios(monkeypatch, *, disabled=(), no_nodes=()):
    async def active_ids():
        return {1}

    async def list_scenarios(tenant_id):
        return [
            SimpleNamespace(id=i, scenario_code=code, enabled=code not in disabled)
            for i, code in enumerate(mod.DEFAULT_SCENARIOS, start=1)
        ]

    async def routes(tenant_id, scenario_id):
        return [object()]

    async def flows(tenant_id, scenario_id):
        return [SimpleNamespace(id=scenario_id * 10)]

    async def nodes(*, tenant_id, flow_definition_id):
        code = list(mod.DEFAULT_SCENARIOS)[flow_definition_id // 10 - 1]
        return [] if code in no_nodes else [{"id": 1}]

    monkeypatch.setattr(mod.TenantDao, "aget_active_ids", active_ids)
    monkeypatch.setattr(mod.ApprovalScenarioRepository, "list_scenarios", list_scenarios)
    monkeypatch.setattr(mod.ApprovalScenarioRepository, "list_route_rules", routes)
    monkeypatch.setattr(mod.ApprovalScenarioRepository, "list_flow_definitions", flows)
    monkeypatch.setattr(mod.ApprovalScenarioAdminService, "list_nodes", nodes)


async def test_iam006_passes_when_all_default_scenarios_are_complete(monkeypatch):
    scenarios(monkeypatch)
    assert status(await run(mod.approval_scenarios_seeded)) == "pass"


async def test_iam006_names_disabled_and_incomplete_scenarios(monkeypatch):
    scenarios(monkeypatch, disabled=("channel_subscribe_request",), no_nodes=("app_publish_request",))
    outcome = await run(mod.approval_scenarios_seeded)
    assert outcome.status == "fail"
    assert "频道订阅审批未启用" in outcome.reason and "应用发布审批没有审批节点" in outcome.reason


# ---- IAM-007 self registration -------------------------------------------


async def test_iam007_only_reports_the_switch(monkeypatch):
    use_settings(monkeypatch, db={"env": {"enable_registration": True}})
    outcome = await run(mod.self_registration_switch)
    assert outcome.status == "pass" and "已开启" in outcome.reason
    use_settings(monkeypatch, db={})
    assert "已关闭" in (await run(mod.self_registration_switch)).reason


# ---- IAM-008 multi tenant --------------------------------------------------


def tenants(monkeypatch, tenant):
    async def by_code(code):
        return tenant

    async def by_id(tenant_id):
        return tenant

    async def active_tenant(user_id):
        return SimpleNamespace(tenant_id=1)

    monkeypatch.setattr(mod.TenantDao, "aget_by_code", by_code)
    monkeypatch.setattr(mod.TenantDao, "aget_by_id", by_id)
    monkeypatch.setattr(mod.UserTenantDao, "aget_active_user_tenant", active_tenant)


async def test_iam008_disabled_when_multi_tenant_is_off(monkeypatch):
    use_settings(monkeypatch)
    assert (await run(mod.multi_tenant_shape)).status == "disabled"


async def test_iam008_pass_and_fail_on_the_root_tenant(monkeypatch):
    use_settings(monkeypatch, multi_tenant=SimpleNamespace(enabled=True, default_tenant_code="default"))
    admin(monkeypatch)
    tenants(monkeypatch, SimpleNamespace(tenant_name="默认租户", status="active"))
    assert (await run(mod.multi_tenant_shape)).status == "pass"
    tenants(monkeypatch, SimpleNamespace(tenant_name="默认租户", status="disabled"))
    assert (await run(mod.multi_tenant_shape)).status == "fail"


# ---- IAM-009 licenses ------------------------------------------------------


def licenses(monkeypatch, rows):
    @asynccontextmanager
    async def session():
        yield object()

    async def list_status(now, *, repo, etl_sync=None):
        assert etl_sync is None  # read-only: never refresh the ETL row
        return {"licenses": rows}

    monkeypatch.setattr(mod, "get_async_db_session", session)
    monkeypatch.setattr(mod, "list_license_status", list_status)


def lic(code, state, days=None):
    return {"license_code": code, "display_state": state, "days_remaining": days, "checked_at": "2026-12-09"}


async def test_iam009_disabled_on_open_source(monkeypatch):
    use_settings(monkeypatch)
    assert (await run(mod.commercial_licenses)).status == "disabled"


async def test_iam009_warns_on_expiring_and_fails_on_expired(monkeypatch):
    use_settings(monkeypatch, pro=True)
    licenses(monkeypatch, [lic("gateway", "expiring", 10), lic("etl", "normal")])
    outcome = await run(mod.commercial_licenses)
    assert outcome.status == "pass" and "10 天后到期" in outcome.reason
    licenses(monkeypatch, [lic("gateway", "expired", 0)])
    assert (await run(mod.commercial_licenses)).status == "fail"
    licenses(monkeypatch, [])
    assert (await run(mod.commercial_licenses)).status == "fail"


# ---- IAM-010 gateway HMAC --------------------------------------------------


def sso_logs(monkeypatch, statuses):
    async def logs(page, limit):
        return [SimpleNamespace(status=s, create_time="2026-12-09 10:00") for s in statuses], len(statuses)

    monkeypatch.setattr(mod.OrgSyncLogDao, "aget_gateway_sso_logs", logs)


async def test_iam010_states(monkeypatch):
    use_settings(monkeypatch)
    assert (await run(mod.gateway_hmac_secret)).status == "disabled"
    use_settings(monkeypatch, pro=True, sso_sync=SimpleNamespace(gateway_hmac_secret=""))
    assert (await run(mod.gateway_hmac_secret)).status == "fail"
    use_settings(monkeypatch, pro=True)
    sso_logs(monkeypatch, ["success"])
    assert "成功于" in (await run(mod.gateway_hmac_secret)).reason
    sso_logs(monkeypatch, [])
    outcome = await run(mod.gateway_hmac_secret)
    assert outcome.status == "pass" and "实际单点登录一次" in outcome.reason


# ---- IAM-011 org sync sources --------------------------------------------


def org_sync(monkeypatch, configs, connect):
    async def active_ids():
        return {1}

    async def get_list(tenant_id, status=None):
        assert status == "active"
        return configs

    class Provider:
        def __init__(self, name):
            self.name = name

        async def test_connection(self):
            return connect(self.name)

    def get_provider(provider, auth):
        if provider == "sso_gateway":
            raise PermissionServiceUnavailableError()  # any platform error: no puller for this row
        return Provider(provider)

    monkeypatch.setattr(mod.TenantDao, "aget_active_ids", active_ids)
    monkeypatch.setattr(mod.OrgSyncConfigDao, "aget_list", get_list)
    monkeypatch.setattr(mod, "decrypt_auth_config", lambda raw: {})
    monkeypatch.setattr(mod, "get_provider", get_provider)


def cfg(provider):
    return SimpleNamespace(provider=provider, config_name=f"{provider}-1", auth_config="x")


def connected(name):
    return {"connected": True, "org_name": "示例公司", "total_depts": 3, "total_members": 9}


async def test_iam011_disabled_without_pull_sources(monkeypatch):
    org_sync(monkeypatch, [cfg("sso_gateway")], connected)
    assert (await run(mod.org_sync_sources)).status == "disabled"


async def test_iam011_pass_and_fail(monkeypatch):
    org_sync(monkeypatch, [cfg("feishu")], connected)
    outcome = await run(mod.org_sync_sources)
    assert outcome.status == "pass" and "9 人" in outcome.reason

    def broken(name):
        raise ConnectionError("timeout")

    org_sync(monkeypatch, [cfg("feishu"), cfg("wecom")], broken)
    outcome = await run(mod.org_sync_sources)
    assert outcome.status == "fail" and "wecom" in outcome.reason


# ---- IAM-012 password policy (read only) ----------------------------------


async def test_iam012_disabled_when_nothing_is_on(monkeypatch):
    use_settings(monkeypatch)
    assert (await run(mod.password_policy)).status == "disabled"


async def test_iam012_reports_the_lockout_disables_the_account(monkeypatch):
    use_settings(
        monkeypatch,
        password=SimpleNamespace(password_valid_period=90, login_error_time_window=5, max_error_times=3),
        multi_login=False,
    )
    outcome = await run(mod.password_policy)
    assert outcome.status == "pass"
    assert "90 天过期" in outcome.reason and "停用账号" in outcome.reason and "多处同时登录" in outcome.reason


# ---- IAM-013 quota ---------------------------------------------------------


async def test_iam013_warns_on_zero_role_quota_and_full_tenant(monkeypatch):
    use_settings(monkeypatch, multi_tenant=SimpleNamespace(enabled=True, default_tenant_code="default"))

    async def role(role_id):
        return SimpleNamespace(quota_config={"channel": 0})

    async def active_ids():
        return {1}

    async def by_ids(ids):
        return [SimpleNamespace(id=1, tenant_name="根", quota_config={"storage_gb": 10, "user_count": -1})]

    async def storage(ids):
        return {1: 9.5}

    async def user_counts(ids):
        return {1: 100}

    monkeypatch.setattr(mod.RoleDao, "aget_role_by_id", role)
    monkeypatch.setattr(mod.TenantDao, "aget_active_ids", active_ids)
    monkeypatch.setattr(mod.TenantDao, "aget_by_ids", by_ids)
    monkeypatch.setattr(mod.QuotaService, "get_storage_used_gb_batch", storage)
    monkeypatch.setattr(mod.TenantDao, "acount_tenant_users_batch", user_counts)
    outcome = await run(mod.quota_not_blocking)
    assert outcome.status == "pass"
    assert "「频道数量」配额是 0" in outcome.reason and "存储空间(GB)已用 9.5/10" in outcome.reason


async def test_iam013_quiet_with_defaults(monkeypatch):
    use_settings(monkeypatch)

    async def role(role_id):
        return SimpleNamespace(quota_config=None)

    monkeypatch.setattr(mod.RoleDao, "aget_role_by_id", role)
    assert await run(mod.quota_not_blocking) is None


# ---- IAM-015 admin info ----------------------------------------------------


async def test_iam015_admin_menu(monkeypatch):
    admin(monkeypatch)
    tenants(monkeypatch, None)

    async def menu_admin(user_id):
        return "admin", ["admin", "build"]

    monkeypatch.setattr(mod, "web_menu", menu_admin)
    assert (await run(mod.admin_info_and_menu)).status == "pass"

    async def menu_user(user_id):
        return [2], ["workstation"]

    monkeypatch.setattr(mod, "web_menu", menu_user)
    assert (await run(mod.admin_info_and_menu)).status == "fail"


# ---- IAM-021 catalog and decision -----------------------------------------


def catalog(monkeypatch, error=None):
    class Runtime:
        async def current_catalog(self):
            if error:
                raise error
            return SimpleNamespace(release_key="f048-initial", version=1)

    async def get_runtime():
        return Runtime()

    monkeypatch.setattr(mod, "get_f048_runtime", get_runtime)


async def test_iam021_pass(monkeypatch):
    catalog(monkeypatch)
    admin(monkeypatch)
    relations(monkeypatch, supers=("1",))
    outcome = await run(mod.permission_catalog_and_decision)
    assert outcome.status == "pass" and "f048-initial" in outcome.reason


async def test_iam021_fails_on_wrong_decisions(monkeypatch):
    catalog(monkeypatch)
    admin(monkeypatch)
    relations(monkeypatch, supers=("9",))
    assert (await run(mod.permission_catalog_and_decision)).status == "fail"
    relations(monkeypatch, supers=("1", "0"))
    assert "不存在的用户" in (await run(mod.permission_catalog_and_decision)).reason


async def test_iam021_fails_without_a_current_catalog(monkeypatch):
    from bisheng.common.errcode.permission import PermissionPublishNotReadyError

    catalog(monkeypatch, error=PermissionPublishNotReadyError())
    outcome = await run(mod.permission_catalog_and_decision)
    assert outcome.status == "fail" and "平台返回错误" in outcome.reason


# ---- IAM-024 brand runtime config -----------------------------------------


def brand(monkeypatch, config, existing=()):
    class Service:
        async def get_runtime_config(self):
            return config

    class Storage:
        async def object_exists(self, bucket, name):
            return name in existing

    async def storage():
        return Storage()

    monkeypatch.setattr(mod, "BrandService", Service)
    monkeypatch.setattr(mod, "get_minio_storage", storage)


async def test_iam024_checks_custom_assets_exist(monkeypatch):
    use_settings(monkeypatch)
    config = {"brandName": {"zh": "毕昇"}, "assets": {"favicon": {"relative_path": "brand-assets/favicon/a.png"}}}
    brand(monkeypatch, config, existing={"brand-assets/favicon/a.png"})
    assert status(await run(mod.brand_runtime_config)) == "pass"
    brand(monkeypatch, config)
    outcome = await run(mod.brand_runtime_config)
    assert outcome.status == "fail" and "浏览器标签图标" in outcome.reason
    brand(monkeypatch, {})
    assert (await run(mod.brand_runtime_config)).status == "fail"


# ---- IAM-030 OIDC ----------------------------------------------------------


def jwks(monkeypatch, kty="EC", crv="P-256"):
    class Keys:
        async def get_jwks(self):
            return {"keys": [{"kty": kty, "crv": crv}]}

    monkeypatch.setattr(mod, "OAuth2KeyService", Keys)
    monkeypatch.setattr(mod, "configured_jwt_secret", lambda: None)


async def test_iam030_uses_dsh_then_open_api_url(monkeypatch):
    jwks(monkeypatch)
    use_settings(monkeypatch, dsh=SimpleNamespace(platform_public_url="https://dsh.example.com"))
    assert "dsh.example.com" in (await run(mod.oidc_issuer_and_jwks)).reason
    use_settings(monkeypatch)
    assert "ai.example.com" in (await run(mod.oidc_issuer_and_jwks)).reason


async def test_iam030_ignores_platform_auth_public_origin(monkeypatch):
    jwks(monkeypatch)
    use_settings(monkeypatch, open_api=SimpleNamespace(public_base_url=""))  # public_origin is still set
    assert (await run(mod.oidc_issuer_and_jwks)).status == "fail"


async def test_iam030_fails_on_local_issuer_or_wrong_key(monkeypatch):
    jwks(monkeypatch)
    use_settings(monkeypatch, open_api=SimpleNamespace(public_base_url="http://127.0.0.1:7860"))
    assert (await run(mod.oidc_issuer_and_jwks)).status == "fail"
    jwks(monkeypatch, kty="RSA", crv=None)
    use_settings(monkeypatch)
    assert (await run(mod.oidc_issuer_and_jwks)).status == "fail"
