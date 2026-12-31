"""F006 T302: the three lists of a run (design decision 17).

Covers AC-34 (pinned), AC-35 (deep research code interpreter is not in a pool),
AC-37 (pool contents), AC-38 (empty pool), AC-42 (relay snapshot), AC-45
(skill dependencies), AC-47 (Open API).
"""

import os
from types import SimpleNamespace

import pytest

from bisheng.linsight.domain.services import tool_assembly
from bisheng.linsight.domain.services.tool_assembly import PinnedTool, plan_run_tools


def _tool(tool_id, key, *, name=None, preset=1, deleted=0, group_id=1):
    return SimpleNamespace(
        id=tool_id,
        tool_key=key,
        name=name or key,
        desc=f"desc {key}",
        is_preset=preset,
        is_delete=deleted,
        type=group_id,
    )


def _group(group_id, children, *, auto=0, default=0, name=None):
    return SimpleNamespace(
        id=group_id,
        name=name or f"group{group_id}",
        description="",
        auto_enabled=auto,
        default_checked=default,
        children=children,
    )


GROUPS = [
    _group(1, [_tool(11, "bisheng_code_interpreter", group_id=1)], auto=1),
    _group(2, [_tool(21, "web_search", group_id=2)], default=1),
    _group(3, [_tool(31, "weather"), _tool(32, "exchange_rate"), _tool(33, "gone", deleted=1)]),
    _group(4, [_tool(41, "crm_lookup_ab12cd34", name="crm_lookup", preset=2, group_id=4)]),
    _group(5, [_tool(51, "bisheng_knowledge_search", group_id=5)], default=1),
    _group(6, [_tool(61, "image_view", group_id=6)], default=1),
    _group(7, [_tool(71, "report_maker", group_id=7)], default=1),
]


@pytest.fixture
def state(monkeypatch):
    """Visible groups and the user's explicit switches; override per test."""
    data = {"groups": GROUPS, "explicit": {}, "migrated": True, "visible_calls": 0, "state_calls": 0}

    async def visible(login_user):
        data["visible_calls"] += 1
        return data["groups"]

    async def opened_state(user_id):
        data["state_calls"] += 1
        return data["explicit"], data["migrated"]

    monkeypatch.setattr(tool_assembly, "_visible_groups", visible)
    monkeypatch.setattr(tool_assembly, "_opened_state", opened_state)

    async def legacy_auto():
        return data.get("legacy_ids", set()), data.get("legacy_keys", set())

    monkeypatch.setattr(tool_assembly, "_legacy_auto_refs", legacy_auto)
    return data


USER = SimpleNamespace(user_id=7)


def _ids(entries):
    return [e.tool_id for e in entries]


def _write_skill(root, name, allowed):
    folder = os.path.join(root, "skills", name)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "SKILL.md"), "w", encoding="utf-8") as handle:
        handle.write(f"---\nname: {name}\ndescription: test skill\nallowed-tools: {allowed}\n---\n\nbody\n")


@pytest.mark.asyncio
async def test_workbench_pins_auto_and_opened_selection_and_pools_the_rest(state):
    state["explicit"] = {31: True}
    plan = await plan_run_tools(
        USER, channel="workbench", tool_payloads=[{"id": 31, "tool_key": "weather", "type": "tool"}]
    )
    # Auto-enabled code interpreter + the checked, opened weather tool.
    assert plan.pinned == [
        PinnedTool(11, True, "bisheng_code_interpreter"),
        PinnedTool(31, True, "weather"),
    ]
    # Opened but not pinned: report_maker (default). Web search is fixed-wired;
    # knowledge search is the dedicated entry; image_view is retired.
    assert _ids(plan.searchable) == [71]
    assert plan.dependency == []


@pytest.mark.asyncio
async def test_a_checked_tool_that_is_not_opened_is_dropped(state):
    state["explicit"] = {71: False}
    plan = await plan_run_tools(USER, channel="workbench", tool_payloads=[{"id": 71, "tool_key": "report_maker"}])
    assert 71 not in [p.tool_id for p in plan.pinned]
    assert 71 not in _ids(plan.searchable)


@pytest.mark.asyncio
async def test_opened_optional_tools_are_searchable_and_unopened_are_not(state):
    state["explicit"] = {31: True, 32: False, 41: True}
    plan = await plan_run_tools(USER, channel="workbench")
    assert _ids(plan.searchable) == [31, 41, 71]


