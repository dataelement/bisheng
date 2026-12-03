"""Ranked online listing filters candidates before loading/checking each page."""

import copy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.api.services import workflow as wf
from bisheng.api.services.workflow import WorkFlowService
from bisheng.common.errcode.permission import PermissionEnumerationIncompleteError
from bisheng.database.models.flow import FlowType


@pytest.fixture
def online(monkeypatch):
    base = datetime(2026, 11, 30)
    rows = [
        {
            "id": f"{i:04}",
            "flow_type": 10,
            "user_id": 7,
            "name": str(i),
            "status": 2,
            "update_time": base - timedelta(minutes=i),
            "_used_rank": 1,
            "_sort_time": base - timedelta(minutes=i),
        }
        for i in range(1, 1021)
    ]
    state = SimpleNamespace(
        rows=rows,
        visible={10: [r["id"] for r in rows[980:]], 5: [], 35: []},
        denied=set(),
        queries=[],
        checked=[],
        actor=SimpleNamespace(user_id=7, current_tenant_id=1, super_admin=False, tenant_admin_tenant_ids=frozenset()),
    )

    async def enumerate_visible(actor, *, resource_type, max_results):
        kind = {"workflow": 10, "assistant": 5, "app": 35}[resource_type]
        return SimpleNamespace(object_ids=tuple(state.visible[kind]))

    async def query(**kwargs):
        state.queries.append(kwargs)
        candidates = list(state.rows)
        typed = kwargs.get("app_type_ids")
        if typed is not None:
            candidates = [r for r in candidates if r["id"] in typed.get(r["flow_type"], [])]
        if kwargs.get("id_list") is not None:
            candidates = [r for r in candidates if r["id"] in kwargs["id_list"]]
        if kwargs.get("flow_type") is not None:
            candidates = [r for r in candidates if r["flow_type"] == kwargs["flow_type"]]
        candidates.sort(key=lambda r: r["id"], reverse=True)
        candidates.sort(key=lambda r: r["_sort_time"], reverse=True)
        candidates.sort(key=lambda r: r["_used_rank"])
        if kwargs.get("cursor"):
            rank, stamp, rid = kwargs["cursor"]
            stamp = datetime.fromisoformat(stamp) if isinstance(stamp, str) else stamp
            candidates = [
                r
                for r in candidates
                if (
                    r["_used_rank"] > rank
                    or (
                        r["_used_rank"] == rank
                        and (r["_sort_time"] < stamp or (r["_sort_time"] == stamp and r["id"] < rid))
                    )
                )
            ]
        limit = kwargs["limit"]
        return copy.deepcopy(candidates[:limit]), len(candidates) > limit

    async def check(user, data, actions):
        assert actions == ("visible",)
        state.checked.extend((r["flow_type"], r["id"]) for r in data)
        admin = state.actor.super_admin or state.actor.current_tenant_id in state.actor.tenant_admin_tenant_ids
        return {
            r["id"]: (
                frozenset({"visible"})
                if r["id"] not in state.denied and (admin or r["id"] in state.visible.get(r["flow_type"], []))
                else frozenset()
            )
            for r in data
        }

    state.runtime = SimpleNamespace(list_visible_objects=AsyncMock(side_effect=enumerate_visible))
    monkeypatch.setattr(wf, "resolve_permission_actor", AsyncMock(side_effect=lambda _: state.actor))
    monkeypatch.setattr(wf, "get_f048_runtime", AsyncMock(return_value=state.runtime))
    monkeypatch.setattr(WorkFlowService, "enabled_app_types", classmethod(lambda cls: {5, 10, 35}))
    monkeypatch.setattr(wf.FlowDao, "aget_all_apps", query)
    monkeypatch.setattr(WorkFlowService, "_application_action_map", check)
    monkeypatch.setattr(WorkFlowService, "_attach_hosted_app_entry_fields", AsyncMock())
    state.enrich = Mock(side_effect=lambda user, data, **kwargs: data)
    monkeypatch.setattr(WorkFlowService, "add_extra_field", state.enrich)
    return state


async def page(**kwargs):
    return await WorkFlowService.get_online_flows_cursor(
        SimpleNamespace(user_id=7),
        None,
        2,
        kwargs.pop("tag_id", None),
        kwargs.pop("flow_type", None),
        page_size=20,
        **kwargs,
    )


async def test_sparse_visibility_checks_only_page_and_probe(online):
    result = await page()
    assert [r["id"] for r in result.data] == [f"{i:04}" for i in range(981, 1001)]
    assert result.has_more and result.next_cursor
    assert len(online.queries) == 1
    assert len(online.checked) == 21
    assert online.runtime.list_visible_objects.await_count == 3


async def test_same_visible_page_avoids_full_candidate_scan(online):
    # The unfiltered scan is the previous online strategy. Both paths use the
    # same independent final permission decisions, so only query work differs.
    baseline, more, _ = await WorkFlowService._scan_visible_apps_cursor(
        user=SimpleNamespace(user_id=7),
        page_size=20,
        status=2,
        action="visible",
        additional_actions=(),
        ranking_user_id=7,
    )
    assert len(online.queries) == 21
    assert len(online.checked) == 1020
    online.queries.clear()
    online.checked.clear()
    result = await page()
    assert [r["id"] for r in result.data] == [r["id"] for r in baseline]
    assert result.has_more is more
    assert len(online.queries) == 1
    assert len(online.checked) == 21


async def test_revoked_candidate_is_rechecked_and_page_refilled(online):
    online.denied.add("0981")
    result = await page()
    assert [r["id"] for r in result.data] == [f"{i:04}" for i in range(982, 1002)]
    assert len(online.queries) == 2
    assert len(online.checked) == 22


