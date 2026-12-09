"""Async optimization candidates preserve ownership, presets and tenant isolation."""

from contextlib import asynccontextmanager
from datetime import datetime

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import bypass_tenant_filter, tenant_execution_scope
from bisheng.core.database import tenant_filter
from bisheng.tool.domain.models.gpts_tools import GptsTools
from bisheng.tool.domain.repositories import saved_tools
from bisheng.tool.domain.repositories.saved_tools import SavedToolRepository


@pytest.fixture
async def tool_catalog(monkeypatch):
    tenant_filter.register_tenant_filter_events()
    monkeypatch.setattr(tenant_filter, "_tenant_aware_tables", tenant_filter._tenant_aware_tables | {"t_gpts_tools"})
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(GptsTools.__table__.create)

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(saved_tools, "get_async_db_session", sessions)
    try:
        with bypass_tenant_filter():
            async with sessions() as session, session.begin():
                for ident, tenant, user, preset, deleted in [
                    (1, 69, 191, 0, 0),
                    (2, 69, 888, 1, 0),
                    (3, 69, 888, 0, 0),
                    (4, 70, 191, 0, 0),
                    (5, 1, 888, 1, 0),
                    (6, 69, 191, 0, 1),
                    (7, 69, 191, 0, 0),
                ]:
                    session.add(
                        GptsTools(
                            id=ident,
                            tenant_id=tenant,
                            name=f"tool-{ident}",
                            tool_key=f"tool-{ident}",
                            user_id=user,
                            is_preset=preset,
                            is_delete=deleted,
                            create_time=datetime(2026, 12, 3),
                        )
                    )
        yield
    finally:
        await engine.dispose()


async def test_async_candidates_are_tenant_local_and_stably_paginated(tool_catalog):
    with tenant_execution_scope(69):
        pages = [await SavedToolRepository.list_for_assistant(191, page, 2) for page in (1, 2, 3)]
        assert [[row.id for row in rows] for rows in pages] == [[7, 2], [1], []]
    with tenant_execution_scope(70):
        assert [row.id for row in await SavedToolRepository.list_for_assistant(191, 1, 50)] == [4]
    with tenant_execution_scope(1):
        assert [row.id for row in await SavedToolRepository.list_for_assistant(191, 1, 50)] == [5]
