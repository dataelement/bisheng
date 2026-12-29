"""Read-only IAM checks: accounts, organization, permissions, approval (F001 T015).

None of these write business data. IAM-004 writes two Redis keys that expire by
themselves (the login key pair and one captcha, which it deletes again).
"""

import asyncio
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import rsa

from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository
from bisheng.approval.domain.services.approval_scenario_admin_service import ApprovalScenarioAdminService
from bisheng.brand.domain.services.brand_service import BrandService
from bisheng.commercial_license.domain.repositories.license_info_repository import LicenseInfoRepository
from bisheng.commercial_license.domain.services.aggregator import list_license_status
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_manager import get_redis_client, get_redis_client_sync
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.database.constants import DefaultRole
from bisheng.database.models.role import RoleDao
from bisheng.database.models.tenant import ROOT_TENANT_ID, TenantDao, UserTenantDao
from bisheng.oauth2_provider.infrastructure.key_service import OAuth2KeyService
from bisheng.org_sync.domain.models.org_sync import OrgSyncConfigDao, OrgSyncLogDao, decrypt_auth_config
from bisheng.org_sync.domain.providers.base import get_provider
from bisheng.permission.application import PermissionObject, PermissionSubject, get_permission_relation_api
from bisheng.permission.application.access import get_f048_runtime
from bisheng.role.domain.services.quota_service import DEFAULT_ROLE_QUOTA, QuotaService
from bisheng.selfcheck.domain.checks.iam.common import iam_check, run_admin, web_menu
from bisheng.selfcheck.domain.registry import Outcome
from bisheng.selfcheck.domain.repositories.iam_repository import IamRepository
from bisheng.user.domain.models.user import UserDao
from bisheng.user.domain.services.jwt_secret import configured_jwt_secret
from bisheng.utils import generate_uuid
from bisheng.utils.constants import CAPTCHA_PREFIX, RSA_KEY

PENDING_STALE_AFTER = timedelta(minutes=5)
EXCEPTION_NAMES = {
    "approver_empty": "找不到审批人",
    "route_missing": "没有匹配的审批分支",
    "execute_failed": "审批通过后执行失败",
}
DEFAULT_SCENARIOS = {
    "channel_subscribe_request": "频道订阅审批",
    "knowledge_space_subscribe_request": "知识空间加入审批",
    "app_publish_request": "应用发布审批",
}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
LICENSE_NAMES = {"gateway": "网关", "etl": "文档解析服务", "dashboard": "数据看板"}
ORG_SYNC_TIMEOUT = 30
PROVIDER_NAMES = {"feishu": "飞书", "wecom": "企业微信", "dingtalk": "钉钉", "generic_api": "自定义接口"}
QUOTA_NAMES = {
    "knowledge_space": "知识空间数量",
    "knowledge_space_file": "知识空间文件容量",
    "knowledge_space_subscribe": "知识空间订阅数量",
    "channel": "频道数量",
    "channel_subscribe": "频道订阅数量",
    "info_source_subscribe": "信息源订阅数量",
    "workflow": "工作流数量",
    "assistant": "助手数量",
    "tool": "工具数量",
    "dashboard": "看板数量",
    "storage_gb": "存储空间(GB)",
    "user_count": "用户数",
}
BRAND_ASSET_NAMES = {
    "favicon": "浏览器标签图标",
    "loginHeroLight": "登录页大图(浅色)",
    "loginHeroDark": "登录页大图(深色)",
    "headerLogoLight": "顶栏 Logo(浅色)",
    "headerLogoDark": "顶栏 Logo(深色)",
    "loadingIcon": "加载图标",
}


