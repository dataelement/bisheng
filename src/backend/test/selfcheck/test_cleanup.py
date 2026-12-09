"""F001 decision 11 / AC-27..AC-29: the per-run cleanup registry."""

from types import SimpleNamespace

import pytest

from bisheng.selfcheck.domain.services import cleanup as mod
from bisheng.selfcheck.domain.services.cleanup import Cleanup


@pytest.fixture(autouse=True)
def _clean_registry(monkeypatch):
    monkeypatch.setattr(Cleanup, "_entries", {})
    monkeypatch.setattr(Cleanup, "_sweepers", {})


async def test_run_deletes_in_reverse_registration_order():
    calls = []

    def deleter(name):
        async def fn():
            calls.append(name)

        return fn

    for name in ("space", "file", "chat"):
        Cleanup.register(7, "knowledge", name, deleter(name))

    assert await Cleanup.run(7) == []
    assert calls == ["chat", "file", "space"]


async def test_failures_and_kept_data_become_retained_and_never_raise():
    calls = []

    async def broken():
        calls.append("broken")
        raise RuntimeError("storage offline")

    async def soft_deleted():
        calls.append("soft")
        return "服务账号只能软删除"

    async def gone():
        calls.append("gone")

    Cleanup.register(7, "workflow", "selfcheck_7_wf", gone)
    Cleanup.register(7, "service_account", "selfcheck_7", soft_deleted)
    Cleanup.register(7, "knowledge", "selfcheck_7_kb", broken)

    retained = await Cleanup.run(7)

    assert calls == ["broken", "soft", "gone"]
    assert retained[0]["kind"] == "knowledge"
    assert retained[0]["ref"] == "selfcheck_7_kb"
    assert "storage offline" in retained[0]["reason"]
    assert retained[1] == {"kind": "service_account", "ref": "selfcheck_7", "reason": "服务账号只能软删除"}
    assert len(retained) == 2


async def test_runs_are_isolated_and_entries_are_consumed():
    calls = []

    async def fn():
        calls.append(1)

    Cleanup.register(1, "k", "a", fn)
    Cleanup.register(2, "k", "b", fn)

    await Cleanup.run(1)
    assert calls == [1]
    assert await Cleanup.run(1) == []
    assert calls == [1]
    await Cleanup.run(2)
    assert calls == [1, 1]


async def test_sweep_stale_runs_every_sweeper_and_reports_failures():
    calls = []

    async def ok():
        calls.append("ok")
        return []

    async def bad():
        calls.append("bad")
        raise RuntimeError("es down")

    Cleanup.add_sweeper("workflow", ok)
    Cleanup.add_sweeper("knowledge", bad)

    retained = await Cleanup.sweep_stale()

    assert sorted(calls) == ["bad", "ok"]
    assert len(retained) == 1
    assert retained[0]["kind"] == "knowledge"
    assert retained[0]["ref"].startswith("selfcheck_")
    assert "es down" in retained[0]["reason"]


async def test_sweeper_may_report_its_own_retained_items():
    async def partial():
        return [{"kind": "knowledge", "ref": "selfcheck_3_kb", "reason": "文件仍在解析"}]

    Cleanup.add_sweeper("knowledge", partial)
    assert await Cleanup.sweep_stale() == [{"kind": "knowledge", "ref": "selfcheck_3_kb", "reason": "文件仍在解析"}]


async def test_prefix_is_selfcheck_plus_run_no(monkeypatch):
    async def aget(run_id):
        return SimpleNamespace(id=run_id, run_no="20261209-01")

    monkeypatch.setattr(mod.SelfcheckRunDao, "aget", aget)
    assert await Cleanup.prefix(5) == "selfcheck_20261209-01"
