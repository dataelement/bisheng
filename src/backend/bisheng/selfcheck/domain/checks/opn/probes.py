"""Read-only OPN checks: credits, statistics, open-platform switches, desktop and governance (F001 T020).

Every check here only reads. Each returns ``None``/``Outcome("pass")`` on success,
``Outcome("disabled")`` when the feature is switched off in this deployment,
``Outcome("ops")`` when a person must judge, and ``Outcome("fail")`` otherwise.
"""

import asyncio
import io
import zipfile
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import urlsplit

from bisheng.common.services.config_service import settings
from bisheng.selfcheck.domain.checks.opn import _common
from bisheng.selfcheck.domain.registry import Outcome, check

CELERY_QUEUE = "celery"
MID_INDICES = ("mid_user_increment", "mid_knowledge_increment", "mid_app_increment", "mid_user_interact_dtl")
# Celery task -> what it syncs, as the report names it.
MID_TASKS = {
    "bisheng.worker.telemetry.mid_table.sync_mid_user_increment": "新增用户",
    "bisheng.worker.telemetry.mid_table.sync_mid_knowledge_increment": "新增知识库",
    "bisheng.worker.telemetry.mid_table.sync_mid_app_increment": "新增应用",
    "bisheng.worker.telemetry.mid_table.sync_mid_user_interact_dtl": "用户互动明细",
}
CLIENT_USAGE_TASKS = {
    "bisheng.worker.telemetry.client_usage.sync_model_calls": "模型调用",
    "bisheng.worker.telemetry.client_usage.sync_client_activity": "客户端活动",
    "bisheng.worker.telemetry.client_usage.sync_active_intervals": "活跃时长",
}
TELEMETRY_INDEX = "base_telemetry_events"
GUEST_KINDS = {"assistant": "助手", "workflow": "工作流"}
# Mid tables are written at 00:30 for the day before; two days of silence means the sync stopped.
MID_STALE_AFTER = timedelta(days=2)


def _beat_tasks() -> set[str]:
    from bisheng.worker import config as worker_config

    return {entry.get("task") for entry in worker_config.beat_schedule.values()}


async def _tenant_ids() -> list[int]:
    from bisheng.database.models.tenant import TenantDao

    return sorted(await TenantDao.aget_active_ids()) or [1]


def _credit_runtime():
    return SimpleNamespace(settings=settings.dsh)


# ---- credits ---------------------------------------------------------------------------------


@check("OPN-001", "probe")
async def credit_billing_runtime(ctx):
    if not settings.credit_billing.enabled:
        return Outcome("pass", "积分计费没有开启，用户使用模型不限额。")  # noqa: RUF001
    from bisheng.dsh.api.endpoints.unified_policy import month_credits

    admin = await _common.admin(ctx)
    balance = await month_credits(_credit_runtime(), admin.tenant_id, admin.user_id)
    if balance.get("used") is None:
        return Outcome(
            "fail",
            "读不到管理员本月的积分用量: 缓存（Redis）里的额度数据还没准备好。",  # noqa: RUF001
            failed_step="读取积分用量",
        )
    if not await _common.queue_consumers(CELERY_QUEUE):
        return Outcome(
            "fail",
            "没有后台进程处理「通用任务」，积分用量不会记账。",  # noqa: RUF001
            failed_step="检查后台进程",
        )
    from bisheng.dsh.runtime import get_model_runtime

    runtime = await get_model_runtime(_credit_runtime())
    gate = f"{runtime.quota.prefix}:{{{admin.tenant_id}:{admin.user_id}}}:gate"
    if await runtime.quota.redis.hget(gate, "backpressure") == "1":
        return Outcome(
            "fail",
            "积分用量积压没有记账，新对话会提示额度暂不可用。",  # noqa: RUF001
            failed_step="检查用量积压",
        )
    return None


