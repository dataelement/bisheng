"""Only the authenticated desktop account's current audit mode, never a supplied target."""

from fastapi import APIRouter, Depends, Request
from loguru import logger

from bisheng.common.errcode.dsh import DshInternalErrorError, DshInvalidRequestError
from bisheng.dsh.api.dependencies import desktop_principal, get_settings
from bisheng.dsh.api.responses import DshRoute
from bisheng.dsh.audit_policy_runtime import read_user_audit_snapshot
from bisheng.dsh.domain.services.access import principal_scope
from bisheng.dsh.domain.services.model_audit_setting import DshModelAuditSettingService

router = APIRouter(route_class=DshRoute)


def get_policy_reader():
    return read_user_audit_snapshot


def get_policy_service(settings=Depends(get_settings), read=Depends(get_policy_reader)):
    return DshModelAuditSettingService(read, timeout_seconds=settings.audit_mode_read_timeout_seconds)


@router.get("/dsh/model-audit/policy")
async def policy(
    request: Request,
    principal=Depends(desktop_principal),
    service=Depends(get_policy_service),
):
    if request.url.query:
        raise DshInvalidRequestError()
    try:
        with principal_scope(principal):
            snapshot = await service.read_current(int(principal.user_id))
        return {"effective_mode": snapshot.mode}
    except Exception as error:
        # Return a real failure instead of displaying an invented OFF state.
        logger.warning("DSH audit policy query unavailable ({})", type(error).__name__)
        raise DshInternalErrorError() from None
