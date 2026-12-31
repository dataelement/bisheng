"""F006 T201: the single "opened" rule shared by every projection and the executor."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.core.context.tenant import current_tenant_id, set_current_tenant_id
from bisheng.tool.domain.services import user_availability
from bisheng.tool.domain.services.user_availability import (
    UserToolAvailabilityService,
    is_opened,
    switch_of,
    usage_mode_of,
)

DONE = "done"


@pytest.fixture
def tenant():
    token = set_current_tenant_id(2)
    yield 2
    current_tenant_id.reset(token)


@pytest.fixture
def migrated(monkeypatch):
    async def marker(tenant_id):
        return DONE

    monkeypatch.setattr(user_availability, "_aread_marker", marker)
    monkeypatch.setattr(user_availability, "_read_marker_sync", lambda tenant_id: DONE)


@pytest.mark.parametrize(
    "mode, explicit, expected",
    [
        ("auto", None, True),
        ("auto", True, True),
        ("auto", False, True),
        ("default", None, True),
        ("default", True, True),
        ("default", False, False),
        ("optional", None, False),
        ("optional", True, True),
        ("optional", False, False),
    ],
)
def test_is_opened_table(mode, explicit, expected):
    assert is_opened(mode, explicit) is expected


@pytest.mark.parametrize("mode", ["optional", "default", "auto"])
@pytest.mark.parametrize("explicit, expected", [(None, True), (True, True), (False, None)])
def test_before_backfill_no_record_is_on(mode, explicit, expected):
    # Legacy reading (C8): only a recorded "false" turns a non-auto item off.
    assert is_opened(mode, explicit, migrated=False) is (expected if expected is not None else mode == "auto")


@pytest.mark.parametrize(
    "row, mode",
    [
        (SimpleNamespace(default_checked=0, auto_enabled=0), "optional"),
        (SimpleNamespace(default_checked=1, auto_enabled=0), "default"),
        (SimpleNamespace(default_checked=0, auto_enabled=1), "auto"),
        (SimpleNamespace(default_checked=1, auto_enabled=1), "auto"),
        (SimpleNamespace(), "optional"),
    ],
)
def test_usage_mode_of(row, mode):
    assert usage_mode_of(row) == mode


def _service(states):
    repo = SimpleNamespace(
        explicit_states=AsyncMock(return_value=states),
        explicit_states_sync=lambda user_id: states,
        save=AsyncMock(),
    )
    return UserToolAvailabilityService(7, repo), repo


def _group(mode):
    return SimpleNamespace(
        id={"optional": 1, "default": 2, "auto": 3}[mode],
        default_checked=int(mode == "default"),
        auto_enabled=int(mode == "auto"),
    )


async def test_switching_modes_follows_the_records(tenant, migrated):
    """AC-23 / AC-24: changing the mode never rewrites user records."""
    group = SimpleNamespace(id=1, default_checked=0, auto_enabled=0)
    untouched = SimpleNamespace(id=10, type=1, is_preset=1)
    turned_on = SimpleNamespace(id=11, type=1, is_preset=1)
    turned_off = SimpleNamespace(id=12, type=1, is_preset=1)
    tools = [untouched, turned_on, turned_off]
    service, repo = _service({11: True, 12: False})

    assert sorted(await service.opened_ids(tools, {1: group})) == [11]
    group.default_checked = 1  # optional -> default
    assert sorted(await service.opened_ids(tools, {1: group})) == [10, 11]
    group.default_checked, group.auto_enabled = 0, 1  # default -> auto: a "false" is ignored, not deleted
    assert sorted(await service.opened_ids(tools, {1: group})) == [10, 11, 12]
    group.auto_enabled = 0  # auto -> optional: the old "false" applies again
    assert sorted(await service.opened_ids(tools, {1: group})) == [11]
    repo.save.assert_not_awaited()


@pytest.mark.parametrize(
    "explicit, expected",
    [
        ({}, None),
        ({10: True}, True),
        ({10: False}, False),
        ({10: False, "group-1": True}, True),
        ({10: True, "group-1": False}, False),
        ({"group-2": True, 1: True}, None),  # another group; a tool whose id equals the group's
    ],
)
def test_group_record_wins_over_the_tool_record(explicit, expected):
    assert switch_of(explicit, 10, 1) is expected


async def test_group_switch_covers_every_tool_including_later_ones(tenant, migrated):
    """F030 AC-11, AC-12, AC-13: per-tool records count only until the group is switched."""
    group = _group("optional")
    tools = [SimpleNamespace(id=i, type=1, is_preset=2) for i in (10, 11)]
    added_later = SimpleNamespace(id=12, type=1, is_preset=2)
    states = {10: True, 11: False}
    service, _ = _service(states)
    assert await service.opened_ids(tools, {1: group}) == {10}

    states["group-1"] = True
    assert await service.opened_ids([*tools, added_later], {1: group}) == {10, 11, 12}
    await service.ensure_opened(12, group)

    states["group-1"] = False
    assert await service.opened_ids([*tools, added_later], {1: group}) == set()
    for tool_id in (10, 12):
        with pytest.raises(PermissionError):
            await service.ensure_opened(tool_id, group)
        with pytest.raises(PermissionError):
            service.ensure_opened_sync(tool_id, group)
    await service.ensure_opened(10, SimpleNamespace(id=1, auto_enabled=1))


async def test_opened_ids_reads_switches_once(tenant, migrated):
    tools = [SimpleNamespace(id=i, type=1, is_preset=0) for i in range(1, 11)]
    service, repo = _service({})
    assert await service.opened_ids(tools, {1: _group("default")}) == set(range(1, 11))
    repo.explicit_states.assert_awaited_once_with(7)


async def test_ensure_opened_guards(tenant, migrated):
    service, _ = _service({5: False})
    await service.ensure_opened(4, _group("default"))
    await service.ensure_opened(5, _group("auto"))
    with pytest.raises(PermissionError):
        await service.ensure_opened(4, _group("optional"))
    with pytest.raises(PermissionError):
        await service.ensure_opened(5, _group("default"))
    with pytest.raises(PermissionError):
        service.ensure_opened_sync(4, _group("optional"))
    service.ensure_opened_sync(4, _group("default"))


async def test_unfinished_backfill_keeps_old_meaning(tenant):
    # conftest provides no marker: the tenant has not been migrated yet.
    service, _ = _service({5: False})
    await service.ensure_opened(4, _group("optional"))
    service.ensure_opened_sync(4, _group("optional"))
    with pytest.raises(PermissionError):
        await service.ensure_opened(5, _group("optional"))


async def test_done_marker_is_cached(tenant, monkeypatch):
    reads = AsyncMock(return_value=DONE)
    monkeypatch.setattr(user_availability, "_aread_marker", reads)
    assert await user_availability.ausage_modes_migrated(2)
    assert await user_availability.ausage_modes_migrated(2)
    reads.assert_awaited_once_with(2)
    assert not await user_availability.ausage_modes_migrated(None)


async def test_skill_records_follow_usage_mode(tenant, migrated, monkeypatch):
    from bisheng.linsight.domain.services.user_skills import UserSkillsService

    monkeypatch.setattr("bisheng.utils.http_middleware._check_is_global_super", AsyncMock(return_value=False))
    rows = [
        SimpleNamespace(id=1, name="opt", source="manual", enabled=True, default_checked=0, auto_enabled=0),
        SimpleNamespace(id=2, name="def", source="builtin", enabled=True, default_checked=1, auto_enabled=0),
        SimpleNamespace(id=3, name="auto", source="manual", enabled=True, default_checked=0, auto_enabled=1),
        SimpleNamespace(
            id=4, name="mine", source="personal", created_by=7, owner_user_id=7, enabled=True, default_checked=0
        ),
    ]
    monkeypatch.setattr(
        "bisheng.permission.application.business_authorization.batch_check_business_actions",
        AsyncMock(return_value={str(row.id): {"visible"} for row in rows}),
    )
    repo = SimpleNamespace(explicit_states=AsyncMock(return_value={3: False}), save=AsyncMock())
    service = UserSkillsService(7, repo)
    states = {row.name: on for row, on in await service.records(False, candidates=rows, actor=object())}
    # AC-16 off until opened; AC-17 default on; F005 auto ignores "false"; AC-26 personal on.
    assert states == {"opt": False, "def": True, "auto": True, "mine": True}
    assert {row.name for row, _ in await service.records(candidates=rows, actor=object())} == {"def", "auto", "mine"}
    ignored = await service.records(candidates=rows, actor=object(), honor_switch=False)
    assert {row.name for row, _ in ignored} == {"opt", "def", "auto", "mine"}
    repo.explicit_states.return_value = {4: False}
    assert {r.name: on for r, on in await service.records(False, candidates=rows, actor=object())}["mine"] is False
