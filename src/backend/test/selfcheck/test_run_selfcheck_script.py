"""Exit codes of scripts/run_selfcheck.py, which the release pipeline branches on."""

from types import SimpleNamespace

import pytest

from bisheng.common.errcode.selfcheck import SelfcheckRunInProgressError
from bisheng.common.errcode.user import UserForbiddenError
from bisheng.core.context import manager
from bisheng.selfcheck.domain.services import bot_account
from bisheng.selfcheck.domain.services.run_service import SelfcheckRunService
from bisheng.user.domain.models.user_role import UserRoleDao
from scripts import run_selfcheck


def entry(item_id, status):
    return {
        "id": item_id,
        "name": f"name {item_id}",
        "status": status,
        "reason": "why",
        "fix_hint": "how",
        "cases": ["E2E-001"],
    }


@pytest.fixture
def world(monkeypatch):
    """A deployment with a disabled, an ordinary and a super administrator, and one finished run."""
    state = SimpleNamespace(
        statuses=["running", "succeeded"],
        failures=[],
        others=[entry("A", "pass")],
        busy=0,
        starters=[],
        cancelled=[],
        clock=0.0,
    )

    async def nothing(*args, **kwargs):
        return None

    async def sleep(seconds):
        state.clock += seconds

    async def admins(role_ids):
        return [SimpleNamespace(user_id=i) for i in (3, 2, 1)]

    async def identity(user_id):
        if user_id == 1:
            raise UserForbiddenError()
        return SimpleNamespace(user_id=user_id, is_global_super=user_id == 3)

    async def start(user, groups, report_url):
        if state.busy:
            state.busy -= 1
            raise SelfcheckRunInProgressError()
        state.starters.append((user.user_id, groups))
        state.report_url = report_url
        return SimpleNamespace(id=9)

    async def get_run(run_id):
        status = state.statuses.pop(0) if len(state.statuses) > 1 else state.statuses[0]
        return {"status": status, "done": 1, "total": 2}

    async def get_report(run_id):
        return {
            "run": {"run_no": "n1"},
            "failures": state.failures,
            "domains": [{"domain": "d", "items": state.others}],
            "retained": [],
            "error": None,
        }

    async def cancel(run_id):
        state.cancelled.append(run_id)

    monkeypatch.setattr(run_selfcheck, "silence_logs", lambda: None)
    monkeypatch.setattr(manager, "initialize_app_context", nothing)
    monkeypatch.setattr(manager, "close_app_context", nothing)
    monkeypatch.setattr(run_selfcheck.asyncio, "sleep", sleep)
    monkeypatch.setattr(run_selfcheck, "time", SimpleNamespace(monotonic=lambda: state.clock))
    monkeypatch.setattr(UserRoleDao, "aget_roles_user", admins)
    monkeypatch.setattr(bot_account, "web_identity", identity)
    for name, fn in (("start", start), ("get_run", get_run), ("get_report", get_report), ("cancel", cancel)):
        monkeypatch.setattr(SelfcheckRunService, name, fn)
    return state


def launch(monkeypatch, *argv):
    monkeypatch.setattr("sys.argv", ["run_selfcheck.py", *argv])
    return run_selfcheck.main()


def test_all_passed_exits_0_and_skips_disabled_and_ordinary_admins(world, monkeypatch):
    assert launch(monkeypatch) == 0
    assert world.starters == [(3, [])]


@pytest.mark.parametrize("status", ["fail", "ops", "skip", "not_run"])
def test_an_item_that_did_not_pass_exits_1_unless_report_only(world, monkeypatch, capsys, status):
    world.others.append(entry("B", status))
    assert launch(monkeypatch) == 1
    assert "B name B" in capsys.readouterr().out
    assert launch(monkeypatch, "--report-only") == 0


def test_browser_items_are_listed_and_do_not_fail_the_run(world, monkeypatch, capsys):
    world.others.append(entry("B", "unchecked"))
    assert launch(monkeypatch) == 0
    assert "未检查 1 项" in capsys.readouterr().out


def test_waits_for_another_run(world, monkeypatch):
    world.busy = 3
    assert launch(monkeypatch) == 0


@pytest.mark.parametrize(
    "setup",
    [
        lambda w: setattr(w, "busy", 10_000),
        lambda w: setattr(w, "statuses", ["interrupted"]),
        lambda w: setattr(w, "statuses", ["running"]),
    ],
    ids=["busy", "interrupted", "timeout"],
)
def test_no_result_exits_2_even_with_report_only(world, monkeypatch, setup):
    setup(world)
    assert launch(monkeypatch, "--report-only") == 2
    assert world.cancelled == ([9] if world.statuses == ["running"] else [])


def test_no_super_administrator_exits_2(world, monkeypatch):
    async def none(role_ids):
        return []

    monkeypatch.setattr(UserRoleDao, "aget_roles_user", none)
    assert launch(monkeypatch) == 2


def test_prints_the_report_link_and_passes_the_address_to_the_message(world, monkeypatch, capsys):
    assert launch(monkeypatch, "--base-url", "http://h:3001/") == 0
    assert world.report_url == "http://h:3001"
    assert capsys.readouterr().out.rstrip().endswith("报告：http://h:3001/system-check?run=9")  # noqa: RUF001
