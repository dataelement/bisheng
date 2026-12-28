import json
from collections import Counter
from dataclasses import asdict
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, Request, UploadFile, WebSocket
from loguru import logger

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.llm_tenant import LLMSystemConfigForbiddenError
from bisheng.common.models.config import ConfigKeyEnum
from bisheng.common.schemas.api import UnifiedResponseModel, resp_200
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.database.models.audit_log import AuditLogDao
from bisheng.database.models.tenant import ROOT_TENANT_ID
from bisheng.llm.application.model_default import current_model_default_tenant
from bisheng.llm.application.model_default_read import get_model_default_read_runtime
from bisheng.llm.domain.repositories.privacy_audit import list_privacy_audit
from bisheng.llm.domain.services.default_reference_extractor import MODEL_DEFAULT_SCHEMAS
from bisheng.llm.domain.services.privacy_redaction import TurnRedaction
from bisheng.llm.domain.services.privacy_settings import PrivacySettings, is_pro, read_settings, save_settings
from bisheng.memory.domain.services.consolidation_prompt import CHAT_INSTRUCTIONS, custom_instructions
from bisheng.utils.http_middleware import _check_is_global_super
from bisheng.utils.mask_data import JsonFieldMasker

from ..domain import LLMService
from ..domain.models.tenant_system_model_config import TenantSystemModelConfigDao
from ..domain.schemas import (
    AssistantLLMConfig,
    EvaluationLLMConfig,
    KnowledgeLLMConfig,
    LLMServerCreateReq,
    ModelRemovalSourcesRequest,
    WorkbenchModelConfig,
)
from ..domain.services.asr_realtime import run_realtime_asr
from ..domain.services.model_discovery import ModelDiscoveryRequest

router = APIRouter(prefix="/llm", tags=["LLM"])


# --- F022 helpers: write-side authz + audit -------------------------------


async def _assert_can_write_system_config(
    login_user: UserPayload,
    target_tenant_id: int,
) -> None:
    """Defense-in-depth check that ``target_tenant_id`` lies within the
    caller's manageable set. Redundant in the natural request path
    (target is sourced from ``get_current_tenant_id()`` which honors
    F019 admin-scope, and admin-scope is super-only) — kept so any
    future refactor that surfaces ``target_tenant_id`` from request
    body still fails closed.
    """
    if await _check_is_global_super(login_user.user_id):
        return
    if target_tenant_id == ROOT_TENANT_ID:
        # Non-super caller targeting Root — disallowed regardless of
        # any partial admin grant they might hold elsewhere.
        raise LLMSystemConfigForbiddenError()
    from bisheng.permission.application import is_tenant_admin

    if await is_tenant_admin(login_user.user_id, target_tenant_id):
        return
    raise LLMSystemConfigForbiddenError()


_AUDIT_MASKER = JsonFieldMasker()


def _redact_payload(payload: dict | None) -> dict:
    """Mask sensitive fields in audit metadata using the project-wide
    ``JsonFieldMasker`` rule set. Today's 5 system-config payloads only
    carry model_id refs + a prompt template, so mask_json is effectively
    a no-op — but routing through the shared masker means any future
    field additions inherit the same desensitization rules as the rest
    of the codebase (see ``bisheng/utils/mask_data.py``).
    """
    if not payload:
        return {}
    return _AUDIT_MASKER.mask_json(payload)


async def _audit_system_config_update(
    login_user: UserPayload,
    key: str,
    target_tenant_id: int,
    before: dict | None,
    after: dict | None,
) -> None:
    """Fire-and-forget audit log for system-config writes. Mirrors the
    F020 ``_write_llm_audit`` shape so SIEM dashboards can join across
    LLM events.
    """
    try:
        await AuditLogDao.ainsert_v2(
            tenant_id=target_tenant_id,
            operator_id=login_user.user_id,
            operator_tenant_id=get_current_tenant_id() or ROOT_TENANT_ID,
            action="llm.system_config.update",
            target_type="llm_system_config",
            target_id=key,
            metadata={
                "key": key,
                "target_tenant_id": target_tenant_id,
                "before": _redact_payload(before),
                "after": _redact_payload(after),
            },
        )
    except Exception:
        logger.exception(
            "audit_log write failed action=llm.system_config.update key={} target_tenant={}",
            key,
            target_tenant_id,
        )


