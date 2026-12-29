from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest


def test_recycle_primary_keys_use_existing_ids():
    from bisheng.knowledge.domain.models.knowledge_space_recycle import (
        KnowledgeSpaceRecycleEntry,
        KnowledgeSpaceRecycleIndexState,
        KnowledgeSpaceRecycleMember,
    )

    assert KnowledgeSpaceRecycleEntry.__table__.c.id.autoincrement is True
    for model in (KnowledgeSpaceRecycleMember, KnowledgeSpaceRecycleIndexState):
        assert [column.name for column in model.__table__.primary_key] == ["tenant_id", "resource_id"]
        assert all(column.autoincrement is False for column in model.__table__.primary_key)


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


async def test_purge_removes_only_target_versions_and_can_retry():
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlmodel import select
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.database.models.group_resource import ResourceTypeEnum
    from bisheng.database.models.tag import TagLink
    from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
    from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.models.knowledge_space_recycle import KnowledgeSpaceRecycleIndexState
    from bisheng.knowledge.domain.services.knowledge_space_recycle_worker import _clean_formal_rows

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            for model in (KnowledgeFile, KnowledgeDocument, KnowledgeDocumentVersion,
                          TagLink, KnowledgeSpaceRecycleIndexState):
                await connection.run_sync(model.__table__.create)
        async with AsyncSession(engine) as session, session.begin():
            files = [(41, 1, 8), (42, 1, 8), (43, 1, 8), (44, 1, 9), (45, 2, 10)]
            for file_id, tenant_id, space_id in files:
                session.add(KnowledgeFile(id=file_id, tenant_id=tenant_id, knowledge_id=space_id,
                                          file_name=f"{file_id}.txt"))
                session.add(TagLink(tenant_id=tenant_id, tag_id=1, resource_id=str(file_id),
                                    resource_type=ResourceTypeEnum.SPACE_FILE.value))
                session.add(KnowledgeSpaceRecycleIndexState(tenant_id=tenant_id, resource_id=file_id,
                                                            space_id=space_id))
            session.add_all([
                KnowledgeDocument(id=20, knowledge_id=8, primary_version_id=72),
                KnowledgeDocument(id=21, knowledge_id=8, primary_version_id=73),
                KnowledgeDocument(id=22, knowledge_id=9, primary_version_id=74),
                KnowledgeDocument(id=23, knowledge_id=10, primary_version_id=75),
                KnowledgeDocumentVersion(id=71, document_id=20, knowledge_file_id=41, version_no=1),
                KnowledgeDocumentVersion(id=72, document_id=20, knowledge_file_id=42, version_no=2, is_primary=True),
                KnowledgeDocumentVersion(id=73, document_id=21, knowledge_file_id=43, version_no=1, is_primary=True),
                KnowledgeDocumentVersion(id=74, document_id=22, knowledge_file_id=44, version_no=1, is_primary=True),
                KnowledgeDocumentVersion(id=75, document_id=23, knowledge_file_id=45, version_no=1, is_primary=True),
            ])
        async with AsyncSession(engine) as session, session.begin():
            await _clean_formal_rows(session, 1, 8, [41, 43, 44, 45])
        async with AsyncSession(engine) as session, session.begin():
            await _clean_formal_rows(session, 1, 8, [41, 43])
            assert set((await session.exec(select(KnowledgeFile.id))).all()) == {42, 44, 45}
            assert set((await session.exec(select(KnowledgeDocumentVersion.id))).all()) == {72, 74, 75}
            docs = (await session.exec(select(KnowledgeDocument))).all()
            assert {doc.id: doc.primary_version_id for doc in docs} == {20: 72, 22: 74, 23: 75}
            assert set((await session.exec(select(TagLink.resource_id))).all()) == {"42", "44", "45"}
            assert set((await session.exec(select(KnowledgeSpaceRecycleIndexState.resource_id))).all()) == {42, 44, 45}
    finally:
        await engine.dispose()


