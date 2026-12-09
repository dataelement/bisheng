"""F009: the Desktop reads three facts before writing a workbench development instruction."""

from types import SimpleNamespace

import pytest

from bisheng.dsh.api.endpoints import workbench_cloud as module


@pytest.fixture
def facts(monkeypatch):
    state = SimpleNamespace(
        runtime=True, admin=False, identity_admin=False, menu=False, apply_mode=False, pending=None, user=object()
    )

    async def load_effective_roles(user_id, **kwargs):
        return SimpleNamespace(is_identity_admin=state.identity_admin)

    async def check_tenant_admin(user_id, tenant_id):
        return state.admin

    async def effective_web_menu_contains(user_id, key):
        assert key == "plugin_workbench_cloud"
        return state.menu

    async def compute_menu_approval_mode_for_menu(user, key):
        assert key == "plugin_workbench_cloud"
        return state.apply_mode

    async def aget_user(user_id):
        return state.user

    async def find_duplicate_active_instance(*, tenant_id, scenario_code, business_key, applicant_user_id):
        assert scenario_code == "menu_access_request"
        assert business_key == f"menu:plugin_workbench_cloud:user:{applicant_user_id}"
        return state.pending

    import bisheng.common.permission_identity as identity
    from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
    from bisheng.user.domain.models.user import UserDao
    from bisheng.user.domain.services.auth import LoginUser

    monkeypatch.setattr(identity, "check_tenant_admin", check_tenant_admin)
    import bisheng.role.application.effective_roles as effective_roles

    monkeypatch.setattr(effective_roles, "load_effective_roles", load_effective_roles)
    monkeypatch.setattr(LoginUser, "effective_web_menu_contains", staticmethod(effective_web_menu_contains))
    monkeypatch.setattr(
        LoginUser, "compute_menu_approval_mode_for_menu", staticmethod(compute_menu_approval_mode_for_menu)
    )
    monkeypatch.setattr(UserDao, "aget_user", staticmethod(aget_user))
    monkeypatch.setattr(
        ApprovalInstanceRepository, "find_duplicate_active_instance", staticmethod(find_duplicate_active_instance)
    )
    monkeypatch.setattr(module.settings.app_runtime, "enabled", True)
    return state


async def test_employee_with_the_cloud_menu_may_build_cloud_workbenches(facts):
    facts.menu = True
    result = await module.workbench_cloud_context(7, 2)
    assert result == {
        "runtime_enabled": True,
        "administrator": False,
        "cloud_allowed": True,
        "menu_key": "plugin_workbench_cloud",
        "can_apply": False,
        "pending_application": None,
    }


async def test_administrators_never_need_the_menu(facts):
    facts.admin = True
    result = await module.workbench_cloud_context(7, 2)
    assert result["cloud_allowed"] is True and result["administrator"] is True
    assert result["can_apply"] is False


async def test_the_platform_administrator_counts_as_an_administrator_too(facts):
    """The super administrator holds the identity admin role, not a tenant-admin record."""
    facts.admin = False
    facts.identity_admin = True
    result = await module.workbench_cloud_context(1, 1)
    assert result["administrator"] is True and result["cloud_allowed"] is True


async def test_employee_without_the_menu_learns_whether_an_application_is_possible(facts, monkeypatch):
    facts.apply_mode = True
    facts.pending = SimpleNamespace(id=51, status="pending")
    monkeypatch.setattr(module.settings.app_runtime, "enabled", False)
    result = await module.workbench_cloud_context(7, 2)
    assert result["runtime_enabled"] is False
    assert result["cloud_allowed"] is False
    assert result["can_apply"] is True
    assert result["pending_application"] == {"instance_id": 51, "status": "pending"}


async def test_role_without_online_application_reports_it(facts):
    facts.apply_mode = False
    result = await module.workbench_cloud_context(7, 2)
    assert result["can_apply"] is False and result["pending_application"] is None


async def test_unknown_user_cannot_apply(facts):
    facts.user = None
    facts.apply_mode = True
    result = await module.workbench_cloud_context(7, 2)
    assert result["can_apply"] is False
