"""F007 — a cloud workbench's service is governed by the enterprise workbench bound to it.

* a manager of the workbench (``manage_permission``) reaches the service's management
  page with ``edit`` / ``publish`` / ``unpublish`` / ``manage_permission``; the owner
  (``delete``) also gets ``delete``; a viewer gets nothing (they use it in the Desktop);
* the application's own grants still count (the publisher owns the application too);
* the application's own grant management is closed for this kind;
* an ordinary application (``kind=app``) is untouched by any of this.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.app_runtime.domain.services import app_authorization_service as mod
from bisheng.common.errcode.permission import PermissionDeniedError
from bisheng.permission.application.identity import PermissionActor

ACTOR = PermissionActor(subject_type="user", subject_id=42, tenant_id=2)


@pytest.fixture
def world(monkeypatch):
    app = SimpleNamespace(id="svc", tenant_id=2, owner_user_id=81, state="online", kind="workbench")
    plain = SimpleNamespace(id="plain", tenant_id=2, owner_user_id=81, state="online", kind="app")
    grants = {"app": {}, "dsh_market_workbench": {}}
    calls = []

    async def batch(identity, *, resource_type, resource_ids, actions):
        calls.append((resource_type, list(resource_ids), list(actions)))
        return {rid: frozenset(grants[resource_type].get(rid, ())) for rid in resource_ids}

    async def single(identity, *, resource_type, resource_id, action, actor=None):
        return action in grants[resource_type].get(resource_id, ())

    monkeypatch.setattr(mod, "batch_check_business_actions", batch)
    monkeypatch.setattr(mod, "check_business_action", single)
    monkeypatch.setattr(mod.AppAuthorizationService, "resolve_actor", AsyncMock(return_value=ACTOR))
    bindings = {"svc": {"id": "wb-1", "tenant_id": 2, "revision": 3, "disabled": False}}
    monkeypatch.setattr(
        "bisheng.dsh_market.domain.workbench_repository.WorkbenchRepository.cloud_binding",
        lambda self, tenant, app_id: bindings.get(app_id),
    )
    return SimpleNamespace(app=app, plain=plain, grants=grants, calls=calls, bindings=bindings)


async def test_a_workbench_manager_gets_the_management_actions_of_the_service(world):
    world.grants["dsh_market_workbench"]["wb-1"] = {"visible", "manage_permission"}
    actions = await mod.AppAuthorizationService.management_actions(ACTOR, [world.app, world.plain])
    assert actions == {"svc": frozenset({"edit", "publish", "unpublish", "manage_permission"})}
    assert ("dsh_market_workbench", ["wb-1"], ["manage_permission", "delete"]) in world.calls
    assert await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.app, "management_read") is world.app
    assert await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.app, "stop") is world.app
    assert await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.app, "log_read") is world.app
    with pytest.raises(PermissionDeniedError):
        await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.app, "destroy")


async def test_the_workbench_owner_may_also_delete_and_own_app_grants_still_count(world):
    world.grants["dsh_market_workbench"]["wb-1"] = {"visible", "manage_permission", "delete"}
    actions = await mod.AppAuthorizationService.management_actions(ACTOR, [world.app])
    assert actions["svc"] == frozenset({"edit", "publish", "unpublish", "manage_permission", "delete"})
    assert await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.app, "destroy") is world.app
    world.grants["dsh_market_workbench"]["wb-1"] = set()
    world.grants["app"]["svc"] = {"edit"}
    assert (await mod.AppAuthorizationService.management_actions(ACTOR, [world.app]))["svc"] == frozenset({"edit"})
    assert await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.app, "metadata_edit") is world.app


async def test_a_viewer_or_an_unbound_service_gets_nothing(world):
    world.grants["dsh_market_workbench"]["wb-1"] = {"visible"}
    assert await mod.AppAuthorizationService.management_actions(ACTOR, [world.app]) == {}
    with pytest.raises(PermissionDeniedError):
        await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.app, "management_read")
    world.grants["dsh_market_workbench"]["wb-1"] = {"manage_permission"}
    world.bindings.clear()
    assert await mod.AppAuthorizationService.management_actions(ACTOR, [world.app]) == {}


async def test_grant_management_of_the_service_itself_is_closed(world):
    world.grants["app"]["svc"] = set(mod.APP_ACTIONS)
    world.grants["dsh_market_workbench"]["wb-1"] = {"manage_permission", "delete"}
    with pytest.raises(PermissionDeniedError) as excinfo:
        await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.app, "grant_manage")
    assert excinfo.value.kwargs.get("reason") == "use_workbench_permission"
    # An ordinary application keeps its own grant management.
    world.grants["app"]["plain"] = {"manage_permission"}
    assert await mod.AppAuthorizationService.authorize_loaded_app(ACTOR, world.plain, "grant_manage") is world.plain
    assert not any(kind == "dsh_market_workbench" and ids == ["plain"] for kind, ids, _ in world.calls)


async def test_the_detail_of_a_cloud_workbench_service_carries_its_bound_workbench(monkeypatch):
    from bisheng.app_runtime.domain.services import app_query_service as query

    app = SimpleNamespace(
        id="svc",
        tenant_id=2,
        owner_user_id=81,
        state="online",
        kind="workbench",
        slug="notes",
        name="便签",
        description="",
        logo=None,
        current_version_id="v1",
        pending_version_id=None,
        create_time=None,
        update_time=None,
    )
    monkeypatch.setattr(query.AppQueryService, "_load_visible", AsyncMock(return_value=app))
    monkeypatch.setattr(
        mod.AppAuthorizationService,
        "management_actions",
        AsyncMock(return_value={"svc": frozenset({"edit", "unpublish"})}),
    )
    view = {
        "id": "wb-1",
        "revision": 3,
        "package_name": "dsh-notes",
        "workbench_key": "example/notes",
        "legacy_id": None,
        "identity_kind": "repository",
        "display_name": "便签",
        "current_version": {"id": "x", "version": "1.0.0"},
        "source": "cloud",
        "publisher_user_id": 81,
        "publisher_name": "zhangsan",
        "disabled": False,
        "review_state": "approved",
        "updated_at": "2026-11-27T00:00:00",
        "screenshots": [],
    }
    monkeypatch.setattr(
        "bisheng.dsh_market.domain.workbench_repository.WorkbenchRepository.cloud_binding",
        lambda self, tenant, app_id: {"id": "wb-1", "revision": 3, "disabled": False} if app_id == "svc" else None,
    )
    monkeypatch.setattr(
        "bisheng.dsh_market.domain.workbench_repository.WorkbenchRepository.get",
        lambda self, tenant, workbench_id: view if workbench_id == "wb-1" else None,
    )
    detail = await query.AppQueryService.get_detail("svc", actor=ACTOR)
    assert detail["kind"] == "workbench" and detail["allowed_actions"] == ["edit", "unpublish"]
    assert detail["workbench"]["id"] == "wb-1" and detail["workbench"]["publisher_name"] == "zhangsan"
    assert detail["workbench"]["current_version"] == {"id": "x", "version": "1.0.0"}
    assert "screenshots" not in detail["workbench"]
    app.kind = "app"
    plain = await query.AppQueryService.get_detail("svc", actor=ACTOR)
    assert plain["kind"] == "app" and "workbench" not in plain
