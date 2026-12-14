"""F001 T020 / AC-27: OPN read-only checks and the dashboard and operation-log smokes.

Every collaborator is replaced with a fake, so the tests pin which service each check
reads and how its result maps to pass / fail / ops / disabled.
"""

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from bisheng.common.services.config_service import settings
from bisheng.selfcheck.domain import registry
from bisheng.selfcheck.domain.checks.opn import _common, probes

ADMIN = SimpleNamespace(user_id=1, user_name="admin", tenant_id=1)
BOT = SimpleNamespace(user_id=7, user_name="selfcheck_bot", tenant_id=1)


def run(check_id):
    return registry.get_check(check_id).fn


def status(outcome):
    return "pass" if outcome is None else outcome.status


@pytest.fixture
def ctx(monkeypatch):
    cleanups = []

    async def admin(_ctx):
        return ADMIN

    monkeypatch.setattr(_common, "admin", admin)
    return SimpleNamespace(
        run_id=3,
        run_no="20261210000000ab01",
        prefix="selfcheck_20261210000000ab01",
        bot=BOT,
        cleanups=cleanups,
        register_cleanup=lambda kind, ref, fn: cleanups.append((kind, ref, fn)),
    )


def consumers(monkeypatch, nodes):
    async def fake(queue, timeout=3.0):
        return nodes

    monkeypatch.setattr(_common, "queue_consumers", fake)


def bs_client(monkeypatch, **values):
    monkeypatch.setattr(settings, "bs_client", settings.bs_client.model_copy(update=values))


def beat(monkeypatch, tasks):
    monkeypatch.setattr(probes, "_beat_tasks", lambda: set(tasks))


def test_registered_ids_match_checklist_tiers():
    expected = {
        "OPN-001": ("probe", "必备", None),
        "OPN-004": ("probe", "可选", "integration"),
        "OPN-011": ("probe", "可选", "desktop"),
        "OPN-012": ("smoke", "可选", "pro"),
        "OPN-013": ("smoke", "必备", None),
        "OPN-029": ("probe", "可选", "integration"),
    }
    for check_id, (tier, level, group) in expected.items():
        spec = registry.get_check(check_id)
        assert (spec.tier, spec.level, spec.group) == (tier, level, group)


# ---- OPN-001 credits -------------------------------------------------------------------------


@pytest.fixture
def credits(monkeypatch):
    from bisheng.dsh import runtime as dsh_runtime
    from bisheng.dsh.api.endpoints import unified_policy

    state = SimpleNamespace(used=5, backpressure="0")

    async def month_credits(runtime, tenant_id, user_id):
        return {"used": state.used, "limit": 10}

    class Redis:
        async def hget(self, key, field):
            assert key == "q:{1:1}:gate"
            return state.backpressure

    async def get_model_runtime(runtime):
        return SimpleNamespace(quota=SimpleNamespace(prefix="q", redis=Redis()))

    monkeypatch.setattr(unified_policy, "month_credits", month_credits)
    monkeypatch.setattr(dsh_runtime, "get_model_runtime", get_model_runtime)
    monkeypatch.setattr(settings.credit_billing, "enabled", True)
    consumers(monkeypatch, ["worker@a"])
    return state


async def test_credits_pass(ctx, credits):
    assert await run("OPN-001")(ctx) is None


async def test_credits_disabled_billing_passes_with_note(ctx, credits, monkeypatch):
    monkeypatch.setattr(settings.credit_billing, "enabled", False)
    outcome = await run("OPN-001")(ctx)
    assert outcome.status == "pass" and "积分计费没有开启" in outcome.reason


@pytest.mark.parametrize(
    ("change", "step"),
    [("used", "读取积分用量"), ("queue", "检查后台进程"), ("backpressure", "检查用量积压")],
)
async def test_credits_fail(ctx, credits, monkeypatch, change, step):
    if change == "used":
        credits.used = None
    elif change == "queue":
        consumers(monkeypatch, [])
    else:
        credits.backpressure = "1"
    outcome = await run("OPN-001")(ctx)
    assert outcome.status == "fail" and outcome.failed_step == step


# ---- OPN-009 rules and pricing ---------------------------------------------------------------


