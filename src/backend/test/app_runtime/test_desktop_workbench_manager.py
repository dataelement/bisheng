"""Web and Desktop use the same bound-workbench management actions."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from bisheng.app_publish.domain.services import desktop_publish_service
from bisheng.app_runtime.domain.services.desktop_apps_service import DesktopAppsService
from bisheng.dsh.domain.services.access import DshPrincipal
from bisheng.permission.application import business_authorization
from test.app_runtime.test_workbench_app_authorization import ACTOR, mod
from test.app_runtime.test_workbench_app_authorization import world as world


async def test_workbench_manager_can_submit_through_desktop(world, monkeypatch, tmp_path):
    world.grants["dsh_market_workbench"]["wb-1"] = {"visible", "manage_permission"}
    world.app.current_version_id = "v1"
    assert await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.app, "release_submit") is world.app

    async def check(identity, *, resource_type, resource_id, action, actor=None):
        return action in world.grants[resource_type].get(resource_id, ())

    monkeypatch.setattr(business_authorization, "check_business_action", check)
    actor = SimpleNamespace(user_id=42, tenant_id=2, user_name="manager", is_global_super=False)
    service = DesktopAppsService(None, SimpleNamespace(get=AsyncMock(return_value=world.app)))
    monkeypatch.setattr(service, "actor", AsyncMock(return_value=actor))
    accepted = AsyncMock(return_value=SimpleNamespace(deployment_id="new-deployment"))
    monkeypatch.setattr(desktop_publish_service.PublishPipelineService, "accept", accepted)
    result = await desktop_publish_service.DesktopPublishService(service).accept(
        DshPrincipal(tenant_id="2", user_id="42", session_id="review"),
        tmp_path / "package.tgz",
        app_id=world.app.id,
        base_version_id="v1",
    )
    assert result.deployment_id == "new-deployment"
