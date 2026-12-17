"""JWT-authenticated personal-token self service."""

from fastapi import APIRouter, Depends, Header, Request, Response

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.open_api.api.public_base_url import resolve_public_base_url
from bisheng.open_api.domain.schemas.personal_token import (
    PersonalTokenInstallPrompt,
    PersonalTokenIssued,
    PersonalTokenScopeSync,
    PersonalTokenStatus,
)
from bisheng.open_api.domain.services.personal_token_service import (
    TOKEN_PURPOSE_MCP,
    PersonalTokenService,
)

router = APIRouter(prefix="/me/api-token", tags=["PersonalToken"])
# The MCP slot: a token an external service issues on the employee's behalf
# (the Qwen Office connector). Separate from the self-signed one so the two
# never overwrite each other.
mcp_router = APIRouter(prefix="/me/mcp-token", tags=["PersonalToken"])


def _tenant_id(user: UserPayload) -> int:
    return int(get_current_tenant_id() or user.tenant_id)


@router.get("", response_model=UnifiedResponseModel[PersonalTokenStatus])
async def get_personal_token_status(
    response: Response,
    user: UserPayload = Depends(UserPayload.get_login_user),
):
    response.headers["Cache-Control"] = "no-store"
    return resp_200(data=await PersonalTokenService.status(tenant_id=_tenant_id(user), user_id=user.user_id))


@router.post("", response_model=UnifiedResponseModel[PersonalTokenIssued])
async def issue_personal_token(
    response: Response,
    user: UserPayload = Depends(UserPayload.get_login_user),
):
    issued = await PersonalTokenService.issue(
        tenant_id=_tenant_id(user),
        user_id=user.user_id,
        operator=user,
    )
    # The plaintext key is in this body: no proxy or browser cache may keep it.
    response.headers["Cache-Control"] = "no-store"
    return resp_200(data=issued)


@router.delete("", response_model=UnifiedResponseModel[dict])
async def delete_personal_token(user: UserPayload = Depends(UserPayload.get_login_user)):
    revoked = await PersonalTokenService.revoke_self(
        tenant_id=_tenant_id(user),
        user_id=user.user_id,
        operator=user,
    )
    return resp_200(data={"revoked": revoked})


@router.get("/install-prompt", response_model=UnifiedResponseModel[PersonalTokenInstallPrompt])
async def get_install_prompt(
    request: Request,
    response: Response,
    _user: UserPayload = Depends(UserPayload.get_login_user),
):
    pack_path = request.app.url_path_for("download_open_api_skill_pack", pack_name="knowledge-search")
    pack_url = f"{resolve_public_base_url(request)}{pack_path}"
    response.headers["Cache-Control"] = "no-store"
    prompt = (
        f"Install the knowledge-search skill from {pack_url}. When I give you my personal access token, "
        "save it with the skill's own command `python3 scripts/search.py --configure --api-key <key>` "
        "(see its SKILL.md); do not put it in a shell profile or environment file."
    )
    return resp_200(data=PersonalTokenInstallPrompt(prompt=prompt, skill_pack_url=pack_url))


@mcp_router.get("", response_model=UnifiedResponseModel[PersonalTokenStatus])
async def get_mcp_token_status(
    response: Response,
    user: UserPayload = Depends(UserPayload.get_login_user),
):
    response.headers["Cache-Control"] = "no-store"
    return resp_200(
        data=await PersonalTokenService.status(
            tenant_id=_tenant_id(user),
            user_id=user.user_id,
            purpose=TOKEN_PURPOSE_MCP,
        )
    )


@mcp_router.post("", response_model=UnifiedResponseModel[PersonalTokenIssued])
async def issue_mcp_token(
    response: Response,
    user: UserPayload = Depends(UserPayload.get_login_user),
):
    issued = await PersonalTokenService.issue(
        tenant_id=_tenant_id(user),
        user_id=user.user_id,
        operator=user,
        purpose=TOKEN_PURPOSE_MCP,
    )
    # The plaintext key is in this body: no proxy or browser cache may keep it.
    response.headers["Cache-Control"] = "no-store"
    return resp_200(data=issued)


@mcp_router.post("/scopes", response_model=UnifiedResponseModel[PersonalTokenScopeSync])
async def sync_mcp_token_scopes(
    response: Response,
    authorization: str | None = Header(default=None),
):
    """Authenticated by the connector token itself — the gateway has no login session here."""
    response.headers["Cache-Control"] = "no-store"
    return resp_200(data=await PersonalTokenService.sync_mcp_scopes(authorization=authorization))


@mcp_router.delete("", response_model=UnifiedResponseModel[dict])
async def delete_mcp_token(user: UserPayload = Depends(UserPayload.get_login_user)):
    revoked = await PersonalTokenService.revoke_self(
        tenant_id=_tenant_id(user),
        user_id=user.user_id,
        operator=user,
        purpose=TOKEN_PURPOSE_MCP,
    )
    return resp_200(data={"revoked": revoked})