async def test_space_purge_removes_live_and_recycled_document_versions(monkeypatch):
    from contextlib import asynccontextmanager, nullcontext
    from functools import partial
    from unittest.mock import AsyncMock

    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlmodel import select
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.database.models.audit_log import AuditLog
    from bisheng.database.models.tag import TagLink
    from bisheng.knowledge.domain.models.knowledge import Knowledge
    from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
    from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.models.knowledge_space_recycle import (
        KnowledgeSpaceRecycleEntry as Entry,
    )
    from bisheng.knowledge.domain.models.knowledge_space_recycle import (
        KnowledgeSpaceRecycleIndexState as IndexState,
    )
    from bisheng.knowledge.domain.models.knowledge_space_recycle import (
        KnowledgeSpaceRecycleMember as Member,
    )
    from bisheng.knowledge.domain.models.knowledge_space_recycle import (
        RecycleState,
    )
    from bisheng.knowledge.domain.models.knowledge_space_upload_stage import KnowledgeSpaceUploadStage
    from bisheng.knowledge.domain.services import knowledge_space_recycle_approval as approval
    from bisheng.knowledge.domain.services import knowledge_space_recycle_worker as worker
    from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

    engine = create_async_engine("sqlite+aiosqlite://")
    document_deletes = []

    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def capture_document_delete(conn, cursor, statement, parameters, context, executemany):
        if statement.upper().startswith("DELETE FROM KNOWLEDGE_DOCUMENT "):
            document_deletes.append(statement.upper())

    @asynccontextmanager
    async def session_factory():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(worker, "get_async_db_session", session_factory)
    monkeypatch.setattr(worker, "index_file_lock", lambda *_: nullcontext())
    monkeypatch.setattr(worker, "_remove_objects", AsyncMock())
    monkeypatch.setattr(worker, "UserPayload", partial(worker.UserPayload, user_role=[]))
    monkeypatch.setattr(approval, "cancel_space_restore_requests", AsyncMock())
    monkeypatch.setattr(KnowledgeSpaceService, "finish_recycle_space_delete", AsyncMock())
    try:
        async with engine.begin() as connection:
            for model in (Knowledge, KnowledgeFile, KnowledgeDocument, KnowledgeDocumentVersion, TagLink,
                          Entry, IndexState, Member, KnowledgeSpaceUploadStage, AuditLog):
                await connection.run_sync(model.__table__.create)
        async with session_factory() as session, session.begin():
            space = Knowledge(id=8, name="Space", type=3, tenant_id=1)
            session.add_all([
                space,
                Knowledge(id=9, name="Other space", type=3, tenant_id=1),
                Entry(id=1, tenant_id=1, space_id=8, resource_id=8, file_type=-1, file_name=space.name,
                      deleter_id=19, operation_key="space:8", state=RecycleState.SPACE_PURGING,
                      created_at=worker.utc_now()),
                Entry(id=2, tenant_id=1, space_id=8, resource_id=42, file_type=1, file_name="42.txt",
                      deleter_id=19, operation_key="file:42", state=RecycleState.TRASHED, created_at=worker.utc_now()),
                Member(tenant_id=1, space_id=8, resource_id=42, entry_id=2, file_type=1),
                IndexState(tenant_id=1, space_id=8, resource_id=42, desired_hidden=True),
            ])
            for file_id, space_id in ((41, 8), (42, 8), (43, 9)):
                session.add(KnowledgeFile(id=file_id, tenant_id=1, knowledge_id=space_id, file_name=f"{file_id}.txt"))
                session.add(KnowledgeDocument(id=file_id, knowledge_id=space_id, primary_version_id=file_id))
                session.add(KnowledgeDocumentVersion(id=file_id, document_id=file_id, knowledge_file_id=file_id,
                                                     version_no=1, is_primary=True))

        await worker._purge_space(1, space, 1)
        # DM8 cannot bind multiple deleted IDs to a scalar RETURNING INTO parameter.
        assert document_deletes and all("RETURNING" not in sql for sql in document_deletes)

        async with session_factory() as session:
            for model in (KnowledgeFile, KnowledgeDocument, KnowledgeDocumentVersion):
                assert (await session.exec(select(model.id))).all() == [43]
            assert (await session.exec(select(Knowledge.id))).all() == [9]
            for model in (Entry, Member, IndexState):
                assert (await session.exec(select(model))).all() == []
    finally:
        await engine.dispose()


