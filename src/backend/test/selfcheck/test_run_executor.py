"""RunExecutor with fake checks (F001 T009, design §4.1, decisions 3, 6, 11).

Covers AC-17, AC-20, AC-21, AC-22, AC-23, AC-47. Runs and results go through the real
DAOs on SQLite; the bot account and the cleanup registry (T011b) are fakes.
"""

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import create_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.errcode.selfcheck import SelfcheckBotNameTakenError
from bisheng.selfcheck.domain.models import result as result_mod
from bisheng.selfcheck.domain.models import run as run_mod
from bisheng.selfcheck.domain.models.result import SelfcheckResult, SelfcheckResultDao
from bisheng.selfcheck.domain.models.run import SelfcheckRun, SelfcheckRunDao
from bisheng.selfcheck.domain.registry import CheckSpec, Outcome
from bisheng.selfcheck.domain.services.run_executor import BROWSER_UNCHECKED_REASON, RunExecutor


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


async def _new_run(run_no="20261209000000ab01", heartbeat_at=None) -> int:
    run = await SelfcheckRunDao.acreate(SelfcheckRun(run_no=run_no, started_by=1, heartbeat_at=heartbeat_at))
    return run.id


class FakeBot:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.calls = []

    def acquire(self, run_id):
        self.calls.append(("acquire", run_id))
        if self.error:
            raise self.error
        return "bot-user"

    def release(self, run_id):
        self.calls.append(("release", run_id))


class FakeCleanup:
    def __init__(self, calls: list | None = None):
        self.calls = calls if calls is not None else []
        self.registered = []

    def register(self, run_id, kind, ref, fn):
        self.calls.append(("register", ref))
        self.registered.append((run_id, kind, ref, fn))

    def run(self, run_id):
        self.calls.append(("run", run_id))
        return [{"kind": "user", "ref": "selfcheck_bot"}]

    def sweep_stale(self):
        self.calls.append(("sweep_stale",))


def _spec(check_id, fn, tier="probe", needs=(), timeout=5.0):
    return CheckSpec(id=check_id, tier=tier, level="必备", group=None, needs=tuple(needs), timeout=timeout, fn=fn)


def _executor(specs, bot=None, cleanup=None, cancelled=None, **kwargs):
    cancelled = cancelled if cancelled is not None else set()

    async def cancel_requested(run_id):
        return run_id in cancelled

    return RunExecutor(
        bot or FakeBot(),
        cleanup or FakeCleanup(),
        checks={spec.id: spec for spec in specs},
        cancel_requested=cancel_requested,
        **kwargs,
    )


async def _results(run_id) -> dict[str, SelfcheckResult]:
    rows = await SelfcheckResultDao.alist_by_run(run_id)
    assert len(rows) == len({row.item_id for row in rows}), "one result row per item"
    return {row.item_id: row for row in rows}


def _ok(order=None, name=None):
    def fn(ctx):
        if order is not None:
            order.append(name)

    return fn


def _fail(ctx):
    raise RuntimeError("connection refused")


async def test_dependency_failure_skips_dependents_with_the_failed_id(db):
    order = []
    specs = [
        _spec("A", _fail),
        _spec("B", _ok(order, "B"), needs=["A"]),
        _spec("C", _ok(order, "C"), tier="smoke", needs=["B"]),
        _spec("D", _ok(order, "D"), tier="smoke", needs=["NOT-IN-RUN"]),
        _spec("E", _ok(order, "E"), needs=["D"]),
    ]
    run_id = await _new_run()
    summary = await _executor(specs).run(run_id, ["A", "B", "C", "D", "E"])

    results = await _results(run_id)
    assert results["A"].status == "fail" and "connection refused" in results["A"].reason
    assert (results["B"].status, results["B"].reason) == ("skip", "它依赖的检查「A」没有通过，这一项跳过")  # noqa: RUF001
    # A skipped prerequisite passes on its root cause.
    assert (results["C"].status, results["C"].reason) == ("skip", "它依赖的检查「A」没有通过，这一项跳过")  # noqa: RUF001
    assert results["D"].status == results["E"].status == "pass"
    assert order == ["D", "E"], "a probe that needs a smoke waits for it"
    assert results["C"].layer == "api" and results["A"].layer == "probe"
    assert summary["counts"]["fail"] == 1 and summary["counts"]["skip"] == 2 and summary["counts"]["pass"] == 2
    assert (await SelfcheckRunDao.aget(run_id)).status == "succeeded"


