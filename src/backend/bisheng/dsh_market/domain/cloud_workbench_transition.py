"""Disable / enable an enterprise workbench; a cloud one takes its hosted app along (F005).

A disabled workbench is hidden from employees and refused at the entry (``entry_authz_service``);
for a cloud workbench the hosted application is stopped as well, so the service does not keep
running for nobody. Enabling resumes the application first: if capacity refuses it, the
workbench stays disabled rather than advertising a service that cannot answer.

The market actor only holds the workbench-level action (F003); the hosted application is
operated as the administrator who asked, or on behalf of the application owner when a menu
holder asked, because the holder's right over the workbench was already checked.
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool

from bisheng.app_runtime.domain.constants import AppState
from bisheng.common.errcode.dsh_market import MarketWorkbenchCloudAppError
from bisheng.common.errcode.permission import PermissionDeniedError
from bisheng.core.database import get_async_db_session
from bisheng.database.models.app import AppDao

DISABLE = "disable"
ENABLE = "enable"
ACTIONS = (DISABLE, ENABLE)

_RUNNING_STATES = {AppState.ONLINE.value, AppState.PENDING_CAPACITY.value}


async def transition(actor, service, workbench_id, revision, action):
    """Apply ``disable`` / ``enable`` and return the updated record."""
    if action not in ACTIONS:
        raise ValueError(f"Unknown workbench action: {action}")
    tenant_id = int(actor.tenant_id)
    record = await run_in_threadpool(service.repository.get, tenant_id, workbench_id)
    if record is None:
        raise LookupError("Workbench not found")
    app_id = (record.get("cloud") or {}).get("app_id") if record.get("source") == "cloud" else None
    if action == DISABLE:
        updated = await run_in_threadpool(service.set_disabled, tenant_id, workbench_id, revision, True)
        if app_id:
            await _stop_app(actor, app_id)
        return updated
    if app_id:
        await _resume_app(actor, app_id)
    return await run_in_threadpool(service.set_disabled, tenant_id, workbench_id, revision, False)


async def _load_app(app_id):
    async with get_async_db_session() as session:
        return await AppDao.aget(session, app_id)


async def _operator(actor, app):
    """The identity that operates the hosted application (see the module docstring)."""
    from bisheng.user.application.runtime_identity import resolve_preview_person

    user_id = int(actor.user_id) if getattr(actor, "admin", False) else int(app.owner_user_id)
    try:
        return await resolve_preview_person(user_id)
    except PermissionDeniedError as exc:
        raise MarketWorkbenchCloudAppError(msg="The application operator is unavailable") from exc


async def _stop_app(actor, app_id):
    from bisheng.app_runtime.domain.services.app_state_service import AppStateService

    app = await _load_app(app_id)
    if app is None or app.state not in _RUNNING_STATES:
        return
    await AppStateService.stop(app_id, actor=await _operator(actor, app))


async def _resume_app(actor, app_id):
    from bisheng.app_runtime.domain.services.app_state_service import AppStateService

    app = await _load_app(app_id)
    if app is None:
        raise MarketWorkbenchCloudAppError(msg="The hosted application no longer exists")
    if app.state in _RUNNING_STATES:
        return
    if app.state != AppState.STOPPED.value:
        raise MarketWorkbenchCloudAppError(msg=f"The hosted application cannot be resumed from state {app.state}")
    result = await AppStateService.resume(app_id, actor=await _operator(actor, app))
    if not result.ok:
        raise MarketWorkbenchCloudAppError(msg=result.reason or "The hosted application did not start")