@check("OPN-009", "probe", needs=("OPN-001",))
async def credit_rules_and_pricing(ctx):
    if not settings.credit_billing.enabled:
        return Outcome("disabled", "积分计费没有开启。")
    from bisheng.dsh.domain.services.pricing import admin_model_pricing, credit_settings_view
    from bisheng.dsh.domain.services.profile import profile_scope
    from bisheng.dsh.domain.services.unified_policy import policy_transaction

    notes = []
    tenant_ids = await _tenant_ids()
    tenants = await _common.tenant_names(tenant_ids) if len(tenant_ids) > 1 else {}
    for tenant_id in tenant_ids:
        with profile_scope(tenant_id):
            view = await credit_settings_view()
            pricing = await admin_model_pricing()
            rules = await policy_transaction(lambda repo: repo.rules())
        label = f"租户「{tenants[tenant_id]}」: " if tenants else ""
        free = [row["model_id"] for row in pricing if row.get("pricing") is None]
        if free:
            names = await _common.model_names(free)
            notes.append(label + f"模型{'、'.join(f'「{names[m]}」' for m in free)}没有设置价格，按免费计")  # noqa: RUF001
        if not rules:
            notes.append(label + "没有配置积分规则，所有人不限额")  # noqa: RUF001
        blocked = [str(rule.get("name") or rule["subject_id"]) for rule in rules if rule.get("monthly_credits") == 0]
        if blocked:
            notes.append(label + f"这些规则的积分额度是 0，等于禁止使用: {'、'.join(blocked)}")  # noqa: RUF001
        base = view.get("base_model_id")
        if base and base not in {row["model_id"] for row in pricing}:
            name = (await _common.model_names([base]))[base]
            notes.append(label + f"积分设置里的基准模型「{name}」已下线，需要重新选择")  # noqa: RUF001
    return Outcome("pass", "；".join(notes) + "。" if notes else None)  # noqa: RUF001


@check("OPN-010", "probe")
async def model_visibility(ctx):
    from bisheng.dsh.domain.services.unified_policy import policy_transaction
    from bisheng.llm.domain.services.llm import LLMService
    from bisheng.workstation.domain.services.workstation_service import WorkStationService

    restricted = []
    for model_id in await LLMService.get_dsh_model_ids():
        payload = await policy_transaction(
            lambda repo, model_id=model_id: repo.visibility(model_id, default_everyone=True)
        )
        if not payload.get("everyone"):
            restricted.append(model_id)
    config = await WorkStationService.aget_config()
    models = config.models if config and isinstance(config.models, list) else []
    default_id = int(models[0].id) if models and str(models[0].id).isdigit() else None
    names = await _common.model_names(restricted) if restricted else {}
    if default_id is not None and default_id in restricted:
        return Outcome(
            "fail",
            f"工作台的默认对话模型「{names[default_id]}」只对部分人可见，其他用户对话时会提示无权使用该模型。",  # noqa: RUF001
        )
    if restricted:
        listed = "、".join(f"「{names[m]}」" for m in restricted)
        return Outcome("pass", f"这些模型限制了可见范围，请确认和要求一致: {listed}。")  # noqa: RUF001
    return None


# ---- statistics ------------------------------------------------------------------------------


async def _stats_es():
    from bisheng.core.search.elasticsearch.manager import get_statistics_es_connection

    return await get_statistics_es_connection()


@check("OPN-002", "probe")
async def telemetry_index(ctx):
    from bisheng.common.services.telemetry.telemetry_service import BaseTelemetryService

    es = await _stats_es()
    if not await es.indices.exists(index=TELEMETRY_INDEX):
        return Outcome(
            "fail",
            f"统计用的全文检索库（Elasticsearch）里没有使用统计索引 {TELEMETRY_INDEX}，使用数据没有地方写。",  # noqa: RUF001
        )
    try:
        BaseTelemetryService._validate_mapping(await es.indices.get_mapping(index=TELEMETRY_INDEX))
    except RuntimeError:
        return Outcome(
            "fail",
            f"使用统计索引 {TELEMETRY_INDEX} 的字段类型不对（user_context.tenant_id 不是 long），按租户统计会出错。",  # noqa: RUF001
        )
    count = (await es.count(index=TELEMETRY_INDEX))["count"]
    if not count:
        return Outcome("pass", "使用统计里还没有数据。登录或使用一次平台后就会有。")
    return None


