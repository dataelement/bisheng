"""Validate application facts before delegating exact actions to F048."""

from bisheng.app_runtime.domain.schemas.app_authorization import (
    APP_ACTIONS,
    MANAGEMENT_ACTIONS,
    AppOperation,
    required_actions,
)
from bisheng.common.errcode.app_factory import AppNotFoundError
from bisheng.common.errcode.permission import InvalidCatalogActionError, PermissionDeniedError
from bisheng.core.context.tenant import get_admin_scope_tenant_id, get_is_management_api
from bisheng.open_api.application.access_context import get_current_open_api_principal
from bisheng.permission.application.business_authorization import (
    batch_check_business_actions,
    check_business_action,
)
from bisheng.permission.application.identity import (
    PermissionActor,
    get_current_permission_actor,
    reset_current_permission_actor,
    resolve_permission_actor,
    set_current_permission_actor,
)

#: F007: how an enterprise workbench's actions reach the cloud service bound to it
#: (plan v1.4 §3.4 「谁能看、能做什么」). ``visible`` alone buys nothing here: a viewer
#: uses the workbench in the Desktop and never enters the management page.
WORKBENCH_TO_APP_ACTIONS: dict[str, tuple[str, ...]] = {
    "manage_permission": ("edit", "publish", "unpublish", "manage_permission"),
    "delete": ("delete",),
}


def is_cloud_workbench(app) -> bool:
    return getattr(app, "kind", None) == "workbench"


