"""OPN checks that write: custom dashboards and the system operation log (F001 T020).

Both act as the admin who started the run: the self-check account has no dashboard
or audit-log menu. Everything they create is named with ``ctx.prefix``.
"""

import asyncio
from datetime import datetime, timedelta

from bisheng.selfcheck.domain.checks.opn import _common
from bisheng.selfcheck.domain.registry import Outcome, check

AUDIT_PAGE = 20


@check("OPN-012", "smoke", level="可选", group="pro")
async def custom_dashboard(ctx):
    from bisheng.common.errcode.telemetry import DashboardMaxError
    from bisheng.telemetry_search.domain.schemas.dashboard import DashboardCreate
    from bisheng.telemetry_search.domain.services.dashboard import DashboardService
    from bisheng.telemetry_search.domain.utils import is_commercial

    if not is_commercial():
        return Outcome("disabled", "当前看板是开源版，只有预置看板，不能自建看板。")  # noqa: RUF001
    service = DashboardService(login_user=await _common.admin(ctx))
    try:
        board = await service.create_dashboard(DashboardCreate(title=f"{ctx.prefix}_dashboard"))
    except DashboardMaxError:
        return Outcome(
            "ops",
            "当前租户的自定义看板已经有 20 个，到了上限，自检没法新建测试看板。删掉不用的看板后可以重新检查。",  # noqa: RUF001
        )
    ctx.register_cleanup("dashboard", board.title, _deleter(service, board.id))
    copied = await service.copy_dashboard(board.id, f"{ctx.prefix}_dashboard_copy")
    ctx.register_cleanup("dashboard", copied.title, _deleter(service, copied.id))
    return None


def _deleter(service, dashboard_id: int):
    async def delete() -> None:
        await service.delete_dashboard(dashboard_id)

    return delete


@check("OPN-013", "smoke")
async def operation_log(ctx):
    from bisheng.api.services.audit_log import AuditLogService
    from bisheng.database.models.audit_log import EventType, ObjectType, SystemId

    admin = await _common.admin(ctx)
    note = f"{ctx.prefix} 系统自检写入测试"
    started = datetime.now() - timedelta(minutes=1)
    # The self-check account is the operator, so the row belongs to it (release contract INV-1).
    await asyncio.to_thread(
        AuditLogService.record,
        operator_id=ctx.bot.user_id,
        operator_name=ctx.bot.user_name,
        system_id=SystemId.SYSTEM.value,
        event_type=EventType.SYSTEM_SELFCHECK.value,
        object_type=ObjectType.NONE.value,
        note=note,
    )
    # Same argument shapes as GET /audit: empty filter lists, not None.
    resp = await AuditLogService.get_audit_log(admin, [], [], started, None, None, None, 1, AUDIT_PAGE, note=note)
    data = getattr(resp, "data", None) or {}
    if not isinstance(data, dict) or not data.get("total"):
        return Outcome(
            "fail",
            "自检写入一条系统操作日志后，在日志列表里查不到。",  # noqa: RUF001
            failed_step="查询日志",
        )
    await AuditLogService.export_audit_log(admin, [], [], started, None, None, None, note=note)
    await AuditLogService.get_audit_scope(admin)
    ctx.register_cleanup("audit_log", note, _kept_audit_log)
    return None


async def _kept_audit_log() -> str:
    return "审计日志按规定不能删除，备注里带自检编号，可以和真实操作区分。"  # noqa: RUF001
