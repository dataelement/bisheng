"""APP checks on preset tools, the code executor and external tool services (read-only probes).

Message-sending tools (DingTalk, Feishu, WeCom, email) are checked for configuration only:
the self-check never calls them (AC-31).
"""

import asyncio
import json
import uuid

import httpx
from loguru import logger

from bisheng.selfcheck.domain.checks.app.common import active_tenant_ids, error_text, seed_json, tenant_names
from bisheng.selfcheck.domain.registry import Outcome, check

CODE_PROBE = 'def main():\n    return {"ok": 1}\n'
# Secret fields each keyed tool needs, named as load_tools receives them. Probed through one tool of the category.
KEYED_TOOLS = {
    "tianyancha_search_company": ("天眼查", ("api_key",)),
    "fire_search_scrape": ("Firecrawl", ("api_key",)),
    "jina_get_markdown": ("Jina AI", ("jina_api_key",)),
    "silicon_flux": ("SiliconFlow", ("siliconflow_api_key",)),
    "feishu_send_message": ("飞书消息", ("app_id", "app_secret")),
    "email_send_email": ("发送邮件", ("email_account", "email_password", "smtp_server", "smtp_port")),
}
# The webhook of these is a call argument, so there is nothing to configure in the platform.
NO_CONFIG_TOOLS = ("钉钉", "企业微信")
# Config field names as the tool settings dialog labels them.
FIELD_TEXT = {
    "api_key": "API Key",
    "jina_api_key": "API Key",
    "siliconflow_api_key": "API Key",
    "app_id": "App ID",
    "app_secret": "App Secret",
    "email_account": "邮箱账号",
    "email_password": "邮箱密码",
    "smtp_server": "SMTP 服务器",
    "smtp_port": "SMTP 端口",
    "server_url": "服务地址",
    "openai_api_base": "接口地址",
    "model": "模型名",
}
OUTBOUND_TARGETS = ("https://export.arxiv.org", "https://hq.sinajs.cn")


async def _preset_tool(tool_key: str):
    """(tool row, category row, parsed extra) of a preset tool in the current tenant, or Nones."""
    from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
    from bisheng.tool.domain.services.executor import ToolExecutor

    tool = await GptsToolsDao.aget_tool_by_tool_key(tool_key)
    if tool is None:
        return None, None, None
    tool_type = await GptsToolsDao.aget_one_tool_type(tool.type)
    return tool, tool_type, ToolExecutor.parse_preset_extra(tool, tool_type)


@check("APP-002", "probe")
async def preset_tools_seeded(ctx):
    """Every active tenant has its own copy of the 18 preset categories and their tools (design §5 pitfall 14)."""
    from sqlmodel import select

    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.core.database import get_async_db_session
    from bisheng.tool.domain.const import ToolPresetType
    from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsType

    expected_types = {row["name"] for row in seed_json("t_gpts_tools_type.json") if not row.get("is_delete")}
    tool_rows = [row for row in seed_json("t_gpts_tools.json") if not row.get("is_delete")]
    expected_keys = {row["tool_key"] for row in tool_rows}
    tool_names = {row["tool_key"]: row.get("name") or row["tool_key"] for row in tool_rows}
    preset = ToolPresetType.PRESET.value
    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            types = await session.exec(
                select(GptsToolsType.tenant_id, GptsToolsType.name).where(
                    GptsToolsType.is_preset == preset, GptsToolsType.is_delete == 0
                )
            )
            tools = await session.exec(
                select(GptsTools.tenant_id, GptsTools.tool_key).where(
                    GptsTools.is_preset == preset, GptsTools.is_delete == 0
                )
            )
            have_types, have_keys = {}, {}
            for tenant_id, name in types.all():
                have_types.setdefault(tenant_id, set()).add(name)
            for tenant_id, key in tools.all():
                have_keys.setdefault(tenant_id, set()).add(key)
    problems = []
    tenant_ids = await active_tenant_ids()
    names = await tenant_names(tenant_ids)
    for tenant_id in tenant_ids:
        missing_types = sorted(expected_types - have_types.get(tenant_id, set()))
        missing_tools = sorted(tool_names[k] for k in expected_keys - have_keys.get(tenant_id, set()))
        parts = [f"缺少工具分类「{'、'.join(missing_types)}」"] if missing_types else []
        parts += [f"缺少工具「{'、'.join(missing_tools)}」"] if missing_tools else []
        if parts:
            who = f"租户「{names[tenant_id]}」" if len(tenant_ids) > 1 else ""
            problems.append(who + "，".join(parts))
    if problems:
        return Outcome("fail", "预置工具不全：" + "；".join(problems))
    return None


