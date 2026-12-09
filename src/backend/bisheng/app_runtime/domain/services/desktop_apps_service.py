"""Desktop identity adapters for the hosted-app catalog and the natural-person publish path.

v3.1.0 F004 (cloud workbench plan v1.4 §4.11): the Desktop-only ticket / session
launch is retired (F001), but the Desktop publish path stays, so ``require``
keeps serving ``DesktopPublishService``.
"""

from dataclasses import dataclass

from bisheng.common.errcode.app_factory import AppNotFoundError
from bisheng.common.errcode.dsh import DshUserDisabledError
from bisheng.dsh.domain.services.access import principal_scope
from bisheng.user.application.dsh_session import validate_desktop_session


async def current_global_super(user_id):
    # Reuse the same current FGA/RBAC facts as the normal hosted-app entry.
    from bisheng.utils.http_middleware import _check_is_global_super

    return await _check_is_global_super(user_id)


async def require_action(actor, **target):
    from bisheng.permission.application.business_authorization import require_business_action

    await require_business_action(actor, **target)


async def check_action(actor, **target):
    from bisheng.permission.application.business_authorization import check_business_action

    return await check_business_action(actor, **target)


@dataclass(frozen=True)
class DesktopActor:
    user_id: int
    tenant_id: int
    user_name: str
    is_global_super: bool = False


class DesktopAppsService:
    def __init__(self, runtime, repository):
        self.runtime, self.repository = runtime, repository

    async def actor(self, principal):
        with principal_scope(principal):
            await validate_desktop_session(self.runtime, principal)
            identity = await self.runtime.identity.check(principal.tenant_id, principal.user_id)
            if not identity.active or (identity.tenant_id, identity.user_id) != (
                principal.tenant_id,
                principal.user_id,
            ):
                raise DshUserDisabledError()
            return DesktopActor(
                int(principal.user_id),
                int(principal.tenant_id),
                identity.user.username,
                bool(await current_global_super(int(principal.user_id))),
            )

    async def require(self, principal, app_id, *actions):
        with principal_scope(principal):
            actor = await self.actor(principal)
            app = await self.repository.get(app_id)
            if app is None or app.state == "deleted" or int(app.tenant_id) != actor.tenant_id:
                raise AppNotFoundError()
            if getattr(app, "kind", "app") == "workbench":
                from bisheng.app_runtime.domain.services.app_authorization_service import AppAuthorizationService
                from bisheng.common.errcode.permission import PermissionDeniedError

                granted = await AppAuthorizationService.management_actions(actor, [app])
                if not set(actions).issubset(granted.get(app.id, frozenset())):
                    raise PermissionDeniedError(reason="action_required", required_actions=list(actions))
            else:
                for action in actions:
                    await require_action(actor, resource_type="app", resource_id=app.id, action=action)
            return actor, app

    async def page(self, principal, *, after=None):
        with principal_scope(principal):
            actor = await self.actor(principal)
            return await workbench_page(actor, self.repository, after=after)


async def workbench_page(actor, repository, *, after=None):
    """Desktop catalog: same tenant, online, visible to the actor (spec AC-22 / INV-2).

    ``use`` is the legacy alias of ``visible`` (``normalize_legacy_action``), the
    action the app square filters by. The square also lists stopped apps;
    Desktop lists online ones only. The id keyset and response shape are what
    BISHENG Desktop 1.3.0 validates — keep them (design 决策 3).
    """
    rows, cursor = await repository.page(after=after)
    items = []
    for app in rows:
        if int(app.tenant_id) != actor.tenant_id or app.state != "online":
            continue
        if getattr(app, "kind", "app") == "workbench":
            # F005: cloud workbenches reach Desktop through the enterprise market, not this catalog.
            continue
        if await check_action(actor, resource_type="app", resource_id=app.id, action="visible"):
            items.append(
                {
                    "id": app.id,
                    "name": app.name,
                    "slug": app.slug,
                    "description": app.description,
                    "state": app.state,
                    "version_id": app.current_version_id,
                    "entry_path": f"/apps/{app.slug}/",
                }
            )
    return {"items": items, "next_cursor": cursor}
