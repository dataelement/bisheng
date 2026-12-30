"""Outbound OAuth APIs. No client-provided tenant, actor, callback URI or tool descriptor."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt, ValidationError

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.tool import McpOAuthError
from bisheng.common.request_scope import RequestScope, request_scope
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.tool.domain.services.mcp_oauth import McpOAuthService
from bisheng.tool.domain.services.mcp_oauth_admin import DraftInput, McpOAuthAdminService

router = APIRouter(prefix="/mcp/oauth")
User = Annotated[UserPayload, Depends(UserPayload.get_login_user)]


class Publication(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tools: list[str]
    confirmed: StrictBool
    revision: StrictInt


@router.get("/drafts")
async def drafts(user: User) -> UnifiedResponseModel:
    return resp_200(data=await McpOAuthAdminService(user).list_drafts())


@router.post("/drafts")
async def save_draft(user: User, req: Any = Body(...)) -> UnifiedResponseModel:
    # Do not include the input (which can contain a client secret) in a FastAPI validation error.
    try:
        body = DraftInput.model_validate(req)
    except ValidationError:
        raise McpOAuthError("unavailable") from None
    return resp_200(data=await McpOAuthAdminService(user).save(body))


@router.get("/drafts/{key}")
async def draft_detail(key: str, user: User) -> UnifiedResponseModel:
    return resp_200(data=await McpOAuthAdminService(user).detail(key))


@router.post("/drafts/{key}/discover")
async def discover(key: str, user: User) -> UnifiedResponseModel:
    return resp_200(data=await McpOAuthAdminService(user).discover(key))


@router.post("/drafts/{key}/preview")
async def preview(key: str, user: User) -> UnifiedResponseModel:
    return resp_200(data=await McpOAuthAdminService(user).preview(key))


@router.post("/drafts/{key}/publish")
async def publish(key: str, req: Publication, request: Request, user: User) -> UnifiedResponseModel:
    return resp_200(
        data=await McpOAuthAdminService(user).publish(key, req.tools, req.confirmed, request, revision=req.revision)
    )


@router.get("/connections")
@request_scope(RequestScope.PERSONAL)
async def connections(user: User) -> UnifiedResponseModel:
    return resp_200(data=await McpOAuthService(user.user_id).connections())


@router.post("/connections/{group_id}/disconnect")
@request_scope(RequestScope.PERSONAL)
async def disconnect(group_id: int, user: User) -> UnifiedResponseModel:
    return resp_200(data=await McpOAuthService(user.user_id).disconnect(group_id))


@router.get("/callback", response_class=HTMLResponse)
@request_scope(RequestScope.PERSONAL)
async def callback(request: Request, user: User):
    language = request.headers.get("accept-language", "").lower()[:2]
    success, failed = {
        "en": (
            "Authorization complete. Return to BiSheng to continue.",
            "Authorization failed. Return to BiSheng and reconnect your work account.",
        ),
        "ja": (
            "認証が完了しました。BiSheng に戻って続行してください。",
            "認証できませんでした。BiSheng に戻り、ご自身の業務アカウントで再接続してください。",
        ),
    }.get(language, ("授权已完成。请返回毕昇继续。", "授权未完成。请返回毕昇核对本人工作账号或重新连接。"))
    query = request.query_params
    headers = {
        "Cache-Control": "no-store",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    }
    try:
        if len(query.getlist("state")) != 1 or any(len(query.getlist(k)) > 1 for k in ("code", "iss", "error")):
            raise McpOAuthError("stale")
        await McpOAuthService(user.user_id).callback(
            user, query["state"], query.get("iss"), None if "error" in query else query.get("code")
        )
    except BaseErrorCode:
        return HTMLResponse(failed, status_code=400, headers=headers)
    return HTMLResponse(success, headers=headers)
