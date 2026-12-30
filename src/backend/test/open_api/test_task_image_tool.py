from types import SimpleNamespace

import pytest

from bisheng.open_api.domain.services.task_mode_service import OpenApiToolUnavailableError, OpenTaskModeService


def test_task_allows_image_alias_only_for_same_authorized_preset_id_and_group():
    child = {"id": 4, "tool_key": "dalle_image_generator", "is_preset": 1}
    group = {"is_preset": 1, "children": [child]}
    request = SimpleNamespace(id=4, tool_key="image_generation")
    OpenTaskModeService.check_tools([request], {"tools": [group]})
    for change in ({"id": 9}, {"is_preset": 0}):
        with pytest.raises(OpenApiToolUnavailableError):
            OpenTaskModeService.check_tools([request], {"tools": [{**group, "children": [{**child, **change}]}]})


def test_task_daily_projection_does_not_repeat_group_preset_flag_on_children():
    request = SimpleNamespace(id=4, tool_key="dalle_image_generator")
    child = {"id": 4, "name": "image", "tool_key": "image_generation", "desc": "image"}
    group = {"id": 4, "is_preset": 1, "children": [child]}
    OpenTaskModeService.check_tools([request], {"tools": [group]})
    request.tool_key = "image_generation"
    group["is_preset"] = 2
    with pytest.raises(OpenApiToolUnavailableError):
        OpenTaskModeService.check_tools([request], {"tools": [group]})


def test_ambiguous_image_preset_is_rejected_before_task_submission():
    group = {
        "is_preset": 1,
        "children": [{"id": 4, "tool_key": "image_generation"}, {"id": 9, "tool_key": "dalle_image_generator"}],
    }
    with pytest.raises(OpenApiToolUnavailableError):
        OpenTaskModeService.check_tools([SimpleNamespace(id=4, tool_key="image_generation")], {"tools": [group]})
