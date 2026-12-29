from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService
from bisheng.approval.domain.services.approval_exception_service import ApprovalExceptionService
from bisheng.approval.domain.services.approval_scenario_admin_service import ApprovalScenarioAdminService
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.admin_scope import AdminScopeTenantRequiredError
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.schemas.api import resp_200
from bisheng.core.context.tenant import get_admin_scope_tenant_id, is_management_all_tenants
from bisheng.utils import get_request_ip

router = APIRouter(prefix="/approval/admin", tags=["approval"])


class ScenarioUpsertReq(BaseModel):
    scenario_code: str
    scenario_name: str
    enabled: bool = False


class ScenarioUpdateReq(BaseModel):
    scenario_name: str | None = None
    enabled: bool | None = None
    display_name: str | None = None


class ExceptionRetryReq(BaseModel):
    action: str = Field(default="retry")
    approver_user_ids: list[int] = Field(default_factory=list)


class RouteCreateReq(BaseModel):
    route_name: str
    route_type: str
    sort_order: int = 0
    flow_definition_id: int | None = None
    match_config: dict = Field(default_factory=dict)


class RouteUpdateReq(BaseModel):
    route_name: str | None = None
    route_type: str | None = None
    sort_order: int | None = None
    flow_definition_id: int | None = None
    match_config: dict | None = None
    enabled: bool | None = None


class FlowCreateReq(BaseModel):
    flow_name: str
    is_active: bool = True


class FlowUpdateReq(BaseModel):
    flow_name: str | None = None
    is_active: bool | None = None


class RouteReorderReq(BaseModel):
    ordered_route_ids: list[int]


class NodeListReq(BaseModel):
    nodes: list[dict]


def _tenant(login_user, *, allow_all=False):
    if login_user.is_global_super:
        selected = get_admin_scope_tenant_id()
        if selected is not None:
            return selected
        if is_management_all_tenants():
            if allow_all:
                return None
            # A global list is not an implicit write target for child scenarios.
            raise AdminScopeTenantRequiredError()
    return login_user.tenant_id


async def _ensure_admin(login_user: UserPayload) -> None:
    if login_user.is_global_super:
        return
    from bisheng.permission.application import is_tenant_admin

    if await is_tenant_admin(login_user.user_id, login_user.tenant_id):
        return
    raise HTTPException(status_code=403, detail="Admin access required")


@router.get("/scenario-presets")
async def list_scenario_presets(login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    return resp_200(await ApprovalScenarioAdminService.list_presets())


@router.get("/app-options")
async def list_app_options(
    keyword: str = Query(default="", max_length=255),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=50),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    """Applications a branch condition may name, limited to the managed tenant."""
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.list_app_options(
            tenant_id=_tenant(login_user), keyword=keyword, page=page, limit=limit
        )
    )


