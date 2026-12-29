"""Regression tests for re-uploading a folder while its old copy is in the bin."""

from contextlib import nullcontext
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.knowledge.domain.models import knowledge_space_file as files
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    KnowledgeSpaceRecycleEntry as Entry,
    KnowledgeSpaceRecycleMember as Member,
    RecycleState,
)
from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as recycle
from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import KnowledgeSpaceMutationRepository


@pytest.fixture
async def folder_session(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            for model in (KnowledgeFile, Entry, Member):
                await connection.run_sync(model.__table__.create)
        async with AsyncSession(engine) as session, session.begin():
            monkeypatch.setattr(files, "get_async_db_session", lambda: nullcontext(session))
            session.add(KnowledgeFile(id=41, tenant_id=1, knowledge_id=8, file_type=0,
                                      file_name="minutes", file_level_path=""))
            session.add(Entry(id=5, tenant_id=1, space_id=8, resource_id=41, file_type=0,
                              file_name="minutes", deleter_id=7, operation_key="delete",
                              state=RecycleState.TRASHED, created_at=datetime.now()))
            session.add(Member(tenant_id=1, resource_id=41, space_id=8, entry_id=5, file_type=0))
            await session.flush()
            yield session
    finally:
        await engine.dispose()


async def test_reupload_uses_only_live_folder_and_preserves_restore_conflict(folder_session):
    session = folder_session
    repo = KnowledgeSpaceMutationRepository(session)
    lookup = dict(tenant_id=1, space_id=8, folder_name="minutes", file_level_path="")
    assert await repo.get_folder_by_name_and_path(**lookup) is None
    assert await files.SpaceFileDao.count_folder_by_name(8, "minutes", "") == 0

    session.add(KnowledgeFile(id=42, tenant_id=1, knowledge_id=8, file_type=0,
                              file_name="minutes", file_level_path=""))
    await session.flush()
    assert (await repo.get_folder_by_name_and_path(**lookup)).id == 42
    assert await files.SpaceFileDao.count_folder_by_name(8, "minutes", "") == 1
    assert await recycle.restore_name_conflicts(session, 1, await session.get(Entry, 5), None)


async def test_explicit_target_rejected_until_restored(folder_session, monkeypatch, configured_upload_type_source):
    from bisheng.knowledge.domain.services import knowledge_space_service as space

    session = folder_session
    monkeypatch.setattr(space, "get_current_tenant_id", lambda: 1)
    monkeypatch.setattr(space, "get_async_db_session", lambda: nullcontext(session))
    monkeypatch.setattr(space.KnowledgeDao, "aquery_by_id", AsyncMock(
        return_value=SimpleNamespace(type=space.KnowledgeTypeEnum.SPACE.value),
    ))
    owner = space.KnowledgeSpaceService(None, SimpleNamespace(user_id=7, user_name="editor"))
    owner._get_folder_for_action = AsyncMock(return_value=await session.get(KnowledgeFile, 41))
    owner._require_action = AsyncMock()
    command = SimpleNamespace(action="upload", space_id=8, source_parent_id=41, file_name="notes.txt")
    with pytest.raises(space.SpaceFolderNotFoundError):
        await owner._load_space_listing_scope(8, 41)
    with pytest.raises(space.SpaceFileChangeInvalidStateError):
        await owner.authorize_file_change(command)
    entry = await session.get(Entry, 5)
    entry.state = RecycleState.RESTORED
    await recycle.release_members(session, entry)
    assert (await owner._load_space_listing_scope(8, 41))[1].id == 41
    await owner.authorize_file_change(command)
    owner._require_action.assert_awaited_once_with("folder", 41, "upload_file")


async def test_queued_deletion_keeps_name_reserved_but_blocks_writes(folder_session):
    session = folder_session
    entry = await session.get(Entry, 5)
    entry.state = RecycleState.DELETING
    await session.flush()
    assert await files.SpaceFileDao.count_folder_by_name(8, "minutes", "") == 1
    assert not await recycle.folder_is_unavailable(session, 1, 8, 41, listing=True)
    assert await recycle.folder_is_unavailable(session, 1, 8, 41, listing=False)
