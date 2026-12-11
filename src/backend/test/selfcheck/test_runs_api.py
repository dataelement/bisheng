"""Self-check run endpoints, Celery task and in-app message (F001 T013a, design §4.1, §6, §7).

Covers AC-04, AC-17..AC-20, AC-23, AC-32..AC-37. Runs and results use the real DAOs on SQLite;
Redis, the Celery dispatch, the audit writer, the inbox and user names are fakes.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import create_engine
from sqlmodel.ext.asyncio.session import AsyncSession
from starlette.testclient import TestClient

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.selfcheck.domain import checklist, registry
from bisheng.selfcheck.domain.models import result as result_mod
from bisheng.selfcheck.domain.models import run as run_mod
from bisheng.selfcheck.domain.models.result import SelfcheckResult, SelfcheckResultDao
from bisheng.selfcheck.domain.models.run import SelfcheckRun, SelfcheckRunDao
from bisheng.selfcheck.domain.registry import CheckSpec
from bisheng.selfcheck.domain.services import browser_probe, run_service
from bisheng.selfcheck.domain.services.cleanup import Cleanup
from bisheng.selfcheck.domain.services.run_executor import RunExecutor

SUPER = SimpleNamespace(user_id=1, user_name="admin", tenant_id=1, is_global_super=True)
CHILD_ADMIN = SimpleNamespace(user_id=55, user_name="child_admin", tenant_id=5, is_global_super=False)
NORMAL = SimpleNamespace(user_id=7, user_name="alice", tenant_id=1, is_global_super=False)

DOCS_CHECKLIST = Path(__file__).resolve().parents[4] / "docs" / "deploy-checklist" / "v3.2.0" / "checks.json"
# Registered fakes: two required checks and one check of the optional "pro" group.
REQUIRED_PROBE = "INF-001"
REQUIRED_SMOKE = next(i for i in checklist.items().values() if i["level"] == "必备" and i["tier"] == "smoke")["id"]
PRO_ITEM = next(i for i in checklist.items().values() if i["group"] == "pro" and i["tier"] in ("probe", "smoke"))["id"]
REQUIRED_BROWSER = sorted(
    i["id"] for i in checklist.items().values() if i["level"] == "必备" and i["tier"] == "browser"
)
REQUIRED_OPS = [i["id"] for i in checklist.items().values() if i["level"] == "必备" and i["tier"] == "ops"]
SECRET = "sk-abcdef1234567890XYZ"


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "selfcheck.db"
    engine = create_engine(f"sqlite:///{path}")
    SelfcheckRun.__table__.create(engine)
    SelfcheckResult.__table__.create(engine)
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")

    @asynccontextmanager
    async def async_session():
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(run_mod, "get_async_db_session", async_session)
    monkeypatch.setattr(result_mod, "get_async_db_session", async_session)
    yield
    engine.dispose()


class FakeRedis:
    def __init__(self):
        self.store = {}

    async def asetNx(self, key, value, expiration=3600):
        await asyncio.sleep(0)  # let a concurrent caller interleave
        if key in self.store:
            return False
        self.store[key] = value
        return True

    async def adelete(self, key):
        self.store.pop(key, None)


@pytest.fixture
def fakes(db, monkeypatch):
    calls = SimpleNamespace(dispatched=[], audits=[], inbox=[], cancelled=[], redis=FakeRedis())
    specs = {
        cid: CheckSpec(cid, checklist.items()[cid]["tier"], "必备", None, (), 5, lambda ctx: None)
        for cid in (REQUIRED_PROBE, REQUIRED_SMOKE, PRO_ITEM)
    }
    monkeypatch.setattr(registry, "_REGISTRY", specs)
    monkeypatch.setattr(registry, "load_all", lambda: None)

    async def redis():
        return calls.redis

    async def cancel(run_id):
        calls.cancelled.append(run_id)

    async def send_inbox(user_id, text):
        calls.inbox.append((user_id, text))

    async def user_names(user_ids):
        return {1: "admin"}

    monkeypatch.setattr(run_service, "_redis", redis)
    monkeypatch.setattr(run_service, "_dispatch", lambda run_id, report_url: calls.dispatched.append(run_id))
    monkeypatch.setattr(run_service, "_audit", lambda **kw: calls.audits.append(kw))
    monkeypatch.setattr(run_service, "_send_inbox", send_inbox)
    monkeypatch.setattr(run_service, "_user_names", user_names)
    monkeypatch.setattr(RunExecutor, "request_cancel", staticmethod(cancel))
    calls.uploaded = []

    async def upload(run_no):
        calls.uploaded.append(run_no)
        return browser_probe.object_name(run_no)

    monkeypatch.setattr(browser_probe, "upload", upload)
    monkeypatch.setattr(
        browser_probe, "link", lambda run_no: _signed(f"/object/bisheng/selfcheck_{run_no}/p.txt?sig=1")
    )
    return calls


async def _signed(url):
    return url


def _client(user) -> TestClient:
    from bisheng.main import _EXCEPTION_HANDLERS
    from bisheng.selfcheck.api.router import router

    app = FastAPI(exception_handlers=_EXCEPTION_HANDLERS)
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    app.dependency_overrides[UserPayload.get_login_user_from_ws] = lambda: user
    return TestClient(app)


async def _finished_run(run_no="20261209000000ab01", status="succeeded", groups=(), summary=None, **times) -> int:
    items = [REQUIRED_PROBE, REQUIRED_SMOKE] + ([PRO_ITEM] if "pro" in groups else [])
    # A live run beats; without it the stale-heartbeat rule marks the run interrupted on read.
    times.setdefault("heartbeat_at", datetime.now())
    run = await SelfcheckRunDao.acreate(
        SelfcheckRun(
            run_no=run_no,
            started_by=1,
            status=status,
            scope={"required": True, "groups": list(groups), "items": items, "browser_items": REQUIRED_BROWSER},
            summary=summary or {"retained": [], "error": None},
            **times,
        )
    )
    return run.id


async def _add(run_id, item_id, status, reason=None, layer="probe"):
    await SelfcheckResultDao.aadd(
        SelfcheckResult(run_id=run_id, item_id=item_id, layer=layer, status=status, reason=reason)
    )


# ---- start / scope / lock --------------------------------------------------


def test_start_stores_the_scope_and_dispatches(fakes):
    body = _client(SUPER).post("/api/v1/selfcheck/runs", json={"groups": ["pro"]}).json()
    assert body["status_code"] == 200
    run_id = body["data"]["run_id"]
    assert fakes.dispatched == [run_id]

    run = asyncio.run(SelfcheckRunDao.aget(run_id))
    assert run.status == "running" and run.started_by == 1
    assert run.heartbeat_at is not None, "heartbeat set at creation, so a queued run is not judged stale"
    assert run.scope["required"] is True and run.scope["groups"] == ["pro"]
    # Only registered checks run; browser items come from the checklist; ops items never run.
    assert set(run.scope["items"]) == {REQUIRED_PROBE, REQUIRED_SMOKE, PRO_ITEM}
    assert run.scope["browser_items"] == REQUIRED_BROWSER
    assert not set(REQUIRED_OPS) & set(run.scope["items"] + run.scope["browser_items"])


def test_required_only_scope_leaves_optional_checks_out(fakes):
    run_id = _client(SUPER).post("/api/v1/selfcheck/runs", json={"groups": []}).json()["data"]["run_id"]
    assert PRO_ITEM not in asyncio.run(SelfcheckRunDao.aget(run_id)).scope["items"]


def test_unknown_group_is_rejected(fakes):
    body = _client(SUPER).post("/api/v1/selfcheck/runs", json={"groups": ["other"]}).json()
    assert body["status_code"] == 422
    assert fakes.dispatched == []


def test_second_start_while_running_gives_28201_with_the_running_run(fakes):
    client = _client(SUPER)
    first = client.post("/api/v1/selfcheck/runs", json={"groups": []}).json()["data"]["run_id"]
    second = client.post("/api/v1/selfcheck/runs", json={"groups": []}).json()
    assert second["status_code"] == 28201
    assert second["data"]["run_id"] == first, "the page jumps to the running run (AC-19)"
    assert fakes.dispatched == [first]


async def test_a_failed_dispatch_marks_the_run_failed_and_raises(fakes, monkeypatch):
    def broken(run_id, report_url):
        raise ConnectionError("broker down")

    monkeypatch.setattr(run_service, "_dispatch", broken)
    with pytest.raises(ConnectionError):
        await run_service.SelfcheckRunService.start(SUPER, [], "")

    (run,) = await SelfcheckRunDao.alist_recent()
    assert run.status == "failed" and run.finish_time is not None
    assert "broker down" in run.summary["error"]
    assert await SelfcheckRunDao.alist_running() == [], "a failed dispatch does not block the next run"


async def test_concurrent_starts_create_one_run(fakes):
    outcomes = await asyncio.gather(
        *(run_service.SelfcheckRunService.start(SUPER, [], "") for _ in range(3)), return_exceptions=True
    )
    runs = [o for o in outcomes if isinstance(o, SelfcheckRun)]
    assert len(runs) == 1
    assert all(getattr(o, "code", None) == 28201 for o in outcomes if o not in runs)
    assert len(await SelfcheckRunDao.alist_recent()) == 1
    assert fakes.redis.store == {}, "the start lock is released"


async def test_a_stale_running_run_does_not_block_a_new_one(fakes):
    stale = await SelfcheckRunDao.acreate(
        SelfcheckRun(run_no="old", started_by=1, heartbeat_at=datetime.now() - timedelta(minutes=6))
    )
    run = await run_service.SelfcheckRunService.start(SUPER, [], "")
    assert run.id != stale.id
    assert (await SelfcheckRunDao.aget(stale.id)).status == "interrupted"


async def test_creating_the_21st_run_deletes_the_oldest(fakes):
    ids = [await _finished_run(run_no=f"r{i:02d}") for i in range(20)]
    await _add(ids[0], REQUIRED_PROBE, "pass")
    await run_service.SelfcheckRunService.start(SUPER, [], "")

    kept = [run.id for run in await SelfcheckRunDao.alist_recent(limit=100)]
    assert len(kept) == 20 and ids[0] not in kept and ids[1] in kept
    assert await SelfcheckResultDao.alist_by_run(ids[0]) == []


def test_each_run_writes_one_audit_entry(fakes):
    client = _client(SUPER)
    client.post("/api/v1/selfcheck/runs", json={"groups": ["pro"]})
    client.post("/api/v1/selfcheck/runs", json={"groups": []})  # rejected: no second entry
    assert len(fakes.audits) == 1
    audit = fakes.audits[0]
    assert audit["event_type"] == "system_selfcheck"
    assert audit["operator_id"] == 1 and audit["object_name"].startswith("系统自检")


# ---- list / detail / cancel / browser results ------------------------------


async def test_run_detail_shows_progress_and_problems(fakes):
    run_id = await _finished_run(status="running")
    await SelfcheckRunDao.aupdate_fields(run_id, summary={"running": [REQUIRED_SMOKE]})
    await _add(run_id, REQUIRED_PROBE, "fail", f"connect refused, api_key={SECRET}")

    data = _client(SUPER).get(f"/api/v1/selfcheck/runs/{run_id}").json()["data"]
    assert data["status"] == "running"
    assert (data["done"], data["total"]) == (1, 2 + len(REQUIRED_BROWSER))
    assert [i["id"] for i in data["running"]] == [REQUIRED_SMOKE]
    assert [p["id"] for p in data["problems"]] == [REQUIRED_PROBE]
    assert SECRET not in json.dumps(data)
    statuses = {i["id"]: i["status"] for i in data["items"]}
    assert statuses[REQUIRED_PROBE] == "fail" and statuses[REQUIRED_SMOKE] == "running"
    assert all(statuses[b] == "pending" for b in REQUIRED_BROWSER)
    assert [b["id"] for b in data["browser_items"] if not b["done"]] == REQUIRED_BROWSER


async def test_run_detail_shows_a_dead_run_as_interrupted(fakes):
    """The worker died: the page must stop showing the run as running (same rule as the list)."""
    run_id = await _finished_run(status="running", heartbeat_at=datetime.now() - timedelta(minutes=6))

    data = _client(SUPER).get(f"/api/v1/selfcheck/runs/{run_id}").json()["data"]

    assert data["status"] == "interrupted" and data["finish_time"] is not None
    assert data["running"] == [] and data["browser_probe"]["object_url"] is None


async def test_cancelling_a_dead_run_reports_it_interrupted(fakes):
    run_id = await _finished_run(status="running", heartbeat_at=datetime.now() - timedelta(minutes=6))

    data = _client(SUPER).post(f"/api/v1/selfcheck/runs/{run_id}/cancel").json()["data"]

    assert data["status"] == "interrupted"
    assert fakes.cancelled == [], "no worker is left to ask"


async def test_run_detail_gives_the_page_a_download_link_while_running(fakes):
    run_id = await _finished_run(run_no="20261210000000ab02", status="running")
    probe = _client(SUPER).get(f"/api/v1/selfcheck/runs/{run_id}").json()["data"]["browser_probe"]
    assert probe == {
        "object_url": "/object/bisheng/selfcheck_20261210000000ab02/p.txt?sig=1",
        "object_size": len(browser_probe.CONTENT),
    }
    await SelfcheckRunDao.aupdate_fields(run_id, status="succeeded")
    done = _client(SUPER).get(f"/api/v1/selfcheck/runs/{run_id}").json()["data"]["browser_probe"]
    assert done["object_url"] is None, "the object is deleted when the run ends"


def test_start_stores_how_the_admins_request_reached_the_entrance(fakes):
    client = _client(SUPER)
    run_id = client.post("/api/v1/selfcheck/runs", json={"groups": []}, headers={"origin": "http://testserver"}).json()[
        "data"
    ]["run_id"]
    entry = asyncio.run(SelfcheckRunDao.aget(run_id)).scope["entry"]
    assert entry["origin"] == "http://testserver"
    assert set(entry) == {"origin", "public_origin", "origin_allowed", "error"}


def test_missing_run_gives_28204(fakes):
    assert _client(SUPER).get("/api/v1/selfcheck/runs/999").json()["status_code"] == 28204
    assert _client(SUPER).get("/api/v1/selfcheck/runs/999/report").json()["status_code"] == 28204


async def test_cancel_asks_the_worker_to_stop(fakes):
    run_id = await _finished_run(status="running")
    body = _client(SUPER).post(f"/api/v1/selfcheck/runs/{run_id}/cancel").json()
    assert body["status_code"] == 200 and fakes.cancelled == [run_id]

    done = await _finished_run(run_no="done")
    assert _client(SUPER).post(f"/api/v1/selfcheck/runs/{done}/cancel").json()["data"]["status"] == "succeeded"
    assert fakes.cancelled == [run_id], "a finished run is not cancelled again"


async def test_browser_results_are_accepted_once_and_only_while_running(fakes):
    run_id = await _finished_run(status="running")
    client = _client(SUPER)
    post = lambda item, status="pass": client.post(  # noqa: E731
        f"/api/v1/selfcheck/runs/{run_id}/browser-results", json={"item_id": item, "status": status}
    ).json()
    assert post(REQUIRED_BROWSER[0])["data"]["accepted"] is True
    assert post(REQUIRED_BROWSER[0], "fail")["data"]["accepted"] is False
    assert post(REQUIRED_PROBE)["data"]["accepted"] is False, "not a browser item of this run"
    await SelfcheckRunDao.aupdate_fields(run_id, status="succeeded")
    assert post(REQUIRED_BROWSER[1])["data"]["accepted"] is False


async def test_list_returns_recent_runs_newest_first(fakes):
    first = await _finished_run(run_no="a")
    second = await _finished_run(run_no="b", groups=["pro"])
    data = _client(SUPER).get("/api/v1/selfcheck/runs").json()["data"]
    assert [r["id"] for r in data] == [second, first]
    assert data[0]["scope"]["groups"] == [{"key": "pro", "name": "商业版"}]
    assert data[0]["started_by"] == {"user_id": 1, "user_name": "admin"}


# ---- report ----------------------------------------------------------------


async def test_report_lists_scope_counts_and_failures_first(fakes):
    start = datetime(2026, 12, 9, 10, 0, 0)
    run_id = await _finished_run(
        groups=["pro"],
        create_time=start,
        finish_time=start + timedelta(minutes=3),
        summary={
            "retained": [{"kind": "user", "ref": "selfcheck_bot", "reason": "已停用"}],
            "error": None,
        },
    )
    await _add(run_id, PRO_ITEM, "fail", "optional failed")
    await _add(run_id, REQUIRED_SMOKE, "pass")
    await _add(run_id, REQUIRED_PROBE, "ops", "redis unreachable")
    await _add(run_id, REQUIRED_BROWSER[0], "pass", layer="browser")
    # A browser post that raced the run end leaves a second row; the real result wins.
    await _add(run_id, REQUIRED_BROWSER[1], "unchecked", "检查期间没有打开自检页面", layer="browser")
    await _add(run_id, REQUIRED_BROWSER[1], "pass", layer="browser")
    for browser_id in REQUIRED_BROWSER[2:]:
        await _add(run_id, browser_id, "unchecked", "检查期间没有打开自检页面", layer="browser")

    report = _client(SUPER).get(f"/api/v1/selfcheck/runs/{run_id}/report").json()["data"]
    run = report["run"]
    assert run["status"] == "succeeded"
    assert run["scope"] == {"required": True, "groups": [{"key": "pro", "name": "商业版"}]}
    assert run["started_by"] == {"user_id": 1, "user_name": "admin"}
    assert run["create_time"].startswith("2026-12-09T10:00") and run["finish_time"].startswith("2026-12-09T10:03")

    unchecked = len(REQUIRED_BROWSER) - 2
    assert report["counts"] == {
        "pass": 3,
        "fail": 1,
        "ops": 1,
        "skip": 0,
        "disabled": 0,
        "unchecked": unchecked,
        "not_run": 0,
    }
    # Required failures first, then optional ones (AC-33).
    assert [f["id"] for f in report["failures"]] == [REQUIRED_PROBE, PRO_ITEM]
    failure = report["failures"][0]
    item = checklist.items()[REQUIRED_PROBE]
    assert failure["name"] == item["title"] and failure["fix_hint"] == item["fix_hint"]
    assert failure["needs_ops"] is True and failure["cases"] == item["cases"]
    # The rest is grouped by domain, each item once.
    rest = [i["id"] for d in report["domains"] for i in d["items"]]
    assert sorted(rest) == sorted([REQUIRED_SMOKE, *REQUIRED_BROWSER])
    assert all(d["domain"] for d in report["domains"])
    # Ops-only items are listed with how to check them by hand (AC-35).
    expected_manual = [i["id"] for i in checklist.in_scope(["pro"]) if i["tier"] == "ops"]
    assert set(REQUIRED_OPS) < set(expected_manual)
    assert [m["id"] for m in report["manual_checks"]] == expected_manual
    assert report["retained"] == [{"kind": "user", "ref": "selfcheck_bot", "reason": "已停用"}]
    # AC-46: no check-method wording reaches the page.
    text = json.dumps(report, ensure_ascii=False)
    assert '"tier"' not in text and '"layer"' not in text


async def test_copy_for_ops_lists_ops_failures_with_key_and_hint(fakes):
    run_id = await _finished_run()
    ops_item = next(i for i in checklist.items().values() if i["ops_key"] and i["tier"] != "ops")
    await _add(run_id, REQUIRED_PROBE, "ops", "redis unreachable")
    await _add(run_id, ops_item["id"], "fail", "x")
    await _add(run_id, REQUIRED_SMOKE, "fail", "admin can fix this")

    text = _client(SUPER).get(f"/api/v1/selfcheck/runs/{run_id}/report").json()["data"]["ops_text"]
    assert REQUIRED_PROBE in text and checklist.items()[REQUIRED_PROBE]["fix_hint"] in text
    assert ops_item["id"] in text and ops_item["ops_key"] in text and ops_item["fix_hint"] in text
    assert REQUIRED_SMOKE not in text or checklist.items()[REQUIRED_SMOKE]["ops_key"]


async def test_failed_page_check_links_its_screenshot(fakes, monkeypatch):
    # AC-43: the failure detail carries the screenshot; other rows carry none.
    run_id = await _finished_run()
    await SelfcheckResultDao.aadd(
        SelfcheckResult(
            run_id=run_id,
            item_id=REQUIRED_SMOKE,
            layer="ui",
            status="fail",
            reason="没有回答",
            failed_step="等待回答",
            screenshot_key="selfcheck_20261209000000ab01/ui/x.png",
        )
    )
    await _add(run_id, REQUIRED_PROBE, "pass")

    async def link(key):
        return f"/tmp-bucket/{key}?sig" if key else None

    monkeypatch.setattr(run_service, "_screenshot_url", link)
    report = _client(SUPER).get(f"/api/v1/selfcheck/runs/{run_id}/report").json()["data"]
    failure = next(e for e in report["failures"] if e["id"] == REQUIRED_SMOKE)
    assert failure["screenshot_url"] == "/tmp-bucket/selfcheck_20261209000000ab01/ui/x.png?sig"
    assert failure["failed_step"] == "等待回答"
    passed = next(e for d in report["domains"] for e in d["items"] if e["id"] == REQUIRED_PROBE)
    assert passed["screenshot_url"] is None


@pytest.mark.parametrize(
    "secret_text, secret",
    [
        (f"llm call failed: api_key={SECRET}", SECRET),
        ('{"password": "Hunter2!x"}', "Hunter2!x"),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl", "eyJhbGciOiJIUzI1NiJ9"),
        ("cannot connect mysql+pymysql://root:Pa55word@db:3306/bisheng", "Pa55word"),
        ("token: abcdefghijklmnop", "abcdefghijklmnop"),
        ("secret_key=minio-secret-123", "minio-secret-123"),
    ],
)
async def test_credentials_are_masked_in_report_and_message(fakes, secret_text, secret):
    run_id = await _finished_run(
        status="failed",
        summary={"retained": [{"kind": "x", "ref": "y", "reason": secret_text}], "error": secret_text},
    )
    await _add(run_id, REQUIRED_PROBE, "fail", secret_text)
    report = _client(SUPER).get(f"/api/v1/selfcheck/runs/{run_id}/report").json()["data"]
    assert secret not in json.dumps(report, ensure_ascii=False)
    assert "***" in report["failures"][0]["reason"]

    await run_service.SelfcheckRunService.notify_finished(run_id, "https://bisheng.example.com")
    assert fakes.inbox and secret not in fakes.inbox[-1][1]


# ---- worker side -------------------------------------------------------------


async def test_finished_run_sends_one_inbox_message_to_the_starter(fakes):
    run_id = await _finished_run()
    await _add(run_id, REQUIRED_PROBE, "pass")
    await _add(run_id, REQUIRED_SMOKE, "fail", "x")
    await _add(run_id, REQUIRED_BROWSER[0], "unchecked", "检查期间没有打开自检页面", layer="browser")

    await run_service.SelfcheckRunService.notify_finished(run_id, "https://bisheng.example.com")
    assert len(fakes.inbox) == 1
    user_id, text = fakes.inbox[0]
    assert user_id == 1
    assert "通过 1 项" in text and "失败 1 项" in text and "跳过 0 项" in text and "未检查 1 项" in text
    assert f"https://bisheng.example.com/system-check?run={run_id}" in text


async def test_execute_runs_the_stored_scope_and_then_notifies(fakes, monkeypatch):
    run_id = await _finished_run(status="running")
    seen = {}

    async def fake_run(self, rid, item_ids, browser_items):
        seen.update(rid=rid, items=list(item_ids), browser=list(browser_items), tenant=get_current_tenant_id())
        await SelfcheckRunDao.aupdate_fields(rid, status="succeeded", finish_time=datetime.now())
        return {}

    monkeypatch.setattr(RunExecutor, "run", fake_run)
    registered = []
    monkeypatch.setattr(Cleanup, "register", lambda rid, kind, ref, fn: registered.append((rid, kind, ref)))
    await run_service.SelfcheckRunService.execute(run_id, "")
    assert seen["items"] == [REQUIRED_PROBE, REQUIRED_SMOKE] and seen["browser"] == REQUIRED_BROWSER
    assert len(fakes.inbox) == 1
    # The browser download object is uploaded before the checks and deleted by the run cleanup.
    assert fakes.uploaded == ["20261209000000ab01"]
    assert registered == [(run_id, "minio_object", "selfcheck_20261209000000ab01/browser_probe.txt")]


async def test_a_crashed_run_still_notifies(fakes, monkeypatch):
    run_id = await _finished_run(status="running")

    async def boom(self, *args):
        await SelfcheckRunDao.aupdate_fields(run_id, status="failed", summary={"error": "RuntimeError: x"})
        raise RuntimeError("x")

    monkeypatch.setattr(RunExecutor, "run", boom)
    with pytest.raises(RuntimeError):
        await run_service.SelfcheckRunService.execute(run_id, "")
    assert len(fakes.inbox) == 1 and "异常" in fakes.inbox[0][1]


def test_dispatch_puts_the_root_tenant_in_the_task_headers(monkeypatch):
    from bisheng.worker import selfcheck as worker

    sent = {}
    monkeypatch.setattr(worker.execute_selfcheck_run, "apply_async", lambda **kw: sent.update(kw))
    run_service._dispatch(5, "https://x")
    assert sent["args"] == [5, "https://x"]
    assert sent["queue"] == "celery" and sent["headers"] == {"tenant_id": 1}


def test_task_body_runs_in_the_root_tenant(monkeypatch):
    from bisheng.core.context.tenant import set_current_tenant_id
    from bisheng.worker import selfcheck as worker

    seen = {}

    async def execute(run_id, report_url):
        seen.update(run_id=run_id, tenant=get_current_tenant_id())

    monkeypatch.setattr(run_service.SelfcheckRunService, "execute", staticmethod(execute))
    token = set_current_tenant_id(5)  # a leaked child-tenant context must not reach the run
    try:
        worker.execute_selfcheck_run.run(7, "")
    finally:
        from bisheng.core.context.tenant import current_tenant_id

        current_tenant_id.reset(token)
    assert seen == {"run_id": 7, "tenant": 1}


# ---- groups / ws-ping / permissions -----------------------------------------


def test_groups_list_the_twelve_optional_groups(fakes, monkeypatch):
    seen = []

    async def detect_all(page_origin):
        seen.append(page_origin)
        return {g["key"]: {"state": "on" if g["key"] == "pro" else "off", "basis": "b"} for g in checklist.groups()}

    monkeypatch.setattr(run_service.groups, "detect_all", detect_all)
    client = _client(SUPER)
    data = client.get("/api/v1/selfcheck/groups", headers={"Referer": "https://ai.example.com/sys"}).json()["data"]
    assert seen == ["https://ai.example.com"]
    assert data["required"]["item_count"] > 0 and data["required"]["est_seconds"] > 0
    assert len(data["groups"]) == 12
    pro = next(g for g in data["groups"] if g["key"] == "pro")
    assert pro["name"] == "商业版" and pro["intro"]
    assert pro["item_count"] == len(pro["items"]) > 0
    rows = [checklist.items()[i["id"]] for i in pro["items"]]
    probes = sum(r["est_seconds"] for r in rows if r["tier"] == "probe")
    # Probes run 8 at a time; smoke and UI checks run one after another.
    assert pro["est_seconds"] == sum(r["est_seconds"] for r in rows if r["tier"] != "probe") + -(-probes // 8)
    assert pro["state"] == "on" and pro["basis"] == "b"
    text = json.dumps(data, ensure_ascii=False)
    assert '"tier"' not in text and "probe" not in text and "smoke" not in text


def test_items_are_named_by_their_admin_title(fakes):
    data = _client(SUPER).get("/api/v1/selfcheck/groups").json()["data"]
    item = data["required"]["items"][0]
    assert item["name"] == checklist.items()[item["id"]]["title"]


def test_an_item_without_a_title_falls_back_to_feature(monkeypatch):
    item = {**checklist.items()["INF-001"]}
    item.pop("title")
    monkeypatch.setattr(checklist, "items", lambda: {"INF-001": item})
    assert run_service._item_base("INF-001")["name"] == item["feature"]


def test_ws_ping_answers_pong(fakes):
    with _client(SUPER).websocket_connect("/api/v1/selfcheck/ws-ping") as ws:
        assert ws.receive_json() == {"type": "pong"}


@pytest.mark.parametrize("user", [CHILD_ADMIN, NORMAL], ids=["child_admin", "normal_user"])
@pytest.mark.parametrize(
    "method, path, payload",
    [
        ("post", "/api/v1/selfcheck/runs", {"groups": []}),
        ("get", "/api/v1/selfcheck/runs", None),
        ("get", "/api/v1/selfcheck/runs/1", None),
        ("get", "/api/v1/selfcheck/runs/1/report", None),
        ("post", "/api/v1/selfcheck/runs/1/cancel", None),
        ("post", "/api/v1/selfcheck/runs/1/browser-results", {"item_id": "INF-028", "status": "pass"}),
        ("get", "/api/v1/selfcheck/groups", None),
    ],
)
def test_only_the_global_super_admin_passes(fakes, user, method, path, payload):
    kwargs = {"json": payload} if payload is not None else {}
    body = getattr(_client(user), method)(path, **kwargs).json()
    assert body["status_code"] == 28202
    assert fakes.dispatched == [] and fakes.cancelled == []


def test_ws_ping_rejects_other_users(fakes):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect), _client(NORMAL).websocket_connect("/api/v1/selfcheck/ws-ping") as ws:
        ws.receive_json()


def test_route_paths_do_not_contain_config():
    from bisheng.selfcheck.api.router import router

    assert all("config" not in route.path.lower() for route in router.routes)


def test_packaged_checklist_matches_the_docs_copy():
    assert checklist.CHECKLIST_PATH.read_bytes() == DOCS_CHECKLIST.read_bytes(), (
        "copy docs/deploy-checklist/v3.2.0/checks.json to src/backend/bisheng/selfcheck/checks.json"
    )
