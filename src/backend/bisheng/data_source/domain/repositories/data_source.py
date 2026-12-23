"""Database access of F017. The tenant filter applies to every statement here."""

from __future__ import annotations

from collections.abc import Sequence

from sqlmodel import col, delete, func, select

from bisheng.core.database import get_async_db_session
from bisheng.data_source.domain.models.data_source import (
    DataSource,
    DataSourceQueryLog,
    DataSourceRule,
    DataSourceTable,
    DataSourceUsage,
)


class DataSourceRepository:
    async def get_source(self, data_source_id: str) -> DataSource | None:
        return (await self._all(select(DataSource).where(DataSource.id == data_source_id)) or [None])[0]

    async def list_sources(self) -> Sequence[DataSource]:
        return await self._all(select(DataSource).order_by(col(DataSource.create_time).desc(), DataSource.id))

    async def list_tables(self, data_source_id: str) -> Sequence[DataSourceTable]:
        return await self._all(
            select(DataSourceTable)
            .where(DataSourceTable.data_source_id == data_source_id)
            .order_by(DataSourceTable.name, DataSourceTable.id)
        )

    async def list_rules(self, data_source_id: str) -> Sequence[DataSourceRule]:
        return await self._all(
            select(DataSourceRule)
            .where(DataSourceRule.data_source_id == data_source_id)
            .order_by(DataSourceRule.sort_order, DataSourceRule.id)
        )

    async def add_log(self, log: DataSourceQueryLog) -> None:
        await self.save(log)

    async def save(self, *rows) -> None:
        async with get_async_db_session() as session:
            session.add_all(rows)
            await session.commit()
            for row in rows:
                await session.refresh(row)

    async def replace_rules(self, table_id: str, rules: Sequence[DataSourceRule]) -> None:
        async with get_async_db_session() as session:
            await session.exec(delete(DataSourceRule).where(col(DataSourceRule.table_id) == table_id))
            session.add_all(rules)
            await session.commit()

    async def delete_source(self, data_source_id: str) -> None:
        """The query log is kept: it is the record of who read what."""
        async with get_async_db_session() as session:
            for model in (DataSourceRule, DataSourceTable, DataSourceUsage):
                await session.exec(delete(model).where(col(model.data_source_id) == data_source_id))
            await session.exec(delete(DataSource).where(col(DataSource.id) == data_source_id))
            await session.commit()

    async def page_logs(self, data_source_id: str, page: int, page_size: int):
        where = DataSourceQueryLog.data_source_id == data_source_id
        async with get_async_db_session() as session:
            total = (await session.exec(select(func.count()).select_from(DataSourceQueryLog).where(where))).one()
            rows = await session.exec(
                select(DataSourceQueryLog)
                .where(where)
                .order_by(col(DataSourceQueryLog.create_time).desc(), DataSourceQueryLog.id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            return rows.all(), int(total)

    async def list_usages(self, data_source_id: str) -> Sequence[DataSourceUsage]:
        return await self._all(select(DataSourceUsage).where(DataSourceUsage.data_source_id == data_source_id))

    async def _all(self, statement):
        async with get_async_db_session() as session:
            return (await session.exec(statement)).all()