async def test_a_check_may_skip_itself_and_its_dependents_follow(db):
    # A ui check that would sign the admin out reports skip, not fail (F001 T023b).
    def skipped(ctx):
        return Outcome("skip", "只能在一处登录")

    specs = [_spec("U", skipped, tier="ui"), _spec("V", _ok(), tier="ui", needs=["U"])]
    run_id = await _new_run()
    await _executor(specs).run(run_id, ["U", "V"])
    results = await _results(run_id)
    assert (results["U"].status, results["U"].reason) == ("skip", "只能在一处登录")
    assert (results["V"].status, results["V"].reason) == ("skip", "只能在一处登录")


async def test_disabled_items_are_not_failures(db):
    specs = [
        _spec("OPT-1", lambda ctx: Outcome(status="disabled", reason="联网搜索未配置")),
        _spec("OPT-2", _ok(), tier="smoke", needs=["OPT-1"]),
    ]
    run_id = await _new_run()
    summary = await _executor(specs).run(run_id, ["OPT-1", "OPT-2"])

    results = await _results(run_id)
    assert (results["OPT-1"].status, results["OPT-1"].reason) == ("disabled", "联网搜索未配置")
    assert (results["OPT-2"].status, results["OPT-2"].reason) == (
        "disabled",
        "它依赖的检查「OPT-1」未启用，这一项也不检查",  # noqa: RUF001
    )
    assert summary["counts"]["fail"] == 0 and summary["counts"]["disabled"] == 2


async def test_probes_run_eight_at_a_time_smokes_serially_and_ui_last(db):
    active = {"probe": 0, "smoke": 0, "ui": 0}
    peak = {"probe": 0, "smoke": 0, "ui": 0}
    events = []
    eight_running = asyncio.Event()

    def tracked(tier):
        async def fn(ctx):
            active[tier] += 1
            peak[tier] = max(peak[tier], active[tier])
            events.append(("start", tier, dict(active)))
            if peak["probe"] == 8:
                eight_running.set()
            if tier == "probe":
                # Hold the first batch until 8 overlap; SQLite writes can delay starts on a busy machine.
                await asyncio.wait_for(eight_running.wait(), timeout=2)
            await asyncio.sleep(0.02)
            active[tier] -= 1

        return fn

    specs = (
        [_spec(f"P{i}", tracked("probe")) for i in range(12)]
        + [_spec(f"S{i}", tracked("smoke"), tier="smoke") for i in range(3)]
        + [_spec(f"U{i}", tracked("ui"), tier="ui") for i in range(2)]
    )
    run_id = await _new_run()
    ids = ["U0", "S0", "P0", "U1"] + [spec.id for spec in specs if spec.id not in {"U0", "S0", "P0", "U1"}]
    await _executor(specs).run(run_id, ids)

    assert peak == {"probe": 8, "smoke": 1, "ui": 1}
    ui_starts = [snapshot for kind, tier, snapshot in events if tier == "ui"]
    assert all(snapshot["probe"] == 0 and snapshot["smoke"] == 0 for snapshot in ui_starts)
    first_ui = next(i for i, event in enumerate(events) if event[1] == "ui")
    assert all(event[1] == "ui" for event in events[first_ui:]), "ui checks run after every probe and smoke"