@pytest.fixture
async def recycle_space(monkeypatch, request):
    file_name, status = getattr(request, "param", ("original.txt", 2))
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

        async def _permission_actor(self):
            return self

        super_admin = False
        grants = None

        async def _resource_adapter(self, kind):
            assert kind == "knowledge_file"
            return self

        async def resolve_permission_targets_from_rows(self, *, rows, knowledge, actor, action):
            assert knowledge.id == 8 and actor is self
            assert all(row.knowledge_id == 8 and row.tenant_id == 1 for row in rows)
            self.batches.append((action, {row.id for row in rows}))
            return [(("folder" if row.file_type == 0 else "knowledge_file"), str(row.id)) for row in rows]

    async def check_verified(*, actor, targets, actions):
        action, = actions
        return {key: actions for key in targets if actor.may_delete and (
            actor.grants is None or int(key[1]) in actor.grants[action]
        )}

    monkeypatch.setattr(services, "batch_check_verified_business_actions", check_verified)
    monkeypatch.setattr(repo, "get_async_db_session", session_factory)
    monkeypatch.setattr(services, "get_async_db_session", session_factory)
    monkeypatch.setattr(worker, "get_async_db_session", session_factory)
    dispatched = []
    monkeypatch.setattr(services, "dispatch_recycle", lambda *args: dispatched.append(args))
    parse_jobs = []
    monkeypatch.setattr("bisheng.worker.knowledge.scheduler.enqueue_or_dispatch", lambda **kwargs: parse_jobs.append(kwargs))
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
                              file_name=file_name, file_size=100, file_level_path="/37", status=status),
            ])
            await session.commit()

        owner = Owner()
        owner.batches = []
        service = services.KnowledgeSpaceRecycleService(owner)
        yield service, session_factory, owner, dispatched, parse_jobs, file_name, status
    finally:
        current_tenant_id.reset(token)
        await engine.dispose()


async def test_recycle_entry_and_empty_list_never_scan_space_files(recycle_space, monkeypatch):
    from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as repo

    service, _, owner, *_ = recycle_space
    owner.may_delete = False

    def unexpected_lookup(*args, **kwargs):
        pytest.fail("Menu visibility and an empty recycle bin must not probe file or space permissions")

    monkeypatch.setattr(owner, "_check_action", unexpected_lookup)
    monkeypatch.setattr(owner, "_batch_actions", unexpected_lookup)
    monkeypatch.setattr(repo, "file_rows", unexpected_lookup)
    assert await service.list_items(8, access_only=True) == {"allowed": True}
    assert (await service.list_items(8))["data"] == []


async def test_recycle_batches_delete_and_path_visibility_across_sparse_pages(recycle_space, monkeypatch):
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.models.knowledge_space_recycle import KnowledgeSpaceRecycleEntry as Entry

    service, session_factory, owner, *_ = recycle_space
    async with session_factory() as session:
        for identifier, kind in [(36, 0), (37, 0), (38, 0), (39, 1), (40, 0), (41, 1), (43, 1)]:
            session.add(KnowledgeFile(id=identifier, knowledge_id=9 if identifier == 43 else 8,
                                      tenant_id=1, file_type=kind, file_name=str(identifier), status=2))
        for identifier, kind in [(38, 0), (39, 1), (40, 0), (41, 0), (42, 1), (43, 1), (44, 1)]:
            session.add(Entry(tenant_id=1, space_id=8, resource_id=identifier, file_type=kind,
                              file_name=str(identifier), original_path="/36/37", deleter_id=19,
                              operation_key=str(identifier), state="trashed", created_at=datetime.now(UTC)))
        await session.commit()

    def unexpected_lookup(*args, **kwargs):
        pytest.fail("Recycle listing must not resolve each file or parent by ID")

    monkeypatch.setattr(owner, "_batch_actions", unexpected_lookup)
    owner.super_admin, owner.data_scope = True, "restricted"
    # 41 has the wrong type, 43 belongs to another space and 44 no longer exists.
    owner.grants = {"delete": {40, 41, 42, 43, 44}, "visible": {37, 38, 39}}
    first = await service.list_items(8, sort_by="file_name", sort_order="asc", page_size=1)
    assert [(row["resource_id"], row["parent_path"]) for row in first["data"]] == [(40, "37")]
    assert first["has_more"] and owner.batches[0] == ("delete", {38, 39})
    assert owner.batches[-1] == ("visible", {36, 37})
    owner.grants["visible"] = {36}
    last = await service.list_items(8, sort_by="file_name", sort_order="asc", page_size=1,
                                    cursor=first["next_cursor"])
    assert [(row["resource_id"], row["parent_path"]) for row in last["data"]] == [(42, None)]
    assert not last["has_more"] and last["next_cursor"] is None


