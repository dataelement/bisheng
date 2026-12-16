"""Employee default model for new conversations, shared by the web client and Desktop.

The web client signs in with its browser session; Desktop sends its own access token.
Both resolve to the same (tenant, user) row, so the setting follows the employee.
"""

from fastapi import APIRouter, Depends, HTTPException, Request

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.schemas.api import resp_200
from bisheng.dsh.domain.schemas.default_model import DefaultModelUpdate
from bisheng.dsh.domain.services.access import employee_tenant_scope
from bisheng.dsh.domain.services.default_model import read_default_model, save_default_model
from bisheng.user.application.dsh_session import is_desktop_bearer

router = APIRouter(prefix="/dsh/me")


async def employee(request: Request) -> tuple[int, int]:
    """``(tenant_id, user_id)`` of one verified credential: a Desktop token or the browser session.

    Browser credentials go through the ordinary selection (platform cookies, legacy
    cookie, Bearer; conflicting ones are refused), the same one the middleware used.
    The tenant always comes from the verified identity, never from a second credential.
    """
    if is_desktop_bearer(request.headers.get("authorization", "")):
        from bisheng.dsh.access_runtime import get_runtime, get_settings
        from bisheng.dsh.api.dependencies import desktop_principal

        try:
            principal = await desktop_principal(request, await get_runtime(request, get_settings()))
        except BaseErrorCode as exc:
            # Same shape as the market's Desktop branch, so the client maps it to re-login.
            raise HTTPException(
                getattr(exc, "HttpStatus", 503),
                {"error": exc.Msg, "code": getattr(exc, "ClientCode", "authorization_unavailable")},
            ) from exc
        return int(principal.tenant_id), int(principal.user_id)
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.user.domain.services.auth import AuthJwt

    user = await UserPayload.get_login_user(AuthJwt(request))
    return int(user.tenant_id), int(user.user_id)


@router.get("/default-model")
async def get_default_model(identity: tuple[int, int] = Depends(employee)):
    tenant_id, user_id = identity
    with employee_tenant_scope(tenant_id):
        return resp_200(data=await read_default_model(user_id))


@router.put("/default-model")
async def put_default_model(body: DefaultModelUpdate, identity: tuple[int, int] = Depends(employee)):
    tenant_id, user_id = identity
    with employee_tenant_scope(tenant_id):
        return resp_200(data=await save_default_model(user_id, body))