@pytest.fixture
def pricing(monkeypatch):
    from bisheng.dsh.domain.services import pricing as pricing_mod
    from bisheng.dsh.domain.services import unified_policy

    state = SimpleNamespace(pricing=[{"model_id": 3, "pricing": {"input": "1"}}], rules=[{"subject_id": 2}], base=3)

    async def view():
        return {"base_model_id": state.base}

    async def model_pricing():
        return state.pricing

    async def policy_transaction(fn):
        return state.rules

    async def tenant_ids():
        return [1]

    monkeypatch.setattr(pricing_mod, "credit_settings_view", view)
    monkeypatch.setattr(pricing_mod, "admin_model_pricing", model_pricing)
    monkeypatch.setattr(unified_policy, "policy_transaction", policy_transaction)
    monkeypatch.setattr(probes, "_tenant_ids", tenant_ids)
    monkeypatch.setattr(settings.credit_billing, "enabled", True)
    return state


async def test_pricing_pass(ctx, pricing):
    outcome = await run("OPN-009")(ctx)
    assert outcome.status == "pass" and outcome.reason is None


async def test_pricing_lists_hints(ctx, pricing):
    pricing.pricing = [{"model_id": 4, "pricing": None}]
    pricing.rules = [{"subject_id": 2, "name": "研发部", "monthly_credits": 0}]
    outcome = await run("OPN-009")(ctx)
    assert outcome.status == "pass"
    assert (
        "「编号 4」没有设置价格" in outcome.reason
        and "研发部" in outcome.reason
        and "基准模型「编号 3」已下线" in outcome.reason
    )


async def test_pricing_disabled(ctx, pricing, monkeypatch):
    monkeypatch.setattr(settings.credit_billing, "enabled", False)
    assert (await run("OPN-009")(ctx)).status == "disabled"


# ---- OPN-010 visibility ----------------------------------------------------------------------


@pytest.fixture
def visibility(monkeypatch):
    from bisheng.dsh.domain.services import unified_policy
    from bisheng.llm.domain.services.llm import LLMService
    from bisheng.workstation.domain.services.workstation_service import WorkStationService

    state = SimpleNamespace(restricted=set())

    async def model_ids():
        return [3, 4]

    async def policy_transaction(fn):
        return fn(
            SimpleNamespace(
                visibility=lambda model_id, default_everyone: {"everyone": model_id not in state.restricted}
            )
        )

    async def aget_config():
        return SimpleNamespace(models=[SimpleNamespace(id="3")])

    monkeypatch.setattr(LLMService, "get_dsh_model_ids", model_ids)
    monkeypatch.setattr(unified_policy, "policy_transaction", policy_transaction)
    monkeypatch.setattr(WorkStationService, "aget_config", aget_config)
    return state


async def test_visibility_pass(ctx, visibility):
    assert await run("OPN-010")(ctx) is None


async def test_visibility_lists_restricted(ctx, visibility):
    visibility.restricted = {4}
    outcome = await run("OPN-010")(ctx)
    assert outcome.status == "pass" and "4" in outcome.reason


async def test_visibility_default_model_restricted_fails(ctx, visibility):
    visibility.restricted = {3}
    assert (await run("OPN-010")(ctx)).status == "fail"


# ---- OPN-002 / 003 / 015 statistics ----------------------------------------------------------


class FakeIndices:
    def __init__(self, existing):
        self.existing = existing

    async def exists(self, index):
        return index in self.existing

    async def get_mapping(self, index):
        return {"mapping": True}


class FakeEs:
    def __init__(self, existing=(), count=3, latest=None):
        self.indices = FakeIndices(set(existing))
        self._count, self.latest = count, latest

    async def count(self, index):
        return {"count": self._count}

    async def search(self, index, size, sort):
        hits = [{"_source": {"timestamp": self.latest}}] if self.latest else []
        return {"hits": {"hits": hits}}


def es(monkeypatch, fake):
    async def connect():
        return fake

    monkeypatch.setattr(probes, "_stats_es", connect)


@pytest.fixture
def mapping(monkeypatch):
    from bisheng.common.services.telemetry.telemetry_service import BaseTelemetryService

    state = SimpleNamespace(ok=True)

    def validate(resp):
        if not state.ok:
            raise RuntimeError("bad")

    monkeypatch.setattr(BaseTelemetryService, "_validate_mapping", staticmethod(validate))
    return state


