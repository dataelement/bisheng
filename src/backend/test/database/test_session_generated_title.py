"""Generated titles cannot replace a concurrent rename or another tenant's row."""

import asyncio
from contextlib import asynccontextmanager, contextmanager
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.chat_session.application.chat import client as client_module
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.database.models import session as session_module


@pytest.fixture
async def database(monkeypatch, tmp_path):
    path = tmp_path / "sessions.sqlite"
    engine = create_engine(f"sqlite:///{path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    session_module.MessageSession.__table__.create(engine)

    @contextmanager
    def database_session():
        with Session(engine) as session:
            yield session

    @asynccontextmanager
    async def async_database_session():
        async with AsyncSession(async_engine) as session:
            yield session

    monkeypatch.setattr(session_module, "get_sync_db_session", database_session)
    monkeypatch.setattr(session_module, "get_async_db_session", async_database_session)
    try:
        yield engine
    finally:
        await async_engine.dispose()
        engine.dispose()


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize(
    "existing_name,write_tenant,deleted,expected",
    [
        (None, 1, False, "Generated title"),
        ("", 1, False, "Generated title"),
        ("New Chat", 1, False, "New Chat"),
        ("My chosen title", 1, False, "My chosen title"),
        ("", 2, False, ""),
        ("", 1, True, ""),
    ],
)
async def test_generated_title_only_updates_empty_name_in_own_tenant(
    database, existing_name, write_tenant, deleted, expected, asynchronous
):
    with bypass_tenant_filter():
        with Session(database) as session:
            session.add(
                session_module.MessageSession(
                    chat_id="generated-title",
                    name=existing_name,
                    tenant_id=1,
                    flow_type=10,
                    user_id=3,
                    is_delete=deleted,
                )
            )
            session.commit()
        method = (
            session_module.MessageSessionDao.update_session_name
            if asynchronous
            else session_module.MessageSessionDao.update_session_name_sync
        )
        updated = method("generated-title", "Generated title", only_if_default=True, tenant_id=write_tenant)
        if asynchronous:
            updated = await updated
        with Session(database) as session:
            assert session.get(session_module.MessageSession, "generated-title").name == expected
        assert updated is (expected == "Generated title")


@pytest.mark.parametrize("action", [None, "Saved manual title", "New Chat", "delete"])
async def test_assistant_title_cannot_overwrite_changes_while_model_waits(database, monkeypatch, action):
    stored = session_module.MessageSession(chat_id="race", name="", tenant_id=1, flow_type=5, user_id=3)
    client = client_module.ChatClient.__new__(client_module.ChatClient)
    client.new_session, client.user_id = stored, 3
    started, release = asyncio.Event(), asyncio.Event()

    async def generate(**kwargs):
        started.set()
        await asyncio.wait_for(release.wait(), timeout=5)
        return "Generated title"

    monkeypatch.setattr(client_module.LLMService, "get_optional_chat_title_llm", AsyncMock(return_value=object()))
    monkeypatch.setattr(client_module, "generate_conversation_title_async", generate)
    with bypass_tenant_filter():
        with Session(database) as session:
            session.add(stored)
            session.commit()
            session.refresh(stored)
            session.expunge(stored)
        task = asyncio.create_task(client.generate_session_title("Question"))
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            if action == "delete":
                with Session(database) as session:
                    row = session.get(session_module.MessageSession, "race")
                    row.is_delete = True
                    session.add(row)
                    session.commit()
            elif action is not None:
                await session_module.MessageSessionDao.update_session_name("race", action)
        finally:
            release.set()
            await task
        with Session(database) as session:
            row = session.get(session_module.MessageSession, "race")
            assert row.name == ("" if action == "delete" else action or "Generated title")
            assert row.is_delete is (action == "delete")
        if action is None:
            assert client.new_session.name == "Generated title"


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_generated_title_requires_an_explicit_tenant(database, asynchronous):
    with bypass_tenant_filter(), pytest.raises(ValueError, match="tenant_id is required"):
        if asynchronous:
            await session_module.MessageSessionDao.update_session_name("race", "Title", only_if_default=True)
        else:
            session_module.MessageSessionDao.update_session_name_sync("race", "Title", only_if_default=True)