@check("OPN-003", "probe", needs=("OPN-002",))
async def mid_table_sync(ctx):
    missing = [label for task, label in MID_TASKS.items() if task not in _beat_tasks()]
    if missing:
        return Outcome(
            "fail",
            f"定时任务清单里少了看板的每日同步任务: {'、'.join(missing)}。看板里的这些数据不会更新。"
            "定时任务清单在配置文件 config.yaml 的 celery_task.beat_schedule 里。",
        )
    if not await _common.queue_consumers(CELERY_QUEUE):
        return Outcome("fail", "没有后台进程处理「通用任务」，看板数据不会同步。")  # noqa: RUF001
    es = await _stats_es()
    latest = None
    for index in MID_INDICES:
        if not await es.indices.exists(index=index):
            continue
        hits = (await es.search(index=index, size=1, sort=[{"timestamp": {"order": "desc"}}]))["hits"]["hits"]
        if hits:
            value = hits[0]["_source"].get("timestamp")
            latest = max(latest or 0, int(value)) if value is not None else latest
    if latest is None:
        return Outcome("ops", "看板还没有同步过数据。数据每天 00:30 同步一次，部署不到一天时属于正常，请第二天再检查。")  # noqa: RUF001
    if datetime.now() - datetime.fromtimestamp(latest) > MID_STALE_AFTER:
        return Outcome(
            "ops",
            f"看板数据停在 {datetime.fromtimestamp(latest):%Y-%m-%d}，最近两天没有同步。"  # noqa: RUF001
            "如果这两天没人使用平台，也会是这样。",  # noqa: RUF001
        )
    return None


@check("OPN-015", "probe", needs=("OPN-002",))
async def dashboards(ctx):
    from bisheng.telemetry_search.domain.services.dashboard import DashboardService

    service = DashboardService(login_user=await _common.admin(ctx))
    boards = await service.get_dashboards()
    if not boards:
        return Outcome("fail", "看板列表是空的: 平台预置的看板没有初始化。")
    if not await service.get_dataset_options():
        return Outcome("fail", "看板没有可用的数据集: 平台预置的数据集没有初始化。")
    detail = await service.get_dashboard_detail(boards[0].id, from_share=False)
    components = getattr(detail, "components", None) or []
    if components:
        try:
            await service.query_component_data(boards[0].id, components[0].id)
        except Exception as exc:
            return Outcome(
                "fail",
                f"看板「{boards[0].title}」里的图表查不出数据（{str(exc)[:200] or type(exc).__name__}）。",  # noqa: RUF001
                failed_step="查询图表数据",
            )
    return None


# ---- open platform switches ------------------------------------------------------------------


@check("OPN-004", "probe", level="可选", group="integration")
async def pat_switches(ctx):
    from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService

    if not settings.open_api.pat_enabled:
        return Outcome("disabled", "个人令牌在部署配置里被关闭了（config.yaml 里的 open_api.pat_enabled 为 false）。")  # noqa: RUF001
    off = [
        tenant_id
        for tenant_id in await _tenant_ids()
        if not (await TenantSettingService.get_response(tenant_id)).effective_enabled
    ]
    if off:
        names = await _common.tenant_names(off)
        listed = "、".join(f"「{names[t]}」" for t in off)
        return Outcome("pass", f"这些租户没有打开个人令牌: {listed}。需要时到「系统」菜单的「AI 助手接入」页签打开。")
    return None


def _skill_pack_base_url(base_url: str) -> str:
    from bisheng.open_api.domain.services.skill_pack_service import SkillPackService

    archive = zipfile.ZipFile(io.BytesIO(SkillPackService.build("knowledge-search", base_url=base_url)))
    script = archive.read("knowledge-search/scripts/search.py").decode("utf-8")
    return base_url if base_url in script else ""


@check("OPN-005", "probe", level="可选", group="integration", needs=("OPN-004",))
async def skill_pack_address(ctx):
    base_url = (settings.open_api.public_base_url or "").strip().rstrip("/")
    if not base_url:
        return Outcome(
            "ops",
            "配置文件 config.yaml 里的 open_api.public_base_url（平台对外地址）为空。"  # noqa: RUF001
            "技能包里的平台地址要从用户下载时的请求里推断，平台自己没法判断对不对。",  # noqa: RUF001
        )
    if _common.is_internal_host(urlsplit(base_url).netloc):
        return Outcome(
            "fail",
            f"open_api.public_base_url（平台对外地址）填的是内网地址 {base_url}，用户电脑上的技能包访问不到平台。",  # noqa: RUF001
        )
    if not await asyncio.to_thread(_skill_pack_base_url, base_url):
        return Outcome("fail", "生成的知识检索技能包里没有写进平台地址，镜像里的技能包模板可能有问题。")  # noqa: RUF001
    return None


