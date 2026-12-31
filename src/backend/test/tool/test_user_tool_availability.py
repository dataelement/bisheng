from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.models.config import Config
from bisheng.core.context.tenant import current_tenant_id, set_current_tenant_id
from bisheng.tool.domain.repositories import user_availability as repository_module
from bisheng.tool.domain.repositories.user_availability import UserToolAvailabilityRepository
from bisheng.tool.domain.services.user_availability import UserToolAvailabilityService, manages_availability


@pytest.fixture
async def availability_store(tmp_path, monkeypatch):
    path = tmp_path / "tool-availability.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    sync_engine = create_engine(f"sqlite:///{path}")
    async with engine.begin() as connection:
        await connection.run_sync(lambda sync: Config.__table__.create(sync))

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine) as session:
            yield session

    @contextmanager
    def sync_sessions():
        with Session(sync_engine) as session:
            yield session

    monkeypatch.setattr(repository_module, "get_async_db_session", sessions)
    monkeypatch.setattr(repository_module, "get_sync_db_session", sync_sessions)
    token = set_current_tenant_id(2)
    try:
        store = UserToolAvailabilityRepository()
        store.sync_engine = sync_engine
        yield store
    finally:
        current_tenant_id.reset(token)
        await engine.dispose()
        sync_engine.dispose()


async def test_availability_persists_and_isolates_accounts_and_tenants(availability_store):
    store = availability_store
    assert store.explicit_state_sync(7, 38) is None
    await store.save(7, 38, False)
    assert await store.explicit_states(7) == {38: False}
    assert store.explicit_state_sync(7, 38) is False
    assert store.explicit_states_sync(8) == {}
    token = set_current_tenant_id(3)
    try:
        assert await store.explicit_states(7) == {}
    finally:
        current_tenant_id.reset(token)
    await store.save(7, 38, True)
    assert await store.explicit_states(7) == {38: True}
    assert store.explicit_states_sync(7) == {38: True}


async def test_group_record_is_read_with_the_tool_records_and_survives_the_upgrade_cleanup(availability_store):
    """F030: same prefix, one query; the F006 cleanup only touches records of tool ids."""
    from datetime import datetime, timedelta

    store = availability_store
    await store.save(7, 38, True)
    await UserToolAvailabilityService(7, store).save_group(38, True)
    assert await store.explicit_states(7) == {38: True, "group-38": True}
    assert store.explicit_states_sync(7) == {38: True, "group-38": True}
    async with repository_module.get_async_db_session() as session:
        assert await store.adelete_true_where(session, {38}, datetime.now() + timedelta(days=2), 99) == 1
        await session.commit()
    assert await store.explicit_states(7) == {"group-38": True}


async def test_explicit_states_sync_reads_all_tools_in_one_query(availability_store):
    store = availability_store
    for tool_id in range(1, 11):
        await store.save(7, tool_id, tool_id % 2 == 0)
    statements = []
    engine = store.sync_engine
    listen = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", listen)
    try:
        states = store.explicit_states_sync(7)
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    assert states == {tool_id: tool_id % 2 == 0 for tool_id in range(1, 11)}
    assert len(statements) == 1


@pytest.mark.parametrize("kind", [0, 1, 2])
def test_all_tool_kinds_read_account_availability(kind):
    assert manages_availability(SimpleNamespace(id=38, is_preset=kind, tool_key="example"))


@pytest.mark.parametrize(
    "app_type, expected",
    [("daily_chat", True), ("linsight", True), ("dsh_desktop", True), ("workflow", False), ("assistant", False)],
)
def test_personal_preferences_apply_to_chat_and_work(app_type, expected):
    from bisheng.tool.domain.services.user_availability import uses_account_availability

    assert uses_account_availability(app_type) is expected


def test_missing_tenant_cannot_read_an_account_setting():
    token = current_tenant_id.set(None)
    try:
        with pytest.raises(PermissionError):
            UserToolAvailabilityRepository.prefix(7)
    finally:
        current_tenant_id.reset(token)


def test_bypass_cannot_build_an_account_prefix():
    from bisheng.core.context.tenant import bypass_tenant_filter

    token = set_current_tenant_id(2)
    try:
        with bypass_tenant_filter(), pytest.raises(PermissionError):
            UserToolAvailabilityRepository.prefix(7)
        with bypass_tenant_filter(), pytest.raises(PermissionError):
            UserToolAvailabilityRepository().tenant_prefix()
    finally:
        current_tenant_id.reset(token)
