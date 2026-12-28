"""F073 configuration query (spec AC-04, AC-05, AC-06, AC-07)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode import open_api as errors
from bisheng.common.errcode.permission import PermissionServiceUnavailableError
from bisheng.common.schemas.api import PageInfiniteCursorData
from bisheng.open_api.domain.schemas.task_mode import OpenTaskSubmitReq
from bisheng.open_api.domain.services.task_mode_service import OpenTaskModeService
from test.open_api.task_mode_support import CONFIG, LOGIN_USER, delegated_principal, sa_principal


@pytest.fixture
def workbench(monkeypatch):
    monkeypatch.setattr(
        "bisheng.llm.domain.services.LLMService.get_workbench_llm_candidates",
        AsyncMock(return_value=SimpleNamespace(linsight_default_model_id="7")),
    )


async def test_task_config_lists_models_default_tools_and_skills(task_mode_seams, workbench):
    config = await OpenTaskModeService.task_config(sa_principal(), LOGIN_USER)

    assert config["models"] == CONFIG["models"]
    assert config["default_model_id"] == "7"
    assert config["tools"] == CONFIG["tools"]
    assert config["skills"] == [{"name": "contract-review", "display_name": "contract-review", "description": None}]


async def test_default_model_outside_the_list_is_not_advertised(task_mode_seams, monkeypatch):
    monkeypatch.setattr(
        "bisheng.llm.domain.services.LLMService.get_workbench_llm_candidates",
        AsyncMock(return_value=SimpleNamespace(linsight_default_model_id="99")),
    )
    config = await OpenTaskModeService.task_config(sa_principal(), LOGIN_USER)
    assert config["default_model_id"] is None


async def test_whatever_the_config_lists_is_accepted_at_submit(task_mode_seams, workbench):
    """AC-05: query and submit share the same checks."""
    config = await OpenTaskModeService.task_config(sa_principal(), LOGIN_USER)
    tool = config["tools"][0]["children"][0]
    req = OpenTaskSubmitReq.model_validate(
        {
            "run_mode": "task",
            "execution": "async",
            "clientTimestamp": "t",
            "text": "go",
            "model": config["models"][0]["id"],
            "skills": [s["name"] for s in config["skills"]],
            "tools": [{"id": tool["id"], "tool_key": tool["tool_key"]}],
        }
    )
    await OpenTaskModeService.submit(sa_principal(), req, LOGIN_USER)
    assert task_mode_seams.submitted is not None


async def test_disabled_skill_disappears_and_is_then_rejected(task_mode_seams, workbench):
    task_mode_seams.skills = set()
    config = await OpenTaskModeService.task_config(sa_principal(), LOGIN_USER)
    assert config["skills"] == []
    req = OpenTaskSubmitReq.model_validate(
        {
            "run_mode": "task",
            "execution": "async",
            "clientTimestamp": "t",
            "text": "go",
            "model": "7",
            "skills": ["contract-review"],
        }
    )
    with pytest.raises(errors.OpenApiTaskSkillUnavailableError):
        await OpenTaskModeService.submit(sa_principal(), req, LOGIN_USER)


async def test_delegated_user_without_task_mode_cannot_query(task_mode_seams, workbench):
    task_mode_seams.menu_ok = False
    with pytest.raises(errors.OpenApiTaskModeForbiddenError):
        await OpenTaskModeService.task_config(delegated_principal(), LOGIN_USER)
    with pytest.raises(errors.OpenApiTaskModeForbiddenError):
        await OpenTaskModeService.list_knowledge(
            None, delegated_principal(), LOGIN_USER, knowledge_type="space", name=None, cursor=None, page_size=10
        )


def _space(space_id, name, ts):
    from datetime import datetime

    return SimpleNamespace(
        id=space_id, name=name, type=3, description=None, update_time=datetime(2026, 9, ts), create_time=None
    )


@pytest.fixture
def visible_spaces(monkeypatch, task_mode_seams):
    pages = AsyncMock(
        side_effect=[
            PageInfiniteCursorData(
                data=[_space(2, "Policy", 3), _space(3, "合同模板", 2)],
                page_size=2,
                has_more=True,
                next_cursor="native-next",
            ),
            PageInfiniteCursorData(data=[_space(1, "合同库", 1)], page_size=2, has_more=False),
            PageInfiniteCursorData(
                data=[_space(3, "合同模板", 2), _space(1, "合同库", 1)], page_size=10, has_more=False
            ),
        ]
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeSpaceService.list_visible_spaces", pages
    )
    return pages


async def test_spaces_are_the_visible_ones_paged_and_searchable(visible_spaces):
    page = await OpenTaskModeService.list_knowledge(
        None, sa_principal(), LOGIN_USER, knowledge_type="space", name=None, cursor=None, page_size=2
    )
    assert [item["id"] for item in page.data] == [2, 3]
    assert page.has_more is True
    second = await OpenTaskModeService.list_knowledge(
        None, sa_principal(), LOGIN_USER, knowledge_type="space", name=None, cursor=page.next_cursor, page_size=2
    )
    assert [item["id"] for item in second.data] == [1]
    assert second.has_more is False

    searched = await OpenTaskModeService.list_knowledge(
        None, sa_principal(), LOGIN_USER, knowledge_type="space", name="合同", cursor=None, page_size=10
    )
    assert [item["id"] for item in searched.data] == [3, 1]
    assert [call.kwargs for call in visible_spaces.await_args_list] == [
        {"keyword": None, "name_only": True, "cursor": None, "page_size": 2},
        {"keyword": None, "name_only": True, "cursor": "native-next", "page_size": 2},
        {"keyword": "合同", "name_only": True, "cursor": None, "page_size": 10},
    ]


async def test_space_query_failure_is_not_an_empty_list(task_mode_seams, monkeypatch):
    visible = AsyncMock(side_effect=PermissionServiceUnavailableError())
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeSpaceService.list_visible_spaces",
        visible,
    )
    with pytest.raises(PermissionServiceUnavailableError):
        await OpenTaskModeService.list_knowledge(
            None, sa_principal(), LOGIN_USER, knowledge_type="space", name=None, cursor=None, page_size=10
        )
    visible.assert_awaited_once_with(keyword=None, name_only=True, cursor=None, page_size=10)


async def test_libraries_consume_the_name_only_visible_space_page(task_mode_seams, monkeypatch):
    row = SimpleNamespace(id=5, name="docs", description="d", update_time=None)
    visible = AsyncMock(
        return_value=PageInfiniteCursorData(data=[row], page_size=100, has_more=False, next_cursor=None)
    )
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeSpaceService.list_visible_spaces", visible
    )
    page = await OpenTaskModeService.list_knowledge(
        None, sa_principal(), LOGIN_USER, knowledge_type="library", name="d", cursor=None, page_size=500
    )
    visible.assert_awaited_once_with(keyword="d", name_only=True, cursor=None, page_size=100)
    assert page.page_size == 100
    assert page.data == [{"id": 5, "name": "docs", "description": "d", "update_time": None}]


async def test_unknown_knowledge_type_is_rejected(task_mode_seams):
    from bisheng.common.errcode.knowledge import KnowledgeTypeNotSupportedError

    with pytest.raises(KnowledgeTypeNotSupportedError):
        await OpenTaskModeService.list_knowledge(
            None, sa_principal(), LOGIN_USER, knowledge_type="personal", name=None, cursor=None, page_size=10
        )


@pytest.mark.parametrize(
    "model_state",
    [
        SimpleNamespace(model_type="llm", online=False),
        SimpleNamespace(model_type="embedding", online=True),
        None,
    ],
)
async def test_models_submit_would_reject_are_not_listed(task_mode_seams, workbench, model_state):
    """AC-05 / AC-06: offline, non-LLM or deleted workbench models are not offered."""
    task_mode_seams.model = model_state
    config = await OpenTaskModeService.task_config(sa_principal(), LOGIN_USER)
    assert config["models"] == []
    assert config["default_model_id"] is None
