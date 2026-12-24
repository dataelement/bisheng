# ruff: noqa: RUF001  # basis sentences are Chinese text for administrators
"""Detect whether an optional check group is in use (F001 design decision 13, AC-16, AC-48).

One read-only detector per group key. Each returns ``state`` "on", "off" or "needs_judgement"
and a one-sentence ``basis`` an administrator can read. The scope page checks a group by
default only when its state is "on". Nothing here writes configuration.

Deployment-wide view: database scans bypass the tenant filter, and model defaults are read
for the root tenant. A reader that fails turns only its own group into "needs_judgement".
"""

import asyncio
import ipaddress
import json
import os
from urllib.parse import urlsplit

from loguru import logger

from bisheng.common.services.config_service import settings

ON, OFF, JUDGE = "on", "off", "needs_judgement"
IMAGE_TOOL_KEYS = ("image_generation", "dalle_image_generator")


def _result(found: list[str], off_basis: str) -> dict:
    if found:
        return {"state": ON, "basis": f"检测到{'、'.join(found)}。"}
    return {"state": OFF, "basis": off_basis}


# ---- readers (database / Celery); tests patch these -------------------------------------------


async def _count(statement) -> int:
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.core.database import get_async_db_session

    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            return int((await session.exec(statement)).one() or 0)


async def _rows(statement) -> list:
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.core.database import get_async_db_session

    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            return list((await session.exec(statement)).all())


async def _celery_hosts() -> set[str] | None:
    """Distinct machines among the Celery nodes that answer a ping; None when none answer."""
    from bisheng.worker.main import bisheng_celery

    replies = await asyncio.to_thread(bisheng_celery.control.ping, timeout=1.0)
    hosts = {name.split("@", 1)[-1] for reply in replies or [] for name in reply}
    return hosts or None


async def _pat_tenant_count() -> int:
    from sqlalchemy import func
    from sqlmodel import select

    from bisheng.open_api.domain.models.open_api_tenant_setting import OpenApiTenantSetting

    return await _count(
        select(func.count()).select_from(OpenApiTenantSetting).where(OpenApiTenantSetting.pat_enabled == True)  # noqa: E712
    )


async def _oauth2_client_count() -> int:
    from sqlalchemy import func
    from sqlmodel import select

    from bisheng.oauth2_provider.domain.models.client import BUILTIN_DSH_CLIENT_ID, OAuth2Client

    return await _count(
        select(func.count())
        .select_from(OAuth2Client)
        .where(OAuth2Client.enabled == True, OAuth2Client.client_id != BUILTIN_DSH_CLIENT_ID)  # noqa: E712
    )


async def _org_sync_count() -> int:
    from sqlalchemy import func
    from sqlmodel import select

    from bisheng.org_sync.domain.models.org_sync import OrgSyncConfig

    return await _count(select(func.count()).select_from(OrgSyncConfig).where(OrgSyncConfig.status == "active"))


