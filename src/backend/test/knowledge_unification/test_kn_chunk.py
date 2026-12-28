"""T099: original chunk entry enforces its actual container/version before IO."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.errcode.knowledge import KnowledgeProcessingConflictError
from bisheng.knowledge.domain.models.knowledge import Knowledge, KnowledgeDao, KnowledgeState
from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
from test.knowledge_unification import test_move_scope_repository as native

store, tenant, moving = native.store, native.tenant, native.moving


class IndexIOReached(Exception):
    pass


@pytest.fixture
async def chunk_entry(moving, monkeypatch):
    actions, io = [], []

    def load(ident):
        with Session(moving.sync) as session:
            return session.get(Knowledge, ident)

    def authorize(*, login_user, knowledge_id, action):
        actions.append((knowledge_id, action))
        if not login_user.allowed:
            raise UnAuthorizedError()
        assert action == "edit"

    def index(*args, **kwargs):
        io.append((args, kwargs))
        raise IndexIOReached()

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(moving.engine) as session:
            yield session

    from bisheng.knowledge.domain.repositories.knowledge_version_read_repository import KnowledgeVersionReadRepository

    monkeypatch.setattr(KnowledgeService, "version_read_repository", KnowledgeVersionReadRepository(sessions))
    monkeypatch.setattr(KnowledgeDao, "query_by_id", staticmethod(load))
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile, KnowledgeFileDao

    def file(ident):
        with Session(moving.sync) as session:
            return session.get(KnowledgeFile, ident)

    monkeypatch.setattr(KnowledgeFileDao, "query_by_id_sync", staticmethod(file))
    monkeypatch.setattr(KnowledgeService.permission_service, "ensure_action_sync", authorize)
    from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag

    monkeypatch.setattr(KnowledgeRag, "init_knowledge_milvus_vectorstore_sync", index)
    visible = AsyncMock()
    monkeypatch.setitem(
        KnowledgeService.update_knowledge_chunk.__func__.__globals__, "require_business_action", visible
    )
    user = UserPayload(user_id=7, tenant_id=101, user_role=[])
    object.__setattr__(user, "allowed", True)
    return SimpleNamespace(database=moving, user=user, actions=actions, io=io, visible=visible)


def invoke(entry, action, *, space_id=10, file_id=82):
    if action == "update":
        return KnowledgeService.update_knowledge_chunk(None, entry.user, space_id, file_id, 0, "edited", "")
    return KnowledgeService.delete_knowledge_chunk(None, entry.user, space_id, file_id, 0)


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_foreign_container_file_is_rejected_before_any_index_io(chunk_entry, action):
    entry = chunk_entry
    with pytest.raises(HTTPException) as failure:
        await asyncio.to_thread(invoke, entry, action, space_id=11, file_id=82)
    assert failure.value.status_code == 404 and not entry.io
    assert entry.actions == [(11, "edit")]


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_real_pending_model_transition_blocks_chunk_before_index_io(chunk_entry, action):
    entry = chunk_entry
    with Session(entry.database.sync) as session:
        row = session.get(Knowledge, 10)
        row.state = KnowledgeState.PUBLISHED.value
        row.model_transition = {"schema_version": 1, "operation_id": "actual-pending"}
        session.add(row)
        session.commit()
    with pytest.raises(KnowledgeProcessingConflictError):
        await asyncio.to_thread(invoke, entry, action)
    assert not entry.io and entry.actions == [(10, "edit")]


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_container_edit_and_file_visibility_allow_historical_physical_version(chunk_entry, action):
    entry = chunk_entry
    with pytest.raises(IndexIOReached):
        await asyncio.to_thread(invoke, entry, action)
    assert entry.actions == [(10, "edit")] and len(entry.io) == 1


async def test_file_rename_without_original_container_edit_is_insufficient(chunk_entry):
    entry = chunk_entry
    object.__setattr__(entry.user, "allowed", False)
    with pytest.raises(HTTPException) as failure:
        await asyncio.to_thread(invoke, entry, "delete")
    assert failure.value.status_code == 403 and not entry.io
    assert entry.actions == [(10, "edit")]


@pytest.mark.parametrize("action", ["update", "delete"])
async def test_hidden_file_is_rejected_before_any_index_write(chunk_entry, action):
    entry = chunk_entry
    entry.visible.side_effect = UnAuthorizedError()
    with pytest.raises(UnAuthorizedError):
        await asyncio.to_thread(invoke, entry, action)
    assert not entry.io
    entry.visible.assert_awaited_once_with(entry.user, resource_type="knowledge_file", resource_id=82, action="visible")


@pytest.mark.parametrize("external_conflict", [False, True])
async def test_delete_refreshes_before_updater_and_preserves_real_conflicts(
    chunk_entry, monkeypatch, external_conflict
):
    from unittest.mock import Mock

    from bisheng.common.errcode.knowledge import KnowledgeFileFailedError
    from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao

    vector = Mock()
    vector.col.delete.return_value.delete_count = 1
    vector.col.schema.fields = []
    vector.col.query_iterator.return_value.next.return_value = []
    es = Mock()
    result = {"total": 1, "noops": 0, "failures": [], "version_conflicts": 0, "timed_out": False}
    es.client.delete_by_query.return_value = dict(result, deleted=1)

    def update(**kwargs):
        # A stale search snapshot includes the deleted row, causing a version conflict.
        if external_conflict or not es.client.delete_by_query.call_args.kwargs.get("refresh"):
            return {**result, "updated": 0, "version_conflicts": 1}
        return dict(result, updated=1)

    es.client.update_by_query.side_effect = update
    monkeypatch.setattr(KnowledgeRag, "init_knowledge_milvus_vectorstore_sync", Mock(return_value=vector))
    monkeypatch.setattr(KnowledgeRag, "init_knowledge_es_vectorstore_sync", Mock(return_value=es))
    saved = Mock()
    monkeypatch.setattr(KnowledgeFileDao, "update_file_updater", saved)
    if external_conflict:
        with pytest.raises(KnowledgeFileFailedError):
            await asyncio.to_thread(invoke, chunk_entry, "delete")
        saved.assert_not_called()
    else:
        assert await asyncio.to_thread(invoke, chunk_entry, "delete")
        saved.assert_called_once()