async def test_telemetry_pass(ctx, monkeypatch, mapping):
    es(monkeypatch, FakeEs({"base_telemetry_events"}))
    assert await run("OPN-002")(ctx) is None


async def test_telemetry_empty_index_is_a_note(ctx, monkeypatch, mapping):
    es(monkeypatch, FakeEs({"base_telemetry_events"}, count=0))
    assert (await run("OPN-002")(ctx)).status == "pass"


async def test_telemetry_missing_or_bad_mapping_fails(ctx, monkeypatch, mapping):
    es(monkeypatch, FakeEs())
    assert (await run("OPN-002")(ctx)).status == "fail"
    es(monkeypatch, FakeEs({"base_telemetry_events"}))
    mapping.ok = False
    assert "long" in (await run("OPN-002")(ctx)).reason


async def test_mid_tables_pass(ctx, monkeypatch):
    import time

    beat(monkeypatch, probes.MID_TASKS)
    consumers(monkeypatch, ["worker@a"])
    es(monkeypatch, FakeEs({"mid_user_increment"}, latest=int(time.time()) - 86400))
    assert await run("OPN-003")(ctx) is None


async def test_mid_tables_fail_and_ops(ctx, monkeypatch):
    beat(monkeypatch, list(probes.MID_TASKS)[:2])
    outcome = await run("OPN-003")(ctx)
    assert outcome.status == "fail" and "新增应用、用户互动明细" in outcome.reason
    beat(monkeypatch, probes.MID_TASKS)
    consumers(monkeypatch, [])
    assert (await run("OPN-003")(ctx)).status == "fail"
    consumers(monkeypatch, ["worker@a"])
    es(monkeypatch, FakeEs())
    assert (await run("OPN-003")(ctx)).status == "ops"  # no data yet: recheck tomorrow
    es(monkeypatch, FakeEs({"mid_app_increment"}, latest=1_000_000_000))
    assert (await run("OPN-003")(ctx)).status == "ops"  # stale


@pytest.fixture
def dashboard(monkeypatch):
    from bisheng.telemetry_search.domain.services import dashboard as mod

    state = SimpleNamespace(
        boards=[SimpleNamespace(id=1, title="使用概览")], datasets=["d"], query_error=None, queried=[]
    )

    class Service:
        def __init__(self, login_user=None):
            assert login_user is ADMIN

        async def get_dashboards(self):
            return state.boards

        async def get_dataset_options(self):
            return state.datasets

        async def get_dashboard_detail(self, dashboard_id, from_share):
            return SimpleNamespace(components=[SimpleNamespace(id="c1")])

        async def query_component_data(self, dashboard_id, component_id):
            state.queried.append(component_id)
            if state.query_error:
                raise state.query_error

    monkeypatch.setattr(mod, "DashboardService", Service)
    return state


async def test_dashboards_pass(ctx, dashboard):
    assert await run("OPN-015")(ctx) is None
    assert dashboard.queried == ["c1"]


async def test_dashboards_fail(ctx, dashboard):
    dashboard.query_error = ConnectionError("es down")
    outcome = await run("OPN-015")(ctx)
    assert outcome.failed_step == "查询图表数据" and "使用概览" in outcome.reason and "es down" in outcome.reason
    dashboard.boards = []
    assert (await run("OPN-015")(ctx)).status == "fail"


# ---- OPN-004 / 005 / 006 / 007 open platform -------------------------------------------------


async def test_pat_switches(ctx, monkeypatch):
    from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService

    on = {1}

    async def get_response(tenant_id):
        return SimpleNamespace(effective_enabled=tenant_id in on)

    async def tenant_ids():
        return [1, 5]

    monkeypatch.setattr(TenantSettingService, "get_response", get_response)
    monkeypatch.setattr(probes, "_tenant_ids", tenant_ids)
    monkeypatch.setattr(settings.open_api, "pat_enabled", True)
    outcome = await run("OPN-004")(ctx)
    assert outcome.status == "pass" and "5" in outcome.reason
    on.add(5)
    assert await run("OPN-004")(ctx) is None
    monkeypatch.setattr(settings.open_api, "pat_enabled", False)
    assert (await run("OPN-004")(ctx)).status == "disabled"


