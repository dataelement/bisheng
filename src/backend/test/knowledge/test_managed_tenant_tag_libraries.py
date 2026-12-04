"""Managed-tenant tag writes use real ORM tenant hooks and transactions."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlmodel import select

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.knowledge import KnowledgeSpaceTagLibraryInvalidError, KnowledgeSpaceTagLibraryNotExistError
from bisheng.common.errcode.knowledge_space import SpaceNotFoundError
from bisheng.common.errcode.permission import PermissionDeniedError
from bisheng.core.context.tenant import bypass_tenant_filter, get_current_tenant_id, tenant_execution_scope
from bisheng.core.database import tenant_filter
from bisheng.knowledge.domain.models import knowledge as knowledge_model
from bisheng.knowledge.domain.models import knowledge_space_tag_library as model
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService
from bisheng.knowledge.domain.services.knowledge_space_tag_library_service import KnowledgeSpaceTagLibraryService
from test.fixtures.managed_tenant import managed_db as managed_db
from test.fixtures.managed_tenant import management_scope


@pytest.fixture
async def tag_db(managed_db, monkeypatch):
    await managed_db.create(model.KnowledgeSpaceTagLibrary, knowledge_model.Knowledge)
    monkeypatch.setattr(model, "get_async_db_session", managed_db.sessions)
    monkeypatch.setattr(knowledge_model, "get_async_db_session", managed_db.sessions)
    monkeypatch.setattr(
        tenant_filter,
        "_tenant_aware_tables",
        set(tenant_filter._tenant_aware_tables or ()) | {"knowledge_space_tag_library", "knowledge"},
    )
    return managed_db


async def all_libraries(db):
    with bypass_tenant_filter():
        async with db.sessions() as session:
            return (await session.exec(select(model.KnowledgeSpaceTagLibrary))).all()


@pytest.mark.parametrize("home,target", [(1, 60), (1, 1), (60, 60)])
async def test_public_library_created_and_updated_only_in_selected_tenant(tag_db, home, target):
    identity = UserPayload(user_id=7, tenant_id=home, user_role=[])
    service = KnowledgeSpaceTagLibraryService(identity)
    with management_scope(home, target):
        created = await service.create_library("Tags", None, [" first "])
        updated = await service.update_library(created.id, tags=["second"])
        assert updated.tags == ["second"]
        assert (await service.list_libraries()).total == 1
        assert identity.tenant_id == home
        assert get_current_tenant_id() == target
    rows = await all_libraries(tag_db)
    assert [(row.tenant_id, row.user_id, row.tags) for row in rows] == [(target, 7, ["second"])]
    with tenant_execution_scope(65):
        assert (await service.list_libraries()).total == 0
        with pytest.raises(KnowledgeSpaceTagLibraryNotExistError):
            await service.update_library(created.id, tags=["foreign"])


@pytest.mark.parametrize("existing", [False, True])
async def test_managed_space_edit_keeps_private_library_in_space_tenant(tag_db, monkeypatch, existing):
    with tenant_execution_scope(60):
        async with tag_db.sessions() as session:
            session.add(
                knowledge_model.Knowledge(
                    id=42, name="Child", tenant_id=60, user_id=8, type=knowledge_model.KnowledgeTypeEnum.SPACE.value
                )
            )
            await session.commit()
        original = (
            await model.KnowledgeSpaceTagLibraryDao.aupsert_private(42, 60, 8, ["original"]) if existing else None
        )
    service = KnowledgeSpaceService(None, UserPayload(user_id=7, tenant_id=1, user_role=[]))
    permission = AsyncMock()
    monkeypatch.setattr(service, "_require_action", permission)
    monkeypatch.setattr(service, "_is_auto_tag_feature_visible", AsyncMock(return_value=True))
    with management_scope(1, 60):
        result = await service.update_knowledge_space(42, auto_tag_enabled=True, auto_tag_custom_tags=[" updated "])
        library = await model.KnowledgeSpaceTagLibraryDao.aget(result.auto_tag_library_id)
        assert (library.tenant_id, library.owner_knowledge_id, library.tags) == (60, 42, ["updated"])
        assert library.user_id == (8 if existing else 7)
        if original:
            assert library.id == original.id
        assert get_current_tenant_id() == 60
    permission.assert_awaited_once_with("knowledge_space", 42, "edit")
    assert len(await all_libraries(tag_db)) == 1
    with tenant_execution_scope(1):
        assert await model.KnowledgeSpaceTagLibraryDao.aget(library.id) is None


@pytest.mark.parametrize("target", [60, 65])
async def test_space_edit_denial_leaves_private_tags_unchanged(tag_db, monkeypatch, target):
    with tenant_execution_scope(60):
        async with tag_db.sessions() as session:
            session.add(
                knowledge_model.Knowledge(
                    id=42, name="Child", tenant_id=60, user_id=8, type=knowledge_model.KnowledgeTypeEnum.SPACE.value
                )
            )
            await session.commit()
        original = await model.KnowledgeSpaceTagLibraryDao.aupsert_private(42, 60, 8, ["original"])
    service = KnowledgeSpaceService(None, UserPayload(user_id=7, tenant_id=60, user_role=[]))
    permission = AsyncMock(side_effect=PermissionDeniedError())
    monkeypatch.setattr(service, "_require_action", permission)
    expected = PermissionDeniedError if target == 60 else SpaceNotFoundError
    with management_scope(60, target), pytest.raises(expected):
        await service.update_knowledge_space(42, auto_tag_enabled=True, auto_tag_custom_tags=["denied"])
    if target == 65:
        permission.assert_not_awaited()
    rows = await all_libraries(tag_db)
    assert [(row.id, row.tenant_id, row.tags) for row in rows] == [(original.id, 60, ["original"])]


async def test_private_upsert_cannot_reassign_existing_tenant(tag_db):
    with tenant_execution_scope(60):
        original = await model.KnowledgeSpaceTagLibraryDao.aupsert_private(42, 60, 8, ["original"])
        with pytest.raises(KnowledgeSpaceTagLibraryInvalidError):
            await model.KnowledgeSpaceTagLibraryDao.aupsert_private(42, 1, 7, ["wrong"])
    rows = await all_libraries(tag_db)
    assert [(row.id, row.tenant_id, row.tags) for row in rows] == [(original.id, 60, ["original"])]


@pytest.mark.parametrize("operation", ["public_create", "public_update", "private_create", "private_update"])
async def test_refresh_failure_rolls_back_tag_write(tag_db, monkeypatch, operation):
    with tenant_execution_scope(60):
        if operation == "public_update":
            original = await model.KnowledgeSpaceTagLibraryDao.ainsert(
                model.KnowledgeSpaceTagLibrary(tenant_id=60, name="Tags", tags=["original"], tag_count=1, user_id=8)
            )
        elif operation == "private_update":
            original = await model.KnowledgeSpaceTagLibraryDao.aupsert_private(42, 60, 8, ["original"])

    @asynccontextmanager
    async def failing_sessions():
        async with tag_db.sessions() as session:
            monkeypatch.setattr(session, "refresh", AsyncMock(side_effect=RuntimeError("refresh failed")))
            yield session

    monkeypatch.setattr(model, "get_async_db_session", failing_sessions)
    with management_scope(1, 60), pytest.raises(RuntimeError, match="refresh failed"):
        if operation == "public_create":
            await KnowledgeSpaceTagLibraryService(SimpleNamespace(user_id=7, tenant_id=1)).create_library(
                "Tags", None, ["new"]
            )
        elif operation == "public_update":
            await model.KnowledgeSpaceTagLibraryDao.aupdate(original.id, tags=["changed"])
        else:
            await model.KnowledgeSpaceTagLibraryDao.aupsert_private(42, 60, 7, ["changed"])
    rows = await all_libraries(tag_db)
    if operation.endswith("create"):
        assert rows == []
    else:
        assert [(row.id, row.tenant_id, row.tags) for row in rows] == [(original.id, 60, ["original"])]
