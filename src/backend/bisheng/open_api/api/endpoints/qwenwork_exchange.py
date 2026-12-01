"""``POST /api/v1/open-api/qwenwork/exchange`` — Qwen Office seamless sign-in.

The caller presents the enterprise SSO access token Qwen Office handed it
(jsBridge ``auth.getToken`` in an embedded page, or ``QWENWORK_SSO_TOKEN`` in
the agent runtime) as ``Authorization: Bearer``. That token is not ours, so
the path is exempt from the JWT middleware; the service verifies it with the
SSO itself.
"""

from typing import Literal

from fastapi import APIRouter, Header, Request, Response
from fastapi.responses import JSONResponse
from loguru import logger
from pydantic import BaseModel, ConfigDict

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.open_api import QwenworkSsoError, QwenworkSsoTokenInvalidError
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.open_api.api.exception_handlers import open_api_auth_exception_handler
from bisheng.open_api.domain.schemas.personal_token import PersonalTokenIssued
from bisheng.open_api.domain.services.qwenwork_exchange_service import (
    GRANT_PAT,
    GRANT_SESSION,
    QwenworkExchangeService,
)
from bisheng.utils import get_request_ip

router = APIRouter(prefix="/open-api/qwenwork", tags=["OpenAPI"])


class QwenworkExchangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # ``pat``: a short-lived read-only token for the knowledge MCP / Open API.
    # ``session``: a web session for the 知源 UI opened inside Qwen Office.
    grant: Literal["pat", "session"] = GRANT_PAT


class QwenworkSession(BaseModel):
    user_id: int
    user_name: str
    tenant_id: int
    access_token: str
    # Seconds until the session expires; the embedded page renews before then.
    expires_in: int


def _bearer(authorization: str | None) -> str:
    text = (authorization or "").strip()
    if not text.lower().startswith("bearer "):
        raise QwenworkSsoTokenInvalidError()
    return text[7:].strip()


def _business_error_body(exc: BaseErrorCode) -> dict:
    """The body the platform's own handler gives a business error.

    The endpoint catches the errors that are not ours (a disabled tenant,
    a closed personal token slot) so the answer can carry the same
    ``Cache-Control: no-store`` every other answer here carries. The body
    has to stay the one the platform's handler would have produced, or a
    caller that reads it sees a different answer than it would have.
    """

    data = {"exception": str(exc), **exc.kwargs} if exc.kwargs else {"exception": str(exc)}
    return {"status_code": exc.code, "status_message": exc.message, "data": data}


@router.post("/exchange", response_model=UnifiedResponseModel[PersonalTokenIssued | QwenworkSession])
async def exchange(
    payload: QwenworkExchangeRequest,
    request: Request,
    response: Response,
    authorization: str | None = Header(default=None),
):
    # Both answers carry a credential in the body: nothing may cache them.
    response.headers["Cache-Control"] = "no-store"
    ip_address = get_request_ip(request)

    try:
        # Inside the try: a missing or malformed bearer is a refusal of ours,
        # and it has to come back the way every other refusal here does.
        token = _bearer(authorization)
        if payload.grant == GRANT_SESSION:
            from bisheng.user.domain.services.auth import AuthJwt, LoginUser

            employee, access_token, lifetime = await QwenworkExchangeService.exchange_session(
                token, ip_address=ip_address
            )
            LoginUser.set_access_cookies(access_token, auth_jwt=AuthJwt(res=response), max_age=lifetime)
            return resp_200(
                data=QwenworkSession(
                    user_id=int(employee.user.user_id),
                    user_name=employee.user.user_name,
                    tenant_id=employee.tenant_id,
                    access_token=access_token,
                    expires_in=lifetime,
                )
            )

        return resp_200(data=await QwenworkExchangeService.exchange_pat(token, ip_address=ip_address))
    except QwenworkSsoError as exc:
        # The exchange answers with HTTP 200 and a business code, so a refusal
        # never reaches the caller as an HTTP status an ingress could alert
        # on. It is written to the audit instead, where support can find it.
        await QwenworkExchangeService.audit_refusal(exc, ip_address=ip_address)
        # The refusal goes back through the platform's own handler, so its body
        # is the one every other v1 error has. The header is added here
        # because the handler builds its own response: a 200 without it may be
        # cached by whatever sits in between.
        refusal = await open_api_auth_exception_handler(request, exc)
        refusal.headers["Cache-Control"] = "no-store"
        return refusal
    except BaseErrorCode as exc:
        # A refusal that is not ours (a disabled tenant, a closed personal
        # token slot): the platform's handler would answer with this body
        # and no header, so the body is rebuilt here — and the header is
        # added, because this answer may carry a credential too.
        logger.error(f"{request.method} {request.url} {exc!s}")
        return JSONResponse(
            status_code=200,
            content=_business_error_body(exc),
            headers={"Cache-Control": "no-store"},
        )
