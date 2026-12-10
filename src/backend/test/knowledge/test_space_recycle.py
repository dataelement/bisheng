from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest


def test_restore_checks_the_original_parent_id_and_space():
    from bisheng.knowledge.domain.services.knowledge_space_recycle_service import original_parent_block

    root = SimpleNamespace(original_parent_id=None, space_id=8)
    item = SimpleNamespace(original_parent_id=42, space_id=8)
    recreated = SimpleNamespace(id=43, knowledge_id=8, file_type=0)
    moved = SimpleNamespace(id=42, knowledge_id=9, file_type=0)
    original = SimpleNamespace(id=42, knowledge_id=8, file_type=0)

    assert original_parent_block(root, None, False) is None
    assert original_parent_block(item, recreated, False) == "original_parent_missing"
    assert original_parent_block(item, moved, False) == "original_parent_missing"
    assert original_parent_block(item, original, True) == "original_parent_trashed"
    assert original_parent_block(item, original, False) is None


@pytest.mark.parametrize("state", ["restore_pending", "restoring", "deleting"])
def test_expiration_preserves_pending_operations(state):
    from bisheng.knowledge.domain.services.knowledge_space_recycle_service import is_due_for_purge

    now = datetime.now(UTC)
    item = SimpleNamespace(state=state, expire_at=now - timedelta(days=1))

    assert not is_due_for_purge(item, now)
    item.state = "trashed"
    assert is_due_for_purge(item, now)


@pytest.mark.asyncio
async def test_recycle_lifecycle_keeps_file_bytes_and_authorizes_current_delete(monkeypatch):
    from contextlib import asynccontextmanager

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.core.context.tenant import current_tenant_id
    from bisheng.database.models.audit_log import AuditLog
    from bisheng.knowledge.domain.models.knowledge import Knowledge
    from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
    from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.models.knowledge_space_file_change_request import KnowledgeSpaceFileChangeRequest
    from bisheng.knowledge.domain.models.knowledge_space_recycle import (
        KnowledgeSpaceRecycleEntry,
        KnowledgeSpaceRecycleIndexState,
        KnowledgeSpaceRecycleMember,
    )
    from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as repo
    from bisheng.knowledge.domain.services import knowledge_space_recycle_service as services
    from bisheng.knowledge.domain.services import knowledge_space_recycle_worker as worker

    engine = create_async_engine("sqlite+aiosqlite://")

    @asynccontextmanager
    async def session_factory():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    class Owner:
        request = None
        login_user = SimpleNamespace(user_id=19, user_name="Owner")
        may_delete = True

        def _file_change_visibility_service(self):
            return SimpleNamespace(require_explicit_tenant=lambda: 1)

        async def _check_action(self, *_):
            return False

        async def _batch_actions(self, _kind, ids, actions):
            return {str(identifier): set(actions) if self.may_delete else set() for identifier in ids}

    monkeypatch.setattr(repo, "get_async_db_session", session_factory)
    monkeypatch.setattr(services, "get_async_db_session", session_factory)
    monkeypatch.setattr(worker, "get_async_db_session", session_factory)
    dispatched = []
    monkeypatch.setattr(services, "dispatch_recycle", lambda *args: dispatched.append(args))
    token = current_tenant_id.set(1)
    try:
        async with engine.begin() as connection:
            for model in (Knowledge, KnowledgeFile, KnowledgeDocument, KnowledgeDocumentVersion,
                          KnowledgeSpaceRecycleEntry, KnowledgeSpaceRecycleMember,
                          KnowledgeSpaceRecycleIndexState, KnowledgeSpaceFileChangeRequest, AuditLog):
                await connection.run_sync(model.__table__.create)
        async with session_factory() as session:
            session.add_all([
                Knowledge(id=8, name="Space", type=3, tenant_id=1),
                KnowledgeFile(id=42, knowledge_id=8, tenant_id=1, file_type=1, user_id=15,
                              file_name="original.txt", file_size=100, file_level_path="/37", status=2),
            ])
            await session.commit()

        owner = Owner()
        service = services.KnowledgeSpaceRecycleService(owner)
        assert (await service.trash(8, [42]))["items"][0]["decision"] == "direct"
        assert await repo.hidden_ids(1, [8]) == {42}
        assert await repo.pending_ids(1, 8) == [42]
        listed = (await service.list_items(8))["data"][0]
        assert listed["status"] == "trashed"
        assert listed["restore_block_reason"] == "original_parent_missing"
        assert listed["expire_time"] - listed["delete_time"] == timedelta(days=30)
        assert (await service.restore(8, [42]))["items"][0]["reason"] == "original_parent_missing"
        async with session_factory() as session:
            file = await session.get(KnowledgeFile, 42)
            assert (file.file_size, file.user_id, file.status) == (100, 15, 2)
        owner.may_delete = False
        assert await service.list_items(8, access_only=True) == {"allowed": False}
        assert (await service.purge(8, [42]))["items"][0]["decision"] == "invalid"
        assert len(dispatched) == 1
        owner.may_delete = True
        async with session_factory() as session:
            session.add(KnowledgeFile(id=37, knowledge_id=8, tenant_id=1, file_type=0, file_name="Original folder"))
            await session.commit()
        assert (await service.restore(8, [42]))["items"][0]["decision"] == "queued"
        async with session_factory() as session:
            state = await session.get(KnowledgeSpaceRecycleIndexState, (1, 42))
            assert (state.version, state.desired_hidden) == (2, False)
            state.applied_version = state.version
            await session.commit()
        assert await repo.pending_ids(1, 8) == [42]
        assert await repo.hidden_ids(1, [8]) == {42}
        await worker._finish_restore(1, 8, dispatched[-1][1])
        assert await repo.pending_ids(1, 8) == []
        assert await repo.hidden_ids(1, [8]) == set()
    finally:
        current_tenant_id.reset(token)
        await engine.dispose()
