"""WS-038: the F006 upgrade migration of tool and skill usage modes is done for every tenant."""

from bisheng.selfcheck.domain.registry import Outcome, check

SHOWN_TENANTS = 10
PHASE_LABELS = {None: "未开始", "modes": "已写入使用方式", "cleaned": "已清理旧记录"}


async def migration_rows() -> list[dict]:
    """``{tenant_id, phase}`` of every tenant, any status (adapter; tests replace it)."""
    from bisheng.workstation.domain.services.capability_usage_mode_backfill import averify

    return (await averify())["rows"]


@check("WS-038", tier="probe")
async def ws_038_capability_usage_modes_migrated(ctx):
    pending = [row for row in await migration_rows() if row["phase"] != "done"]
    if not pending:
        return None
    shown = "；".join(  # noqa: RUF001
        f"租户 {row['tenant_id']}（{PHASE_LABELS.get(row['phase'], row['phase'])}）"  # noqa: RUF001
        for row in pending[:SHOWN_TENANTS]
    )
    more = f" 等 {len(pending)} 个租户" if len(pending) > SHOWN_TENANTS else ""
    return Outcome(
        "fail",
        f"工具与技能的升级迁移没有完成: {shown}{more}。完成前，这些租户的用户按升级前的规则使用工具和技能。",  # noqa: RUF001
        "升级迁移",
    )