async def test_skill_pack_address(ctx, monkeypatch):
    monkeypatch.setattr(settings.open_api, "public_base_url", "")
    assert (await run("OPN-005")(ctx)).status == "ops"
    monkeypatch.setattr(settings.open_api, "public_base_url", "http://127.0.0.1:7860")
    assert (await run("OPN-005")(ctx)).status == "fail"
    monkeypatch.setattr(settings.open_api, "public_base_url", "https://ai.example.com")
    assert await run("OPN-005")(ctx) is None  # builds the real pack from the repo templates


def test_skill_pack_template_carries_base_url():
    from bisheng.open_api.domain.services.skill_pack_service import SkillPackService

    data = SkillPackService.build("knowledge-search", base_url="https://ai.example.com")
    script = zipfile.ZipFile(io.BytesIO(data)).read("knowledge-search/scripts/search.py").decode()
    assert "https://ai.example.com" in script


async def test_dev_toolkit(ctx, monkeypatch, tmp_path):
    from bisheng.dev_toolkit.domain.services import artifact_service

    wheel = tmp_path / "cli.whl"
    wheel.write_bytes(b"x")
    snapshot = SimpleNamespace(cli=SimpleNamespace(path=wheel), sdk=SimpleNamespace(path=Path(tmp_path / "missing")))
    monkeypatch.setattr(artifact_service, "read_snapshot", lambda: snapshot)
    monkeypatch.setattr(settings.open_platform, "enabled", False)
    assert (await run("OPN-006")(ctx)).status == "disabled"
    monkeypatch.setattr(settings.open_platform, "enabled", True)
    outcome = await run("OPN-006")(ctx)
    assert outcome.status == "fail" and "SDK" in outcome.reason
    (tmp_path / "missing").write_bytes(b"x")
    assert await run("OPN-006")(ctx) is None


@pytest.fixture
def guest(monkeypatch):
    from bisheng.user.application import runtime_identity
    from bisheng.utils import http_middleware

    state = SimpleNamespace(config={"enable_guest_access": True, "user": 9}, active=True, supers=set(), links=[])

    async def aget_from_db(self, key):
        assert key == "default_operator"
        return state.config

    async def records(ids):
        return {9: (SimpleNamespace(user_id=9), "active" if state.active else "inactive", 1)}

    async def is_super(user_id, **kwargs):
        return user_id in state.supers

    async def links():
        return state.links

    monkeypatch.setattr(type(settings), "aget_from_db", aget_from_db)
    monkeypatch.setattr(runtime_identity, "read_current_person_records", records)
    monkeypatch.setattr(http_middleware, "_check_is_global_super", is_super)
    monkeypatch.setattr(probes, "_enabled_guest_links", links)
    return state


async def test_guest_operator_pass(ctx, guest):
    assert await run("OPN-007")(ctx) is None


async def test_guest_operator_off_is_pass(ctx, guest):
    guest.config = {"enable_guest_access": False}
    assert (await run("OPN-007")(ctx)).status == "pass"


async def test_guest_operator_fails(ctx, guest):
    guest.supers = {9}
    outcome = await run("OPN-007")(ctx)
    assert outcome.status == "ops" and "超级管理员" in outcome.reason
    guest.supers = {11}
    guest.links = [("guest_link:assistant:abc", 11)]
    assert "助手「abc」" in (await run("OPN-007")(ctx)).reason
    guest.active = False
    assert (await run("OPN-007")(ctx)).status == "fail"
    guest.config = {"enable_guest_access": True}
    assert "default_operator.user" in (await run("OPN-007")(ctx)).reason


# ---- desktop ---------------------------------------------------------------------------------


async def test_desktop_config(ctx, monkeypatch):
    from bisheng.common.errcode.dsh import DshAuthorizationUnavailableError
    from bisheng.dsh.domain.services.settings import DshSettingsService

    broken = []

    async def read(self):
        if broken:
            raise DshAuthorizationUnavailableError()

    monkeypatch.setattr(DshSettingsService, "read", read)
    bs_client(monkeypatch, platform_public_url=None)
    assert await run("OPN-008")(ctx) is None
    bs_client(monkeypatch, platform_public_url="http://localhost:3001")
    assert (await run("OPN-008")(ctx)).status == "fail"
    broken.append(1)
    assert (await run("OPN-008")(ctx)).status == "fail"


