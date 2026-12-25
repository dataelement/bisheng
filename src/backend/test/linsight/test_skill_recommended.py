"""Exercise the real switch transaction and the user's selectable list."""

from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.linsight import SkillNotFoundError, SkillValidationError
from bisheng.linsight.domain.models.linsight_skill import LinsightSkillDao
from bisheng.linsight.domain.services.skill_service import SkillService
from test.linsight.test_personal_skill_provisioning import USER, env  # noqa: F401


@pytest.fixture(autouse=True)
def usage_modes_writable(monkeypatch):
    """F006: backfill phase A has committed, so usage-mode switches are accepted."""
    from bisheng.tool.domain.services import user_availability

    async def marker(tenant_id):
        return "modes"

    monkeypatch.setattr(user_availability, "_aread_marker", marker)


@pytest.mark.parametrize("switch", ["status", "usage_mode"])
async def test_ineligible_clears_recommendation_and_recovery_does_not_restore(env, switch):  # noqa: F811
    service = SkillService(store=env.store)

    async def change(eligible: bool) -> bool:
        if switch == "status":
            return await service.set_status("he-tong", eligible)
        result = await service.set_usage_mode("he-tong", "optional" if eligible else "auto")
        return result["recommendation_cleared"]

    await service.set_recommended("he-tong", True)
    assert next(s for s in await service.get_selectable(USER) if s.name == "he-tong").recommended
    assert await change(False) is True
    assert "he-tong" not in {s.name for s in await service.get_selectable(USER)}
    with pytest.raises(SkillValidationError):
        await service.set_recommended("he-tong", True)
    assert await change(True) is False
    assert not next(s for s in await service.get_selectable(USER) if s.name == "he-tong").recommended


async def test_shadowing_does_not_inherit_recommendation(env):  # noqa: F811
    service = SkillService(store=env.store)
    await service.set_recommended("pdf", True)
    # Same directory, different display names: neither hides the other.
    pdf = [s for s in await service.get_selectable(USER) if s.name == "pdf"]
    assert {s.id for s in pdf if s.recommended} == {env.enterprise.id}
    assert {s.id for s in pdf if not s.recommended} == {env.personal.id}
    env.personal.display_name = env.enterprise.display_name
    await LinsightSkillDao.update(env.personal)
    assert not next(s for s in await service.get_selectable(USER) if s.name == "pdf").recommended
    await LinsightSkillDao.set_enabled("pdf", False, owner_user_id=USER)
    assert next(s for s in await service.get_selectable(USER) if s.name == "pdf").recommended
    await service.set_recommended("pdf", False)
    assert not next(s for s in await service.get_selectable(USER) if s.name == "pdf").recommended
    with pytest.raises(SkillNotFoundError):
        await service.set_recommended("does-not-exist", True)


async def test_recommendation_does_not_bypass_personal_preference_or_permission(env, monkeypatch):  # noqa: F811
    service = SkillService(store=env.store)
    await service.set_recommended("he-tong", True)
    disabled = AsyncMock(return_value={env.contract.id: False})
    monkeypatch.setattr(
        "bisheng.linsight.domain.services.user_skills.SkillAvailabilityRepository.explicit_states", disabled
    )
    # F006 AC-33: a recommended skill the user turned off is still offered, marked not opened.
    assert {s.name: s.enabled for s in await service.get_selectable(USER)}["he-tong"] is False
    disabled.return_value = {}
    monkeypatch.setattr(
        "bisheng.permission.application.business_authorization.batch_check_business_actions",
        AsyncMock(return_value={}),
    )
    assert await service.get_selectable(USER) == []


async def test_personal_display_name_hides_recommendation_with_different_directory(env):  # noqa: F811
    from bisheng.linsight.domain.services.personal_skill_service import PersonalSkillService

    service = SkillService(store=env.store)
    center = PersonalSkillService(store=env.store)
    await service.set_recommended("he-tong", True)
    env.personal.display_name = env.contract.display_name
    await LinsightSkillDao.update(env.personal)
    rows = await service.get_selectable(USER)
    assert [row.id for row in rows if row.display_name == env.contract.display_name] == [env.personal.id]
    assert not any(row.recommended for row in rows)
    assert env.contract.id not in {row.id for row in (await center.list_center(USER)).enterprise}
    assert env.contract.id not in {row.id for row in await center.list_candidates(USER)}
    await LinsightSkillDao.set_enabled("pdf", False, owner_user_id=USER)
    assert any(row.id == env.contract.id and row.recommended for row in await service.get_selectable(USER))
