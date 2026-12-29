"""Host-only Desktop credential exchange; the response contains an HttpOnly cookie value."""

from json import JSONDecodeError

from fastapi import APIRouter, Depends, Request

from bisheng.common.errcode.dsh import DshInvalidAccessTokenError
from bisheng.dsh.api.dependencies import DshRuntime, get_runtime
from bisheng.dsh.api.responses import DshRoute
from bisheng.dsh.domain.services.web_session import create_web_session

router = APIRouter(route_class=DshRoute)


@router.post(
    "/dsh/web-session",
    deprecated=True,
    description="Deprecated Desktop bridge. Existing DSH and platform Desktop credentials remain supported during migration. New clients use POST /api/v1/auth/web-session and consume its one-time ticket.",
)
async def web_session(request: Request, runtime: DshRuntime = Depends(get_runtime)):
    if len(request.headers.getlist("authorization")) != 1:
        raise DshInvalidAccessTokenError()
    max_age = None
    try:
        payload = await request.json()
    except (JSONDecodeError, ValueError):
        # Older clients post an empty body. A missing lifetime keeps the default.
        payload = None
    if isinstance(payload, dict):
        max_age = payload.get("max_age")
    return await create_web_session(runtime, request.headers["authorization"], max_age)
