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
MID_TASKS = tuple(
    f"bisheng.worker.telemetry.mid_table.{name}"
    for name in (
        "sync_mid_user_increment",
        "sync_mid_knowledge_increment",
        "sync_mid_app_increment",
        "sync_mid_user_interact_dtl",
    )
)
CLIENT_USAGE_TASKS = tuple(
    f"bisheng.worker.telemetry.client_usage.{name}"
    for name in ("sync_model_calls", "sync_client_activity", "sync_active_intervals")
)
TELEMETRY_INDEX = "base_telemetry_events"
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
        return Outcome("pass", "积分计费已关闭(credit_billing.enabled=false), 不限额使用")
    from bisheng.dsh.api.endpoints.unified_policy import month_credits

    admin = await _common.admin(ctx)
    balance = await month_credits(_credit_runtime(), admin.tenant_id, admin.user_id)
    if balance.get("used") is None:
        return Outcome(
            "fail",
            "积分用量读取不到(Redis 额度状态未就绪)。请确认 Redis 版本≥7, "
            "backend-worker 中 celery beat 和消费 celery 队列的 worker 都在运行。",
            failed_step="month_credits",
        )
    if not await _common.queue_consumers(CELERY_QUEUE):
        return Outcome(
            "fail",
            "没有 worker 消费 celery 队列, 积分用量不会入库。请启动 backend-worker 中的 default 或 min_worker。",
            failed_step="celery_queue",
        )
    from bisheng.dsh.runtime import get_model_runtime

    runtime = await get_model_runtime(_credit_runtime())
    gate = f"{runtime.quota.prefix}:{{{admin.tenant_id}:{admin.user_id}}}:gate"
    if await runtime.quota.redis.hget(gate, "backpressure") == "1":
        return Outcome(
            "fail",
            "积分用量积压(backpressure=1), 新对话会提示额度暂不可用。请确认 celery beat 在运行(每 2 秒派发用量入库)。",
            failed_step="backpressure",
        )
    return None


@check("OPN-009", "probe", needs=("OPN-001",))
async def credit_rules_and_pricing(ctx):
    if not settings.credit_billing.enabled:
        return Outcome("disabled", "积分计费未开启(credit_billing.enabled=false)")
    from bisheng.dsh.domain.services.pricing import admin_model_pricing, credit_settings_view
    from bisheng.dsh.domain.services.profile import profile_scope
    from bisheng.dsh.domain.services.unified_policy import policy_transaction

    notes = []
    for tenant_id in await _tenant_ids():
        with profile_scope(tenant_id):
            view = await credit_settings_view()
            pricing = await admin_model_pricing()
            rules = await policy_transaction(lambda repo: repo.rules())
        label = f"租户 {tenant_id}: "
        free = [str(row["model_id"]) for row in pricing if row.get("pricing") is None]
        if free:
            notes.append(label + f"模型 {','.join(free)} 未设置价格, 按免费计")
        if not rules:
            notes.append(label + "未配置积分规则, 所有人不限额")
        blocked = [str(rule.get("name") or rule["subject_id"]) for rule in rules if rule.get("monthly_credits") == 0]
        if blocked:
            notes.append(label + f"规则额度为 0(禁止使用): {','.join(blocked)}")
        base = view.get("base_model_id")
        if base and base not in {row["model_id"] for row in pricing}:
            notes.append(label + f"基准模型 {base} 已下线, 请在积分设置里重新选择")
    return Outcome("pass", "; ".join(notes) or None)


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
    if default_id is not None and default_id in restricted:
        return Outcome(
            "fail",
            f"工作台默认对话模型 {default_id} 只对部分人员可见, 其他用户对话会提示无权使用该模型。"
            "请在『模型』菜单该模型的可见范围里改为全员可见或加入对应用户组。",
        )
    if restricted:
        return Outcome("pass", f"以下模型限制了可见范围, 请确认与要求一致: {','.join(map(str, restricted))}")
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
            f"统计索引 {TELEMETRY_INDEX} 不存在。请检查 telemetry_elasticsearch.url 指向的 ES 是否可写, 然后重启 backend。",
        )
    try:
        BaseTelemetryService._validate_mapping(await es.indices.get_mapping(index=TELEMETRY_INDEX))
    except RuntimeError:
        return Outcome(
            "fail",
            f"统计索引 {TELEMETRY_INDEX} 的 user_context.tenant_id 不是 long 类型。"
            "请删除该索引后重启 backend 让它按正确映射重建。",
        )
    count = (await es.count(index=TELEMETRY_INDEX))["count"]
    if not count:
        return Outcome("pass", "统计索引里还没有事件, 登录或使用一次平台后会出现")
    return None