@check("APP-003", "probe")
async def code_executor(ctx):
    from bisheng.common.services.config_service import settings
    from bisheng.tool.domain.services.sandbox_conf_service import SANDBOX_TOKEN_MASK, SandboxConfService
    from bisheng.workflow.nodes.code.code_parse import load_code_interpreter_extra, make_code_parser

    if not (await asyncio.to_thread(settings.get_workflow_conf)).code_node_enabled:
        return Outcome("disabled", "代码节点没有开启（「系统配置」里的 workflow.code_node_enabled 是 false）")
    extra = await asyncio.to_thread(load_code_interpreter_extra)
    kind = extra.get("type") or "local"
    if kind not in ("container", "e2b"):
        return Outcome(
            "fail",
            f"代码执行器的运行方式是 {kind}，用户写的代码会直接在平台服务器上运行，没有隔离",
            failed_step="执行器类型",
        )
    if kind == "container":
        endpoints = (await asyncio.to_thread(SandboxConfService.get))["endpoints"]
        results = (await SandboxConfService.test(endpoints=endpoints, token=SANDBOX_TOKEN_MASK))["results"]
        if not results:
            return Outcome("fail", "代码执行器没有配置执行器地址", failed_step="执行器地址")
        bad = [f"{r['url']}（{r['status']}）" for r in results if r["status"] != "ok"]
        if bad:
            return Outcome("fail", "这些代码执行器地址连不上：" + "；".join(bad), failed_step="执行器地址")
    result = await asyncio.to_thread(lambda: make_code_parser(CODE_PROBE).exec_method("main"))
    if result != {"ok": 1}:
        return Outcome("fail", f"代码执行器运行一段示例代码，返回的结果不对：{result!r}", failed_step="运行示例代码")
    return None


@check("APP-004", "probe", level="可选", group="extra_components")
async def onlyoffice(ctx):
    from bisheng.common.services.config_service import settings

    office_url = await asyncio.to_thread(settings.get_from_db, "office_url")
    secret = await asyncio.to_thread(settings.get_from_db, "office_jwt_secret")
    if not office_url and not secret:
        return Outcome("disabled", "「系统配置」里没有填 OnlyOffice 地址（office_url）")
    if not office_url or not secret:
        return Outcome(
            "fail", "「系统配置」里的 office_url（OnlyOffice 地址）和 office_jwt_secret（OnlyOffice 密钥）只填了一个"
        )
    url = f"{str(office_url).rstrip('/')}/healthcheck"
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            response = await client.get(url)
    except httpx.HTTPError as exc:
        # office_url is the browser-facing address; the server may legitimately not reach it.
        return Outcome(
            "ops",
            f"平台服务器访问不到 {url}（{error_text(exc)}）。这个地址是给用户浏览器用的，"
            "服务器访问不到不一定有问题：请运维确认用户的浏览器能打开它",
        )
    if response.status_code != 200 or response.text.strip() != "true":
        return Outcome(
            "fail",
            f"OnlyOffice 健康检查地址 {url} 返回的不是正常结果（HTTP {response.status_code}，内容 {response.text[:50]!r}）",
        )
    return None


@check("APP-005", "probe", level="可选", group="external_services")
async def web_search(ctx):
    from bisheng.tool.domain.services.executor import ToolExecutor

    tool, tool_type, extra = await _preset_tool("web_search")
    if tool is None:
        return Outcome("fail", "找不到联网搜索工具，预置工具没有初始化完整")
    kind = extra.get("type")
    if extra.get("enabled") is False or not kind:
        return Outcome("disabled", "联网搜索没有启用或没有选择搜索服务商")
    conf = (extra.get("config") or {}).get(kind) or {}
    required = {"searXNG": "server_url", "custom": None}.get(kind, "api_key")
    if required and not conf.get(required):
        return Outcome(
            "fail", f"联网搜索服务商 {kind} 没有填写{FIELD_TEXT.get(required, required)}", failed_step="配置"
        )
    # The bare tool instance: a self-check call must not be billed or logged as a user tool call.
    instance = await asyncio.to_thread(ToolExecutor._init_preset_tool, tool, tool_type)
    result = await asyncio.to_thread(instance.invoke, {"query": "bisheng"})
    if not result:
        return Outcome("fail", f"联网搜索（服务商 {kind}）搜索测试词没有返回结果", failed_step="搜索")
    return None


