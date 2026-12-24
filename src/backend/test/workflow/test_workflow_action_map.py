"""F010: share is a concrete action, not a substitute for app visibility."""

from unittest.mock import AsyncMock

import pytest

from bisheng.api.services.workflow import WorkFlowService
from bisheng.common.errcode.permission import (
    PermissionProjectionFailedError,
    PermissionPublishNotReadyError,
    PermissionServiceUnavailableError,
)
from bisheng.common.services.config_service import settings
from bisheng.database.models.flow import FlowType

HOSTED = FlowType.HOSTED_APP.value
WORKFLOW = FlowType.WORKFLOW.value
ASSISTANT = FlowType.ASSISTANT.value


@pytest.fixture
def action_probe(monkeypatch):
    monkeypatch.setattr(settings.app_runtime, "enabled", True)

    async def allow(user, *, resource_type, resource_ids, actions):
        return {resource_id: frozenset(actions) for resource_id in resource_ids}

    probe = AsyncMock(side_effect=allow)
    monkeypatch.setattr("bisheng.api.services.workflow.batch_check_business_actions", probe)
    return probe


def _rows():
    return [
        {"id": "wf-1", "flow_type": WORKFLOW},
        {"id": "asst-1", "flow_type": ASSISTANT},
        {"id": "app-1", "flow_type": HOSTED, "slug": "example", "app_state": "online"},
    ]


async def test_all_types_keep_visibility_and_share_but_drop_unrelated_actions(action_probe):
    await WorkFlowService._application_action_map(object(), _rows(), ("visible", "edit", "share", "upload_file"))
    assert {
        call.kwargs["resource_type"]: call.kwargs["actions"] for call in action_probe.await_args_list
    } == dict.fromkeys(("workflow", "assistant", "app"), ("visible", "edit", "share"))


async def test_enrich_checks_only_running_hosted_entries_with_a_slug(action_probe):
    rows = _rows()
    rows.extend(
        [
            {**rows[-1], "id": "stopped", "app_state": "stopped"},
            {**rows[-1], "id": "unknown", "app_state": None},
            {**rows[-1], "id": "missing", "slug": None},
            {**rows[-1], "id": "malformed", "slug": "bad/entry"},
        ]
    )
    await WorkFlowService.aenrich_apps_can_share(object(), rows)
    assert [row["can_share"] for row in rows] == [True, True, True, False, False, False, False]
    assert {call.kwargs["resource_type"]: call.kwargs["resource_ids"] for call in action_probe.await_args_list} == {
        "workflow": ["wf-1"],
        "assistant": ["asst-1"],
        "app": ["app-1"],
    }
    assert all(call.kwargs["actions"] == ("share",) for call in action_probe.await_args_list)


@pytest.mark.parametrize("allowed_type", ["workflow", "assistant", "app"])
async def test_can_share_is_keyed_by_type_even_if_ids_coincide(action_probe, allowed_type):
    async def allow_one(user, *, resource_type, resource_ids, actions):
        return {"same": frozenset(actions) if resource_type == allowed_type else frozenset()}

    action_probe.side_effect = allow_one
    rows = [{**row, "id": "same"} for row in _rows()]
    await WorkFlowService.aenrich_apps_can_share(object(), rows)
    assert [row["can_share"] for row in rows] == [kind == allowed_type for kind in ("workflow", "assistant", "app")]


async def test_managed_flag_does_not_grant_hosted_share(action_probe):
    action_probe.side_effect = None
    action_probe.return_value = {}
    rows = _rows()
    await WorkFlowService.aenrich_apps_can_share(object(), rows, managed=True)
    assert [row["can_share"] for row in rows] == [True, True, False]


@pytest.mark.parametrize(
    "error", [PermissionServiceUnavailableError, PermissionPublishNotReadyError, PermissionProjectionFailedError]
)
async def test_optional_hosted_share_failure_does_not_drop_visible_rows(action_probe, error):
    async def fail_for_hosted(user, *, resource_type, resource_ids, actions):
        if resource_type == "app":
            raise error()
        return {resource_id: frozenset(actions) for resource_id in resource_ids}

    action_probe.side_effect = fail_for_hosted
    rows = _rows()
    rows[-1]["can_share"] = True
    await WorkFlowService.aenrich_apps_can_share(object(), rows)
    assert [row["can_share"] for row in rows] == [True, True, False]
    with pytest.raises(error):
        await WorkFlowService.filter_apps_by_action(object(), rows, "visible")