async def _read_before_snapshot(target_tenant_id: int, key: str) -> dict | None:
    """Read the current row for the audit ``before`` field. ``aresolve``
    isn't right here — we want the literal own-row state, not the Root
    fallback. Returns None when the row is absent.
    """
    row = await TenantSystemModelConfigDao.aget(target_tenant_id, key)
    if row is None or not row.value:
        return None
    try:
        return json.loads(row.value)
    except (TypeError, ValueError):
        return None


def _envelope(cfg, inherited: bool, blocked: bool) -> dict[str, Any]:
    """Wrap a typed config dump for the GET responses."""
    if hasattr(cfg, "model_dump"):
        data = cfg.model_dump()
    else:
        data = cfg
    return {
        "data": data,
        "inherited_from_root": inherited,
        "fallback_blocked": blocked,
    }


async def _read_default_metadata(key, login_user):
    raw = await get_model_default_read_runtime().aget_default(key, login_user=login_user)
    config = MODEL_DEFAULT_SCHEMAS[key].model_validate_json(raw.payload_json)
    return config, raw.inherited_from_root, raw.fallback_blocked


def _resolve_write_target(login_user: UserPayload) -> int:
    """Use the actual current/F019 tenant; explicit identities never select it."""
    return current_model_default_tenant()


# --- LLM server CRUD (unchanged from F020) ---------------------------------