class AppAuthorizationService:
    """Application policy owns validity; F048 alone owns permission decisions."""

    @staticmethod
    async def load_app(app_id: str):
        from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeDeliveryRepository

        return await RuntimeDeliveryRepository().get_application(app_id)

    @staticmethod
    async def resolve_actor(identity) -> PermissionActor:
        principal = get_current_open_api_principal()
        contextual_actor = get_current_permission_actor()
        if principal is not None:
            if contextual_actor is None or (
                contextual_actor.subject_type,
                contextual_actor.subject_id,
                contextual_actor.tenant_id,
            ) != (
                principal.authorization_subject_type,
                principal.authorization_subject_id,
                principal.tenant_id,
            ):
                raise PermissionDeniedError(reason="authenticated_actor_unavailable")
            return contextual_actor
        if isinstance(identity, PermissionActor):
            return identity
        if contextual_actor is not None and contextual_actor.subject_type != "user":
            raise PermissionDeniedError(reason="authenticated_actor_unavailable")
        return await resolve_permission_actor(identity)

    @staticmethod
    def validate_facts(app, actor: PermissionActor) -> None:
        scope = get_admin_scope_tenant_id() if get_is_management_api() else None
        tenant_id = scope if scope is not None else actor.tenant_id
        if (
            app is None
            or not getattr(app, "id", None)
            or getattr(app, "state", None) not in {"draft", "online", "pending_capacity", "stopped"}
            or int(getattr(app, "tenant_id", 0) or 0) != int(tenant_id)
            or int(getattr(app, "owner_user_id", 0) or 0) <= 0
            or (int(tenant_id) != actor.tenant_id and not actor.super_admin)
        ):
            raise AppNotFoundError()

    @classmethod
    async def authorize_app(cls, identity, app_id: str, operation: AppOperation | str, *, resume: bool = False):
        app = await cls.load_app(app_id)
        if app is not None and app.id != app_id:
            raise AppNotFoundError()
        return await cls.authorize_loaded_app(identity, app, operation, resume=resume)

    @classmethod
    async def authorize_loaded_app(
        cls, identity, app, operation: AppOperation | str, *, resume: bool = False, external: bool = False
    ):
        try:
            purpose = AppOperation(operation)
        except ValueError as exc:
            raise PermissionDeniedError(reason="unsupported_operation") from exc
        actor = await cls.resolve_actor(identity)
        cls.validate_facts(app, actor)
        if (
            getattr(app, "kind", None) == "external"
            and not external
            and purpose
            not in (
                AppOperation.GRANT_MANAGE,
                AppOperation.WITHDRAW,
            )
        ):
            raise AppNotFoundError()
        if is_cloud_workbench(app):
            # F007: the cloud service of a cloud workbench is governed by the enterprise
            # workbench it is bound to. Its own grant management is closed so the two
            # permission sets cannot drift apart (plan v1.4 §4.4).
            if purpose is AppOperation.GRANT_MANAGE:
                raise PermissionDeniedError(reason="use_workbench_permission")
            granted = await cls._cloud_workbench_actions(identity, actor, app)
            if purpose is AppOperation.MANAGEMENT_READ:
                if MANAGEMENT_ACTIONS.intersection(granted):
                    return app
                raise PermissionDeniedError(
                    reason="management_action_required", required_actions=sorted(MANAGEMENT_ACTIONS)
                )
            actions = required_actions(purpose, resume=resume)
            if not set(actions).issubset(granted):
                raise PermissionDeniedError(reason="action_required", required_actions=list(actions))
            return app
        if purpose is AppOperation.MANAGEMENT_READ:
            for action in APP_ACTIONS:
                if action not in MANAGEMENT_ACTIONS:
                    continue
                try:
                    allowed = await check_business_action(
                        identity, resource_type="app", resource_id=app.id, action=action, actor=actor
                    )
                except InvalidCatalogActionError:
                    # Disabled actions contribute no permission to this OR query.
                    continue
                if allowed:
                    return app
            raise PermissionDeniedError(
                reason="management_action_required", required_actions=sorted(MANAGEMENT_ACTIONS)
            )
        actions = required_actions(purpose, resume=resume)
        for action in actions:
            if not await check_business_action(
                identity, resource_type="app", resource_id=app.id, action=action, actor=actor
            ):
                raise PermissionDeniedError(reason="action_required", required_actions=list(actions))
        return app

    @classmethod
    async def management_actions(cls, identity, loaded_apps) -> dict[str, frozenset[str]]:
        actor = await cls.resolve_actor(identity)
        candidates = []
        workbenches = []
        for app in loaded_apps:
            try:
                cls.validate_facts(app, actor)
            except AppNotFoundError:
                continue
            candidates.append(app.id)
            if is_cloud_workbench(app):
                workbenches.append(app)
        if not candidates:
            return {}
        token = set_current_permission_actor(actor)
        try:
            actions = await batch_check_business_actions(
                identity, resource_type="app", resource_ids=candidates, actions=APP_ACTIONS
            )
            actions = dict(actions)
            for app in workbenches:
                # F007: a cloud workbench's managers reach its service through the
                # enterprise workbench's grants (plan v1.4 §4.4).
                mapped = await cls._bound_workbench_actions(identity, actor, app)
                actions[app.id] = frozenset(actions.get(app.id, frozenset())) | mapped
        finally:
            reset_current_permission_actor(token)
        return {app_id: value for app_id, value in actions.items() if MANAGEMENT_ACTIONS.intersection(value)}

    @classmethod
    async def _cloud_workbench_actions(cls, identity, actor, app) -> frozenset[str]:
        """The application's own actions plus those derived from the bound workbench (F007)."""
        token = set_current_permission_actor(actor)
        try:
            own = await batch_check_business_actions(
                identity, resource_type="app", resource_ids=[app.id], actions=APP_ACTIONS
            )
            return frozenset(own.get(app.id, frozenset())) | await cls._bound_workbench_actions(identity, actor, app)
        finally:
            reset_current_permission_actor(token)

    @staticmethod
    async def _bound_workbench_actions(identity, actor, app) -> frozenset[str]:
        """Map the bound enterprise workbench's F048 actions onto application actions.

        A manager (``manage_permission`` on the workbench) may read, maintain, disable /
        enable and grant; the owner (``delete``) may also delete. Administrators already
        hold every action on both sides. No binding, or no grant, maps to nothing.
        """
        from starlette.concurrency import run_in_threadpool

        from bisheng.core.database import get_sync_db_session
        from bisheng.dsh_market.domain.permission import WORKBENCH_RESOURCE_TYPE
        from bisheng.dsh_market.domain.workbench_repository import WorkbenchRepository

        binding = await run_in_threadpool(
            WorkbenchRepository(get_sync_db_session).cloud_binding, int(app.tenant_id or 0), app.id
        )
        if not binding:
            return frozenset()
        granted = await batch_check_business_actions(
            identity,
            resource_type=WORKBENCH_RESOURCE_TYPE,
            resource_ids=[binding["id"]],
            actions=WORKBENCH_TO_APP_ACTIONS.keys(),
        )
        mapped: set[str] = set()
        for action in granted.get(binding["id"], frozenset()):
            mapped.update(WORKBENCH_TO_APP_ACTIONS.get(action, ()))
        return frozenset(mapped)
