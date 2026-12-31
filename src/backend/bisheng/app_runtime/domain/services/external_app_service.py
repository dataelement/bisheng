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
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.database.models.user_link import UserLinkDao
from bisheng.permission.application.access import get_f048_resource_adapter
from bisheng.permission.application.business_authorization import check_business_action
from bisheng.workstation.domain.services.constants import USED_APP_RECENT_TYPE


def _tenant(user):
    return int(get_current_tenant_id() or user.tenant_id)


def _check_revision(link, revision):
    if revision != link.revision:
        raise AppStateConflictError()


async def _authorize(user, app, operation):
    await AppAuthorizationService.authorize_loaded_app(user, app, operation, external=True)


def _status(app, link):
    return {"id": app.id, "state": app.state, "revision": link.revision}


async def _cancel_legacy_request(instance_id):
    if instance_id:
        from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService

        await ApprovalCenterService.cancel_instance_by_business(instance_id=instance_id, reason="external_app_updated")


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
                if app.state == "online" and data.external_url != link.published_url:
                    await _authorize(user, app, "approved_start")
                    link.published_url = data.external_url
                pending = link.approval_instance_id
                link.pending_release_id = link.approval_instance_id = None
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
            await _cancel_legacy_request(pending)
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
    async def change_state(user, app_id, action, revision=None):
        operation, target, audit = {
            "publish": ("approved_start", "online", AppAuditAction.PUBLISH),
            "resume": ("approved_start", "online", AppAuditAction.RESUME),
            "stop": ("stop", "stopped", AppAuditAction.STOP),
            "delete": ("destroy", "deleted", AppAuditAction.DELETE),
        }[action]
        record = None
        async with external_app(app_id, _tenant(user), write=True) as (app, link):
            await _authorize(user, app, operation)
            if revision is not None:
                _check_revision(link, revision)
            if target == "online":
                if app.state not in ("draft", "stopped") or (action == "resume" and app.state != "stopped"):
                    raise AppStateConflictError()
                # A legacy draft may need a corrected URL before it can go online.
                try:
                    link.published_url = validate_target(link.draft_url)
                except ValueError:
                    raise AppStateConflictError() from None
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
        await _cancel_legacy_request(pending)
        await AppStateService._audit(audit, app, user)
        return result