def _is_local(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host in LOCAL_HOSTS or host.startswith("127.")


async def _tenant_names(tenant_ids: list[int]) -> dict[int, str]:
    """Tenant names for display; an id stays the label when the lookup fails."""
    try:
        with bypass_tenant_filter():
            tenants = await TenantDao.aget_by_ids(list(tenant_ids))
        names = {t.id: t.tenant_name for t in tenants}
    except Exception:
        names = {}
    return {tid: names.get(tid) or f"编号 {tid}" for tid in tenant_ids}


@iam_check("IAM-001", "probe")
async def failed_tuple_backlog(ctx):
    dead, stale, fresh = await IamRepository.failed_tuple_backlog(PENDING_STALE_AFTER)
    if dead or stale:
        return Outcome(
            "fail",
            f"有 {dead + stale} 条权限变更没有写进权限服务，相关用户的授权还没生效。"  # noqa: RUF001
            f"其中 {dead} 条多次重试后已放弃，{stale} 条超过 5 分钟仍没补上。",  # noqa: RUF001
        )
    if fresh:
        return Outcome("pass", f"有 {fresh} 条权限变更在 5 分钟内写入失败，平台正在自动重试。")  # noqa: RUF001
    return None


@iam_check("IAM-002", "probe")
async def approval_exception_backlog(ctx):
    counts = await IamRepository.open_approval_exceptions()
    if counts:
        detail = "、".join(f"{EXCEPTION_NAMES.get(kind, kind)} {n} 条" for kind, n in counts.most_common())
        return Outcome("fail", f"有 {sum(counts.values())} 条异常审批单没有处理: {detail}。")
    return None


@iam_check("IAM-003", "probe")
async def super_admin_present(ctx):
    permissions = await get_permission_relation_api()
    ids = await permissions.list_subject_ids(
        resource=PermissionObject("system", "global"), relation="super_admin", subject_type="user"
    )
    users = await UserDao.aget_user_by_ids([int(i) for i in ids if i.isdigit()]) or []
    active = sorted(u.user_id for u in users if u.delete == 0)
    names = "、".join(u.user_name for u in sorted(users, key=lambda u: u.user_id) if u.delete == 0)
    if not active:
        return Outcome("fail", "找不到可用的超级管理员账号: 权限服务里没有登记超级管理员，或登记的账号都已停用。")  # noqa: RUF001
    if 1 not in active:
        return Outcome("pass", f"超级管理员共 {len(active)} 人: {names}。第一个注册的账号已不再是超级管理员。")
    return Outcome("pass", f"超级管理员共 {len(active)} 人: {names}。")


def _login_key_pair():
    """Same logic as GET /api/v1/user/public_key: reuse or publish the 2048-bit pair."""
    redis = get_redis_client_sync()
    pair = redis.get(RSA_KEY)
    if pair is None:
        candidate = rsa.newkeys(2048)
        pair = candidate if redis.setNx(RSA_KEY, candidate, expiration=3600) else redis.get(RSA_KEY)
    return pair


@iam_check("IAM-004", "probe")
async def login_prerequisites(ctx):
    pair = await asyncio.to_thread(_login_key_pair)
    if (
        not isinstance(pair, tuple)
        or len(pair) != 2
        or not isinstance(pair[0], rsa.PublicKey)
        or not isinstance(pair[1], rsa.PrivateKey)
        or pair[0].n.bit_length() < 2048
        or pair[0].n != pair[1].n
    ):
        return Outcome("fail", "缓存（Redis）里的登录加密密钥不完整，登录页拿不到公钥，用户无法登录。")  # noqa: RUF001
    redis = await get_redis_client()
    key = CAPTCHA_PREFIX + generate_uuid()[:8]
    await redis.aset(key, "selfcheck", expiration=300)
    stored = await redis.aget(key)
    await redis.adelete(key)
    if stored != "selfcheck":
        return Outcome("fail", "验证码写入缓存（Redis）后读不回来，登录时验证码会一直校验失败。")  # noqa: RUF001
    use_captcha = await settings.aget_from_db("use_captcha")
    return Outcome("pass", f"登录加密密钥和验证码都正常。登录验证码当前{'开启' if use_captcha else '关闭'}。")


@iam_check("IAM-005", "probe")
async def browser_origin_config(ctx):
    conf = settings.platform_auth
    origin = conf.public_origin or settings.bs_client.platform_public_url
    if not origin:
        return Outcome(
            "fail",
            "配置文件 config.yaml 里的 platform_auth.public_origin（用户访问平台的地址）为空。"  # noqa: RUF001
            "平台只能按请求头猜测登录来源，经过反向代理访问时登录可能被拒绝（报 403 csrf_rejected）。",  # noqa: RUF001
        )
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.path not in ("", "/") or parts.query:
        return Outcome(
            "fail",
            f"platform_auth.public_origin（用户访问平台的地址）填的是 {origin}，格式不对: "  # noqa: RUF001
            "只能写协议、域名和端口，不能带路径。",  # noqa: RUF001
        )
    if _is_local(origin):
        return Outcome(
            "fail",
            f"platform_auth.public_origin（用户访问平台的地址）填的是本机地址 {origin}，"  # noqa: RUF001
            "其它电脑上的浏览器登录会被拒绝。",
        )
    notes = [f"平台只接受从 {origin.rstrip('/')} 发起的浏览器登录"]
    others = [o for o in conf.allowed_browser_origins if not _is_local(o)]
    if others:
        notes.append(f"另外还接受 {'、'.join(others)}")
    elif conf.allowed_browser_origins:
        notes.append("额外允许的登录来源（allowed_browser_origins）只有本机地址")  # noqa: RUF001
    notes.append("如果用户还从其它域名或经过防火墙（WAF）访问，请从那个入口实际登录一次确认")  # noqa: RUF001
    return Outcome("pass", "；".join(notes) + "。")  # noqa: RUF001


async def _scenario_problems(tenant_id: int) -> list[str]:
    by_code = {s.scenario_code: s for s in await ApprovalScenarioRepository.list_scenarios(tenant_id)}
    problems = []
    for code, name in DEFAULT_SCENARIOS.items():
        scenario = by_code.get(code)
        if scenario is None:
            problems.append(f"{name}不存在")
            continue
        if not scenario.enabled:
            problems.append(f"{name}未启用")
            continue
        if not await ApprovalScenarioRepository.list_route_rules(tenant_id, scenario.id):
            problems.append(f"{name}没有条件分支")
            continue
        flows = await ApprovalScenarioRepository.list_flow_definitions(tenant_id, scenario.id)
        nodes = [
            await ApprovalScenarioAdminService.list_nodes(tenant_id=tenant_id, flow_definition_id=flow.id)
            for flow in flows
        ]
        if not any(nodes):
            problems.append(f"{name}没有审批节点" if flows else f"{name}没有审批流程")
    return problems


@iam_check("IAM-006", "probe")
async def approval_scenarios_seeded(ctx):
    with bypass_tenant_filter():
        tenant_ids = sorted(await TenantDao.aget_active_ids())
        found = [(tid, p) for tid in tenant_ids for p in await _scenario_problems(tid)]
    if found:
        names = await _tenant_names(tenant_ids) if len(tenant_ids) > 1 else {}
        problems = [f"租户「{names[tid]}」的{p}" if names else p for tid, p in found]
        return Outcome("fail", "审批场景不完整: " + "；".join(problems) + "。")  # noqa: RUF001
    return None


@iam_check("IAM-007", "probe")
async def self_registration_switch(ctx):
    env = await settings.aget_from_db("env") or {}
    if env.get("enable_registration"):
        return Outcome(
            "pass",
            "自助注册已开启: 任何能打开登录页的人都能自己注册账号。企业内部部署一般应关闭。",
        )
    return Outcome("pass", "自助注册已关闭。")


@iam_check("IAM-008", "probe", level="可选", group="multi_tenant")
async def multi_tenant_shape(ctx):
    conf = settings.multi_tenant
    if not conf.enabled:
        return Outcome("disabled", "多租户没有开启。")
    code = (conf.default_tenant_code or "default").strip() or "default"
    with bypass_tenant_filter():
        tenant = await TenantDao.aget_by_code(code) or await TenantDao.aget_by_id(ROOT_TENANT_ID)
    if tenant is None or tenant.status != "active":
        return Outcome("fail", f"多租户已开启，但默认根租户（编码 {code}）不存在或已停用。")  # noqa: RUF001
    admin = await run_admin(ctx)
    leaf = await UserTenantDao.aget_active_user_tenant(admin.user_id)
    leaf_id = leaf.tenant_id if leaf else ROOT_TENANT_ID
    leaf_name = (await _tenant_names([leaf_id]))[leaf_id]
    return Outcome(
        "pass",
        f"多租户已开启。默认根租户是「{tenant.tenant_name}」，发起自检的管理员属于租户「{leaf_name}」。",  # noqa: RUF001
    )


@iam_check("IAM-009", "probe", level="可选", group="pro")
async def commercial_licenses(ctx):
    if not settings.get_system_login_method().bisheng_pro:
        return Outcome("disabled", "当前是开源版，没有商业版许可证。")  # noqa: RUF001
    async with get_async_db_session() as session:
        # etl_sync=None keeps this read-only; the status page refreshes the ETL row itself.
        data = await list_license_status(datetime.now(), repo=LicenseInfoRepository(session))
    licenses = data["licenses"]
    if not licenses:
        return Outcome("fail", "平台里没有任何许可证记录: 网关从来没有上报过许可证。")
    expired = [
        LICENSE_NAMES.get(x["license_code"], x["license_code"]) for x in licenses if x["display_state"] == "expired"
    ]
    if expired:
        return Outcome("fail", f"这些许可证已过期: {'、'.join(expired)}。")
    notes = []
    for x in licenses:
        state = f"将在 {x['days_remaining']} 天后到期" if x["display_state"] == "expiring" else "正常"
        name = LICENSE_NAMES.get(x["license_code"], x["license_code"])
        notes.append(f"{name}许可证{state}（网关最近一次上报: {x['checked_at'] or '没有'}）")  # noqa: RUF001
    return Outcome("pass", "；".join(notes) + "。")  # noqa: RUF001


@iam_check("IAM-010", "probe", level="可选", group="pro")
async def gateway_hmac_secret(ctx):
    if not settings.get_system_login_method().bisheng_pro:
        return Outcome("disabled", "当前是开源版，没有网关统一登录。")  # noqa: RUF001
    if not settings.sso_sync.gateway_hmac_secret:
        return Outcome(
            "fail",
            "没有配置网关签名密钥（环境变量 BISHENG_GATEWAY_HMAC_SECRET），"  # noqa: RUF001
            "网关发来的单点登录和组织同步请求都会被拒绝。",
        )
    logs, _ = await OrgSyncLogDao.aget_gateway_sso_logs(page=1, limit=20)
    succeeded = [log for log in logs if log.status in ("success", "partial")]
    if succeeded:
        return Outcome("pass", f"网关签名密钥已配置，最近一次网关登录同步成功于 {succeeded[0].create_time}。")  # noqa: RUF001
    return Outcome(
        "pass",
        "网关签名密钥已配置，但还没有一次成功的网关登录同步。请从网关实际单点登录一次，确认两边密钥一致。",  # noqa: RUF001
    )


@iam_check("IAM-011", "probe", level="可选", group="integration", timeout=150)
async def org_sync_sources(ctx):
    with bypass_tenant_filter():
        tenant_ids = sorted(await TenantDao.aget_active_ids())
        configs = [c for tid in tenant_ids for c in await OrgSyncConfigDao.aget_list(tid, status="active")]
    results, failures = [], []
    for config in configs:
        try:
            provider = get_provider(config.provider, decrypt_auth_config(config.auth_config))
        except BaseErrorCode:
            continue  # gateway SSO seed rows and other non-pull sources have no provider
        label = f"组织同步「{config.config_name}」（{PROVIDER_NAMES.get(config.provider, config.provider)}）"  # noqa: RUF001
        try:
            info = await asyncio.wait_for(provider.test_connection(), ORG_SYNC_TIMEOUT)
        except Exception as e:
            detail = f"{ORG_SYNC_TIMEOUT} 秒内没有响应" if isinstance(e, TimeoutError) else str(e)[:200]
            failures.append(f"{label}连接失败: {detail or type(e).__name__}")
            continue
        if not info.get("connected"):
            failures.append(f"{label}连接失败")
            continue
        results.append(
            f"{label}连接正常: 「{info.get('org_name')}」"
            f"共 {info.get('total_depts')} 个部门、{info.get('total_members')} 人"
        )
    if not results and not failures:
        return Outcome("disabled", "没有启用中的组织同步配置。")
    if failures:
        return Outcome("fail", "；".join(failures + results) + "。")  # noqa: RUF001
    return Outcome("pass", "；".join(results) + "。")  # noqa: RUF001


@iam_check("IAM-012", "probe", level="可选", group="default_off")
async def password_policy(ctx):
    conf = await settings.get_password_conf()
    login = await settings.aget_system_login_method()
    on = []
    if conf.password_valid_period:
        on.append(f"密码 {conf.password_valid_period} 天过期")
    if conf.max_error_times:
        if conf.login_error_time_window:
            on.append(
                f"{conf.login_error_time_window} 分钟内连续输错 {conf.max_error_times} 次停用账号"
                "(是停用, 不是临时锁定, 需要管理员在用户管理中恢复)"
            )
        else:
            on.append(f"设置了输错次数上限 {conf.max_error_times} 次，但统计时间窗口为 0 分钟，上限不会生效")  # noqa: RUF001
    if not login.allow_multi_login:
        on.append("限制同一账号在同一登录租户内的多处同时登录。网页、手机、桌面各保留一个主登录")
    if not on:
        return Outcome("disabled", "密码过期、输错停用账号、限制同类端多处同时登录都没有开启。")
    return Outcome("pass", "；".join(on) + "。")  # noqa: RUF001


@iam_check("IAM-013", "probe", level="可选", group="credits_quota")
async def quota_not_blocking(ctx):
    role = await RoleDao.aget_role_by_id(DefaultRole)
    quota = {**DEFAULT_ROLE_QUOTA, **((role.quota_config if role else None) or {})}
    warnings = [
        f"默认角色的「{QUOTA_NAMES.get(k, k)}」配额是 0，普通用户无法创建"  # noqa: RUF001
        for k in DEFAULT_ROLE_QUOTA
        if quota.get(k) == 0
    ]
    if settings.multi_tenant.enabled:
        with bypass_tenant_filter():
            tenants = await TenantDao.aget_by_ids(sorted(await TenantDao.aget_active_ids()))
            ids = [t.id for t in tenants]
            storage = await QuotaService.get_storage_used_gb_batch(ids)
            users = await TenantDao.acount_tenant_users_batch(ids)
        for tenant in tenants:
            limits = tenant.quota_config or {}
            for key, used in (("storage_gb", storage.get(tenant.id, 0)), ("user_count", users.get(tenant.id, 0))):
                limit = limits.get(key)
                if limit not in (None, -1) and used >= 0.9 * limit:
                    warnings.append(f"租户「{tenant.tenant_name}」的{QUOTA_NAMES.get(key, key)}已用 {used:g}/{limit}")
    if warnings:
        return Outcome("pass", "注意: " + "；".join(warnings) + "。")  # noqa: RUF001
    return None


@iam_check("IAM-015", "probe", needs=("IAM-003",))
async def admin_info_and_menu(ctx):
    admin = await run_admin(ctx)
    role, menus = await web_menu(admin.user_id)
    if role != "admin":
        return Outcome(
            "fail",
            "发起自检的超级管理员登录后拿到的不是管理员角色，管理后台的菜单会不全。",  # noqa: RUF001
        )
    if not menus:
        return Outcome("fail", "超级管理员的菜单是空的，进不了管理后台。")  # noqa: RUF001
    leaf = await UserTenantDao.aget_active_user_tenant(admin.user_id)
    leaf_id = leaf.tenant_id if leaf else ROOT_TENANT_ID
    leaf_name = (await _tenant_names([leaf_id]))[leaf_id]
    return Outcome("pass", f"超级管理员能看到 {len(menus)} 个菜单，属于租户「{leaf_name}」。")  # noqa: RUF001


@iam_check("IAM-021", "probe")
async def permission_catalog_and_decision(ctx):
    runtime = await get_f048_runtime()
    catalog = await runtime.current_catalog()
    admin = await run_admin(ctx)
    permissions = await get_permission_relation_api()
    target = PermissionObject("system", "global")
    if not await permissions.check(
        subject=PermissionSubject("user", str(admin.user_id)), relation="super_admin", resource=target
    ):
        return Outcome("fail", "权限判定结果不对: 权限服务认为发起自检的超级管理员不是超级管理员。")
    if await permissions.check(subject=PermissionSubject("user", "0"), relation="super_admin", resource=target):
        return Outcome("fail", "权限判定结果不对: 一个不存在的用户也被判成了超级管理员。")
    return Outcome("pass", f"权限规则已发布（版本 {catalog.release_key}，v{catalog.version}），权限判定正常。")  # noqa: RUF001


@iam_check("IAM-024", "probe")
async def brand_runtime_config(ctx):
    config = await BrandService().get_runtime_config()
    if not config or not config.get("brandName"):
        return Outcome("fail", "读不到品牌设置，登录页和前台会缺少平台名称和 Logo。")  # noqa: RUF001
    assets = dict(config.get("assets") or {})
    if (config.get("loading") or {}).get("icon"):
        assets["loadingIcon"] = config["loading"]["icon"]
    storage = await get_minio_storage()
    bucket = settings.object_storage.minio.public_bucket
    missing = [
        key
        for key, asset in assets.items()
        if asset.get("relative_path") and not await storage.object_exists(bucket, asset["relative_path"])
    ]
    if missing:
        names = "、".join(BRAND_ASSET_NAMES.get(key, key) for key in missing)
        return Outcome("fail", f"文件存储（MinIO 公共桶 {bucket}）里找不到这些品牌素材: {names}。")  # noqa: RUF001
    return None


@iam_check("IAM-030", "probe", level="可选", group="integration")
async def oidc_issuer_and_jwks(ctx):
    # Same order as oidc.resolve_public_origin; platform_auth.public_origin is not used there.
    issuer = settings.dsh.platform_public_url or settings.open_api.public_base_url
    if not issuer:
        return Outcome(
            "fail",
            "没有配置平台对外地址: 配置文件 config.yaml 里的 open_api.public_base_url "
            "和 bs_client.platform_public_url 都为空。平台给第三方应用签发的令牌里，"  # noqa: RUF001
            "签发地址会随访问方式变化，第三方应用校验令牌会失败。",  # noqa: RUF001
        )
    if _is_local(issuer):
        return Outcome("fail", f"平台对外的身份认证地址是本机地址 {issuer}，第三方应用访问不到。")  # noqa: RUF001
    key = (await OAuth2KeyService().get_jwks())["keys"][0]
    if (key.get("kty"), key.get("crv")) != ("EC", "P-256"):
        return Outcome(
            "fail",
            f"身份认证的签名公钥类型不对: 现在是 {key.get('kty')}/{key.get('crv')}，应该是 EC/P-256。",  # noqa: RUF001
        )
    note = f"平台对外的身份认证地址是 {issuer.rstrip('/')}，签名公钥正常"  # noqa: RUF001
    if configured_jwt_secret():
        note += "。配置文件里设置了 jwt_secret，多台服务器部署时请确认每台的 jwt_secret 相同"  # noqa: RUF001
    return Outcome("pass", note + "。")