@check("APP-006", "probe", level="可选", group="external_services")
async def web_fetch(ctx):
    tool, _, extra = await _preset_tool("web_fetch")
    if tool is None:
        return Outcome("fail", "找不到网页读取工具，预置工具没有初始化完整")
    kind = extra.get("type")
    conf = (extra.get("config") or {}).get(kind or "") or {}
    if not conf.get("api_key"):
        return Outcome("disabled", "网页读取工具没有填写 API Key")
    if kind != "deepseek":
        return Outcome("fail", f"网页读取工具的服务类型是 {kind}，目前只支持 DeepSeek")
    # shortcut: configuration only; an offline site has no URL every deployment can reach. Add an admin-set test URL then.
    return None


@check("APP-007", "smoke", level="可选", group="external_services", timeout=240)
async def image_generation(ctx):
    from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
    from bisheng.tool.domain.services.executor import ToolExecutor
    from bisheng_langchain.gpts.load_tools import load_tools

    tool, tool_type, _ = await _preset_tool("image_generation")
    if tool is None:
        tool, tool_type, _ = await _preset_tool("dalle_image_generator")
    if tool is None:
        return Outcome("fail", "找不到图像生成工具，预置工具没有初始化完整")
    params = ToolExecutor.parse_preset_tool_params(tool, tool_type)
    if not params.get("openai_api_key"):
        return Outcome("disabled", "图像生成工具没有填写 API Key")
    missing = [key for key in ("openai_api_base", "model") if not params.get(key)]
    if missing:
        return Outcome(
            "fail", f"图像生成工具没有填写{'、'.join(FIELD_TEXT.get(k, k) for k in missing)}", failed_step="配置"
        )
    storage = get_minio_storage_sync()
    stored = []

    def upload(data: bytes, content_type: str) -> str:
        # The tmp bucket expires objects on its own, so a run that dies before cleanup leaves nothing for long.
        name = f"{ctx.prefix}_{uuid.uuid4().hex}.{content_type.rsplit('/', 1)[-1]}"
        storage.put_object_tmp_sync(object_name=name, file=data, content_type=content_type)

        async def remove():
            await storage.remove_object(bucket_name=storage.tmp_bucket, object_name=name)

        ctx.register_cleanup("minio_object", name, remove)
        stored.append(name)
        return storage.get_share_link_sync(name, storage.tmp_bucket, clear_host=False)

    instance = load_tools({tool.tool_key: {**params, "upload_image": upload}})[0]
    result = await asyncio.to_thread(instance.invoke, {"query": "一个红色的圆形，白色背景"})
    if not result:
        return Outcome("fail", "图像生成接口没有返回图片", failed_step="生成图片")
    for name in stored:
        if not await storage.object_exists(storage.tmp_bucket, name):
            return Outcome("fail", "生成的图片没有存进文件存储", failed_step="保存图片")
    return Outcome("pass", "纯文字生图成功。参考图传输、原图顺序和成图复用请按 E2E-071 验收。")


@check("APP-008", "probe", level="可选", group="external_services")
async def keyed_tools(ctx):
    configured, unconfigured, partial = [], [], []
    for tool_key, (label, keys) in KEYED_TOOLS.items():
        tool, _, extra = await _preset_tool(tool_key)
        if tool is None:
            unconfigured.append(label)
            continue
        filled = [key for key in keys if extra.get(key)]
        if len(filled) == len(keys):
            configured.append(label)
        elif filled:
            partial.append(f"{label}（缺 {'、'.join(FIELD_TEXT.get(k, k) for k in keys if k not in filled)}）")
        else:
            unconfigured.append(label)
    summary = f"已配置：{'、'.join(configured) or '无'}；未配置：{'、'.join(unconfigured) or '无'}；"
    summary += f"{'、'.join(NO_CONFIG_TOOLS)}的 Webhook 在调用时填写，不需要在平台配置"
    if partial:
        return Outcome("fail", f"这些工具只填了一部分：{'；'.join(partial)}。{summary}", failed_step="配置")
    # shortcut: an unconfigured tool is not a failure; we do not know which tools a site needs.
    return Outcome("pass", summary)


def _tool_urls(row) -> list[str]:
    from bisheng.tool.domain.const import ToolPresetType

    if row.is_preset == ToolPresetType.API.value:
        return [row.server_host] if row.server_host else []
    try:
        servers = json.loads(row.openapi_schema or "{}").get("mcpServers", {})
    except (json.JSONDecodeError, AttributeError):
        return []
    return [conf["url"] for conf in servers.values() if isinstance(conf, dict) and conf.get("url")]


def _personal_profile(row):
    from bisheng.common.errcode.tool import McpOAuthError
    from bisheng.mcp_manage import oauth
    from bisheng.tool.domain.const import ToolPresetType
    from bisheng.tool.domain.services.mcp_oauth import oauth_version

    if getattr(row, "is_preset", None) == ToolPresetType.API.value or not oauth_version(row.openapi_schema):
        return None
    urls = _tool_urls(row)
    if len(urls) != 1:
        raise McpOAuthError("stale")
    return oauth.trusted_profile(row.tenant_id, urls[0])


