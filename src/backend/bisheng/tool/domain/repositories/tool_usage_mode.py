"""Writes of a tool group's usage mode; the two flags are always written together (F006 decision 2)."""

from sqlalchemy import update
from sqlmodel import select

from bisheng.core.database import get_async_db_session
from bisheng.core.database.tenant_filter import apply_strict_tenant_filter
from bisheng.tool.domain.models.gpts_tools import GptsToolsType

# usage mode -> (default_checked, auto_enabled)
MODE_FLAGS = {"optional": (0, 0), "default": (1, 0), "auto": (0, 1)}


class ToolUsageModeRepository:
    @staticmethod
    async def aset(tool_type_id: int, mode: str) -> GptsToolsType | None:
        """Set one group of the current tenant under a row lock; ``None`` when the row is not this tenant's."""
        default_checked, auto_enabled = MODE_FLAGS[mode]
        async with get_async_db_session() as session:
            statement = select(GptsToolsType).where(GptsToolsType.id == tool_type_id, GptsToolsType.is_delete == 0)
            row = (
                await session.exec(apply_strict_tenant_filter(statement, GptsToolsType.tenant_id).with_for_update())
            ).first()
            if row is None:
                return None
            row.default_checked, row.auto_enabled = default_checked, auto_enabled
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return row

    @staticmethod
    async def abulk_set(session, modes: dict[int, str]) -> None:
        """Set every group the current tenant owns: ids in ``modes`` get that mode, the rest become optional.

        Runs in the caller's transaction (backfill phase A)."""

        def scoped(statement):
            return apply_strict_tenant_filter(statement, GptsToolsType.tenant_id)

        await session.execute(
            scoped(update(GptsToolsType).where(GptsToolsType.is_delete == 0).values(default_checked=0, auto_enabled=0))
        )
        for mode in ("default", "auto"):
            ids = sorted(tool_type_id for tool_type_id, value in modes.items() if value == mode)
            if ids:
                default_checked, auto_enabled = MODE_FLAGS[mode]
                await session.execute(
                    scoped(
                        update(GptsToolsType)
                        .where(GptsToolsType.id.in_(ids))
                        .values(default_checked=default_checked, auto_enabled=auto_enabled)
                    )
                )
