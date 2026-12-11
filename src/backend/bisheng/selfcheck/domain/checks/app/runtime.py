# ruff: noqa: RUF001
"""APP checks on the app-factory runtime layer (hosted applications). All read-only.

Every check here reports ``disabled`` unless ``app_runtime.enabled`` is on.
"""

from datetime import datetime

from loguru import logger

from bisheng.selfcheck.domain.checks.app.common import active_tenant_ids, error_text, run_starter, tenant_names
from bisheng.selfcheck.domain.registry import Outcome, check

DISABLED_REASON = "应用工场没有启用（配置文件 config.yaml 里的 app_runtime.enabled 是 false）"
SECRET_FIELDS = ("manager_hmac_secret", "proxy_hmac_secret", "obo_secret", "runtime_control_secret")


def _runtime_conf():
    from bisheng.common.services.config_service import settings

    return settings.app_runtime if settings.app_runtime.enabled else None


async def _manager_status() -> dict:
    from bisheng.app_runtime.domain.services.orchestrator_client import orchestrator_client

    return await orchestrator_client.runtime_status()


@check("APP-001", "probe", level="可选", group="integration")
async def runtime_layer(ctx):
    from sqlmodel import select

    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeNode
    from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import (
        RuntimeConflict,
        RuntimeDeliveryRepository,
    )
    from bisheng.common.services.config_service import settings
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.core.database import get_async_db_session

    conf = _runtime_conf()
    if conf is None:
        return Outcome("disabled", DISABLED_REASON)
    problems = [
        f"config.yaml 里的 app_runtime.{name}（运行组件密钥）没有填写"
        for name in SECRET_FIELDS
        if not getattr(conf, name)
    ]
    if not conf.runtime_service_keys:
        problems.append("环境变量 BISHENG_RUNTIME_SERVICE_KEYS（运行组件服务密钥）没有填写")
    if conf.obo_secret and conf.obo_secret == settings.jwt_secret:
        problems.append("config.yaml 里的 app_runtime.obo_secret 和 jwt_secret 用了同一个值，两者必须不同")

    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            nodes = (await session.exec(select(RuntimeNode))).all()
    now = datetime.utcnow()
    fresh = [
        n
        for n in nodes
        if n.status == "ready" and (now - n.heartbeat_at).total_seconds() <= conf.runtime_node_max_age_seconds
    ]
    stale = [f"{n.id}（状态 {n.status}，最后心跳 {n.heartbeat_at:%H:%M:%S} UTC）" for n in nodes if n not in fresh]
    if not fresh:
        problems.append("没有一台运行节点在按时上报心跳" + (f"：{'；'.join(stale)}" if stale else ""))
    repository = RuntimeDeliveryRepository()
    for node in fresh:
        try:
            await repository.require_host_isolation(node.id)
        except RuntimeConflict:
            problems.append(f"运行节点 {node.id} 没有上报有效的网络隔离结果")
    status = await _manager_status()
    if not status.get("backend_available"):
        problems.append("运行环境管理组件（runtime-manager）报告容器服务不可用")
    if problems:
        return Outcome("fail", "；".join(problems))
    return Outcome("pass", f"心跳正常的运行节点：{'、'.join(n.id for n in fresh)}") if stale else None


@check("APP-009", "probe", level="可选", group="integration", needs=["APP-001"])
async def runtime_status(ctx):
    if _runtime_conf() is None:
        return Outcome("disabled", DISABLED_REASON)
    status = await _manager_status()
    if not status.get("backend_available"):
        return Outcome(
            "fail", f"运行环境管理组件（runtime-manager）报告容器服务不可用（返回内容：{str(status)[:200]}）"
        )
    return None


@check("APP-010", "probe", level="可选", group="integration", needs=["APP-001"])
async def publish_approval_scenario(ctx):
    from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository
    from bisheng.core.context.tenant import bypass_tenant_filter

    if _runtime_conf() is None:
        return Outcome("disabled", DISABLED_REASON)
    problems = []
    tenant_ids = await active_tenant_ids()
    names = await tenant_names(tenant_ids)
    with bypass_tenant_filter():
        for tenant_id in tenant_ids:
            who = f"租户「{names[tenant_id]}」" if len(tenant_ids) > 1 else ""
            scenario = await ApprovalScenarioRepository.get_scenario_by_code(tenant_id, "app_publish_request")
            if scenario is None or not scenario.enabled:
                problems.append(f"{who}没有启用「托管应用发布」审批场景")
                continue
            if not await _has_approver(ApprovalScenarioRepository, tenant_id, scenario.id):
                problems.append(f"{who}「托管应用发布」审批流程没有配置审批人")
    if problems:
        return Outcome("fail", "；".join(problems))
    return None


async def _has_approver(repo, tenant_id: int, scenario_id: int) -> bool:
    for definition in await repo.list_flow_definitions(tenant_id, scenario_id):
        if not definition.is_active:
            continue
        version = await repo.get_active_flow_version(tenant_id, definition.id)
        if version is None:
            continue
        nodes = await repo.list_node_definitions(tenant_id, version.id)
        if nodes and all(node.approver_config for node in nodes):
            return True
    return False


@check("APP-032", "probe", level="可选", group="integration", needs=["APP-001"], timeout=60)
async def hosted_apps(ctx):
    from sqlmodel import select

    from bisheng.app_runtime.domain.services.orchestrator_client import orchestrator_client
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.core.database import get_async_db_session
    from bisheng.database.models.app import App

    if _runtime_conf() is None:
        return Outcome("disabled", DISABLED_REASON)
    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            apps = (await session.exec(select(App).where(App.state == "online"))).all()
    if not apps:
        return Outcome("pass", "没有已上线的托管应用，只检查了运行环境")
    unhealthy = []
    for app in apps:
        try:
            status = await orchestrator_client.status(app_id=app.id)
        except Exception as exc:
            logger.opt(exception=True).warning("[selfcheck run={}] app {} status failed", ctx.run_id, app.id)
            unhealthy.append(f"「{app.name}」：查询运行状态失败（{error_text(exc)}）")
            continue
        if "unhealthy" in (status.get("phase"), status.get("health")):
            unhealthy.append(f"「{app.name}」：运行状态不健康")
    await orchestrator_client.logs(app_id=apps[0].id, tail=20)
    if unhealthy:
        return Outcome("fail", "；".join(unhealthy))
    return None


@check("APP-033", "probe", level="可选", group="integration", needs=["APP-001"])
async def runtime_audit_records(ctx):
    from bisheng.app_governance.domain.services.runtime_audit_query_service import RuntimeAuditQueryService

    if _runtime_conf() is None:
        return Outcome("disabled", DISABLED_REASON)
    admin = await run_starter(ctx)
    service = RuntimeAuditQueryService()
    for kind in ("model", "capability", "access"):
        await service.list(admin, kind, {}, limit=10)
    return None


@check("APP-034", "probe", level="可选", group="integration", needs=["APP-001"])
async def cloud_workbench_catalog(ctx):
    from bisheng.app_runtime.domain.repositories.desktop_app_repository import DesktopAppRepository
    from bisheng.app_runtime.domain.services.desktop_apps_service import workbench_page

    if _runtime_conf() is None:
        return Outcome("disabled", DISABLED_REASON)
    actor = ctx.bot or await run_starter(ctx)
    page = await workbench_page(actor, DesktopAppRepository())
    if not isinstance(page, dict) or not isinstance(page.get("items"), list):
        return Outcome("fail", f"云工作台目录接口返回的数据格式不对：{page!r}"[:300])
    return None