@check("OPN-003", "probe", needs=("OPN-002",))
async def mid_table_sync(ctx):
    missing = [task for task in MID_TASKS if task not in _beat_tasks()]
    if missing:
        return Outcome("fail", f"看板每日同步任务未注册: {','.join(missing)}。请检查 celery_task.beat_schedule 配置。")
    if not await _common.queue_consumers(CELERY_QUEUE):
        return Outcome(
            "fail", "没有 worker 消费 celery 队列, 看板数据不会同步。请启动 backend-worker 中的 default 或 min_worker。"
        )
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
        return Outcome("ops", "看板中间表还没有数据。数据每天 00:30 同步, 部署不足一天属正常, 请次日复查。")
    if datetime.now() - datetime.fromtimestamp(latest) > MID_STALE_AFTER:
        return Outcome(
            "ops",
            f"看板中间表最新数据停在 {datetime.fromtimestamp(latest):%Y-%m-%d}。"
            "请确认 backend-worker 中 celery beat 在运行; 若近两天平台无人使用也会如此。",
        )
    return None


@check("OPN-015", "probe", needs=("OPN-002",))
async def dashboards(ctx):
    from bisheng.telemetry_search.domain.services.dashboard import DashboardService

    service = DashboardService(login_user=await _common.admin(ctx))
    boards = await service.get_dashboards()
    if not boards:
        return Outcome("fail", "看板列表为空, 预置看板没有初始化。请重启 backend 让它执行初始化。")
    if not await service.get_dataset_options():
        return Outcome("fail", "看板数据集为空, 预置数据集没有初始化。请重启 backend 让它执行初始化。")
    detail = await service.get_dashboard_detail(boards[0].id, from_share=False)
    components = getattr(detail, "components", None) or []
    if components:
        try:
            await service.query_component_data(boards[0].id, components[0].id)
        except Exception as exc:
            return Outcome(
                "fail", f"看板组件查询失败: {type(exc).__name__}。请检查统计 ES 是否可连通。", failed_step="query"
            )
    return None


# ---- open platform switches ------------------------------------------------------------------


@check("OPN-004", "probe", level="可选", group="integration")
async def pat_switches(ctx):
    from bisheng.open_api.domain.services.tenant_setting_service import TenantSettingService

    if not settings.open_api.pat_enabled:
        return Outcome("disabled", "部署级个人令牌已关闭(open_api.pat_enabled=false)")
    off = [
        str(tenant_id)
        for tenant_id in await _tenant_ids()
        if not (await TenantSettingService.get_response(tenant_id)).effective_enabled
    ]
    if off:
        return Outcome("pass", f"以下租户未打开个人令牌: {','.join(off)}。需要时在管理后台『个人令牌』设置里打开。")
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
            "未配置 open_api.public_base_url, 技能包地址取自用户请求头, 后台无法判定。"
            "请在 config.yaml 填写用户浏览器访问平台的地址, 或让反向代理转发 X-Forwarded-Proto 和 X-Forwarded-Host。",
        )
    if _common.is_internal_host(urlsplit(base_url).netloc):
        return Outcome("fail", f"open_api.public_base_url 是内网地址 {base_url}, 用户电脑上的技能包访问不到。")
    if not await asyncio.to_thread(_skill_pack_base_url, base_url):
        return Outcome("fail", "knowledge-search 技能包里没有写入平台地址, 请检查镜像中的技能包模板。")
    return None


@check("OPN-006", "probe", level="可选", group="integration")
async def dev_toolkit_artifacts(ctx):
    if not settings.open_platform.enabled:
        return Outcome("disabled", "开放平台扩展未启用(open_platform.enabled=false)")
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
            f"本节点缺少 {'/'.join(missing)} 安装件。当前镜像没有打包开发工具包, 请换用包含开发工具包的正式镜像。",
        )
    return None