@check("OPN-006", "probe", level="可选", group="integration")
async def dev_toolkit_artifacts(ctx):
    if not settings.open_platform.enabled:
        return Outcome("disabled", "开放平台扩展没有启用（config.yaml 里的 open_platform.enabled 为 false）。")  # noqa: RUF001
    from bisheng.dev_toolkit.domain.services.artifact_service import read_snapshot

    snapshot = await asyncio.to_thread(read_snapshot)
    missing = [
        name
        for name, artifact in (("CLI", snapshot.cli), ("SDK", snapshot.sdk))
        if artifact is None or not artifact.path.is_file()
    ]
    if missing:
        return Outcome(
            "fail",
            f"这台服务器上没有{'和'.join(missing)}的安装包，当前镜像没有打包开发工具包。",  # noqa: RUF001
        )
    return None


@check("OPN-007", "probe")
async def guest_operator(ctx):
    from bisheng.user.application.runtime_identity import read_current_person_records
    from bisheng.utils.http_middleware import _check_is_global_super

    config = await settings.aget_from_db("default_operator") or {}
    if not config.get("enable_guest_access"):
        return Outcome("pass", "免登录链接已全局关闭。")
    operator = config.get("user")
    if not isinstance(operator, int) or operator <= 0:
        return Outcome("fail", "免登录链接已开启，但「系统配置」里的 default_operator.user 没有填执行身份账号。")  # noqa: RUF001
    user, state, _tenant = (await read_current_person_records([operator])).get(operator, (None, "inactive", None))
    if user is None or state != "active":
        return Outcome(
            "fail",
            f"免登录链接的执行身份账号（用户编号 {operator}）不存在或已停用，"  # noqa: RUF001
            "这个编号填在「系统配置」的 default_operator.user 里。",
        )
    operator_name = getattr(user, "user_name", None) or f"用户编号 {operator}"
    risky = [f"系统默认（{operator_name}）"] if await _check_is_global_super(operator) else []  # noqa: RUF001
    for link_key, link_user in await _enabled_guest_links():
        if link_user and await _check_is_global_super(link_user):
            risky.append(f"{await _guest_link_label(link_key)}（{await _common.user_names([link_user])}）")  # noqa: RUF001
    if risky:
        # The factory default is the super admin; ops decides which account to use, so the run
        # is not failed for it (decision 2026-12-10).
        return Outcome(
            "ops",
            f"这些免登录链接用超级管理员身份执行，打开链接的匿名访问者会拿到超级管理员权限: {'、'.join(risky)}。",  # noqa: RUF001
        )
    return None


async def _guest_link_label(link_key: str) -> str:
    """``助手「名称」`` for ``guest_link:assistant:<id>``; the id stays when the name cannot be read."""
    _, kind, app_id = (link_key.split(":", 2) + ["", ""])[:3]  # noqa: RUF005
    name = app_id
    try:
        if kind == "assistant":
            from bisheng.database.models.assistant import AssistantDao

            name = (await AssistantDao.aget_one_assistant(app_id)).name
        elif kind == "workflow":
            from bisheng.database.models.flow import FlowDao

            name = (await FlowDao.aget_flow_by_id(app_id)).name
    except Exception:
        pass
    return f"{GUEST_KINDS.get(kind, '应用')}「{name}」"


async def _enabled_guest_links() -> list[tuple[str, int | None]]:
    from sqlmodel import select

    from bisheng.common.models.config import Config
    from bisheng.core.database import get_async_db_session
    from bisheng.public_endpoints.domain.services.guest_link import parse_app_guest_link

    async with get_async_db_session() as session:
        rows = (await session.exec(select(Config).where(Config.key.like("guest_link:%")))).all()
    links = []
    for row in rows:
        link = parse_app_guest_link(row.value, strict=False)
        if link.enabled:
            links.append((row.key, link.user_id))
    return links


# ---- desktop client --------------------------------------------------------------------------


@check("OPN-008", "probe", level="可选", group="desktop")
async def desktop_config(ctx):
    from bisheng.common.errcode.dsh import DshAuthorizationUnavailableError
    from bisheng.dsh.domain.services.settings import DshSettingsService

    try:
        await DshSettingsService().read()
    except DshAuthorizationUnavailableError:
        return Outcome("fail", "桌面端接入配置读不出来，保存的配置已损坏。")  # noqa: RUF001
    public_url = settings.bs_client.platform_public_url
    if public_url and _common.is_internal_host(urlsplit(public_url).netloc):
        return Outcome(
            "fail",
            f"bs_client.platform_public_url（桌面端使用的平台地址）填的是内网地址 {public_url}，"  # noqa: RUF001
            "桌面端登录后会跳到错误地址。",
        )
    return None