@pytest.fixture
def audit_admin(monkeypatch):
    from bisheng.dsh import audit_admin_runtime

    state = SimpleNamespace(mode="OFF", readiness_calls=0)

    class Modes:
        async def read_admin(self, user_id, tenant_id):
            return SimpleNamespace(mode=state.mode)

    class Queries:
        async def readiness(self, user_id, tenant_id):
            state.readiness_calls += 1

    monkeypatch.setattr(
        audit_admin_runtime, "build_audit_administration", lambda s: SimpleNamespace(modes=Modes(), queries=Queries())
    )
    return state


async def test_model_audit(ctx, audit_admin, monkeypatch):
    assert (await run("OPN-011")(ctx)).status == "disabled"
    audit_admin.mode = "METADATA"
    assert await run("OPN-011")(ctx) is None and audit_admin.readiness_calls == 1
    audit_admin.mode = "CONTENT"
    monkeypatch.setenv("BS_DSH_MODEL_AUDIT_KEYS", "{}")
    bs_client(monkeypatch, audit_active_key_id="k1")
    outcome = await run("OPN-011")(ctx)
    assert outcome.status == "fail" and "审计密钥不可用" in outcome.reason
    import base64
    import json

    monkeypatch.setenv("BS_DSH_MODEL_AUDIT_KEYS", json.dumps({"k1": base64.b64encode(b"k" * 32).decode()}))
    assert await run("OPN-011")(ctx) is None


async def test_quota_redis_version(ctx, monkeypatch):
    from bisheng.dsh import runtime as dsh_runtime

    state = SimpleNamespace(version="7.0.4", activated=0)

    class Redis:
        async def info(self, section):
            return {"redis_version": state.version}

    class Runtime:
        quota = SimpleNamespace(redis=Redis())

        async def activate(self):
            state.activated += 1

    async def get_model_runtime(runtime):
        return Runtime()

    monkeypatch.setattr(dsh_runtime, "get_model_runtime", get_model_runtime)
    assert await run("OPN-027")(ctx) is None and state.activated == 1
    state.version = "6.2.14"
    assert "升级到 7" in (await run("OPN-027")(ctx)).reason


async def test_plugin_market(ctx, monkeypatch):
    from bisheng.dsh_market import infrastructure

    exists = []

    class Service:
        def install_policy(self, tenant):
            return {}

        def list_plugins(self, tenant, query, page, size, employee):
            return {"data": []}

    class Storage:
        client = SimpleNamespace(bucket="bisheng", check_bucket_exists_sync=lambda name: bool(exists))

    monkeypatch.setattr(infrastructure, "get_market_service", Service)
    monkeypatch.setattr(infrastructure, "MarketStorage", Storage)
    assert (await run("OPN-028")(ctx)).status == "fail"
    exists.append(1)
    assert await run("OPN-028")(ctx) is None


async def test_client_usage(ctx, monkeypatch):
    from bisheng.telemetry_search.application import usage_analytics

    queried = []

    async def query_usage(scope, query):
        queried.append(query.metrics)
        return {"series": []}

    monkeypatch.setattr(usage_analytics, "query_usage", query_usage)
    monkeypatch.setattr(settings.client_usage_telemetry, "enabled", False)
    assert (await run("OPN-030")(ctx)).status == "disabled"
    monkeypatch.setattr(settings.client_usage_telemetry, "enabled", True)
    beat(monkeypatch, list(probes.CLIENT_USAGE_TASKS)[:2])
    outcome = await run("OPN-030")(ctx)
    assert outcome.status == "fail" and "活跃时长" in outcome.reason and "模型调用" not in outcome.reason
    beat(monkeypatch, probes.CLIENT_USAGE_TASKS)
    assert await run("OPN-030")(ctx) is None and queried == [["tokens"]]


