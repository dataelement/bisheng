"""Bindings are transactional, tenant-owned and preserve original personal owners."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlmodel import select

from bisheng.assistant.domain.models.runtime import AssistantSkillBinding
from bisheng.assistant.domain.schemas.runtime import SkillBindingSummary
from bisheng.assistant.domain.services.skill_binding_service import SkillBindingService


async def test_unconfigured_skill_save_does_not_initialize_skill_storage(runtime_db, runtime_context, monkeypatch):
    from unittest.mock import Mock

    from bisheng.linsight.application import assistant_skills

    storage = Mock(side_effect=AssertionError("ordinary assistant edits must not initialize skill storage"))
    monkeypatch.setattr(assistant_skills, "SkillStore", storage)
    service = SkillBindingService()
    async with runtime_db.sessions() as session, session.begin():
        assert await service.save(session, "assistant-a", None, SimpleNamespace(user_id=7)) == []
    storage.assert_not_called()


async def test_none_preserves_and_empty_list_clears_only_target(runtime_db, runtime_context):
    async with runtime_db.sessions() as session, session.begin():
        session.add(
            AssistantSkillBinding(
                tenant_id=101,
                assistant_id="assistant-a",
                skill_id=2,
                kind="personal",
                owner_user_id=10,
                selected_by=10,
                name_snapshot="Original",
            )
        )
        session.add(
            AssistantSkillBinding(
                tenant_id=101, assistant_id="other", skill_id=3, kind="tenant", selected_by=7, name_snapshot="Other"
            )
        )
    port = SimpleNamespace(validate_new_bindings=AsyncMock(return_value=[]))
    service = SkillBindingService(port=port)
    async with runtime_db.sessions() as session, session.begin():
        kept = await service.save(session, "assistant-a", None, SimpleNamespace(user_id=7))
        assert kept[0].owner_user_id == 10
        port.validate_new_bindings.assert_not_awaited()
        await service.save(session, "assistant-a", [], SimpleNamespace(user_id=7))
    async with runtime_db.sessions() as session:
        rows = list((await session.execute(select(AssistantSkillBinding))).scalars())
    assert [row.assistant_id for row in rows] == ["other"]


async def test_retained_personal_owner_is_not_replaced_by_current_editor(runtime_db, runtime_context):
    original = SkillBindingSummary(skill_id=2, name="Original", kind="personal", owner_user_id=10)
    port = SimpleNamespace(validate_new_bindings=AsyncMock(return_value=[original]))
    service = SkillBindingService(port=port)
    async with runtime_db.sessions() as session, session.begin():
        await service.save(session, "assistant-a", [2], SimpleNamespace(user_id=7))
    async with runtime_db.sessions() as session:
        row = (await session.execute(select(AssistantSkillBinding))).scalar_one()
    assert row.owner_user_id == 10 and row.selected_by == 7