@pytest.mark.asyncio
async def test_a_group_switch_opens_or_closes_every_tool_of_the_group(state):
    """F030 AC-11, AC-20: the per-tool records no longer count once the group was switched."""
    state["explicit"] = {31: False, "group-3": True}
    assert {31, 32} <= set(_ids((await plan_run_tools(USER, channel="workbench")).searchable))
    state["explicit"] = {31: True, "group-3": False}
    checked = [{"id": 31, "tool_key": "weather", "type": "tool"}]
    plan = await plan_run_tools(USER, channel="workbench", tool_payloads=checked)
    assert not {31, 32} & {*_ids(plan.searchable), *(tool.tool_id for tool in plan.pinned)}


@pytest.mark.asyncio
async def test_before_the_backfill_no_record_reads_as_on(state):
    state["migrated"] = False
    state["explicit"] = {32: False}
    plan = await plan_run_tools(USER, channel="workbench")
    assert _ids(plan.searchable) == [31, 41, 71]


@pytest.mark.asyncio
async def test_web_search_selected_by_key_only_is_pinned(state):
    plan = await plan_run_tools(USER, channel="workbench", tool_payloads=[{"tool_key": "web_search", "type": "tool"}])
    assert PinnedTool(21, True, "web_search") in plan.pinned


@pytest.mark.asyncio
async def test_deep_research_tree_selection_is_read(state):
    state["explicit"] = {31: True}
    plan = await plan_run_tools(USER, channel="workbench", tool_tree=[{"children": [{"id": 31}]}])
    assert 31 in [p.tool_id for p in plan.pinned]


@pytest.mark.asyncio
async def test_nothing_opened_means_empty_pools(state):
    state["groups"] = [_group(3, [_tool(31, "weather")])]
    plan = await plan_run_tools(USER, channel="workbench")
    assert plan.pinned == [] and plan.searchable == [] and plan.dependency == []


@pytest.mark.asyncio
async def test_open_api_uses_only_the_passed_tools_without_the_switch(state):
    state["explicit"] = {32: False}
    plan = await plan_run_tools(
        USER,
        channel="open_api",
        tool_payloads=[{"id": 32, "tool_key": "exchange_rate"}, {"id": 999, "tool_key": "unknown"}],
    )
    # No auto-enabled code interpreter, no pools, the switch does not apply (AC-46, AC-47).
    assert plan.pinned == [PinnedTool(32, False, "exchange_rate")]
    assert plan.searchable == [] and plan.dependency == []
    assert state["state_calls"] == 0


@pytest.mark.asyncio
async def test_skill_dependencies_match_tool_key_then_name(state, tmp_path):
    # weather by key, crm_lookup by its MCP name, Bash(git:*) matches nothing.
    _write_skill(str(tmp_path), "crm-report", "weather crm_lookup Bash(git:*)")
    plan = await plan_run_tools(USER, channel="workbench", skill_root=str(tmp_path))
    assert _ids(plan.dependency) == [31, 41]
    assert plan.skill_dependencies == {"crm-report": [31, 41]}
    assert plan.tool_aliases == {"crm_lookup": "crm_lookup_ab12cd34"}


@pytest.mark.asyncio
async def test_an_ambiguous_name_is_not_a_dependency(state, tmp_path):
    state["groups"] = [
        _group(4, [_tool(41, "a_1", name="lookup", preset=2), _tool(42, "a_2", name="lookup", preset=2)]),
    ]
    _write_skill(str(tmp_path), "s", "lookup")
    plan = await plan_run_tools(USER, channel="workbench", skill_root=str(tmp_path))
    assert plan.dependency == [] and plan.skill_dependencies == {}


@pytest.mark.asyncio
async def test_a_fixed_wired_dependency_is_pinned_without_the_switch(state, tmp_path):
    state["explicit"] = {21: False}  # the user turned web search off
    _write_skill(str(tmp_path), "research", "web_search")
    plan = await plan_run_tools(USER, channel="workbench", skill_root=str(tmp_path))
    assert PinnedTool(21, False, "web_search") in plan.pinned
    assert 21 not in _ids(plan.dependency)


@pytest.mark.asyncio
async def test_any_exempt_source_wins_for_a_pinned_tool(state, tmp_path):
    _write_skill(str(tmp_path), "research", "web_search")
    plan = await plan_run_tools(
        USER, channel="workbench", tool_payloads=[{"id": 21, "tool_key": "web_search"}], skill_root=str(tmp_path)
    )
    assert [p for p in plan.pinned if p.tool_id == 21] == [PinnedTool(21, False, "web_search")]


@pytest.mark.asyncio
async def test_a_dependency_that_is_opened_stays_searchable_only(state, tmp_path):
    _write_skill(str(tmp_path), "s", "report_maker")
    plan = await plan_run_tools(USER, channel="workbench", skill_root=str(tmp_path))
    assert _ids(plan.searchable) == [71]
    assert plan.dependency == []
    assert plan.skill_dependencies == {"s": [71]}