async def test_runtime_audit(ctx, monkeypatch):
    from bisheng.app_governance.domain.services import runtime_audit_query_service as mod

    kinds = []

    class Service:
        async def list(self, user, kind, filters, limit, cursor, tenant_id):
            kinds.append(kind)

    monkeypatch.setattr(mod, "RuntimeAuditQueryService", Service)
    monkeypatch.setattr(settings.app_runtime, "enabled", False)
    assert (await run("OPN-029")(ctx)).status == "disabled"
    monkeypatch.setattr(settings.app_runtime, "enabled", True)
    beat(monkeypatch, [])
    assert (await run("OPN-029")(ctx)).status == "fail"
    beat(monkeypatch, ["runtime_audit_reconcile"])
    assert await run("OPN-029")(ctx) is None
    assert kinds[-3:] == ["model", "capability", "access"]


# ---- OPN-012 / 013 smokes --------------------------------------------------------------------


@pytest.fixture
def boards(monkeypatch):
    from bisheng.common.errcode.telemetry import DashboardMaxError
    from bisheng.telemetry_search.domain import utils
    from bisheng.telemetry_search.domain.services import dashboard as mod

    state = SimpleNamespace(pro=True, full=False, created=[], deleted=[])

    class Service:
        def __init__(self, login_user=None):
            assert login_user is ADMIN

        async def create_dashboard(self, data):
            if state.full:
                raise DashboardMaxError()
            state.created.append(data.title)
            return SimpleNamespace(id=len(state.created), title=data.title)

        async def copy_dashboard(self, dashboard_id, new_title):
            state.created.append(new_title)
            return SimpleNamespace(id=len(state.created), title=new_title)

        async def delete_dashboard(self, dashboard_id):
            state.deleted.append(dashboard_id)

    monkeypatch.setattr(mod, "DashboardService", Service)
    monkeypatch.setattr(utils, "is_commercial", lambda: state.pro)
    return state


async def test_custom_dashboard_created_and_cleaned(ctx, boards):
    assert await run("OPN-012")(ctx) is None
    assert all(title.startswith(ctx.prefix) for title in boards.created)
    for _kind, _ref, fn in reversed(ctx.cleanups):
        assert await fn() is None
    assert boards.deleted == [2, 1]


async def test_custom_dashboard_disabled_and_full(ctx, boards):
    boards.pro = False
    assert (await run("OPN-012")(ctx)).status == "disabled"
    boards.pro, boards.full = True, True
    assert (await run("OPN-012")(ctx)).status == "ops"
    assert ctx.cleanups == []


@pytest.fixture
def audit(monkeypatch):
    from bisheng.api.services.audit_log import AuditLogService

    state = SimpleNamespace(rows=[], exported=0)

    def record(**kwargs):
        state.rows.append(kwargs)

    def endpoint_shape(group_ids, operator_ids):
        # GET /audit always passes lists; _prepare_audit_query calls list(group_ids) (run 1: None raised TypeError).
        assert isinstance(group_ids, list) and isinstance(operator_ids, list)

    async def get_audit_log(login_user, group_ids, operator_ids, *args, note=None, **kwargs):
        endpoint_shape(group_ids, operator_ids)
        total = sum(1 for row in state.rows if note in row["note"])
        return SimpleNamespace(data={"data": [], "total": total})

    async def export(login_user, group_ids, operator_ids, *args, note=None, **kwargs):
        endpoint_shape(group_ids, operator_ids)
        state.exported += 1
        return [], 0

    async def scope(login_user):
        return {}

    monkeypatch.setattr(AuditLogService, "record", record)
    monkeypatch.setattr(AuditLogService, "get_audit_log", get_audit_log)
    monkeypatch.setattr(AuditLogService, "export_audit_log", export)
    monkeypatch.setattr(AuditLogService, "get_audit_scope", scope)
    return state


async def test_operation_log_pass(ctx, audit):
    assert await run("OPN-013")(ctx) is None
    row = audit.rows[0]
    assert row["operator_id"] == BOT.user_id and row["note"].startswith(ctx.prefix)
    assert audit.exported == 1
    (_kind, _ref, fn) = ctx.cleanups[0]
    assert await fn()  # kept on purpose, reported as retained


async def test_operation_log_write_lost_fails(ctx, audit, monkeypatch):
    from bisheng.api.services.audit_log import AuditLogService

    monkeypatch.setattr(AuditLogService, "record", lambda **kwargs: None)  # record swallows its errors
    outcome = await run("OPN-013")(ctx)
    assert outcome.status == "fail" and outcome.failed_step == "查询日志"