@router.get("/scenarios")
async def list_scenarios(login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    return resp_200(await ApprovalScenarioAdminService.list_scenarios(tenant_id=_tenant(login_user, allow_all=True)))


@router.post("/scenarios")
async def create_scenario(req: ScenarioUpsertReq, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.create_scenario(
            tenant_id=_tenant(login_user),
            payload=req.model_dump(),
            operator_user_id=login_user.user_id,
            operator_user_name=login_user.user_name,
        )
    )


@router.put("/scenarios/{scenario_id}")
async def update_scenario(
    scenario_id: int,
    req: ScenarioUpdateReq,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.update_scenario(
            tenant_id=_tenant(login_user),
            scenario_id=scenario_id,
            payload=req.model_dump(exclude_none=True),
            operator_user_id=login_user.user_id,
            operator_user_name=login_user.user_name,
            ip_address=get_request_ip(request),
        )
    )


@router.get("/scenarios/{scenario_id}/routes")
async def list_routes(scenario_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.list_routes(
            tenant_id=_tenant(login_user, allow_all=True), scenario_id=scenario_id
        )
    )


@router.post("/scenarios/{scenario_id}/routes")
async def create_route(
    scenario_id: int,
    req: RouteCreateReq,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.create_route(
            tenant_id=_tenant(login_user),
            scenario_id=scenario_id,
            payload=req.model_dump(),
            operator_user_id=login_user.user_id,
            operator_user_name=login_user.user_name,
        )
    )


@router.put("/routes/{route_rule_id}")
async def update_route(
    route_rule_id: int,
    req: RouteUpdateReq,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.update_route(
            tenant_id=_tenant(login_user),
            route_rule_id=route_rule_id,
            payload=req.model_dump(exclude_none=True),
            operator_user_id=login_user.user_id,
            operator_user_name=login_user.user_name,
        )
    )


@router.get("/scenarios/{scenario_id}/flows")
async def list_flows(scenario_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.list_flows(
            tenant_id=_tenant(login_user, allow_all=True), scenario_id=scenario_id
        )
    )


@router.post("/scenarios/{scenario_id}/flows")
async def create_flow(
    scenario_id: int,
    req: FlowCreateReq,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.create_flow(
            tenant_id=_tenant(login_user),
            scenario_id=scenario_id,
            payload=req.model_dump(),
            operator_user_id=login_user.user_id,
            operator_user_name=login_user.user_name,
        )
    )


@router.put("/flows/{flow_definition_id}")
async def update_flow(
    flow_definition_id: int,
    req: FlowUpdateReq,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.update_flow(
            tenant_id=_tenant(login_user),
            flow_definition_id=flow_definition_id,
            payload=req.model_dump(exclude_none=True),
        )
    )


@router.get("/flows/{flow_definition_id}/nodes")
async def list_nodes(flow_definition_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    try:
        data = await ApprovalScenarioAdminService.list_nodes(
            tenant_id=_tenant(login_user, allow_all=True), flow_definition_id=flow_definition_id
        )
    except ValueError:
        from bisheng.common.errcode.approval import ApprovalFlowNotFoundError

        return ApprovalFlowNotFoundError.return_resp()
    return resp_200(data)


@router.delete("/scenarios/{scenario_id}")
async def delete_scenario(scenario_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    await ApprovalScenarioAdminService.delete_scenario(
        tenant_id=_tenant(login_user),
        scenario_id=scenario_id,
        operator_user_id=login_user.user_id,
        operator_user_name=login_user.user_name,
    )
    return resp_200({"deleted": scenario_id})


@router.delete("/routes/{route_rule_id}")
async def delete_route(route_rule_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    await ApprovalScenarioAdminService.delete_route(
        tenant_id=_tenant(login_user),
        route_rule_id=route_rule_id,
        operator_user_id=login_user.user_id,
        operator_user_name=login_user.user_name,
    )
    return resp_200({"deleted": route_rule_id})


@router.patch("/scenarios/{scenario_id}/routes/reorder")
async def reorder_routes(
    scenario_id: int,
    req: RouteReorderReq,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    await ApprovalScenarioAdminService.reorder_routes(
        tenant_id=_tenant(login_user),
        scenario_id=scenario_id,
        ordered_route_ids=req.ordered_route_ids,
        operator_user_id=login_user.user_id,
        operator_user_name=login_user.user_name,
    )
    return resp_200({"reordered": req.ordered_route_ids})


@router.delete("/flows/{flow_definition_id}")
async def delete_flow(flow_definition_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    await ApprovalScenarioAdminService.delete_flow(
        tenant_id=_tenant(login_user),
        flow_definition_id=flow_definition_id,
        operator_user_id=login_user.user_id,
        operator_user_name=login_user.user_name,
    )
    return resp_200({"deleted": flow_definition_id})


@router.get("/flows/{flow_definition_id}/versions/{flow_version_id}")
async def get_flow_version(
    flow_definition_id: int,
    flow_version_id: int,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.get_flow_version(
            tenant_id=_tenant(login_user),
            flow_definition_id=flow_definition_id,
            flow_version_id=flow_version_id,
        )
    )


@router.put("/flows/{flow_definition_id}/nodes")
async def set_flow_nodes(
    flow_definition_id: int,
    req: NodeListReq,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.set_flow_nodes(
            tenant_id=_tenant(login_user),
            flow_definition_id=flow_definition_id,
            nodes_payload=req.nodes,
            operator_user_id=login_user.user_id,
            operator_user_name=login_user.user_name,
            ip_address=get_request_ip(request),
        )
    )


@router.get("/exceptions")
async def list_exceptions(login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalScenarioAdminService.list_open_exceptions(tenant_id=_tenant(login_user, allow_all=True))
    )


class CancelExceptionReq(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


@router.get("/exceptions/{exception_id}/approver-candidates")
async def list_exception_approver_candidates(
    exception_id: int,
    keyword: str = Query(default="", max_length=255),
    page: int = Query(default=1, ge=1),
    limit: int = Query(default=50, ge=1, le=50),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalExceptionService.list_approver_candidates(
            exception_id=exception_id,
            tenant_id=_tenant(login_user),
            keyword=keyword,
            page=page,
            limit=limit,
        )
    )


@router.post("/exceptions/{exception_id}/retry")
async def retry_exception(
    exception_id: int,
    req: ExceptionRetryReq,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    try:
        result = await ApprovalExceptionService.retry_exception_api(
            exception_id=exception_id,
            tenant_id=_tenant(login_user),
            action=req.action,
            operator_user_id=login_user.user_id,
            approver_user_ids=req.approver_user_ids,
            ip_address=get_request_ip(request),
        )
    except BaseErrorCode as exc:
        return exc.return_resp_instance()
    return resp_200(result)


@router.post("/exceptions/{exception_id}/cancel")
async def cancel_exception(
    exception_id: int,
    req: CancelExceptionReq,
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    await _ensure_admin(login_user)
    try:
        result = await ApprovalExceptionService.cancel_exception_api(
            exception_id=exception_id,
            tenant_id=_tenant(login_user),
            operator_user_id=login_user.user_id,
            reason=req.reason,
            ip_address=get_request_ip(request),
        )
    except BaseErrorCode as exc:
        return exc.return_resp_instance()
    return resp_200(result)


@router.get("/instances/{instance_id}")
async def get_admin_instance_detail(instance_id: int, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    await _ensure_admin(login_user)
    return resp_200(
        await ApprovalCenterService.get_instance_detail(
            instance_id=instance_id,
            login_user=login_user,
            management=True,
        )
    )