@check("OPN-007", "probe")
async def guest_operator(ctx):
    from bisheng.user.application.runtime_identity import read_current_person_records
    from bisheng.utils.http_middleware import _check_is_global_super

    config = await settings.aget_from_db("default_operator") or {}
    if not config.get("enable_guest_access"):
        return Outcome("pass", "免登录链接已全局关闭(default_operator.enable_guest_access=false)")
    operator = config.get("user")
    if not isinstance(operator, int) or operator <= 0:
        return Outcome("fail", "免登录链接已开启, 但系统配置 default_operator.user 没有填写执行身份账号。")
    user, state, _tenant = (await read_current_person_records([operator])).get(operator, (None, "inactive", None))
    if user is None or state != "active":
        return Outcome(
            "fail", f"免登录链接执行身份账号 {operator} 不存在或已停用, 请修改系统配置 default_operator.user。"
        )
    risky = [f"系统默认({operator})"] if await _check_is_global_super(operator) else []
    for link_key, link_user in await _enabled_guest_links():
        if link_user and await _check_is_global_super(link_user):
            risky.append(f"{link_key}({link_user})")
    if risky:
        # The factory default is the super admin; ops decides which account to use, so the run
        # is not failed for it (decision 2026-12-10).
        return Outcome(
            "ops",
            f"免登录链接的执行身份是超级管理员, 匿名访问者会拿到超管权限: {','.join(risky)}。"
            "请改成只被授权了分享应用所需资源的普通账号。",
        )
    return None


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
        return Outcome("fail", "桌面端接入配置损坏, 请在管理后台桌面端设置里重新保存。")
    public_url = settings.bs_client.platform_public_url
    if public_url and _common.is_internal_host(urlsplit(public_url).netloc):
        return Outcome("fail", f"bs_client.platform_public_url 是内网地址 {public_url}, 桌面端登录后会跳回错误地址。")
    return None


@check("OPN-011", "probe", level="可选", group="desktop", needs=("OPN-008",))
async def desktop_model_audit(ctx):
    from bisheng.dsh.audit_admin_runtime import build_audit_administration
    from bisheng.dsh.infrastructure.model_audit_keys import AuditKeyRing

    admin = await _common.admin(ctx)
    service = build_audit_administration(settings.dsh)
    mode = await service.modes.read_admin(admin.user_id, None)
    if mode.mode == "OFF":
        return Outcome("disabled", "桌面端模型审计未开启")
    if mode.mode == "CONTENT":
        try:
            AuditKeyRing.from_environment(active_id=settings.bs_client.audit_active_key_id).resolve(
                settings.bs_client.audit_active_key_id
            )
        except ValueError:
            return Outcome(
                "fail",
                "已开启正文审计, 但本节点的审计密钥不可用。请在 backend 和 worker 的环境变量 BS_DSH_MODEL_AUDIT_KEYS "
                "中配置 32 字节 base64 密钥, 并让 bs_client.audit_active_key_id 指向其中一个, 然后重启。",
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
            f"Redis 版本是 {version}, 低于 7。桌面端和网页端的积分额度会一直提示暂不可用, 请把 Redis 升级到 7.x。",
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
        return Outcome("fail", f"插件市场使用的 MinIO bucket {client.bucket} 不存在, 请检查 MinIO 配置。")
    return None


@check("OPN-030", "probe", level="可选", group="desktop", needs=("OPN-002",))
async def client_usage_analytics(ctx):
    if settings.client_usage_telemetry.enabled is not True:
        return Outcome("disabled", "桌面端用量统计未开启(client_usage_telemetry.enabled)")
    missing = [task for task in CLIENT_USAGE_TASKS if task not in _beat_tasks()]
    if missing:
        return Outcome(
            "fail", f"桌面端用量每日同步任务未注册: {','.join(missing)}。请重启 backend-worker 中的 celery beat。"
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
        return Outcome("disabled", "应用工场运行时未启用(app_runtime.enabled=false)")
    from bisheng.app_governance.domain.services.runtime_audit_query_service import RuntimeAuditQueryService

    admin = await _common.admin(ctx)
    for kind in ("model", "capability", "access"):
        await RuntimeAuditQueryService().list(admin, kind, {}, limit=1, cursor=None, tenant_id=None)
    if "runtime_audit_reconcile" not in _beat_tasks():
        return Outcome(
            "fail", "运行审计对账任务 runtime_audit_reconcile 未注册, 请重启 backend-worker 中的 celery beat。"
        )
    return None
