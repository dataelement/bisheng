"""Startup hides retired built-in tools in a database seeded before they were retired.

The seed JSON is only imported into an empty database, so dropping a tool from it
does not reach existing installs; ``_retire_preset_tools`` soft-deletes the rows.
"""

import json

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common import init_data
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsType


@pytest.fixture()
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[GptsTools.__table__, GptsToolsType.__table__])
    db_session = AsyncSession(bind=engine, expire_on_commit=False)
    yield db_session
    await db_session.close()
    await engine.dispose()


async def _add(session, type_name, tool_keys, tenant_id=1):
    tool_type = GptsToolsType(name=type_name, is_preset=1, tenant_id=tenant_id)
    session.add(tool_type)
    await session.flush()
    for key in tool_keys:
        session.add(GptsTools(name=key, tool_key=key, type=tool_type.id, is_preset=1, tenant_id=tenant_id, desc=""))
    await session.commit()
    return tool_type.id


async def test_retires_bing_search_in_every_tenant_and_its_empty_category(session):
    root_type = await _add(session, "Bing web搜索", ["bing_search"], tenant_id=1)
    child_type = await _add(session, "Bing web搜索", ["bing_search"], tenant_id=2)
    kept_type = await _add(session, "联网搜索", ["web_search"])

    # Startup runs this inside its tenant-filter bypass, so it reaches every tenant.
    with bypass_tenant_filter():
        await init_data._retire_preset_tools(session)
        tools = {(row.tenant_id, row.tool_key): row.is_delete for row in (await session.exec(select(GptsTools))).all()}
        types = {row.id: row.is_delete for row in (await session.exec(select(GptsToolsType))).all()}
    assert tools == {(1, "bing_search"): 1, (2, "bing_search"): 1, (1, "web_search"): 0}
    assert types == {root_type: 1, child_type: 1, kept_type: 0}


async def test_keeps_a_category_that_still_has_a_live_tool(session):
    type_id = await _add(session, "混合分类", ["bing_search", "web_search"])

    await init_data._retire_preset_tools(session)

    tool_type = (await session.exec(select(GptsToolsType).where(GptsToolsType.id == type_id))).one()
    assert tool_type.is_delete == 0


def test_seed_no_longer_ships_retired_tools():
    tools = json.loads(init_data.read_from_conf("../database/data/t_gpts_tools.json"))
    assert not {row["tool_key"] for row in tools} & set(init_data.RETIRED_TOOL_KEYS)