async def test_ranked_cursor_pages_keep_used_first_ties_without_gaps(online):
    online.rows[-1]["_used_rank"] = 0
    # Equal timestamps still use the descending ID tie-breaker.
    online.rows[-2]["_sort_time"] = online.rows[-3]["_sort_time"]
    first = await page()
    second = await page(cursor=first.next_cursor)
    combined = [r["id"] for r in first.data + second.data]
    assert combined[0] == "1020"
    assert len(combined) == len(set(combined)) == 40
    assert set(combined) == set(online.visible[10])
    assert combined.index("1019") < combined.index("1018")
    assert not second.has_more
    assert all("_used_rank" not in r and "_sort_time" not in r for r in first.data + second.data)


async def test_visibility_ids_are_filtered_by_resource_type(online):
    online.visible = {10: ["same"], 5: [], 35: []}
    source = online.rows[0]
    online.rows = [{**source, "id": "same", "flow_type": kind} for kind in [10, 5, 35]]
    result = await page()
    assert [(r["flow_type"], r["id"]) for r in result.data] == [(10, "same")]


async def test_empty_visible_set_skips_sql_and_enrichment(online):
    online.visible = {10: [], 5: [], 35: []}
    result = await page()
    assert result.data == [] and not result.has_more
    assert online.queries == [] and online.checked == []
    online.enrich.assert_not_called()


async def test_tag_intersects_visibility_before_query(online, monkeypatch):
    monkeypatch.setattr(
        wf.TagDao, "aget_resources_by_tags", AsyncMock(return_value=[SimpleNamespace(resource_id="0982")])
    )
    result = await page(tag_id=9)
    assert [r["id"] for r in result.data] == ["0982"]
    assert online.queries[0]["app_type_ids"][10] == ["0982"]
    assert online.queries[0]["app_state_in"] == {"online", "stopped"}


@pytest.mark.parametrize("admin", ["super", "current_tenant"])
async def test_admin_avoids_visible_enumeration(online, admin):
    online.actor.super_admin = admin == "super"
    online.actor.tenant_admin_tenant_ids = frozenset({1}) if admin == "current_tenant" else frozenset()
    result = await page()
    assert len(result.data) == 20
    assert len(online.checked) == 21
    online.runtime.list_visible_objects.assert_not_awaited()


async def test_admin_of_another_tenant_does_not_skip_enumeration(online):
    online.actor.tenant_admin_tenant_ids = frozenset({2})
    await page(flow_type=FlowType.WORKFLOW.value)
    assert online.runtime.list_visible_objects.await_count == 1
    assert online.runtime.list_visible_objects.await_args.kwargs["resource_type"] == "workflow"


async def test_incomplete_enumeration_fails_before_query(online):
    online.runtime.list_visible_objects.side_effect = PermissionEnumerationIncompleteError()
    with pytest.raises(PermissionEnumerationIncompleteError):
        await page()
    assert online.queries == []


async def test_disabled_hosted_runtime_is_not_enumerated(online, monkeypatch):
    monkeypatch.setattr(WorkFlowService, "enabled_app_types", classmethod(lambda cls: {5, 10}))
    await page()
    assert {call.kwargs["resource_type"] for call in online.runtime.list_visible_objects.await_args_list} == {
        "workflow",
        "assistant",
    }
    assert 35 not in online.queries[0]["app_type_ids"]


async def test_empty_tag_skips_enumeration_and_sql(online, monkeypatch):
    monkeypatch.setattr(wf.TagDao, "aget_resources_by_tags", AsyncMock(return_value=[]))
    result = await page(tag_id=9)
    assert result.data == []
    online.runtime.list_visible_objects.assert_not_awaited()
    assert online.queries == []


def test_empty_page_does_not_query_owner_versions_or_tags(monkeypatch):
    owners = Mock()
    versions = Mock()
    tags = Mock()
    monkeypatch.setattr(wf.UserDao, "get_user_by_ids", owners)
    monkeypatch.setattr(wf.FlowVersionDao, "get_list_by_flow_ids", versions)
    monkeypatch.setattr(wf.TagDao, "get_tags_by_resource", tags)
    assert WorkFlowService.add_extra_field(SimpleNamespace(), []) == []
    owners.assert_not_called()
    versions.assert_not_called()
    tags.assert_not_called()


@pytest.mark.parametrize("kinds", [(10, 5, 35), (5, 35)])
def test_page_enrichment_only_loads_workflow_versions_and_unique_owners(monkeypatch, kinds):
    owners = Mock(return_value=[])
    versions = Mock(return_value=[])
    monkeypatch.setattr(wf.UserDao, "get_user_by_ids", owners)
    monkeypatch.setattr(wf.FlowVersionDao, "get_list_by_flow_ids", versions)
    monkeypatch.setattr(wf.TagDao, "get_tags_by_resource", Mock(return_value={}))
    monkeypatch.setattr(WorkFlowService, "get_logo_share_link", staticmethod(lambda value: value))
    monkeypatch.setattr(WorkFlowService, "enabled_app_types", classmethod(lambda cls: {5, 10, 35}))
    rows = [{"id": str(kind), "flow_type": kind, "user_id": 7, "logo": ""} for kind in kinds]
    WorkFlowService.add_extra_field(SimpleNamespace(), rows)
    owners.assert_called_once_with([7])
    if 10 in kinds:
        versions.assert_called_once_with(["10"])
    else:
        versions.assert_not_called()
