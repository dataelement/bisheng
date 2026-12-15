"""Isolated storage for assistant runtime tests; never uses deployment data."""

from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.assistant.domain.models.runtime import (
    AssistantSkillBinding,
    AssistantWorkspace,
    AssistantWorkspaceFile,
)
from bisheng.assistant.domain.schemas.runtime import RunContext
from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.core.context.tenant import current_tenant_id
from bisheng.database.models.session import MessageSession


@pytest.fixture
def runtime_context():
    token = current_tenant_id.set(101)
    try:
        yield RunContext(
            source_channel="assistant_chat",
            execution_tenant_id=101,
            source_tenant_id=101,
            subject=SessionSubject.natural_person(tenant_id=101, user_id=7),
            app_id="assistant-a",
            chat_id="chat-a",
        )
    finally:
        current_tenant_id.reset(token)


@pytest.fixture
async def runtime_db(tmp_path):
    path = tmp_path / "runtime.sqlite"
    engine = create_engine(f"sqlite:///{path}")
    SQLModel.metadata.create_all(
        engine,
        tables=[
            AssistantSkillBinding.__table__,
            AssistantWorkspace.__table__,
            AssistantWorkspaceFile.__table__,
            MessageSession.__table__,
        ],
    )
    with Session(engine) as session:
        session.add(MessageSession(chat_id="chat-a", tenant_id=101, user_id=7, flow_id="assistant-a", flow_type=5))
        session.commit()
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")

    def sessions():
        return AsyncSession(async_engine, expire_on_commit=False)

    yield SimpleNamespace(
        engine=engine, async_engine=async_engine, sessions=sessions, sync_sessions=lambda: Session(engine)
    )
    await async_engine.dispose()
    engine.dispose()
