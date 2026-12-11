"""Natural-person submission adapter; no service credential is issued.

v3.1.0 F005 (cloud workbench plan v1.4 §4.3): a first cloud workbench publish
needs the 插件和工作台 → 使用云端服务 menu toggle; an update needs manager level
on the enterprise workbench the hosted app is bound to. Administrators pass.
"""

from dataclasses import dataclass
from types import SimpleNamespace

from starlette.concurrency import run_in_threadpool

from bisheng.app_publish.domain.services.publish_pipeline_service import PublishPipelineService
from bisheng.common.errcode.app_factory import AppStateConflictError
from bisheng.common.errcode.app_publish import (
    AppCloudWorkbenchManageRequiredError,
    AppCloudWorkbenchPermissionError,
    AppNotOwnedBySubjectError,
)
from bisheng.dsh.domain.services.access import principal_scope


@dataclass(frozen=True)
class DesktopPublishIdentity:
    tenant_id: int
    resource_owner_user_id: int
    effective_user_id: int
    actor_id: int
    actor_name: str
    actor_kind: str = "natural_person"
    credential_id: None = None
    source: str = "desktop"
    is_global_super: bool = False
    _runtime_credential_reference: dict | None = None

    @property
    def user_id(self):
        return self.effective_user_id


def publish_identity(actor, owner_user_id, principal):
    return DesktopPublishIdentity(
        actor.tenant_id,
        owner_user_id,
        actor.user_id,
        actor.user_id,
        actor.user_name,
        is_global_super=bool(getattr(actor, "is_global_super", False)),
        _runtime_credential_reference={"kind": "dsh_session", "principal": principal.model_dump()},
    )


async def _is_administrator(actor) -> bool:
    from bisheng.common.permission_identity import check_tenant_admin

    return bool(getattr(actor, "is_global_super", False)) or await check_tenant_admin(actor.user_id, actor.tenant_id)


async def _holds_cloud_menu(actor) -> bool:
    from bisheng.database.models.role_access import WebMenuResource
    from bisheng.user.domain.services.auth import LoginUser

    return await LoginUser.effective_web_menu_contains(actor.user_id, WebMenuResource.PLUGIN_WORKBENCH_CLOUD.value)


async def _manages_bound_workbench(actor, app) -> bool | None:
    """Manager level on the enterprise workbench bound to ``app``; ``None`` when nothing is bound yet.

    A cloud workbench is registered as an enterprise workbench only once it goes online. A draft
    whose first attempt failed (platform check, capacity, a rejected approval) has no record, so
    "manager of the bound workbench" is not a question that can be asked of it.
    """
    from bisheng.dsh_market.domain import permission as market_permission
    from bisheng.dsh_market.infrastructure import get_workbench_service

    repository = get_workbench_service().repository
    record = await run_in_threadpool(repository.permission_record_for_app, actor.tenant_id, app.id)
    if record is None:
        return None
    market_actor = SimpleNamespace(
        user_id=actor.user_id, tenant_id=actor.tenant_id, global_super=bool(getattr(actor, "is_global_super", False))
    )
    manageable = await market_permission._actionable_ids(
        market_actor,
        market_permission.WORKBENCH_RESOURCE_TYPE,
        [market_permission.MarketPermissionRecord(**record)],
        market_permission.MANAGE_ACTION,
    )
    return record["id"] in manageable


def cloud_workbench_gate(actor):
    """The Desktop entrance's manifest gate (F005): only cloud workbenches are gated."""

    async def gate(manifest, app):
        if not getattr(manifest, "is_workbench", False):
            return
        if await _is_administrator(actor):
            return
        manages = None if app is None else await _manages_bound_workbench(actor, app)
        if manages is None:
            # A first publish, or a new attempt on a draft that never went online (the caller
            # already checked the actor may edit and publish that application): the cloud menu
            # is the gate, as for any first publish.
            if not await _holds_cloud_menu(actor):
                raise AppCloudWorkbenchPermissionError()
        elif not manages:
            raise AppCloudWorkbenchManageRequiredError()

    return gate


class DesktopPublishService:
    def __init__(self, apps):
        self.apps = apps

    async def accept(
        self,
        principal,
        package_path,
        *,
        app_id=None,
        base_version_id=None,
        confirm_schema_change=False,
        release_notes=None,
    ):
        with principal_scope(principal):
            if app_id:
                actor, app = await self.apps.require(principal, app_id, "edit", "publish")
                owner = int(app.owner_user_id)
                if app.current_version_id != base_version_id:
                    raise AppStateConflictError(
                        msg="The published version changed. Fetch source again and merge your changes.",
                        details={"reason": "base_version_changed"},
                    )
            else:
                actor = await self.apps.actor(principal)
                owner = actor.user_id
                if base_version_id is not None:
                    raise AppNotOwnedBySubjectError(details={"reason": "unexpected_base_version"})
            return await PublishPipelineService.accept(
                package_path=package_path,
                principal=publish_identity(actor, owner, principal),
                app_id=app_id,
                confirm_schema_change=confirm_schema_change,
                release_notes=release_notes,
                base_version_id=base_version_id,
                check_base_version=bool(app_id),
                manifest_gate=cloud_workbench_gate(actor),
            )

    async def detail(self, principal, app_id):
        """What the Desktop needs about one of the employee's own applications (F009).

        A project whose publish record names the application but not its last
        deployment (a refused attempt leaves it that way) still has to submit the
        next version against the version that is online; this is where it reads it.
        """
        with principal_scope(principal):
            _actor, app = await self.apps.require(principal, app_id, "edit")
            return {
                "app_id": app.id,
                "slug": app.slug,
                "name": app.name,
                "kind": getattr(app, "kind", None) or "app",
                "state": app.state,
                "current_version_id": app.current_version_id,
                "pending_version_id": app.pending_version_id,
            }

    async def status(self, principal, app_id, deployment_id):
        with principal_scope(principal):
            actor, app = await self.apps.require(principal, app_id, "edit")
            result = await PublishPipelineService.get_deployment_status(
                deployment_id, principal=publish_identity(actor, int(app.owner_user_id), principal)
            )
            if result.get("app_id") != app_id:
                raise AppNotOwnedBySubjectError()
            return result