@pytest.mark.parametrize("recycle_space", [("original.txt", 2), ("original.txt", 1), ("original.pdf", 1)], indirect=True)
async def test_recycle_lifecycle_keeps_file_bytes_and_authorizes_current_delete(recycle_space):
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.models.knowledge_space_recycle import KnowledgeSpaceRecycleIndexState
    from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as repo
    from bisheng.knowledge.domain.services import knowledge_space_recycle_worker as worker

    service, session_factory, owner, dispatched, parse_jobs, file_name, status = recycle_space
    assert (await service.trash(8, [42]))["items"][0]["decision"] == "direct"
    assert await repo.hidden_ids(1, [8]) == {42}
    assert await repo.pending_ids(1, 8) == [42]
    page = await service.list_items(8)
    listed = page["data"][0]
    assert listed["status"] == "trashed"
    assert listed["restore_block_reason"] == "original_parent_missing"
    assert listed["expire_time"] - listed["delete_time"] == timedelta(days=30)
    assert listed["delete_time"] <= page["server_time"] < listed["expire_time"]
    assert page["server_time"].tzinfo is UTC
    assert (await service.restore(8, [42]))["items"][0]["reason"] == "original_parent_missing"
    async with session_factory() as session:
        file = await session.get(KnowledgeFile, 42)
        assert (file.file_size, file.user_id, file.status) == (100, 15, status)
    owner.may_delete = False
    assert await service.list_items(8, access_only=True) == {"allowed": True}
    assert (await service.list_items(8))["data"] == []
    assert (await service.restore(8, [42]))["items"][0]["decision"] == "invalid"
    assert await service.clear(8) == {"items": []}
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
    if status == 1:
        expected = {
            "user_id": 15, "file_id": 42, "file_name": file_name, "preview_cache_key": None,
            "callback_url": None, "idempotency_key": f"recycle-restore:{dispatched[-1][1]}:42",
        }
        if file_name.endswith(".pdf"):
            expected.update(track_pdf=True, reuse_pdf_page_count=True)
        assert parse_jobs == [expected]
    else:
        assert parse_jobs == []


async def test_folder_size_includes_only_files_in_this_entry_and_sorts_legacy_rows(recycle_space):
    from sqlmodel import select

    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
    from bisheng.knowledge.domain.models.knowledge_space_recycle import KnowledgeSpaceRecycleEntry as Entry

    service, session_factory, *_ = recycle_space
    async with session_factory() as session:
        for identifier, kind, path, size in [
            (37, 0, "", None), (38, 0, "/37", 999), (39, 1, "/37/38", 120),
            (40, 1, "/37", 30), (41, 0, "", None),
        ]:
            session.add(KnowledgeFile(id=identifier, knowledge_id=8, tenant_id=1, file_type=kind,
                                      file_name=str(identifier), file_level_path=path, file_size=size, status=2))
        await session.commit()
    # File 42 (100 bytes) was removed separately before its parent.
    for identifier in (42, 37, 41):
        assert (await service.trash(8, [identifier]))["items"][0]["decision"] == "direct"
    async with session_factory() as session:
        folder = (await session.exec(select(Entry).where(Entry.resource_id == 37))).one()
        assert folder.file_size == 150
        folder.file_size = 0  # Existing entries created before the fix.
        await session.commit()
    page = await service.list_items(8)
    assert {item["resource_id"]: item["file_size"] for item in page["data"]} == {37: 150, 42: 100, 41: 0}
    first = await service.list_items(8, sort_by="file_size", page_size=1)
    assert first["data"][0]["resource_id"] == 37
    rest = await service.list_items(8, sort_by="file_size", cursor=first["next_cursor"])
    assert [item["resource_id"] for item in rest["data"]] == [42, 41]


@pytest.mark.parametrize("name,digest", [("old.txt", "new"), ("new.txt", "old"), ("old.txt", "old")])
async def test_upload_dedup_ignores_recycled_files_only(monkeypatch, name, digest):
    from contextlib import nullcontext

    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.knowledge.domain.models import knowledge_file as files
    from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
    from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as recycle
    from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
        KnowledgeSpaceMutationRepository,
    )

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            for model in (files.KnowledgeFile, KnowledgeDocumentVersion, recycle.Entry, recycle.Member):
                await connection.run_sync(model.__table__.create)
        async with AsyncSession(engine) as session, session.begin():
            monkeypatch.setattr(files, "get_async_db_session", lambda: nullcontext(session))
            repo = KnowledgeSpaceMutationRepository(session)
            entry = recycle.Entry(id=1, tenant_id=1, space_id=8, resource_id=42, file_type=1,
                                  file_name="old.txt", deleter_id=19, operation_key="file:42",
                                  state="trashed", created_at=datetime.now(UTC))
            session.add_all([
                files.KnowledgeFile(id=42, tenant_id=1, knowledge_id=8, file_name="old.txt", md5="old"),
                entry,
                recycle.Member(tenant_id=1, space_id=8, resource_id=42, file_type=1, entry_id=1),
            ])

            def sync_matches(sync_session):
                monkeypatch.setattr(files, "get_sync_db_session", lambda: nullcontext(sync_session))
                return files.KnowledgeFileDao.get_file_by_condition(8, md5_=digest, file_name=name)

            async def check(expected):
                await session.flush()
                assert [row.id for row in await session.run_sync(sync_matches)] == expected
                preview = await files.KnowledgeFileDao.get_repeat_file(8, md5_=digest, file_name=name)
                formal = await repo.find_duplicate_file(tenant_id=1, space_id=8, file_name=name, content_hash=digest)
                for row in (preview, formal):
                    assert ([row.id] if row else []) == expected

            await check([])
            session.add(files.KnowledgeFile(id=43, tenant_id=1, knowledge_id=8, file_name=name, md5=digest))
            await check([43])
            assert await recycle.restore_name_conflicts(session, 1, entry, None) == (name == "old.txt")
    finally:
        await engine.dispose()


