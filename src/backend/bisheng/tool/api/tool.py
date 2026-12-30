import json
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, Request
from pydantic import BaseModel, Field

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.mcp_manage.langchain.tool import McpTool
from bisheng.mcp_manage.manager import ClientManager
from bisheng.role.domain.services.quota_service import QuotaResourceType, require_quota
from bisheng.tool.api import mcp_oauth, mcp_pending
from bisheng.tool.domain.models.gpts_tools import GptsToolsTypeRead
from bisheng.tool.domain.schemas import TestToolReq
from bisheng.tool.domain.services.egress import map_tool_egress_error
from bisheng.tool.domain.services.openapi import OpenApiSchema
from bisheng.tool.domain.services.read_projection import mask_configuration
from bisheng.tool.domain.services.sandbox_conf_service import SandboxConfService
from bisheng.tool.domain.services.test_openapi import TestOpenApiTools, run_saved_openapi_test
from bisheng.tool.domain.services.tool import ToolServices
from bisheng.tool.domain.services.web_search import SettingsWrite
from bisheng.utils import get_request_ip
from bisheng_langchain.utils.egress_policy import DestinationDenied
from bisheng_langchain.utils.safe_http_errors import RequestFailed, RequestTimeout, ResponseTooLarge

router = APIRouter(prefix="/tool", tags=["Tool"])
router.include_router(mcp_oauth.router)
router.include_router(mcp_pending.router)


