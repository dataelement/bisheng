"""Persist only the DSH instance key in the existing global configuration table."""

from contextlib import asynccontextmanager

from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from bisheng.common.models.config import Config
from bisheng.core.database import get_async_db_session

CONFIG_KEY = "dsh_management"


class DshSettingsRepository:
    def __init__(self, key: str = CONFIG_KEY):
        self.key = key

    async def read(self, *, for_update: bool = False) -> str | None:
        async with get_async_db_session() as session:
            statement = select(Config).where(Config.key == self.key)
            if for_update:
                statement = statement.with_for_update()
            row = (await session.exec(statement)).one_or_none()
            return row.value if row else None

    @staticmethod
    async def read_many(keys: list[str]) -> dict[str, str]:
        async with get_async_db_session() as session:
            rows = await session.exec(select(Config.key, Config.value).where(col(Config.key).in_(keys)))
            return dict(rows.all())

    async def save(self, value: str) -> None:
        async with self.locked(value) as row:
            row.value = value

    @asynccontextmanager
    async def locked(self, initial: str):
        """Serialise a read/modify/write, including concurrent first writers."""
        async with get_async_db_session() as session:
            statement = select(Config).where(Config.key == self.key).with_for_update()
            row = (await session.exec(statement)).one_or_none()
            if row is None:
                try:
                    async with session.begin_nested():
                        row = Config(key=self.key, value=initial)
                        session.add(row)
                        await session.flush()
                except IntegrityError:
                    row = (await session.exec(statement)).one()
            yield row
            session.add(row)
            await session.commit()