async def test_item_timeout_fails_that_item_and_the_run_continues(db):
    async def hang(ctx):
        await asyncio.sleep(10)

    specs = [_spec("SLOW", hang, timeout=0.05), _spec("NEXT", _ok(), tier="smoke")]
    run_id = await _new_run()
    await _executor(specs).run(run_id, ["SLOW", "NEXT"])

    results = await _results(run_id)
    assert results["SLOW"].status == "fail" and "超时" in results["SLOW"].reason
    assert results["NEXT"].status == "pass"


async def test_cancel_stops_items_not_yet_started(db):
    cancelled = set()
    bot, cleanup = FakeBot(), FakeCleanup()
    run_id = await _new_run()

    def cancel_now(ctx):
        cancelled.add(ctx.run_id)

    specs = [
        _spec("S1", _ok(), tier="smoke"),
        _spec("S2", cancel_now, tier="smoke"),
        _spec("S3", _ok(), tier="smoke"),
        _spec("U1", _ok(), tier="ui"),
    ]
    summary = await _executor(specs, bot=bot, cleanup=cleanup, cancelled=cancelled).run(
        run_id, ["S1", "S2", "S3", "U1"]
    )

    results = await _results(run_id)
    assert results["S1"].status == results["S2"].status == "pass", "a started item finishes"
    assert results["S3"].status == results["U1"].status == "not_run"
    assert summary["counts"]["not_run"] == 2
    run = await SelfcheckRunDao.aget(run_id)
    assert run.status == "cancelled" and run.finish_time is not None
    assert ("run", run_id) in cleanup.calls and bot.calls[-1] == ("release", run_id)


async def test_stale_running_run_is_interrupted_and_its_data_swept(db):
    now = datetime.now()
    stale = await _new_run("old-1", heartbeat_at=now - timedelta(minutes=6))
    alive = await _new_run("old-2", heartbeat_at=now - timedelta(minutes=1))
    current = await _new_run("new")
    cleanup = FakeCleanup()

    await _executor([], cleanup=cleanup).run(current, [])

    assert (await SelfcheckRunDao.aget(stale)).status == "interrupted"
    assert (await SelfcheckRunDao.aget(stale)).finish_time is not None
    assert (await SelfcheckRunDao.aget(alive)).status == "running"
    assert cleanup.calls[0] == ("sweep_stale",)


async def test_sweep_stale_runs_is_callable_on_its_own(db):
    stale = await _new_run("old", heartbeat_at=datetime.now() - timedelta(minutes=10))
    assert await _executor([]).sweep_stale_runs() == [stale]
    assert await _executor([]).sweep_stale_runs() == []


async def test_lifecycle_order_and_cleanup_registration(db):
    calls = []
    bot, cleanup = FakeBot(), FakeCleanup(calls)
    bot.calls = calls

    def creates(ref):
        def fn(ctx):
            assert ctx.bot == "bot-user" and ctx.prefix == "selfcheck_20261209000000ab01"
            ctx.register_cleanup("knowledge", ref, lambda: None)

        return fn

    specs = [_spec(f"S{i}", creates(f"kb{i}"), tier="smoke") for i in range(3)]
    run_id = await _new_run()
    summary = await _executor(specs, bot=bot, cleanup=cleanup).run(run_id, ["S0", "S1", "S2"])

    # Cleanup.run undoes the registrations in reverse; the executor calls it once, after every check.
    assert calls == [
        ("sweep_stale",),
        ("acquire", run_id),
        ("register", "kb0"),
        ("register", "kb1"),
        ("register", "kb2"),
        ("run", run_id),
        ("release", run_id),
    ]
    assert [reg[:3] for reg in cleanup.registered] == [(run_id, "knowledge", f"kb{i}") for i in range(3)]
    assert summary["retained"] == [{"kind": "user", "ref": "selfcheck_bot"}]


async def test_bot_name_taken_skips_bot_checks_but_runs_probes(db):
    bot = FakeBot(error=SelfcheckBotNameTakenError())
    specs = [_spec("P", _ok()), _spec("S", _ok(), tier="smoke"), _spec("U", _ok(), tier="ui")]
    run_id = await _new_run()
    await _executor(specs, bot=bot).run(run_id, ["P", "S", "U"])

    results = await _results(run_id)
    assert results["P"].status == "pass"
    assert results["S"].status == results["U"].status == "skip"
    assert "28203" in results["S"].reason
    assert bot.calls[-1] == ("release", run_id)


