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


@pytest.mark.parametrize("switch,value", [("set_status", False), ("set_auto_enabled", True)])
async def test_ineligible_clears_recommendation_and_recovery_does_not_restore(env, switch, value):  # noqa: F811
    service = SkillService(store=env.store)
    change = getattr(service, switch)
    await service.set_recommended("he-tong", True)
    assert next(s for s in await service.get_selectable(USER) if s.name == "he-tong").recommended
    assert await change("he-tong", value) is True
    assert "he-tong" not in {s.name for s in await service.get_selectable(USER)}
    with pytest.raises(SkillValidationError):
        await service.set_recommended("he-tong", True)
    assert await change("he-tong", not value) is False
    assert not next(s for s in await service.get_selectable(USER) if s.name == "he-tong").recommended


async def test_shadowing_does_not_inherit_recommendation(env):  # noqa: F811
    service = SkillService(store=env.store)
    await service.set_recommended("pdf", True)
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
