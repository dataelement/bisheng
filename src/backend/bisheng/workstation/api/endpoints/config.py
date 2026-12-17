from typing import Literal

from fastapi import APIRouter, Body, Depends, Query, Request

from bisheng.api.services.audit_log import AuditLogService
from bisheng.api.v1.schemas import (
    KnowledgeSpaceConfig,
    LinsightConfig,
    SubscriptionConfig,
    UnifiedResponseModel,
    WorkstationConfig,
    resp_200,
)
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.services.config_service import settings as bisheng_settings
from bisheng.database.models.audit_log import EventType, ObjectType
from bisheng.workstation.domain.services import WorkStationService

from ..dependencies import LoginUserDep

router = APIRouter()


@router.get("/config", summary="Get workbench configuration", response_model=UnifiedResponseModel)
async def get_config(
    request: Request,
    login_user=LoginUserDep,
    purpose: Literal["navigation"] | None = Query(default=None),
):
    if purpose == "navigation":
        return resp_200(data=await WorkStationService.get_navigation_config())
    ret = await WorkStationService.get_daily_chat_config(include_models=False)
    from bisheng.dsh.domain.services.model_catalog import workbench_models_for_display

    ret.models = await workbench_models_for_display(login_user)
    linsight_config = await WorkStationService.get_linsight_config()
    # `enable_etl4lm` historically gated the frontend on `etl4lm.url` alone, but the
    # parse pipeline now supports mineru / paddle_ocr as alternative providers that
    # also handle images. Use the unified image-parsing capability flag so the flag
    # follows whichever loader_provider is actually selected and configured.
    knowledge_conf = await bisheng_settings.async_get_knowledge()
    ret = ret.model_dump(exclude_unset=True) if ret else {}
    if bisheng_settings.credit_billing.enabled and ret.get("models"):
        from bisheng.dsh.domain.services.pricing import workbench_pricing_hints

        # F016: response-only field; WSModel is also the stored config, so it never carries it.
        hints = await workbench_pricing_hints([str(item.get("id")) for item in ret["models"]])
        for item in ret["models"]:
            item["pricing_hint"] = hints.get(str(item.get("id")))
    from bisheng.dsh.domain.services.capability_catalog import CapabilityCatalogService

    # F006: the menu lists what the user opened; the stored "available tools" list is ignored.
    ret["tools"] = await CapabilityCatalogService(login_user).picker_tools()
    ret["skillEntry"] = {"enabled": True}
    # Organization knowledge bases in this user-facing payload seed default
    # selections and expose display metadata. Filter by `visible` intentionally;
    # whether a selected library may be used is enforced by the retrieval path.
    if ret.get("orgKbs"):
        ret["orgKbs"] = await WorkStationService.afilter_org_kbs_by_visible_permission(ret["orgKbs"], login_user)
    ret["linsightConfig"] = linsight_config.model_dump() if linsight_config else {}
    ret["enable_etl4lm"] = knowledge_conf.image_parser_enabled
    linsight_invitation_code = (await bisheng_settings.aget_all_config()).get("linsight_invitation_code", None)
    ret["linsight_invitation_code"] = linsight_invitation_code if linsight_invitation_code else False
    ret["linsight_cache_dir"] = "./"
    ret["waiting_list_url"] = (await bisheng_settings.aget_linsight_conf()).waiting_list_url
    # Forward the deployment namespace and derive its feature flag from prefix.
    shougang_raw = (await bisheng_settings.aget_all_config()).get("shougang", None)
    if isinstance(shougang_raw, dict):
        prefix = shougang_raw.get("prefix")
        enabled = bool(prefix and str(prefix).strip())
        ret["shougang"] = {**shougang_raw, "enabled": enabled}
    else:
        ret["shougang"] = None
    # Directory trees default to visible; deployments may show space names only.
    ks_raw = (await bisheng_settings.aget_all_config()).get("knowledge_space", None)
    tree_display = True
    if isinstance(ks_raw, dict):
        tree_display = bool(ks_raw.get("tree_structured_directory_display", True))
    ret["knowledge_space"] = {"tree_structured_directory_display": tree_display}
    # Workbench AI assistant custom name, forwarded to the client chat panel header.
    # Sourced from tenant-level config (WORKSTATION_KNOWLEDGE_SPACE / WORKSTATION_SUBSCRIPTION),
    # a different source than the YAML-derived tree_structured_directory_display above.
    # Already tenant-inherited via aresolve; empty string => client falls back to its
    # localized default ("AI 助手").
    ks_assistant_cfg = await WorkStationService.get_knowledge_space_config()
    sub_assistant_cfg = await WorkStationService.get_subscription_config()
    ret["knowledge_space"]["assistant_name"] = (ks_assistant_cfg.assistant_name or "") if ks_assistant_cfg else ""
    ret["subscription"] = {"assistant_name": (sub_assistant_cfg.assistant_name or "") if sub_assistant_cfg else ""}
    # Sidebar entry names for the knowledge-space / subscription modules; the home and
    # app-center ones ride along in the daily config dump above. Empty => client i18n default.
    ret["knowledge_space"]["menu_display_name"] = (ks_assistant_cfg.menu_display_name or "") if ks_assistant_cfg else ""
    ret["subscription"]["menu_display_name"] = (sub_assistant_cfg.menu_display_name or "") if sub_assistant_cfg else ""
    # Only system admins get the setup guide, and only while the subscription key is missing.
    information_conf = await bisheng_settings.aget_intelligence_center_conf()
    ret["subscription"]["setup_guide_url"] = (
        information_conf.setup_guide_url if login_user.is_admin() and not information_conf.is_configured() else ""
    )
    return resp_200(data=ret)