async def test_heartbeat_is_written_while_checks_run(db):
    seen = []

    async def slow(ctx):
        await asyncio.sleep(0.05)
        seen.append((await SelfcheckRunDao.aget(ctx.run_id)).heartbeat_at)
        await asyncio.sleep(0.05)
        seen.append((await SelfcheckRunDao.aget(ctx.run_id)).heartbeat_at)

    run_id = await _new_run()
    await _executor([_spec("SLOW", slow)], heartbeat_interval=0.02).run(run_id, ["SLOW"])

    assert seen[0] is not None and seen[1] > seen[0]


async def test_the_heartbeat_ends_with_the_run_even_when_its_write_is_in_progress(db, monkeypatch):
    """Cancelling a write can surface as a driver error; the heartbeat then slept on and pytest never exited."""
    cleaned = asyncio.Event()
    update = SelfcheckRunDao.aupdate_fields

    async def slow_heartbeat_write(run_id, **fields):
        if "heartbeat_at" in fields:
            try:
                await cleaned.wait()
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                raise RuntimeError("driver error") from None
        return await update(run_id, **fields)

    class SignalsCleanup(FakeCleanup):
        async def run(self, run_id):
            cleaned.set()
            return []

    monkeypatch.setattr(SelfcheckRunDao, "aupdate_fields", slow_heartbeat_write)
    run_id = await _new_run()
    before = asyncio.all_tasks()
    await _executor([_spec("P", _ok())], cleanup=SignalsCleanup()).run(run_id, ["P"])
    await asyncio.sleep(0.1)

    assert asyncio.all_tasks() == before, "no heartbeat is left behind"


async def test_browser_results_missing_at_the_end_become_unchecked_and_late_posts_are_rejected(db):
    run_id = await _new_run()

    async def page_posts_one(ctx):
        assert await RunExecutor.record_browser_result(ctx.run_id, "INF-028", "pass")
        assert not await RunExecutor.record_browser_result(ctx.run_id, "INF-028", "fail"), "already recorded"

    summary = await _executor([_spec("P", page_posts_one)]).run(run_id, ["P"], browser_items=["INF-028", "INF-042"])

    results = await _results(run_id)
    assert (results["INF-028"].status, results["INF-028"].layer) == ("pass", "browser")
    assert (results["INF-042"].status, results["INF-042"].reason) == ("unchecked", BROWSER_UNCHECKED_REASON)
    assert summary["counts"]["unchecked"] == 1 and summary["counts"]["fail"] == 0
    assert not await RunExecutor.record_browser_result(run_id, "INF-042", "pass")
    assert (await _results(run_id))["INF-042"].status == "unchecked"


async def test_executor_error_marks_the_run_failed_and_still_releases_the_bot(db):
    class BrokenCleanup(FakeCleanup):
        def sweep_stale(self):
            raise RuntimeError("minio down")

    bot = FakeBot()
    run_id = await _new_run()
    with pytest.raises(RuntimeError):
        await _executor([], bot=bot, cleanup=BrokenCleanup()).run(run_id, [])

    run = await SelfcheckRunDao.aget(run_id)
    assert run.status == "failed" and "minio down" in run.summary["error"]
    assert bot.calls[-1] == ("release", run_id)