@router.get("/{tool_type_id}/web-search/settings")
async def get_web_search_settings(tool_type_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    from bisheng.tool.domain.services.web_search import get_settings

    await ToolServices(login_user=login_user).require_preset_tool_edit(tool_type_id)
    return resp_200(data=await get_settings(tool_type_id))


@router.put("/{tool_type_id}/web-search/settings")
async def put_web_search_settings(
    tool_type_id: int, req: Any = Body(...), login_user: UserPayload = Depends(UserPayload.get_login_user)
):
    from fastapi import HTTPException
    from pydantic import ValidationError

    from bisheng.tool.domain.services.web_search import put_settings

    await ToolServices(login_user=login_user).require_preset_tool_edit(tool_type_id)
    try:
        validated = SettingsWrite.model_validate(req)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Invalid search settings") from None
    return resp_200(data=await put_settings(tool_type_id, validated, login_user.user_id))


@router.post("/{tool_type_id}/web-search/schema")
async def import_web_search_schema(
    tool_type_id: int, req: Any = Body(...), login_user: UserPayload = Depends(UserPayload.get_login_user)
):
    from bisheng.tool.domain.services.web_search import schema_preview

    await ToolServices(login_user=login_user).require_preset_tool_edit(tool_type_id)
    return resp_200(data=await schema_preview(tool_type_id, req))


@router.post("/{tool_type_id}/web-search/test")
async def test_web_search(
    tool_type_id: int, req: Any = Body(...), login_user: UserPayload = Depends(UserPayload.get_login_user)
):
    from bisheng.tool.domain.services.web_search import search_preview

    await ToolServices(login_user=login_user).require_preset_tool_edit(tool_type_id)
    return resp_200(data=await search_preview(tool_type_id, req))


@router.get("")
async def get_tool_list(
    *,
    is_preset: int | None = None,
    action: Literal["visible"] = "visible",
    view: Literal["legacy", "summary"] = "legacy",
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Query all visibletool Vertical"""
    services = ToolServices(login_user=login_user)
    res = await services.get_tool_list(
        is_preset,
        action,
        include_management=view == "legacy",
    )
    rows = await services.with_usage_modes(res)
    if view == "summary":
        for row in rows:
            for field in ("actions", "write", "delete"):
                row.pop(field, None)
    return resp_200(data=rows)


class ToolUsageModeUpdate(BaseModel):
    usage_mode: Literal["optional", "default", "auto"]


@router.patch("/{tool_type_id}/usage-mode")
async def set_tool_usage_mode(
    request: Request,
    tool_type_id: int,
    payload: ToolUsageModeUpdate,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    """F006: how users get this tool group in workbench chat; tenant admins only."""
    services = ToolServices(request=request, login_user=login_user)
    return resp_200(data=await services.set_usage_mode(tool_type_id, payload.usage_mode))


@router.get("/{tool_type_id}/edit-detail")
async def get_tool_edit_detail(tool_type_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    return resp_200(data=await ToolServices(login_user=login_user).get_edit_detail(tool_type_id))


@router.post("")
@require_quota(QuotaResourceType.TOOL)
async def add_tool_type(
    request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user), req: dict = Body(default={})
):
    """Add customizationtool"""
    req = GptsToolsTypeRead(**req)
    services = ToolServices(request=request, login_user=login_user)

    return resp_200(data=await services.add_tools(req))


@router.put("")
async def update_tool_type(
    request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user), req: dict = Body(default={})
):
    """Custom field updated.tool"""
    confirmed = req.pop("confirm_auth_change", False) is True
    expected_version = req.pop("expected_oauth_version", None)
    req = GptsToolsTypeRead(**req)
    services = ToolServices(request=request, login_user=login_user)

    return resp_200(
        data=await services.update_tools(req, confirm_auth_change=confirmed, expected_oauth_version=expected_version)
    )


@router.delete("")
async def delete_tool_type(
    *,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    tool_type_id: int = Body(..., embed=True),
):
    """Remove Customizer"""
    services = ToolServices(request=request, login_user=login_user)

    await services.delete_tools(tool_type_id)
    return resp_200()


@router.post("/config")
async def update_tool_config(
    *,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    tool_id: int = Body(description="Tool Category UniqueID"),
    extra: dict = Body(..., description="Configuration information for the tool"),
):
    """Update the configuration of the tool and echo the stored result."""
    stored = await ToolServices(login_user=login_user).update_tool_config(tool_id, extra)
    # The editor patches its cached list row from this echo; the list endpoint
    # costs a full FGA batch check, so the dialog cannot wait for it.
    return resp_200(data={"extra": mask_configuration(stored)})


@router.post("/schema")
async def get_tool_schema(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    download_url: str | None = Body(default=None, description="MengunduhurlIf it is not empty, download it firsturl"),
    file_content: str | None = Body(default=None, description="files uploaded"),
):
    """Download or parseopenapi schemaThe contents of the Convert to Assistant Customizer Format"""
    # Temporary SSRF admission: content-only parsing does not need network access.
    if download_url and not login_user.is_global_super:
        raise UnAuthorizedError()
    services = ToolServices(request=request, login_user=login_user)
    tool_type = await services.parse_openapi_schema(download_url, file_content)
    return resp_200(data=tool_type)


@router.post("/mcp/schema")
async def get_mcp_tool_schema(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    file_content: str | None = Body(default=None, embed=True, description="mcpService Configuration Content"),
):
    """analyzingmcpTool Profile"""
    services = ToolServices(request=request, login_user=login_user)
    tool_type = await services.parse_mcp_schema(file_content)
    return resp_200(data=tool_type)


@router.post("/test")
async def tool_run(*, login_user: UserPayload = Depends(UserPayload.get_login_user), req: TestToolReq):
    """Test custom tool"""
    # Restrict arbitrary temporary requests before parsing or constructing a tool.
    if not login_user.is_global_super:
        raise UnAuthorizedError()
    extra = json.loads(req.extra)
    extra.update({"api_location": req.api_location, "parameter_name": req.parameter_name})
    tool_params = OpenApiSchema.parse_openapi_tool_params(
        "test", "test", json.dumps(extra), req.server_host, req.auth_method, req.auth_type, req.api_key
    )

    openapi_tool = TestOpenApiTools.get_api_tool("test", **tool_params)
    try:
        resp = await openapi_tool.arun(req.request_params)
    except (DestinationDenied, RequestFailed, RequestTimeout, ResponseTooLarge) as exc:
        raise map_tool_egress_error(exc) from None
    return resp_200(data=resp)


@router.post("/{tool_type_id}/operations/{operation_id}/test")
async def saved_tool_run(
    tool_type_id: int,
    operation_id: int,
    request_params: dict[str, Any] = Body(..., embed=True),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    if not login_user.is_global_super:
        raise UnAuthorizedError()
    result = await run_saved_openapi_test(login_user, tool_type_id, operation_id, request_params)
    return resp_200(data=result)


@router.post("/mcp/test")
async def mcp_tool_run(login_user: UserPayload = Depends(UserPayload.get_login_user), req: TestToolReq = None):
    """TestmcpTools for Services"""
    # Instantiatemcpservice object, getting a list of tools
    client = await ClientManager.connect_mcp_from_json(req.openapi_schema)
    extra = json.loads(req.extra)
    tool_name = extra.get("name")
    mcp_tool = McpTool.get_mcp_tool(
        name=tool_name,
        description=extra.get("description"),
        mcp_client=client,
        mcp_tool_name=tool_name,
        arg_schema=extra.get("inputSchema", {}),
    )
    resp = await mcp_tool.arun(req.request_params)
    return resp_200(data=resp)


@router.post("/mcp/refresh")
async def refresh_all_mcp_tools(request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Refresh all of the user's currentmcpTools List"""
    services = ToolServices(request=request, login_user=login_user)
    error_name = await services.refresh_all_mcp()
    return resp_200(data=error_name)


@router.get("/linsight/preset", summary="Get a list of Ideas presets", response_model=UnifiedResponseModel)
async def get_linsight_tools():
    """
    Get a list of Ideas presets
    """
    tools = await ToolServices.get_linsight_tools()
    return resp_200(data=tools)


class SandboxEndpointBody(BaseModel):
    endpoints: list[str] = Field(default_factory=list)
    token: str = ""


def _require_sandbox_admin(login_user: UserPayload) -> None:
    if not login_user.is_global_super:
        raise UnAuthorizedError()


@router.get("/sandbox_conf")
async def get_sandbox_conf(login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Page view of sandbox addresses and the masked token."""
    _require_sandbox_admin(login_user)
    return resp_200(data=SandboxConfService.get())


@router.post("/sandbox_conf")
async def save_sandbox_conf(
    request: Request,
    body: SandboxEndpointBody,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Store sandbox addresses and token. Does not require a successful probe."""
    _require_sandbox_admin(login_user)
    await SandboxConfService.save(body.endpoints, body.token, login_user, get_request_ip(request))
    return resp_200()


@router.post("/sandbox_conf/test")
async def test_sandbox_conf(
    body: SandboxEndpointBody,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Probe the addresses currently typed in the dialog."""
    _require_sandbox_admin(login_user)
    return resp_200(data=await SandboxConfService.test(body.endpoints, body.token))