async def _preset_tool_extras(tool_keys: tuple[str, ...]) -> list[dict]:
    """Effective extra of each live preset tool row: the row's own extra, else its category's."""
    from sqlmodel import col, select

    from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsType

    rows = await _rows(
        select(GptsTools.extra, GptsToolsType.extra)
        .join(GptsToolsType, GptsToolsType.id == GptsTools.type)
        .where(col(GptsTools.tool_key).in_(tool_keys), GptsTools.is_delete == 0, GptsToolsType.is_delete == 0)
    )
    extras = []
    for tool_extra, type_extra in rows:
        try:
            value = json.loads(tool_extra or type_extra or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            extras.append(value)
    return extras


async def _mcp_count() -> int:
    from sqlalchemy import func
    from sqlmodel import select

    from bisheng.tool.domain.const import ToolPresetType
    from bisheng.tool.domain.models.gpts_tools import GptsToolsType

    return await _count(
        select(func.count())
        .select_from(GptsToolsType)
        .where(GptsToolsType.is_preset == ToolPresetType.MCP.value, GptsToolsType.is_delete == 0)
    )


async def _finetune_count() -> int:
    from sqlalchemy import func
    from sqlmodel import select

    from bisheng.finetune.domain.models.server import Server

    return await _count(select(func.count()).select_from(Server).where(Server.sft_endpoint != ""))


async def _rerank_count() -> int:
    from sqlalchemy import func
    from sqlmodel import select

    from bisheng.llm.domain.models.llm_server import LLMModel

    return await _count(
        select(func.count()).select_from(LLMModel).where(LLMModel.model_type == "rerank", LLMModel.online == True)  # noqa: E712
    )


async def _menu_access_count() -> int:
    from sqlalchemy import func
    from sqlmodel import select

    from bisheng.approval.domain.models.approval_scenario import ApprovalScenario

    return await _count(
        select(func.count())
        .select_from(ApprovalScenario)
        .where(ApprovalScenario.scenario_code == "menu_access_request", ApprovalScenario.enabled == True)  # noqa: E712
    )


async def _storage_quota_count() -> int:
    """Active tenants with a storage cap; -1 or a missing key means unlimited (QuotaService)."""
    from sqlmodel import select

    from bisheng.database.models.tenant import Tenant

    configs = await _rows(select(Tenant.quota_config).where(Tenant.status == "active"))
    return sum(1 for config in configs if (config or {}).get("storage_gb", -1) not in (-1, None))


async def _model_defaults():
    """Root tenant's stored workbench, knowledge and assistant model defaults (no model admission)."""
    from bisheng.core.context.tenant import DEFAULT_TENANT_ID, tenant_execution_scope
    from bisheng.llm.domain.services.llm import LLMService

    with tenant_execution_scope(DEFAULT_TENANT_ID):
        workbench = (await LLMService.aget_workbench_llm_with_meta(DEFAULT_TENANT_ID))[0]
        knowledge = (await LLMService.aget_knowledge_llm_with_meta(DEFAULT_TENANT_ID))[0]
        assistant = (await LLMService.aget_assistant_llm_with_meta(DEFAULT_TENANT_ID))[0]
    return workbench, knowledge, assistant


# ---- detectors --------------------------------------------------------------------------------


async def _pro(page_origin: str) -> dict:
    if os.getenv("BISHENG_PRO") == "true":
        return {"state": ON, "basis": "环境变量 BISHENG_PRO 为 true，当前是商业版。"}
    return {"state": OFF, "basis": "环境变量 BISHENG_PRO 不是 true，当前是开源版。"}


async def _multi_tenant(page_origin: str) -> dict:
    if settings.multi_tenant.enabled:
        return {"state": ON, "basis": "多租户开关 multi_tenant.enabled 已打开。"}
    return {"state": OFF, "basis": "多租户开关 multi_tenant.enabled 没有打开。"}


async def _deployment(page_origin: str) -> dict:
    found = []
    if (settings.database_url or "").startswith("dm"):
        found.append("使用达梦数据库")
    try:
        hosts = await _celery_hosts()
    except Exception:
        logger.opt(exception=True).warning("selfcheck groups: celery ping failed")
        hosts = None
    if hosts and len(hosts) > 1:
        found.append(f"{len(hosts)} 台服务器在运行后台任务")
    if settings.knowledge_file_worker.ocr_queue_enabled:
        found.append("开启了单独的 OCR 队列 knowledge_file_worker.ocr_queue_enabled")
    if settings.telemetry_elasticsearch.elasticsearch_url:
        found.append("配置了单独的统计 ES telemetry_elasticsearch")
    if not found and hosts is None:
        return {"state": JUDGE, "basis": "后台任务节点没有应答，无法判断是否部署在多台服务器上，需要你判断。"}
    return _result(found, "使用 MySQL，只有 1 台服务器运行后台任务，没有单独的 OCR 队列和统计 ES。")


async def _integration(page_origin: str) -> dict:
    found = []
    if settings.open_api.pat_enabled and await _pat_tenant_count():
        found.append("有租户打开了个人令牌")
    if await _oauth2_client_count():
        found.append("已登记第三方应用的 OAuth2 客户端")
    if settings.app_runtime.enabled:
        found.append("应用工场开关 app_runtime.enabled 已打开")
    if await _org_sync_count():
        found.append("有启用中的组织同步源")
    return _result(found, "个人令牌、OAuth2 客户端、应用工场和组织同步都没有启用。")


async def _desktop(page_origin: str) -> dict:
    return {"state": JUDGE, "basis": "系统无法判断员工是否在用 BS Client 桌面客户端，需要你判断。"}


def _is_ip_or_local(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


async def _network_entry(page_origin: str) -> dict:
    parts = urlsplit(page_origin or "")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return {"state": JUDGE, "basis": "浏览器没有告诉平台访问地址，需要你判断。"}
    if parts.scheme == "https":
        return {"state": ON, "basis": f"浏览器通过 HTTPS 访问平台（{parts.netloc}）。"}
    if not _is_ip_or_local(parts.hostname):
        return {"state": ON, "basis": f"浏览器通过域名 {parts.netloc} 访问平台。"}
    return {"state": OFF, "basis": f"浏览器通过 http 和 IP 地址 {parts.netloc} 访问平台，没有用 HTTPS 或域名。"}


def _search_configured(extra: dict) -> bool:
    if extra.get("enabled", True) is False:
        return False
    kind = extra.get("type") or "deepseek"
    config = extra.get("config") if isinstance(extra.get("config"), dict) else {}
    if kind == "custom":
        return bool(config.get("custom") or extra.get("custom"))
    provider = config.get(kind) if isinstance(config.get(kind), dict) else {}
    if kind == "searXNG":
        return bool(provider.get("server_url") or provider.get("base_url"))
    return bool(provider.get("api_key"))


async def _external_services(page_origin: str) -> dict:
    found = []
    if any(_search_configured(extra) for extra in await _preset_tool_extras(("web_search",))):
        found.append("已配置联网搜索")
    if any(extra.get("openai_api_key") for extra in await _preset_tool_extras(IMAGE_TOOL_KEYS)):
        found.append("已配置图像生成")
    if await _mcp_count():
        found.append("已添加 MCP 服务")
    return _result(found, "联网搜索、图像生成和 MCP 服务都没有配置。")


async def _channel(page_origin: str) -> dict:
    conf = await settings.aget_intelligence_center_conf()
    if conf.base_url:
        return {"state": ON, "basis": "已填写订阅服务地址 information_conf.base_url。"}
    return {"state": OFF, "basis": "订阅服务地址 information_conf.base_url 没有填写。"}


async def _office_url() -> str:
    # Same precedence as /api/v1/env: the env block overrides the top-level key.
    env = await settings.aget_from_db("env") or {}
    url = env.get("office_url") or await settings.aget_from_db("office_url") or ""
    url = url if isinstance(url, str) else ""
    # The shipped template value is http://IP:8701; it means "not filled in yet".
    return "" if urlsplit(url).hostname in (None, "ip") else url


async def _extra_components(page_origin: str) -> dict:
    found = []
    if await _finetune_count():
        found.append("已配置模型微调服务地址")
    if await _office_url():
        found.append("已配置 OnlyOffice 地址 office_url")
    return _result(found, "模型微调服务和 OnlyOffice 地址都没有配置。")


def _slot(model) -> bool:
    return bool(model and (getattr(model, "id", None) or getattr(model, "model_id", None)))


async def _optional_models(page_origin: str) -> dict:
    workbench, knowledge, assistant = await _model_defaults()
    slots = [
        ("读图模型", workbench.image_read_model),
        ("语音识别模型", workbench.asr_model),
        ("语音朗读模型", workbench.tts_model),
        ("会话标题模型", workbench.chat_title_llm),
        ("记忆整理模型", workbench.memory_llm),
        ("助手画像优化模型", assistant.auto_llm),
    ]
    found = [f"已设置{name}" for name, model in slots if _slot(model)]
    if knowledge.asr_model_id:
        found.append("已设置知识库音视频转写模型")
    if await _rerank_count():
        found.append("有上线的 Rerank 模型")
    return _result(found, "读图、语音、会话标题、记忆整理、助手画像优化模型都没有设置，也没有上线的 Rerank 模型。")


async def _default_off(page_origin: str) -> dict:
    found = []
    password = await settings.get_password_conf()
    if password.password_valid_period or password.max_error_times:
        found.append("密码安全策略已打开")
    if await _menu_access_count():
        found.append("菜单权限申请已启用")
    _, knowledge_llm, _ = await _model_defaults()
    if (knowledge_llm.abstract_enabled or knowledge_llm.auto_tag_enabled) and knowledge_llm.extract_title_model_id:
        found.append("文件摘要或自动标签已打开并设置了生成模型")
    if (await settings.async_get_knowledge()).version_management.enabled:
        found.append("文件版本管理已打开")
    if (await settings.aget_all_config()).get("linsight_invitation_code"):
        found.append("深度研究邀请码已打开")
    if settings.knowledge_file_worker.fair_scheduler_enabled:
        found.append("知识库文件公平调度已打开")
    return _result(found, "这些默认关闭的开关都没有打开。")


async def _credits_quota(page_origin: str) -> dict:
    found = []
    if settings.credit_billing.enabled:
        found.append("积分开关 credit_billing.enabled 已打开")
    if count := await _storage_quota_count():
        found.append(f"{count} 个租户设置了存储额度")
    return _result(found, "积分没有开启，也没有租户设置存储额度。")


DETECTORS = {
    "pro": _pro,
    "multi_tenant": _multi_tenant,
    "deployment": _deployment,
    "integration": _integration,
    "desktop": _desktop,
    "network_entry": _network_entry,
    "external_services": _external_services,
    "channel": _channel,
    "extra_components": _extra_components,
    "optional_models": _optional_models,
    "default_off": _default_off,
    "credits_quota": _credits_quota,
}


async def detect(group_key: str, page_origin: str = "") -> dict:
    """``page_origin`` is the scheme://host the admin's browser uses; only "network_entry" reads it."""
    detector = DETECTORS.get(group_key)
    if detector is None:
        return {"state": JUDGE, "basis": "这个分组没有检测规则，需要你判断。"}
    try:
        return await detector(page_origin)
    except Exception:
        logger.opt(exception=True).warning("selfcheck groups: detecting {} failed", group_key)
        return {"state": JUDGE, "basis": "读取相关配置时出错，需要你判断。"}


async def detect_all(page_origin: str) -> dict[str, dict]:
    keys = list(DETECTORS)
    results = await asyncio.gather(*(detect(key, page_origin) for key in keys))
    return dict(zip(keys, results, strict=True))