@router.get("/config/daily", summary="Get daily workbench configuration", response_model=UnifiedResponseModel)
async def get_daily_config(request: Request, login_user=LoginUserDep):
    (
        ret,
        inherited,
        source_tenant_id,
        has_override,
        is_fallback,
    ) = await WorkStationService.get_daily_chat_config_with_meta()
    return resp_200(
        data={
            "data": ret.model_dump(exclude_unset=True) if ret else None,
            "inherited_from_root": inherited,
            "source_tenant_id": source_tenant_id,
            "has_override": has_override,
            # Nothing was stored — this payload is the built-in default, not the
            # admin's settings. The config page confirms before persisting it.
            "is_fallback": is_fallback,
        }
    )


def _audit_conf_saved(login_user: UserPayload, item: str) -> None:
    AuditLogService.record(
        operator_id=login_user.user_id,
        operator_name=login_user.user_name,
        system_id="system",
        event_type=EventType.UPDATE_WORKSTATION_CONF.value,
        object_type=ObjectType.NONE.value,
        note=f"来源=工作台配置；项={item}；结果=成功",
    )


@router.post("/config/daily", summary="Update daily workbench configuration", response_model=UnifiedResponseModel)
async def update_daily_config(
    request: Request,
    data: WorkstationConfig = Body(...),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    ret = await WorkStationService.update_daily_chat_config(data)
    _audit_conf_saved(login_user, "daily")
    return resp_200(data=ret)


@router.get("/config/linsight", summary="Get linsight configuration", response_model=UnifiedResponseModel)
async def get_linsight_config(request: Request, login_user=LoginUserDep):
    ret, inherited, source_tenant_id, has_override = await WorkStationService.get_linsight_config_with_meta()
    return resp_200(
        data={
            "data": ret.model_dump(exclude_unset=True) if ret else None,
            "inherited_from_root": inherited,
            "source_tenant_id": source_tenant_id,
            "has_override": has_override,
        }
    )


@router.post("/config/linsight", summary="Update linsight configuration", response_model=UnifiedResponseModel)
async def update_linsight_config(
    request: Request,
    data: LinsightConfig = Body(...),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    ret = await WorkStationService.update_linsight_config(data)
    _audit_conf_saved(login_user, "linsight")
    return resp_200(data=ret)


@router.get("/config/subscription", summary="Get subscription configuration", response_model=UnifiedResponseModel)
async def get_subscription_config(request: Request, login_user=LoginUserDep):
    ret, inherited, source_tenant_id, has_override = await WorkStationService.get_subscription_config_with_meta()
    return resp_200(
        data={
            "data": ret.model_dump(exclude_unset=True) if ret else None,
            "inherited_from_root": inherited,
            "source_tenant_id": source_tenant_id,
            "has_override": has_override,
        }
    )


@router.post("/config/subscription", summary="Update subscription configuration", response_model=UnifiedResponseModel)
async def update_subscription_config(
    request: Request,
    data: SubscriptionConfig = Body(...),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    ret = await WorkStationService.update_subscription_config(data)
    _audit_conf_saved(login_user, "subscription")
    return resp_200(data=ret)


@router.get("/config/knowledge_space", summary="Get knowledge_space configuration", response_model=UnifiedResponseModel)
async def get_knowledge_space_config(request: Request, login_user=LoginUserDep):
    ret, inherited, source_tenant_id, has_override = await WorkStationService.get_knowledge_space_config_with_meta()
    return resp_200(
        data={
            "data": ret.model_dump(exclude_unset=True) if ret else None,
            "inherited_from_root": inherited,
            "source_tenant_id": source_tenant_id,
            "has_override": has_override,
        }
    )


@router.post(
    "/config/knowledge_space", summary="Update knowledge_space configuration", response_model=UnifiedResponseModel
)
async def update_knowledge_space_config(
    request: Request,
    data: KnowledgeSpaceConfig = Body(...),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    ret = await WorkStationService.update_knowledge_space_config(data)
    _audit_conf_saved(login_user, "knowledge_space")
    return resp_200(data=ret)
