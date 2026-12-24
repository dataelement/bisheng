"""F006 T209: the Open API uses use permission, not personal switches, and only what the caller passed."""

import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.open_api import OpenApiToolUnavailableError
from bisheng.linsight.domain.services.skill_provisioning import materialize_session_skills
from bisheng.open_api.domain.schemas.workstation import OpenDailyToolPayload
from bisheng.open_api.domain.services.task_mode_service import OpenTaskModeService
from test.linsight.test_personal_skill_provisioning import TENANT, USER, env  # noqa: F401


async def test_task_copies_only_the_passed_skills_even_if_switched_off(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        "bisheng.linsight.domain.services.user_skills.SkillAvailabilityRepository.explicit_states",
        AsyncMock(return_value={env.contract.id: False}),
    )
    backend = env.backend()
    result = await materialize_session_skills(backend, TENANT, ["he-tong"], store=env.store, user_id=USER, strict=True)
    assert result.copied == ["he-tong"]
    assert not (backend.file_dir / "skills" / "pdf").exists()


async def test_workbench_still_copies_opened_skills_only(env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(
        "bisheng.linsight.domain.services.user_skills.SkillAvailabilityRepository.explicit_states",
        AsyncMock(return_value={env.contract.id: False}),
    )
    result = await materialize_session_skills(env.backend(), TENANT, ["he-tong"], store=env.store, user_id=USER)
    assert "he-tong" not in result.copied
    assert "pdf" in result.copied


def test_tool_whitelist_check_is_by_listed_children():
    config = {"tools": [{"id": 12, "children": [{"id": 38, "tool_key": "web_search"}]}]}
    OpenTaskModeService.check_tools([OpenDailyToolPayload(id=38, tool_key="web_search")], config)
    with pytest.raises(OpenApiToolUnavailableError):
        OpenTaskModeService.check_tools([OpenDailyToolPayload(id=39, tool_key="other")], config)


def test_open_api_daily_chat_still_drops_skills():
    """Regression (spec AC-46, design Q12): daily chat over the Open API mounts no skills."""
    from bisheng.workstation.domain.services import chat_service

    source = inspect.getsource(chat_service)
    assert 'data.model_copy(update={"skills": [], "task_mode": False})' in source


async def test_assistant_candidates_include_a_switched_off_skill(monkeypatch):
    """T210 / INV-ASST-02: the builder picks among skills they may use, ignoring their own chat switches."""
    from bisheng.linsight.application.assistant_skills import AssistantSkillsPort
    from bisheng.linsight.domain.services.user_skills import UserSkillsService

    row = SimpleNamespace(id=3, name="he-tong", display_name="合同", enabled=True, owner_user_id=0, source="manual")
    repository = SimpleNamespace(alist_candidates=AsyncMock(return_value=[row]))
    monkeypatch.setattr("bisheng.utils.http_middleware._check_is_global_super", AsyncMock(return_value=False))
    monkeypatch.setattr(
        "bisheng.permission.application.business_authorization.batch_check_business_actions",
        AsyncMock(return_value={"3": {"visible"}}),
    )
    monkeypatch.setattr(UserSkillsService, "explicit_states", AsyncMock(return_value={3: False}))
    editor = SimpleNamespace(user_id=USER)
    assert [item.skill_id for item in await AssistantSkillsPort(repository).candidates(editor)] == [3]