@check("OPN-011", "probe", level="可选", group="desktop", needs=("OPN-008",))
async def desktop_model_audit(ctx):
    from bisheng.dsh.audit_admin_runtime import build_audit_administration
    from bisheng.dsh.infrastructure.model_audit_keys import AuditKeyRing

    admin = await _common.admin(ctx)
    service = build_audit_administration(settings.dsh)
    mode = await service.modes.read_admin(admin.user_id, None)
    if mode.mode == "OFF":
        return Outcome("disabled", "桌面端模型调用审计没有开启。")
    if mode.mode == "CONTENT":
        try:
            AuditKeyRing.from_environment(active_id=settings.bs_client.audit_active_key_id).resolve(
                settings.bs_client.audit_active_key_id
            )
        except ValueError:
            return Outcome(
                "fail",
                "已开启正文审计，但这台服务器上的审计密钥不可用，模型调用的正文没法加密保存。",  # noqa: RUF001
            )
    await service.queries.readiness(admin.user_id, None)
    return None


@check("OPN-027", "probe", level="可选", group="desktop")
async def desktop_quota_redis(ctx):
    from bisheng.dsh.runtime import get_model_runtime

    runtime = await get_model_runtime(_credit_runtime())
    info = await runtime.quota.redis.info("server")
    version = str(info.get("redis_version", "0"))
    if int(version.split(".")[0]) < 7:
        return Outcome(
            "fail",
            f"缓存（Redis）版本是 {version}，低于 7。桌面端和网页端的积分额度会一直提示暂不可用，需要升级到 7 以上。",  # noqa: RUF001
        )
    await runtime.activate()
    return None


@check("OPN-028", "probe", level="可选", group="desktop")
async def plugin_market(ctx):
    from bisheng.dsh_market.infrastructure import MarketStorage, get_market_service

    admin = await _common.admin(ctx)
    service = get_market_service()
    await asyncio.to_thread(service.install_policy, admin.tenant_id)
    await asyncio.to_thread(service.list_plugins, admin.tenant_id, "", page=1, size=20, employee=True)
    client = MarketStorage().client
    if not await asyncio.to_thread(client.check_bucket_exists_sync, client.bucket):
        return Outcome("fail", f"插件市场用的文件存储桶（MinIO 桶 {client.bucket}）不存在。")  # noqa: RUF001
    return None


@check("OPN-030", "probe", level="可选", group="desktop", needs=("OPN-002",))
async def client_usage_analytics(ctx):
    if settings.client_usage_telemetry.enabled is not True:
        return Outcome("disabled", "桌面端用量统计没有开启。")
    missing = [label for task, label in CLIENT_USAGE_TASKS.items() if task not in _beat_tasks()]
    if missing:
        return Outcome(
            "fail", f"定时任务清单里少了桌面端用量的每日同步任务: {'、'.join(missing)}。用量分析里的这些数据不会更新。"
        )
    from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
    from bisheng.telemetry_search.application.usage_analytics import query_usage
    from bisheng.telemetry_search.domain.schemas.usage_analytics import UsageAnalyticsQuery

    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    query = UsageAnalyticsQuery(start_at=now - timedelta(days=7), end_at=now, granularity="day", metrics=["tokens"])
    await query_usage(TelemetryReadScope(1), query)
    return None


# ---- hosted applications ---------------------------------------------------------------------


@check("OPN-029", "probe", level="可选", group="integration")
async def runtime_audit(ctx):
    if not settings.app_runtime.enabled:
        return Outcome("disabled", "应用工场没有启用。")
    from bisheng.app_governance.domain.services.runtime_audit_query_service import RuntimeAuditQueryService

    admin = await _common.admin(ctx)
    for kind in ("model", "capability", "access"):
        await RuntimeAuditQueryService().list(admin, kind, {}, limit=1, cursor=None, tenant_id=None)
    if "runtime_audit_reconcile" not in _beat_tasks():
        return Outcome("fail", "定时任务清单里没有托管应用运行审计的对账任务，审计记录不会补齐。")  # noqa: RUF001
    return None