async def test_an_aborted_run_still_cleans_up_before_releasing_the_bot(db):
    """Data a check created is removed even when the run dies midway."""
    calls = []
    bot, cleanup = FakeBot(), FakeCleanup(calls)
    bot.calls = calls
    asked = []

    async def cancel_requested(run_id):
        asked.append(run_id)
        if len(asked) > 1:
            raise ConnectionError("redis gone")
        return False

    def creates(ctx):
        ctx.register_cleanup("knowledge", "kb0", lambda: None)

    executor = RunExecutor(
        bot, cleanup, checks={"S": _spec("S", creates, tier="smoke"), "T": _spec("T", _ok(), tier="smoke")}
    )
    executor._cancel_requested = cancel_requested
    run_id = await _new_run()
    with pytest.raises(ConnectionError):
        await executor.run(run_id, ["S", "T"])

    assert calls[-3:] == [("register", "kb0"), ("run", run_id), ("release", run_id)]
    run = await SelfcheckRunDao.aget(run_id)
    assert run.status == "failed" and "redis gone" in run.summary["error"]
    assert run.summary["retained"] == [{"kind": "user", "ref": "selfcheck_bot"}]


async def test_a_cleanup_error_does_not_hide_the_original_one(db):
    class BrokenCleanup(FakeCleanup):
        def sweep_stale(self):
            raise RuntimeError("minio down")

        def run(self, run_id):
            raise ValueError("cleanup broke too")

    bot = FakeBot()
    run_id = await _new_run()
    with pytest.raises(RuntimeError, match="minio down"):
        await _executor([], bot=bot, cleanup=BrokenCleanup()).run(run_id, [])

    run = await SelfcheckRunDao.aget(run_id)
    assert run.status == "failed" and "minio down" in run.summary["error"]
    assert bot.calls[-1] == ("release", run_id)


async def test_a_cleanup_error_after_a_clean_run_fails_the_run(db):
    class BrokenCleanup(FakeCleanup):
        def run(self, run_id):
            raise ValueError("cleanup broke")

    run_id = await _new_run()
    summary = await _executor([_spec("P", _ok())], cleanup=BrokenCleanup()).run(run_id, ["P"])

    assert (await SelfcheckRunDao.aget(run_id)).status == "failed"
    assert "cleanup broke" in summary["error"]


async def test_long_text_is_cut_to_fit_its_column(db):
    """A node list of a big cluster overflowed node VARCHAR(255): MySQL strict mode error 1406 ended the run."""
    nodes = ",".join(f"celery@worker-{i:03d}.bisheng.svc.cluster.local" for i in range(40))

    def many_nodes(ctx):
        return Outcome("fail", "x" * 30000, failed_step="步" * 300, screenshot_key="k" * 600, node=nodes)

    run_id = await _new_run()
    await _executor([_spec("N", many_nodes)]).run(run_id, ["N"])

    row = (await _results(run_id))["N"]
    assert len(row.node) <= 255 and row.node.endswith("…") and row.node.startswith("celery@worker-000")
    assert len(row.failed_step) <= 255 and row.failed_step.endswith("…")
    assert len(row.screenshot_key) <= 512 and len(row.reason) <= 20000
    assert (await SelfcheckRunDao.aget(run_id)).status == "succeeded"


async def test_short_text_is_stored_unchanged(db):
    def one_node(ctx):
        return Outcome("pass", "ok", node="celery@a")

    run_id = await _new_run()
    await _executor([_spec("N", one_node)]).run(run_id, ["N"])

    row = (await _results(run_id))["N"]
    assert (row.reason, row.node, row.failed_step) == ("ok", "celery@a", None)


def test_check_decorator_registers_and_rejects_duplicates(monkeypatch):
    from bisheng.selfcheck.domain import registry

    monkeypatch.setattr(registry, "_REGISTRY", {})

    @registry.check(id="MDL-003", tier="probe", level="必备", needs=["MDL-001"], timeout=10)
    def probe(ctx):
        return None

    spec = registry.get_check("MDL-003")
    assert (spec.tier, spec.needs, spec.timeout, spec.fn) == ("probe", ("MDL-001",), 10, probe)
    assert registry.all_checks() == [spec]
    with pytest.raises(ValueError):
        registry.check(id="MDL-003", tier="probe")(probe)
    with pytest.raises(ValueError):
        registry.check(id="INF-028", tier="browser")(probe)
