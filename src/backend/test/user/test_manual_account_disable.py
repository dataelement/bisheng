from contextlib import asynccontextmanager, nullcontext
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

from test.fixtures.table_definitions import TABLE_USER, TABLE_USER_ROLE

from bisheng.user.domain.models import user as model


def test_omitting_account_status_never_requests_enable():
    assert model.UserUpdate(user_id=1).delete is None


async def test_sync_cannot_overwrite_manual_disable(async_db_session, monkeypatch):
    @asynccontextmanager
    async def session():
        yield async_db_session

    monkeypatch.setattr(model, "get_async_db_session", session)
    await async_db_session.execute(text("ALTER TABLE user ADD COLUMN disable_source VARCHAR(32)"))
    row = model.User(user_name="employee", password="", delete=1, token_version=7)
    async_db_session.add(row)
    await async_db_session.commit()
    dao = model.UserDao
    assert not await dao.aapply_sync_status(row.user_id, 0, None)
    assert not await dao.aapply_sync_status(row.user_id, 1, "gateway")
    assert await dao.aget_enabled_token_version(row.user_id) is None
    await async_db_session.refresh(row)
    assert row.delete == 1 and row.disable_source is None

    row.delete = 0
    await async_db_session.commit()
    assert await dao.aget_enabled_token_version(row.user_id) == 7
    assert await dao.aapply_sync_status(row.user_id, 1, "org_sync")
    assert await dao.aapply_sync_status(row.user_id, 0, None)
    await async_db_session.refresh(row)
    assert row.delete == 0 and row.disable_source is None


@pytest.fixture
def account_session():
    engine = create_engine("sqlite://")
    with Session(engine) as session:
        session.execute(text(TABLE_USER))
        session.execute(text(TABLE_USER_ROLE))
        session.execute(text("ALTER TABLE user ADD COLUMN disable_source VARCHAR(32)"))
        session.execute(text("ALTER TABLE userrole ADD COLUMN tenant_id INTEGER"))
        yield session
    engine.dispose()


async def test_admin_disable_and_enable_persist_even_when_sync_races(account_session, monkeypatch):
    from bisheng.knowledge.domain.services.department_knowledge_space_service import DepartmentKnowledgeSpaceService
    from bisheng.user.api import user as api

    db_session = account_session
    row = model.User(user_name="member", password="")
    db_session.add(row)
    db_session.flush()
    admin = MagicMock(user_id=99)
    admin.is_admin.return_value = True
    monkeypatch.setattr(api.UserDao, "get_user", lambda uid: row)
    monkeypatch.setattr(api, "get_sync_db_session", lambda: nullcontext(db_session))
    monkeypatch.setattr(api, "clear_error_password_key", MagicMock())
    monkeypatch.setattr(api, "update_user_delete_hook", MagicMock())
    monkeypatch.setattr(api.UserService, "ainvalidate_jwt_after_account_disabled", AsyncMock())
    monkeypatch.setattr(DepartmentKnowledgeSpaceService, "handle_admin_invalidated", AsyncMock())

    # Simulate an upstream disable that landed after the admin loaded an enabled row.
    db_session.execute(text("""UPDATE user SET "delete"=1, disable_source='gateway'"""))
    await api.update(request=MagicMock(), user=model.UserUpdate(user_id=row.user_id, delete=1), login_user=admin)
    assert row.delete == 1 and row.disable_source is None
    api.UserService.ainvalidate_jwt_after_account_disabled.assert_awaited_once_with(row.user_id)
    await api.update(request=MagicMock(), user=model.UserUpdate(user_id=row.user_id, delete=0), login_user=admin)
    assert row.delete == 0 and row.disable_source is None