async def test_restore_review_entry_only_for_other_applicants_pending_requests(monkeypatch):
    from unittest.mock import AsyncMock

    from bisheng.knowledge.domain.services import knowledge_space_recycle_service as recycle
    from bisheng.knowledge.domain.services.knowledge_space_file_change_approver_resolver import (
        KnowledgeSpaceFileChangeApproverResolver,
    )

    owner = SimpleNamespace(login_user=SimpleNamespace(user_id=7),
                            _file_change_visibility_service=lambda: SimpleNamespace(require_explicit_tenant=lambda: 1))
    port = SimpleNamespace(get_statuses=AsyncMock(return_value={
        101: SimpleNamespace(status="pending"), 102: SimpleNamespace(status="approved"),
    }))
    checker = AsyncMock(return_value=True)
    monkeypatch.setattr(KnowledgeSpaceFileChangeApproverResolver, "is_current_approver", checker)
    service = recycle.KnowledgeSpaceRecycleService(owner, approval_status_port=port)
    requests = [
        SimpleNamespace(id=i, resource_id=i+10, approval_instance_id=i+100, applicant_user_id=applicant,
                        execution_state=state)
        for i, applicant, state in [(1, 9, "not_started"), (2, 9, "not_started"), (3, 7, "not_started"),
                                    (4, 9, "queued"), (5, 9, "applying")]
    ]
    entries = [
        recycle.Entry(id=row.id, resource_id=row.resource_id, file_type=1, file_name="test.txt",
                      file_size=1, state="trashed", deleter_id=9, space_id=8, tenant_id=1)
        for row in requests
    ]
    monkeypatch.setattr(recycle.repo, "pending_restores", AsyncMock(return_value=requests))
    monkeypatch.setattr(service, "_parent_blocks", AsyncMock(return_value={row.id: None for row in requests}))
    rows = await service._render_items(None, SimpleNamespace(id=8), entries, now=datetime.now(UTC))
    assert [row.get("restore_approval_request_id") for row in rows] == [1, None, None, None, None]
    assert all(row["status"] == "restore_pending" and not row["can_restore"] and not row["can_purge"] for row in rows)
    port.get_statuses.assert_awaited_once_with(tenant_id=1, approval_instance_ids=(101, 102))
    checker.return_value = False
    assert await service._reviewable_restores(8, requests) == {}
    checker.side_effect = recycle.SpaceFileChangeApproverUnavailableError()
    assert await service._reviewable_restores(8, requests) == {}


async def test_pending_restores_scope_and_lock_set_match():
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.knowledge.domain.models.knowledge_space_file_change_request import KnowledgeSpaceFileChangeRequest
    from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as repo

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(KnowledgeSpaceFileChangeRequest.__table__.create)
        async with AsyncSession(engine) as session, session.begin():
            for i, (tenant, space, action, state) in enumerate([
                (1, 8, "restore", "not_started"), (1, 8, "restore", "applying"),
                (1, 8, "restore", "closed"), (2, 8, "restore", "not_started"),
                (1, 9, "restore", "not_started"), (1, 8, "delete", "not_started"),
                (1, 8, "restore", "queued"),
            ], start=1):
                session.add(KnowledgeSpaceFileChangeRequest(
                    id=i, tenant_id=tenant, space_id=space, resource_id=i, resource_type="knowledge_file",
                    action=action, execution_state=state, approval_instance_id=100+i, applicant_user_id=9,
                    business_key=str(i), request_fingerprint=str(i),
                ))
            await session.flush()
            ids = list(range(1, 7))
            rows = await repo.pending_restores(session, 1, 8, ids)
            assert {row.resource_id: row.approval_instance_id for row in rows} == {1: 101, 2: 102}
            assert await repo.restore_pending_ids(session, 1, 8, ids, lock=True) == {1, 2}
    finally:
        await engine.dispose()
