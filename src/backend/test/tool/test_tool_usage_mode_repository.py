"""Backfill writes of personal switches and tool group usage modes (F006 T103)."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.models.config import Config
from bisheng.core.context.tenant import current_tenant_id, set_current_tenant_id
from bisheng.tool.domain.models.gpts_tools import GptsToolsType
from bisheng.tool.domain.repositories import tool_usage_mode as mode_module
from bisheng.tool.domain.repositories.tool_usage_mode import ToolUsageModeRepository
from bisheng.tool.domain.repositories.user_availability import UserToolAvailabilityRepository


@pytest.fixture
async def store(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'store.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(lambda sync: Config.__table__.create(sync))
        await connection.run_sync(lambda sync: GptsToolsType.__table__.create(sync))

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(mode_module, "get_async_db_session", sessions)
    token = set_current_tenant_id(2)
    try:
        yield sessions
    finally:
        current_tenant_id.reset(token)
        await engine.dispose()


async def _keys(sessions):
    async with sessions() as session:
        return dict((await session.exec(select(Config.key, Config.value))).all())


async def test_insert_missing_keeps_existing_records(store):
    repo = UserToolAvailabilityRepository()
    async with store() as session:
        session.add(Config(key=f"{repo.prefix(7)}1", value="false"))
        await session.commit()
        values = {f"{repo.prefix(7)}1": "true", f"{repo.prefix(7)}2": "true", f"{repo.prefix(8)}1": "true"}
        assert await repo.existing_keys(session, [repo.prefix(7), repo.prefix(8)]) == {f"{repo.prefix(7)}1"}
        assert await repo.ainsert_missing(session, values) == 2
        assert await repo.ainsert_missing(session, values) == 0
        await session.commit()
    assert await _keys(store) == {
        "user-tool-availability:2:7:1": "false",
        "user-tool-availability:2:7:2": "true",
        "user-tool-availability:2:8:1": "true",
    }


async def test_delete_true_honours_every_condition(store):
    repo = UserToolAvailabilityRepository()
    started_at = datetime(2026, 12, 17, 12, 0, 0)
    before, after = started_at - timedelta(minutes=5), started_at + timedelta(minutes=5)
    rows = {
        "user-tool-availability:2:7:1": ("true", before),  # deleted
        "user-tool-availability:2:7:2": ("true", before),  # tool not targeted
        "user-tool-availability:2:7:3": ("false", before),  # off is kept
        "user-tool-availability:2:8:1": ("true", after),  # written during the window
        "user-tool-availability:2:9:1": ("true", before),  # user above the ceiling
        "user-tool-availability:12:7:1": ("true", before),  # another tenant sharing the digit prefix
        "user-skill-availability:2:7:1": ("true", before),  # a skill record
    }
    async with store() as session:
        for key, (value, _) in rows.items():
            session.add(Config(key=key, value=value))
        await session.commit()
        for key, (_, written) in rows.items():
            await session.execute(update(Config).where(Config.key == key).values(update_time=written))
        await session.commit()
        assert await repo.adelete_true_where(session, {1, 3}, started_at, user_id_ceiling=8) == 1
        await session.commit()
    remaining = await _keys(store)
    assert set(rows) - set(remaining) == {"user-tool-availability:2:7:1"}


async def test_usage_mode_write_is_exclusive_and_tenant_scoped(store):
    async with store() as session:
        session.add_all(
            [
                GptsToolsType(id=1, name="own", tenant_id=2, default_checked=1),
                GptsToolsType(id=2, name="root", tenant_id=1),
            ]
        )
        await session.commit()
    row = await ToolUsageModeRepository.aset(1, "auto")
    assert (row.default_checked, row.auto_enabled) == (0, 1)
    assert await ToolUsageModeRepository.aset(2, "auto") is None

    async with store() as session:
        await ToolUsageModeRepository.abulk_set(session, {1: "default", 2: "auto"})
        await session.commit()
        flags = {
            row.id: (row.default_checked, row.auto_enabled) for row in (await session.exec(select(GptsToolsType))).all()
        }
    assert flags == {1: (1, 0), 2: (0, 0)}
