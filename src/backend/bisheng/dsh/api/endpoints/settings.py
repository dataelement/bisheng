"""Manage Desktop access addresses within the configured deployment boundary."""

from fastapi import APIRouter, Depends, Request, Response
from starlette.exceptions import HTTPException

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.platform_auth import PlatformAuthError
from bisheng.common.exceptions.auth import AuthJWTException
from bisheng.common.schemas.api import resp_200
from bisheng.dsh.api.dependencies import get_settings
from bisheng.dsh.api.responses import DshRoute
from bisheng.dsh.config import DshSettings
from bisheng.dsh.domain.schemas.settings import DshManagementSettings
from bisheng.dsh.domain.services.settings import DshSettingsService
from bisheng.dsh.domain.services.updates import UpdateService

router = APIRouter(route_class=DshRoute)
settings_admin = UserPayload.get_admin_user


def settings_service() -> DshSettingsService:
    return DshSettingsService()


def require_deployment(config: DshSettings = Depends(get_settings)) -> DshSettings:
    return config


async def browser_tenant(request: Request):
    """Anonymous discovery cannot select a tenant or expose download links."""
    from bisheng.admin.application.request_admission import authenticate_browser
    from bisheng.user.domain.services.platform_transport import access_credential

    try:
        if request.cookies.get("access_token_cookie") or access_credential(request):
            return (await authenticate_browser(request)).tenant_id
    except (AuthJWTException, PlatformAuthError, HTTPException):
        # Expired sessions must still be able to open the login page.
        return None
    return None


@router.get("/dsh/browser-config")
async def browser_config(
    response: Response,
    updates=Depends(UpdateService),
    tenant=Depends(browser_tenant),
    config: DshSettings = Depends(get_settings),
    service: DshSettingsService = Depends(settings_service),
):
    from bisheng.common.services.config_service import settings

    response.headers["Cache-Control"] = "no-store"
    current = await service.read()
    return resp_200(
        data={
            "management_enabled": True,
            "credit_billing_enabled": bool(settings.credit_billing.enabled),
            **current.model_dump(),
            **await updates.browser(tenant),
        }
    )


@router.get("/dsh/admin/settings")
async def read_settings(
    response: Response,
    user=Depends(settings_admin),
    config=Depends(require_deployment),
    service: DshSettingsService = Depends(settings_service),
):
    response.headers["Cache-Control"] = "no-store"
    return resp_200(data=await service.read())


@router.put("/dsh/admin/settings")
async def save_settings(
    body: DshManagementSettings,
    user=Depends(settings_admin),
    config=Depends(require_deployment),
    service: DshSettingsService = Depends(settings_service),
):
    return resp_200(data=await service.save(body))
