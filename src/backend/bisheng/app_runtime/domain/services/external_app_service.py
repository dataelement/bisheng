from datetime import datetime
from uuid import uuid4

from loguru import logger

from bisheng.app_runtime.domain.constants import AppAuditAction
from bisheng.app_runtime.domain.repositories.external_app import external_app
from bisheng.app_runtime.domain.schemas.external_app import validate_target
from bisheng.app_runtime.domain.services.app_authorization_service import AppAuthorizationService
from bisheng.app_runtime.domain.services.app_provision_service import AppProvisionService
from bisheng.app_runtime.domain.services.app_state_service import AppStateService
from bisheng.common.errcode.app_factory import (
    AppEntryForbiddenError,
    AppEntryNotOnlineError,
    AppNotFoundError,
    AppOnlineCannotDeleteError,
    AppStateConflictError,
)
from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
from bisheng.database.models.user_link import UserLinkDao
from bisheng.permission.application.access import get_f048_resource_adapter
from bisheng.permission.application.business_authorization import check_business_action
from bisheng.workstation.domain.services.constants import USED_APP_RECENT_TYPE


def _tenant(user):
    return int(get_current_tenant_id() or user.tenant_id)


def _check_revision(link, revision):
    if link.pending_release_id or revision != link.revision:
        raise AppStateConflictError()


async def _authorize(user, app, operation):
    await AppAuthorizationService.authorize_loaded_app(user, app, operation, external=True)


def _status(app, link):
    return {"id": app.id, "state": app.state, "revision": link.revision, "pending": bool(link.pending_release_id)}


class ExternalAppService:
    @staticmethod
    async def create(user, data):
        app_id = await AppProvisionService.create_draft(
            name=data.name.strip(),
            description=data.description,
            logo=data.logo,
            kind="external",
            slug="external-" + uuid4().hex,
            external_url=data.external_url,
            owner_user_id=user.user_id,
            tenant_id=_tenant(user),
            actor=await AppAuthorizationService.resolve_actor(user),
        )
        return {"id": app_id, "revision": 1}

    @staticmethod
    async def detail(user, app_id, data=None):
        async with external_app(app_id, _tenant(user), write=data is not None) as (app, link):
            await _authorize(user, app, "metadata_edit")
            if data is not None:
                _check_revision(link, data.revision)
                app.name, app.description, app.logo = data.name.strip(), data.description, data.logo
                link.draft_url = data.external_url
                link.revision += 1
                app.update_time = datetime.now()
            result = dict(
                **_status(app, link),
                name=app.name,
                description=app.description,
                logo=app.logo,
                external_url=link.draft_url,
            )
        if data is not None:
            await AppStateService._audit(AppAuditAction.META_UPDATE, app, user)
        return result

    @staticmethod
    async def resolve_entry(user, app_id):
        async with external_app(app_id, user.tenant_id) as (app, link):
            if app.state != "online" or not link.published_url:
                raise AppEntryNotOnlineError()
            if not await check_business_action(user, resource_type="app", resource_id=app.id, action="visible"):
                raise AppEntryForbiddenError()
            try:
                url = validate_target(link.published_url)
            except ValueError:
                raise AppEntryNotOnlineError() from None
        try:
            UserLinkDao.touch_user_link(user_id=user.user_id, type=USED_APP_RECENT_TYPE, type_detail=app_id)
        except Exception:
            logger.warning("Could not record recent application {}", app_id)
        return {"url": url}

    @staticmethod
    async def publish(user, app_id, revision):
        from bisheng.app_publish.domain.services.publish_approval_service import dispatch, submit_external

        async with external_app(app_id, _tenant(user), write=True) as (app, link):
            await _authorize(user, app, "release_submit")
            _check_revision(link, revision)
            url = validate_target(link.draft_url)
            release_id = uuid4().hex
            approval = await submit_external(app, user, url, revision, release_id)
            if approval is None or approval.decision == "pass":
                link.published_url = url
                AppStateService.transition_external(app, link, "online")
            else:
                link.pending_release_id = release_id
                link.approval_instance_id = approval.instance_id
            result = _status(app, link)
        if approval and approval.outbox_id:
            dispatch(approval.outbox_id)
        await AppStateService._audit(
            AppAuditAction.PUBLISH_PENDING if result["pending"] else AppAuditAction.PUBLISH, app, user
        )
        return result

    @staticmethod
    async def finish(instance_id, payload, approved):
        tenant_id = int(payload["tenant_id"])
        with tenant_execution_scope(tenant_id):
            try:
                async with external_app(payload["app_id"], tenant_id, write=True) as (app, link):
                    if (
                        link.pending_release_id != payload["release_id"]
                        or link.approval_instance_id != instance_id
                        or link.revision != payload["revision"]
                    ):
                        return {"status": "obsolete"}
                    if approved:
                        if link.draft_url != payload["external_url"]:
                            raise AppStateConflictError()
                        link.published_url = validate_target(link.draft_url)
                        AppStateService.transition_external(app, link, "online")
                    else:
                        link.pending_release_id = link.approval_instance_id = None
                    return {"status": app.state}
            except AppNotFoundError:
                return {"status": "deleted"}

    @staticmethod
    async def change_state(user, app_id, action):
        from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService

        if action == "withdraw":
            async with external_app(app_id, _tenant(user)) as (app, link):
                await _authorize(user, app, "withdraw")
                if not link.approval_instance_id:
                    raise AppStateConflictError()
                instance_id = link.approval_instance_id
            await ApprovalCenterService.withdraw_instance(
                instance_id=instance_id, operator_user_id=user.user_id, operator_user_name=user.user_name
            )
            async with external_app(app_id, _tenant(user)) as (app, link):
                return _status(app, link)

        operation, target, audit = {
            "resume": ("approved_start", "online", AppAuditAction.RESUME),
            "stop": ("stop", "stopped", AppAuditAction.STOP),
            "delete": ("destroy", "deleted", AppAuditAction.DELETE),
        }[action]
        record = None
        async with external_app(app_id, _tenant(user), write=True) as (app, link):
            await _authorize(user, app, operation)
            if action == "resume" and (app.state != "stopped" or link.pending_release_id):
                raise AppStateConflictError()
            if action == "delete":
                if app.state == "online":
                    raise AppOnlineCannotDeleteError()
                adapter = await get_f048_resource_adapter("app")
                record = await adapter.load_permission_record(app_id)
                if not record:
                    raise AppNotFoundError()
                await AppStateService._project_delete(adapter, record, app, user)
            pending = link.approval_instance_id
            AppStateService.transition_external(app, link, target)
            result = _status(app, link)
        if record:
            await adapter.cleanup_deleted(record=record, actor=await AppAuthorizationService.resolve_actor(user))
        if pending:
            await ApprovalCenterService.cancel_instance_by_business(instance_id=pending, reason=action)
        await AppStateService._audit(audit, app, user)
        return result