@check("APP-011", "probe", level="可选", group="external_services")
async def tool_egress_targets(ctx):
    from sqlmodel import col, select

    from bisheng.common.errcode.tool import McpOAuthError
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.core.database import get_async_db_session
    from bisheng.tool.domain.const import ToolPresetType
    from bisheng.tool.domain.models.gpts_tools import GptsToolsType
    from bisheng_langchain.utils.egress_policy import DestinationDenied, resolve_destination

    kinds = [ToolPresetType.API.value, ToolPresetType.MCP.value]
    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            rows = (
                await session.exec(
                    select(GptsToolsType).where(col(GptsToolsType.is_preset).in_(kinds), GptsToolsType.is_delete == 0)
                )
            ).all()
    denied = []
    names = await tenant_names(row.tenant_id for row in rows)
    for row in rows:
        try:
            profile = _personal_profile(row)
        except McpOAuthError:
            denied.append(f"「{row.name}」的员工授权目标缺少有效的信任配置")
            continue
        urls = _tool_urls(row)
        if profile:
            urls.extend(
                filter(
                    None,
                    [
                        profile.issuer,
                        profile.authorization_endpoint,
                        profile.token_endpoint,
                        profile.identity_endpoint,
                        profile.revocation_endpoint,
                    ],
                )
            )
        for url in urls:
            try:
                await asyncio.to_thread(resolve_destination, url)
            except DestinationDenied:
                who = f"（租户「{names[row.tenant_id]}」）" if len(names) > 1 else ""
                denied.append(f"「{row.name}」{who}：{url}")
    if denied:
        return Outcome(
            "fail",
            "以下工具的地址或信任配置未通过检查：" + "；".join(denied),
        )
    # shortcut: web search "custom" base_url is not scanned; its template stores the URL in a versioned schema.
    return None


@check("APP-026", "probe", level="可选", group="external_services")
async def outbound_internet(ctx):
    failed = []
    async with httpx.AsyncClient(timeout=10) as client:
        for url in OUTBOUND_TARGETS:
            try:
                await client.head(url)
            except httpx.HTTPError as exc:
                failed.append(f"{url}（{error_text(exc)}）")
    if failed:
        return Outcome("fail", "平台服务器访问不到这些外网地址：" + "；".join(failed))
    return None


@check("APP-028", "probe", level="可选", group="external_services", needs=["APP-011"], timeout=60)
async def mcp_servers(ctx):
    from sqlmodel import select

    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.core.database import get_async_db_session
    from bisheng.mcp_manage import oauth
    from bisheng.mcp_manage.constant import McpClientType
    from bisheng.mcp_manage.manager import ClientManager
    from bisheng.tool.domain.const import ToolPresetType
    from bisheng.tool.domain.models.gpts_tools import GptsToolsType

    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            rows = (
                await session.exec(
                    select(GptsToolsType).where(
                        GptsToolsType.is_preset == ToolPresetType.MCP.value, GptsToolsType.is_delete == 0
                    )
                )
            ).all()
    if not rows:
        return Outcome("disabled", "没有配置 MCP 服务")
    failed = []
    personal = 0
    names = await tenant_names(row.tenant_id for row in rows)
    for row in rows:
        label = f"「{row.name}」" + (f"（租户「{names[row.tenant_id]}」）" if len(names) > 1 else "")
        try:
            profile = _personal_profile(row)
            if profile:
                async with asyncio.timeout(15):
                    await oauth.discover(profile)
                personal += 1
                continue
            client_type, _ = ClientManager.parse_mcp_client_type(row.openapi_schema)
            if client_type == McpClientType.STDIO.value:
                failed.append(f"{label}：用的是 stdio 方式，平台不支持")
                continue
            client = await ClientManager.connect_mcp_from_json(row.openapi_schema)
            async with asyncio.timeout(15):
                await client.list_tools()
        except Exception as exc:
            logger.warning("[selfcheck run={}] MCP {} unreachable ({})", ctx.run_id, row.id, type(exc).__name__)
            failed.append(f"{label}：无法验证服务元数据或读取服务身份工具列表")
    if failed:
        return Outcome("fail", "这些 MCP 服务连不上：" + "；".join(failed))
    if personal:
        return Outcome("pass", f"{personal} 个员工授权服务的公开元数据有效。自检不使用个人连接，请按 E2E-072 验收。")
    return None
