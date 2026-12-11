"""F001 setup guide: inline checks (AC-08 step 1, AC-14 OnlyOffice / information service).

- ``select_env_items`` picks the registered required probes of the infrastructure domain plus
  required probes with an ops key elsewhere; slow items and items that need a run row are left out.
- ``run_checks`` runs them inline: no run row, no bot, cleanups ignored, dependencies within the
  set respected, at most 8 at a time, each capped at 20 seconds, reasons masked.
- ``POST /api/v1/onboarding/env-checks`` and ``POST /api/v1/onboarding/capability-checks/{name}``
  are global-super-admin only.
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.onboarding.domain.services import env_checks
from bisheng.selfcheck.domain.registry import CheckSpec, Outcome

SUPER = SimpleNamespace(user_id=1, user_name="admin", tenant_id=1, is_global_super=True)
NORMAL = SimpleNamespace(user_id=7, user_name="alice", tenant_id=1, is_global_super=False)
INFRA = env_checks.INFRA_DOMAIN


def _item(id, domain=INFRA, level="必备", tier="probe", est=2, ops_key=None):
    return {"id": id, "title": f"{id} title", "domain": domain, "level": level, "tier": tier,
            "est_seconds": est, "ops_key": ops_key, "fix_hint": f"{id} hint"}  # fmt: skip


def _spec(id, fn, needs=(), timeout=30):
    return CheckSpec(id, "probe", "必备", None, tuple(needs), timeout, fn)


def test_selection_rules():
    items = {
        i["id"]: i
        for i in [
            _item("INF-A"),
            _item("INF-SLOW", est=25),
            _item("INF-SMOKE", tier="smoke"),
            _item("INF-OPT", level="可选"),
            _item("IAM-X", domain="账号", ops_key="platform_auth.public_origin"),
            _item("IAM-Y", domain="账号"),
            _item("INF-UNREG"),
            _item("OPN-001", domain="开放", ops_key="credit_billing.enabled"),
        ]
    }
    registered = {"INF-A", "INF-SLOW", "INF-SMOKE", "INF-OPT", "IAM-X", "IAM-Y", "OPN-001"}
    assert env_checks.select_env_items(items, registered) == ["INF-A", "IAM-X"]


def test_selection_on_the_real_checklist():
    from bisheng.selfcheck.domain import checklist, registry

    registry.load_all()
    selected = env_checks.select_env_items(checklist.items(), {spec.id for spec in registry.all_checks()})
    assert selected == [
        "INF-001", "INF-002", "INF-003", "INF-004", "INF-005", "INF-006", "INF-009", "INF-010", "INF-011",
        "INF-012", "INF-013", "INF-014", "INF-023", "INF-025", "INF-026", "INF-030", "INF-044", "IAM-005",
        "OPN-002",
    ]  # fmt: skip


async def test_dependencies_timeouts_errors_and_masking():
    seen = {}

    async def ok(ctx):
        seen["bot"] = ctx.bot
        ctx.register_cleanup("kind", "ref", lambda: None)  # ignored, never raises

    async def broken(ctx):
        return Outcome("fail", "连接失败 password=hunter2")

    async def slow(ctx):
        await asyncio.sleep(5)

    def raises(ctx):
        raise RuntimeError("boom")

    specs = {
        "A": _spec("A", ok),
        "B": _spec("B", broken),
        "C": _spec("C", ok, needs=("B",)),
        "D": _spec("D", ok, needs=("NOT-IN-SET", "A")),
        "E": _spec("E", slow, timeout=0.05),
        "F": _spec("F", raises),
    }
    items = {key: _item(key) for key in specs}
    results = {row["id"]: row for row in await env_checks.run_checks(list(specs), specs=specs, items=items)}

    assert list(results) == list(specs)
    assert seen["bot"] is None
    assert results["A"]["status"] == "pass"
    assert results["B"]["status"] == "fail"
    assert "hunter2" not in results["B"]["reason"]
    # The skip reason names the dependency that failed (wording owned by run_executor.blocked_by).
    assert results["C"]["status"] == "skip" and "B" in results["C"]["reason"]
    assert results["D"]["status"] == "pass"
    assert results["E"]["status"] == "fail" and "超时" in results["E"]["reason"]
    assert results["F"]["status"] == "fail" and "boom" in results["F"]["reason"]
    assert results["A"]["title"] == "A title"
    assert results["B"]["fix_hint"] == "B hint"
    assert set(results["A"]) == {"id", "title", "status", "reason", "fix_hint", "ops_key"}


async def test_per_item_timeout_is_capped(monkeypatch):
    monkeypatch.setattr(env_checks, "MAX_SECONDS", 0.05)

    async def slow(ctx):
        await asyncio.sleep(5)

    specs = {"S": _spec("S", slow, timeout=60)}
    [row] = await env_checks.run_checks(["S"], specs=specs, items={"S": _item("S")})
    assert row["status"] == "fail"


async def test_at_most_eight_at_once():
    running, peak = 0, 0

    async def probe(ctx):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.02)
        running -= 1

    specs = {f"P{i}": _spec(f"P{i}", probe) for i in range(20)}
    await env_checks.run_checks(list(specs), specs=specs, items={key: _item(key) for key in specs})
    assert peak == env_checks.CONCURRENCY == 8


# ---- HTTP ------------------------------------------------------------------------


def _client(user) -> TestClient:
    from bisheng.main import _EXCEPTION_HANDLERS
    from bisheng.onboarding.api.router import router

    app = FastAPI(exception_handlers=_EXCEPTION_HANDLERS)
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    return TestClient(app)


@pytest.fixture
def ran(monkeypatch):
    from bisheng.onboarding.api.endpoints import onboarding

    calls = []

    async def fake_run(ids, **_):
        calls.append(list(ids))
        return [{"id": i, "status": "pass"} for i in ids]

    monkeypatch.setattr(onboarding.env_checks, "run_checks", fake_run)
    monkeypatch.setattr(onboarding.env_checks, "env_item_ids", lambda: ["INF-004", "IAM-005"])
    return calls


def test_env_checks_endpoint(ran):
    body = _client(SUPER).post("/api/v1/onboarding/env-checks").json()
    assert body["status_code"] == 200
    assert [row["id"] for row in body["data"]] == ["INF-004", "IAM-005"]


@pytest.mark.parametrize("name, ids", [("office", ["INF-036"]), ("information", ["WS-006"])])
def test_capability_checks_endpoint(ran, name, ids):
    body = _client(SUPER).post(f"/api/v1/onboarding/capability-checks/{name}").json()
    assert body["status_code"] == 200
    assert ran == [ids]


def test_unknown_capability_is_rejected(ran):
    assert _client(SUPER).post("/api/v1/onboarding/capability-checks/anything").json()["status_code"] == 422
    assert ran == []


@pytest.mark.parametrize("path", ["/api/v1/onboarding/env-checks", "/api/v1/onboarding/capability-checks/office"])
def test_only_the_global_super_admin_runs_checks(ran, path):
    assert _client(NORMAL).post(path).json()["status_code"] == 28202
    assert ran == []
