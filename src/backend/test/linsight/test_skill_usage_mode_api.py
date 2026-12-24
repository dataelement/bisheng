"""F006 T205: the skill usage-mode interface and the picker's ``selectable`` list.

Reuses the sqlite fixture of ``test_personal_skill_provisioning``: tenant skills
``pdf`` and ``he-tong``, a personal ``pdf`` of USER, all visible to USER.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.linsight import SkillValidationError
from bisheng.common.errcode.tool import ToolUsageModeMigratingError
from bisheng.linsight.domain.models.linsight_skill import LinsightSkillDao
from bisheng.linsight.domain.services.skill_service import SkillService
from bisheng.tool.domain.services import user_availability
from test.linsight.test_personal_skill_provisioning import USER, env  # noqa: F401


@pytest.fixture
def marker(monkeypatch):
    state = {"phase": "done"}

    async def read(tenant_id):
        return state["phase"]

    monkeypatch.setattr(user_availability, "_aread_marker", read)
    return state


async def test_usage_mode_is_exclusive_and_clears_recommendation(env, marker):  # noqa: F811
    service = SkillService(store=env.store)
    await LinsightSkillDao.update_switches("he-tong", recommended=True)
    result = await service.set_usage_mode("he-tong", "auto")
    assert result == {
        "ok": True,
        "usage_mode": "auto",
        "default_checked": False,
        "auto_enabled": True,
        "recommendation_cleared": True,
    }
    row = await LinsightSkillDao.get_by_name("he-tong")
    assert (row.auto_enabled, row.default_checked, row.recommended) == (True, False, False)
    await service.set_usage_mode("he-tong", "default")
    row = await LinsightSkillDao.get_by_name("he-tong")
    assert (row.auto_enabled, row.default_checked) == (False, True)
    await service.set_usage_mode("he-tong", "optional")
    row = await LinsightSkillDao.get_by_name("he-tong")
    assert (row.auto_enabled, row.default_checked) == (False, False)


async def test_disabled_skill_rejects_usage_mode(env, marker):  # noqa: F811
    await LinsightSkillDao.set_enabled("he-tong", False)
    with pytest.raises(SkillValidationError):
        await SkillService(store=env.store).set_usage_mode("he-tong", "default")


async def test_legacy_routes_still_work_and_stay_exclusive(env, marker):  # noqa: F811
    """F005 e2e still calls /auto-enabled; both legacy routes go through update_switches."""
    service = SkillService(store=env.store)
    await service.set_default_checked("he-tong", True)
    await service.set_auto_enabled("he-tong", True)
    row = await LinsightSkillDao.get_by_name("he-tong")
    assert (row.auto_enabled, row.default_checked) == (True, False)


@pytest.mark.parametrize("phase", [None, "unknown"])
async def test_before_phase_a_returns_migrating(env, marker, phase):  # noqa: F811
    marker["phase"] = phase
    service = SkillService(store=env.store)
    for call in (
        service.set_usage_mode("he-tong", "default"),
        service.set_default_checked("he-tong", True),
        service.set_auto_enabled("he-tong", True),
    ):
        with pytest.raises(ToolUsageModeMigratingError):
            await call
    row = await LinsightSkillDao.get_by_name("he-tong")
    assert (row.auto_enabled, row.default_checked) == (False, False)


async def test_selectable_lists_opened_and_unopened_recommended(env, marker, monkeypatch):  # noqa: F811
    service = SkillService(store=env.store)
    await service.set_usage_mode("he-tong", "default")
    await LinsightSkillDao.update_switches("he-tong", recommended=True)
    # pdf: the personal copy of USER shadows the tenant one; USER never switched anything.
    rows = {row.name: row for row in await service.get_selectable(USER)}
    assert rows["he-tong"].enabled and rows["he-tong"].default_checked and rows["he-tong"].id == env.contract.id
    monkeypatch.setattr(
        "bisheng.linsight.domain.services.user_skills.SkillAvailabilityRepository.explicit_states",
        AsyncMock(return_value={env.contract.id: False}),
    )
    rows = {row.name: row for row in await service.get_selectable(USER)}
    # Recommended but turned off: still offered, marked not opened (AC-33).
    assert rows["he-tong"].enabled is False and rows["he-tong"].recommended
    await service.set_usage_mode("he-tong", "auto")
    assert "he-tong" not in {row.name for row in await service.get_selectable(USER)}
    await LinsightSkillDao.set_enabled("he-tong", False)
    assert "he-tong" not in {row.name for row in await service.get_selectable(USER)}


async def test_unopened_unrecommended_skill_is_not_selectable(env, marker):  # noqa: F811
    names = {row.name for row in await SkillService(store=env.store).get_selectable(USER)}
    # he-tong is optional and never switched on; the personal pdf is on by default.
    assert "he-tong" not in names
    assert "pdf" in names


def test_usage_mode_route_requires_tenant_admin():
    from bisheng.linsight.api.endpoints.skill import router

    route = next(r for r in router.routes if r.path.endswith("/usage-mode"))
    assert route.methods == {"PATCH"}
    assert UserPayload.get_tenant_admin_user in [d.call for d in route.dependant.dependencies]