@pytest.mark.asyncio
async def test_a_pinned_tool_is_never_pooled_and_names_do_not_repeat(state, tmp_path):
    state["explicit"] = {31: True}
    _write_skill(str(tmp_path), "s", "weather")
    plan = await plan_run_tools(
        USER, channel="workbench", tool_payloads=[{"id": 31, "tool_key": "weather"}], skill_root=str(tmp_path)
    )
    assert 31 in [p.tool_id for p in plan.pinned]
    assert 31 not in _ids(plan.searchable) + _ids(plan.dependency)


@pytest.mark.asyncio
async def test_a_pool_tool_with_the_name_of_a_pinned_one_is_dropped(state):
    state["groups"] = [
        _group(3, [_tool(31, "weather")], auto=1),
        _group(8, [_tool(81, "weather", preset=2, group_id=8)], default=1),
    ]
    plan = await plan_run_tools(USER, channel="workbench")
    assert [p.tool_id for p in plan.pinned] == [31]
    assert plan.searchable == []


@pytest.mark.asyncio
async def test_a_relay_is_cut_to_the_first_run_snapshot(state):
    state["explicit"] = {31: True}
    first = await plan_run_tools(USER, channel="workbench")
    snapshot = first.snapshot()
    # Meanwhile the user opened exchange_rate and an admin made weather auto-enabled.
    state["explicit"] = {31: True, 32: True}
    state["groups"] = [*GROUPS[:2], _group(3, [_tool(31, "weather"), _tool(32, "exchange_rate")], auto=1), *GROUPS[3:]]
    relay = await plan_run_tools(USER, channel="workbench", prior_plan=snapshot)
    all_ids = [p.tool_id for p in relay.pinned] + _ids(relay.searchable) + _ids(relay.dependency)
    assert 32 not in all_ids  # no tool is added to a running conversation
    assert 31 in all_ids


@pytest.mark.asyncio
async def test_a_relay_drops_a_tool_whose_permission_was_revoked(state):
    state["explicit"] = {31: True}
    snapshot = (await plan_run_tools(USER, channel="workbench")).snapshot()
    state["groups"] = [g for g in GROUPS if g.id != 3]
    relay = await plan_run_tools(USER, channel="workbench", prior_plan=snapshot)
    assert 31 not in _ids(relay.searchable)


@pytest.mark.asyncio
async def test_the_number_of_lookups_does_not_grow_with_the_tools(state):
    for count in (100, 1000):
        state["groups"] = [_group(3, [_tool(i, f"t{i}") for i in range(count)], default=1)]
        state["visible_calls"] = state["state_calls"] = 0
        plan = await plan_run_tools(USER, channel="workbench")
        assert len(plan.searchable) == count
        assert (state["visible_calls"], state["state_calls"]) == (1, 1)


@pytest.mark.asyncio
async def test_before_phase_a_old_auto_tools_stay_pinned_without_the_switch_check(state):
    # Columns still 0 (phase A not run); the old config had weather auto-enabled.
    state["migrated"] = False
    state["legacy_keys"] = {"weather"}
    state["explicit"] = {31: False}
    plan = await plan_run_tools(USER, channel="workbench")
    assert PinnedTool(31, False, "weather") in plan.pinned
    assert 31 not in _ids(plan.searchable)


@pytest.mark.asyncio
async def test_groups_still_being_created_are_left_out(state):
    pending = _group(8, [_tool(81, "mcp_pending_x1", preset=2, group_id=8)], default=1)
    pending.is_preset = 2
    pending.creation_state = "CREATING"
    state["groups"] = [*GROUPS, pending]
    plan = await plan_run_tools(USER, channel="workbench")
    assert 81 not in _ids(plan.searchable)
    assert 81 not in [p.tool_id for p in plan.pinned]


async def test_image_skill_alias_must_resolve_to_a_unique_preset(state, tmp_path):
    state["groups"] = [_group(8, [_tool(81, "image_generation", group_id=8)])]
    _write_skill(str(tmp_path), "poster", "dalle_image_generator")
    plan = await plan_run_tools(USER, channel="workbench", skill_root=str(tmp_path))
    assert plan.skill_dependencies == {"poster": [81]}
    assert plan.tool_aliases["dalle_image_generator"] == "image_generation"
    state["groups"].append(_group(9, [_tool(91, "dalle_image_generator", preset=2, group_id=9)]))
    plan = await plan_run_tools(USER, channel="workbench", skill_root=str(tmp_path))
    assert not plan.skill_dependencies