@router.get("/system-settings", response_model=UnifiedResponseModel)
async def system_model_settings(
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    from bisheng.llm.application.system_model_settings import read_system_model_settings

    return resp_200(data=await read_system_model_settings(login_user))


@router.post("/{server_id}/sharing-preview", response_model=UnifiedResponseModel)
async def model_sharing_preview(
    server_id: int,
    shared_child_ids: list[int] = Body(..., embed=True),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    """F005: what saving ``shared_child_ids`` would take away from the children removed from it."""
    from bisheng.llm.application.model_sharing_preview import apreview_sharing_change

    return resp_200(
        data=await apreview_sharing_change(identity=login_user, server_id=server_id, child_ids=shared_child_ids)
    )


@router.get("")
async def get_all_llm(
    request: Request,
    only_shared: bool = Query(
        False,
        description="Return only Root-owned servers currently shared "
        "to ≥1 Child (mount-preview dialog). Super-admin only.",
    ),
    root_only: bool = Query(
        False,
        description="Return every Root-owned server (mount dialog provider selection). Super-admin only.",
    ),
    login_user: UserPayload = Depends(UserPayload.get_login_user),
):
    ret = await LLMService.get_all_llm(only_shared=only_shared, operator=login_user, root_only=root_only)
    return resp_200(data=ret)


@router.post("")
async def add_llm_server(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    server: LLMServerCreateReq = Body(..., description="Service Provider All Data"),
):
    ret = await LLMService.add_llm_server(request, login_user, server)
    return resp_200(data=ret)


@router.delete("")
async def delete_llm_server(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    server_id: int = Body(..., embed=True, description="Service Provider UniqueID"),
    force: Annotated[bool, Query()] = False,
    confirmation_id: Annotated[str | None, Query(max_length=36)] = None,
    plan_digest: Annotated[str | None, Query(pattern="^[0-9a-f]{64}$")] = None,
):
    await LLMService.delete_llm_server(
        request, login_user, server_id, force=force, confirmation_id=confirmation_id, plan_digest=plan_digest
    )
    return resp_200()


@router.put("")
async def update_llm_server(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    server: LLMServerCreateReq = Body(..., description="Service Provider All Data"),
    force: Annotated[bool, Query()] = False,
    confirmation_id: Annotated[str | None, Query(max_length=36)] = None,
    plan_digest: Annotated[str | None, Query(pattern="^[0-9a-f]{64}$")] = None,
):
    ret = await LLMService.update_llm_server(
        request, login_user, server, force=force, confirmation_id=confirmation_id, plan_digest=plan_digest
    )
    return resp_200(data=ret)


@router.post("/removal-plan")
async def precheck_removed_models(
    server: LLMServerCreateReq,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    from bisheng.llm.application.model_references import get_model_reference_application

    result = await (await get_model_reference_application()).aplan_removed_update(identity=login_user, server=server)
    return resp_200(data=asdict(result))


@router.post("/server-removal-plan")
async def precheck_server_removal(
    server_id: int = Body(..., embed=True),
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    from bisheng.llm.application.model_references import get_model_reference_application

    result = await (await get_model_reference_application()).aplan_server_delete(
        identity=login_user, server_id=server_id
    )
    return resp_200(data=asdict(result))


@router.post("/removal-sources")
async def list_removed_model_sources(
    query: ModelRemovalSourcesRequest,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    from bisheng.llm.application.model_references import get_model_reference_application

    result = await (await get_model_reference_application()).alist_sources(identity=login_user, query=query)
    return resp_200(data=asdict(result))


@router.get("/info")
async def get_one_llm(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    server_id: int = Query(..., description="Service Provider UniqueID"),
):
    ret = await LLMService.get_one_llm(server_id, operator=login_user)
    return resp_200(data=ret)


@router.post("/models/discover")
async def discover_provider_models(
    data: ModelDiscoveryRequest,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    result = await LLMService.discover_models(data, login_user)
    return resp_200(data=result)


@router.post("/online")
async def update_model_online(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    model_id: int = Body(..., embed=True, description="Model UniqueID"),
    online: bool = Body(..., embed=True, description="Online or not"),
):
    ret = await LLMService.update_model_online(model_id, online, login_user)
    return resp_200(data=ret)


@router.post("/verify")
async def verify_model_status(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    model_id: int = Body(..., embed=True, description="Model UniqueID"),
):
    """Probe the model once and return its refreshed status.

    A failing probe is a business outcome (status becomes abnormal), not an
    API error -- the response stays 200 and carries the reason.
    """
    ret = await LLMService.verify_model_status(model_id, login_user)
    return resp_200(data=ret)


# --- F022: 5 system-config endpoints with tenant-scoped envelope -----------


@router.get("/workbench", summary="Get workbench-related model configurations", response_model=UnifiedResponseModel)
async def get_workbench_llm(request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Get Idea-Related Model Configurations. Honors admin-scope; envelope
    surfaces ``inherited_from_root`` / ``fallback_blocked`` for the UI."""
    cfg, inherited, blocked = await _read_default_metadata(ConfigKeyEnum.LINSIGHT_LLM.value, login_user)
    from bisheng.dsh.domain.services.model_catalog import project_workbench_config

    cfg = await project_workbench_config(cfg, login_user.user_id, operator=login_user)
    cfg = await LLMService.project_workbench_runtime_capabilities(cfg, login_user=login_user)
    return resp_200(data=_envelope(cfg, inherited, blocked))


@router.get("/workbench/settings", summary="Read editable user model settings", response_model=UnifiedResponseModel)
async def get_workbench_settings(login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user)):
    """Return stored metadata to administrators, preserving hidden and offline rows."""
    target = _resolve_write_target(login_user)
    await _assert_can_write_system_config(login_user, target)
    cfg, inherited, blocked = await _read_default_metadata(ConfigKeyEnum.LINSIGHT_LLM.value, login_user)
    assistant, _, _ = await _read_default_metadata(ConfigKeyEnum.ASSISTANT_LLM.value, login_user)
    data = _envelope(cfg, inherited, blocked)
    auto_llm = assistant.auto_llm
    data["data"]["assistant_optimization_model_id"] = auto_llm.model_id if auto_llm else None
    data["data"]["default_memory_prompt"] = CHAT_INSTRUCTIONS
    return resp_200(data=data)


class WorkbenchSettingsUpdate(WorkbenchModelConfig):
    assistant_optimization_model_id: int | None = None


@router.post("/workbench", summary="Update workbench related model configurations", response_model=UnifiedResponseModel)
async def update_workbench_llm(
    background_tasks: BackgroundTasks,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    config_obj: WorkbenchSettingsUpdate = Body(..., description="Model Configuration Object"),
):
    """Update Idea-Related Model Configurations."""
    target = _resolve_write_target(login_user)
    await _assert_can_write_system_config(login_user, target)
    before = await _read_before_snapshot(target, ConfigKeyEnum.LINSIGHT_LLM.value)
    config = WorkbenchModelConfig.model_validate(config_obj.model_dump(exclude={"assistant_optimization_model_id"}))
    config.memory_prompt = custom_instructions(config.memory_prompt)
    optimization_id = config_obj.assistant_optimization_model_id
    if optimization_id is None:
        ret = await LLMService.update_workbench_llm(
            login_user.user_id, config, background_tasks, tenant_id=target, login_user=login_user
        )
    else:
        assistant_key = ConfigKeyEnum.ASSISTANT_LLM.value
        assistant_before = await _read_before_snapshot(target, assistant_key)
        ret, assistant = await LLMService.update_workbench_and_assistant_optimization(
            config, optimization_id, tenant_id=target, login_user=login_user
        )
        await _audit_system_config_update(
            login_user, assistant_key, target, before=assistant_before, after=assistant.model_dump()
        )
    await _audit_system_config_update(
        login_user,
        ConfigKeyEnum.LINSIGHT_LLM.value,
        target,
        before=before,
        after=config.model_dump(),
    )
    return resp_200(data=ret)


@router.post("/workbench/asr")
async def invoke_workbench_asr(
    request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user), file: UploadFile = None
):
    """Call the workbench'sasrModels Convert Voice to Text"""
    text = await LLMService.invoke_workbench_asr(login_user, file)
    return resp_200(data=text)


@router.websocket("/workbench/asr/ws")
async def workbench_asr_ws(
    websocket: WebSocket,
    login_user: UserPayload = Depends(UserPayload.get_login_user_from_ws),
):
    await run_realtime_asr(websocket, login_user)


@router.post("/workbench/tts")
async def invoke_workbench_tts(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    text: str = Body(..., embed=True, description="Text that needs to be synthesized"),
):
    """Call the workbench'sttsModels Convert text to speech"""
    audio_url = await LLMService.invoke_workbench_tts(login_user, text)
    return resp_200(data=audio_url)


@router.get("/knowledge")
async def get_knowledge_llm(request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    cfg, inherited, blocked = await _read_default_metadata(ConfigKeyEnum.KNOWLEDGE_LLM.value, login_user)
    return resp_200(data=_envelope(cfg, inherited, blocked))


@router.post("/knowledge")
async def update_knowledge_llm(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    data: KnowledgeLLMConfig = Body(..., description="Knowledge Base Default Model Configuration"),
):
    """Update default model configuration for knowledge base"""
    target = _resolve_write_target(login_user)
    await _assert_can_write_system_config(login_user, target)
    before = await _read_before_snapshot(target, ConfigKeyEnum.KNOWLEDGE_LLM.value)
    ret = await LLMService.update_knowledge_llm(data, tenant_id=target, login_user=login_user)
    await _audit_system_config_update(
        login_user,
        ConfigKeyEnum.KNOWLEDGE_LLM.value,
        target,
        before=before,
        after=data.model_dump(),
    )
    return resp_200(data=ret)


@router.get("/assistant")
async def get_assistant_llm(request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Get assistant related model configuration"""
    cfg, inherited, blocked = await _read_default_metadata(ConfigKeyEnum.ASSISTANT_LLM.value, login_user)
    return resp_200(data=_envelope(cfg, inherited, blocked))


@router.post("/assistant")
async def update_assistant_llm(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    data: AssistantLLMConfig = Body(..., description="Assistant Default Model Configuration"),
):
    """Update assistant related model configurations"""
    target = _resolve_write_target(login_user)
    await _assert_can_write_system_config(login_user, target)
    before = await _read_before_snapshot(target, ConfigKeyEnum.ASSISTANT_LLM.value)
    ret = await LLMService.update_assistant_llm(data, tenant_id=target, login_user=login_user)
    await _audit_system_config_update(
        login_user,
        ConfigKeyEnum.ASSISTANT_LLM.value,
        target,
        before=before,
        after=data.model_dump(),
    )
    return resp_200(data=ret)


@router.get("/evaluation")
async def get_evaluation_llm(request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Get evaluation related model configurations"""
    cfg, inherited, blocked = await _read_default_metadata(ConfigKeyEnum.EVALUATION_LLM.value, login_user)
    return resp_200(data=_envelope(cfg, inherited, blocked))


@router.post("/evaluation")
async def update_evaluation_llm(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    data: EvaluationLLMConfig = Body(..., description="Evaluate default model configuration"),
):
    """Update review related model configurations"""
    target = _resolve_write_target(login_user)
    await _assert_can_write_system_config(login_user, target)
    before = await _read_before_snapshot(target, ConfigKeyEnum.EVALUATION_LLM.value)
    ret = await LLMService.update_evaluation_llm(data, tenant_id=target, login_user=login_user)
    await _audit_system_config_update(
        login_user,
        ConfigKeyEnum.EVALUATION_LLM.value,
        target,
        before=before,
        after=data.model_dump(),
    )
    return resp_200(data=ret)


@router.get("/workflow")
async def get_workflow_llm(request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Get workflow-related model configurations"""
    cfg, inherited, blocked = await _read_default_metadata(ConfigKeyEnum.WORKFLOW_LLM.value, login_user)
    return resp_200(data=_envelope(cfg, inherited, blocked))


@router.post("/workflow")
async def update_workflow_llm(
    request: Request,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
    data: EvaluationLLMConfig = Body(..., description="Workflow default model configuration"),
):
    """Update workflow-related model configurations"""
    target = _resolve_write_target(login_user)
    await _assert_can_write_system_config(login_user, target)
    before = await _read_before_snapshot(target, ConfigKeyEnum.WORKFLOW_LLM.value)
    ret = await LLMService.update_workflow_llm(data, tenant_id=target, login_user=login_user)
    await _audit_system_config_update(
        login_user,
        ConfigKeyEnum.WORKFLOW_LLM.value,
        target,
        before=before,
        after=data.model_dump(),
    )
    return resp_200(data=ret)


@router.get("/assistant/llm_list")
async def get_assistant_llm_list(request: Request, login_user: UserPayload = Depends(UserPayload.get_login_user)):
    """Get a list of optional models for the assistant"""
    ret = await LLMService.get_assistant_llm_list(request, login_user)
    return resp_200(data=ret)


async def _authorize_privacy_settings(login_user: UserPayload) -> int:
    if not is_pro():
        raise LLMSystemConfigForbiddenError()
    tenant_id = current_model_default_tenant()
    from bisheng.llm.application.model_default import ModelDefaultApplication

    await ModelDefaultApplication._authorize(login_user, tenant_id)
    return tenant_id


@router.get("/privacy/settings")
async def get_privacy_settings(login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user)):
    tenant_id = await _authorize_privacy_settings(login_user)
    stored = await read_settings(tenant_id)
    return resp_200(
        data={
            "rules": stored.rules if stored else PrivacySettings(),
            "exemptions": stored.exemptions if stored else {},
        }
    )


@router.put("/privacy/settings")
async def put_privacy_settings(
    rules: PrivacySettings,
    add_exemptions: Annotated[
        list[Annotated[str, Body(min_length=1, max_length=1024)]] | None, Body(max_length=100)
    ] = None,
    remove_exemptions: Annotated[list[str] | None, Body(max_length=100)] = None,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    tenant_id = await _authorize_privacy_settings(login_user)
    await save_settings(tenant_id, rules, add_exemptions or (), remove_exemptions or ())
    stored = await read_settings(tenant_id)
    return resp_200(data={"rules": rules, "exemptions": stored.exemptions})


@router.post("/privacy/preview")
async def preview_privacy(
    rules: PrivacySettings,
    text: Annotated[str, Body(max_length=100_000)],
    add_exemptions: Annotated[
        list[Annotated[str, Body(min_length=1, max_length=1024)]] | None, Body(max_length=100)
    ] = None,
    remove_exemptions: Annotated[list[str] | None, Body(max_length=100)] = None,
    login_user: UserPayload = Depends(UserPayload.get_tenant_admin_user),
):
    from secrets import token_bytes

    from bisheng.common.errcode.llm import PrivacyRedactionUnavailableError
    from bisheng.core.config.secret_crypto import get_keyring

    tenant_id = await _authorize_privacy_settings(login_user)
    stored = await read_settings(tenant_id)
    key = bytes.fromhex(get_keyring().decrypt(stored.encrypted_key)) if stored else token_bytes(32)
    from bisheng.llm.domain.services.privacy_redaction import exemption_digest

    exemptions = set(stored.exemptions if stored else ()) - set(remove_exemptions or ())
    exemptions.update(exemption_digest(key, value) for value in add_exemptions or ())
    turn = TurnRedaction(key, rules.compile() if rules.enabled else (), frozenset(exemptions))
    try:
        result = turn.redact(text, timeout=2)
    except (TimeoutError, ValueError):
        raise PrivacyRedactionUnavailableError() from None
    return resp_200(
        data={
            "text": result.text,
            "blocked": result.blocked,
            "kinds": sorted({h.kind for h in result.hits if h.action == "block"}),
            "counts": dict(Counter(h.kind for h in result.hits)),
        }
    )


@router.get("/privacy/audit")
async def get_privacy_audit(
    login_user: UserPayload = Depends(UserPayload.get_login_user),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    days: int = Query(7, ge=1, le=30),
    action: Literal["mask", "warn", "block"] | None = None,
    scene: str | None = Query(None, max_length=64),
    user_id: int | None = None,
    keyword: Annotated[str | None, Query(max_length=255)] = None,
    chat_id: str | None = Query(None, max_length=128),
    start: date | None = None,
    end: date | None = None,
):
    from bisheng.department.domain.services.audit_dept_scope import AuditDeptScopeService

    if not is_pro():
        raise LLMSystemConfigForbiddenError()
    tenant_id = current_model_default_tenant()
    scope = await AuditDeptScopeService.resolve(login_user, tenant_id)
    report = await list_privacy_audit(
        tenant_id,
        scope=scope,
        offset=offset,
        limit=limit,
        days=days,
        action=action,
        scene=scene,
        user_id=user_id,
        keyword=keyword,
        chat_id=chat_id,
        start=start,
        end=end,
    )
    if report["items"]:
        from bisheng.dsh.domain.services.model_display import read_display_names

        names = await read_display_names()
        for item in report["items"]:
            # Only label models resolved by the tenant-scoped audit query.
            if item["model_name"] is not None:
                item["model_name"] = names.get(str(item["model_id"]), item["model_name"])
    return resp_200(data=report)
