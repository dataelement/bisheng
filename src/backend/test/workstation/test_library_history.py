"""Exercise transaction boundaries, projection replay and revocation with a real SQL store."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.storage.chat_attachment import answer_file_id, build_answer_file_object_name
from bisheng.database.models.message import ChatMessage
from bisheng.database.models.session import MessageSession
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion as Research
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryHidden, LibraryPending, LibrarySync
from bisheng.workstation.domain.repositories import library_history as repo
from bisheng.workstation.domain.repositories.library import LibraryRepository
from bisheng.workstation.domain.services import library_history as svc
from bisheng.workstation.domain.services.library import LibraryService

OWNER = SimpleNamespace(tenant_id=1, user_id=7)
DATE = datetime(2023, 1, 2)
KEY = "chat/7/" + "a" * 32 + ".zip"
RESEARCH = "linsight/final_result/v1/12345678.md"


def answer(index=1, **kwargs):
    item = {
        "source": "code_interpreter",
        "file_name": "report.zip",
        "path": "output/report.zip",
        "file_id": "one",
        "object_name": KEY,
    }
    return ChatMessage(
        id=index,
        tenant_id=1,
        user_id=7,
        chat_id="session",
        flow_id="",
        is_bot=True,
        type="end",
        category="agent_answer",
        create_time=DATE,
        files=json.dumps([{**item, **kwargs}]),
    )


@pytest.fixture
async def env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        for model in (
            MessageSession,
            ChatMessage,
            Research,
            LibraryChatItem,
            LibraryHidden,
            LibraryPending,
            LibrarySync,
        ):
            await conn.run_sync(model.__table__.create)
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with sessions() as db, db.begin():
        db.add(MessageSession(tenant_id=1, user_id=7, chat_id="session", flow_type=15))
    stat = Mock(return_value=SimpleNamespace(size=91, last_modified=DATE.replace(tzinfo=UTC)))
    storage = SimpleNamespace(bucket="test", minio_client_sync=SimpleNamespace(stat_object=stat))
    monkeypatch.setattr(repo, "get_async_db_session", sessions)
    monkeypatch.setattr(svc, "get_minio_storage", AsyncMock(return_value=storage))
    yield sessions, stat
    await engine.dispose()


async def rows(sessions, model=LibraryChatItem):
    async with sessions() as db:
        return (await db.exec(select(model))).all()


@pytest.mark.asyncio
async def test_history_research_answer_keyset_revocation_and_hide(env):
    sessions, _stat = env
    async with sessions() as db, db.begin():
        db.add_all(
            [
                answer(),
                answer(2),
                answer(3, source="upload"),
                Research(
                    id="v1",
                    tenant_id=1,
                    user_id=7,
                    session_id="session",
                    question="x",
                    status="completed",
                    output_result={
                        "final_files": [{"file_id": "12345678", "file_name": "报告.md", "file_url": "test/" + RESEARCH}]
                    },
                ),
            ]
        )
    assert await svc.history_state(OWNER) == "syncing"
    await repo.scan_page(1, "answer", 1)
    assert len(await rows(sessions, LibraryPending)) == 1
    await svc.sync_tenant(1)
    items = await rows(sessions)
    assert len(items) == 3
    assert await svc.history_state(OWNER) == "complete"
    assert set((await svc.resolve_chat_items(OWNER, items)).values()) == {KEY, RESEARCH}
    assert not await svc.resolve_chat_items(SimpleNamespace(user_id=8, tenant_id=1), items)
    assert not await svc.resolve_chat_items(SimpleNamespace(user_id=7, tenant_id=2), items)
    first = next(x for x in items if x.source_kind == "answer")
    assert first.modified_at_ms == int(DATE.timestamp() * 1000)
    async with sessions() as db, db.begin():
        db.add(LibraryHidden(tenant_id=1, user_id=7, identity_key=first.identity_key, hidden_at=1))
        for sync in (await db.exec(select(LibrarySync))).all():
            sync.next_at = 0
    await svc.sync_tenant(1)
    assert {x.item_id for x in await rows(sessions)} == {x.item_id for x in items}
    assert len({x.storage_key for x in await rows(sessions)}) == 2
    from bisheng.role.domain.repositories.storage import chat_bytes

    async with sessions() as db:
        # Two answers share one original and the research report is independent.
        assert await db.scalar(chat_bytes(1, 7)) == 182
        assert await db.scalar(chat_bytes(1, 9)) == 0
        assert await db.scalar(chat_bytes(2, 7)) == 0
    async with sessions() as db:
        assert await db.get(LibraryHidden, (1, 7, first.identity_key))
    async with sessions() as db, db.begin():
        session = await db.get(MessageSession, "session")
        session.api_subject_type = "service_account"
    assert not await svc.resolve_chat_items(OWNER, items)
    async with sessions() as db, db.begin():
        session = await db.get(MessageSession, "session")
        session.api_subject_type = None
        session.is_delete = True
    assert not await svc.resolve_chat_items(OWNER, items)


@pytest.mark.asyncio
async def test_retries_and_late_delivery(env):
    sessions, stat = env
    async with sessions() as db, db.begin():
        db.add(answer())
    stat.side_effect = TimeoutError()
    await svc.sync_tenant(1)
    assert await svc.history_state(OWNER) == "partial"
    assert not await rows(sessions)
    (job,) = await rows(sessions, LibraryPending)
    stat.side_effect = None
    await svc._project(job)
    (original,) = await rows(sessions)
    assert await svc.history_state(OWNER) == "complete"
    async with sessions() as db, db.begin():
        source = await db.get(ChatMessage, 1)
        source.files = answer(object_name="chat/9/" + "b" * 32).files
    assert not await svc.resolve_chat_items(OWNER, [original])


@pytest.mark.asyncio
async def test_notification_rollback_commit_and_delete(env):
    sessions, _stat = env
    await svc.sync_tenant(1)
    wake = Mock()
    repo.register_deliveries(wake)
    repo.register_deliveries(wake)
    try:
        async with sessions() as db:
            db.add(answer())
            await db.flush()
            await db.rollback()
        assert not await rows(sessions, LibraryPending)
        wake.assert_not_called()
        async with sessions() as db, db.begin():
            db.add(answer())
        (job,) = await rows(sessions, LibraryPending)
        wake.assert_called_once_with(1, job.id)
        await svc.sync_tenant(1, job.id)
        assert len(await rows(sessions)) == 1
        async with sessions() as db, db.begin():
            session = await db.get(MessageSession, "session")
            session.is_delete = True
            db.info["deleted_owned_sessions"] = [(1, 7, "session")]
        await svc.sync_tenant(1)
        assert not await rows(sessions)
    finally:
        for listener in repo._LISTENERS:
            event.remove(*listener)
        repo._wake = None


def test_direct_copies_and_cross_run_references():
    key = build_answer_file_object_name(7, "run", "workspace", "report.zip")
    msg = answer(object_name=key, workspace_file_id="workspace", file_id=answer_file_id(key))
    msg.extra = json.dumps({"run_id": "run"})
    manifest, unknown = svc._manifest(msg, "answer", "")
    assert manifest and not unknown
    legacy = answer()
    legacy.extra = msg.extra = "pre-structured metadata"
    assert svc._manifest(legacy, "answer", "")[0]
    assert svc._manifest(msg, "answer", "") == ({}, True)
    msg.extra = json.dumps({"run_id": "another"})
    assert svc._manifest(msg, "answer", "") == ({}, True)
    assert svc._manifest(answer(path="output/../scratch/report.zip"), "answer", "") == ({}, True)


@pytest.mark.asyncio
async def test_multiple_outputs_conflicts_and_missing_entries(env, monkeypatch):
    sessions, _ = env
    message = answer()
    first = json.loads(message.files)[0]
    message.files = json.dumps(
        [
            first,
            {**first, "file_id": "unknown", "object_name": "chat/8/" + "b" * 32},
            {**first, "file_id": "missing", "object_name": "chat/7/" + "c" * 32},
            {**first, "file_id": "image", "object_name": "chat/7/" + "d" * 32, "file_name": "photo.jpg"},
        ]
    )
    async with sessions() as db, db.begin():
        db.add(message)

    async def metadata(_storage, key):
        if key.endswith("c" * 32):
            return None
        return SimpleNamespace(size=10)

    monkeypatch.setattr(svc, "_stat", metadata)
    await svc.sync_tenant(1)
    assert {x.name for x in await rows(sessions)} == {"report.zip", "photo.jpg"}
    assert await svc.history_state(OWNER) == "partial"
    (job,) = await rows(sessions, LibraryPending)
    assert job.failure == "unrecognized"
    message.files = json.dumps([first, {**first, "object_name": "chat/7/" + "d" * 32}])
    assert svc._manifest(message, "answer", "") == ({}, True)


@pytest.mark.asyncio
async def test_late_metadata_cannot_overwrite_new_delivery(env, monkeypatch):
    sessions, _ = env
    async with sessions() as db, db.begin():
        db.add(answer())

    async def metadata(_storage, _key):
        async with sessions() as db, db.begin():
            msg = await db.get(ChatMessage, 1)
            msg.files = answer(file_name="new.zip").files
        return SimpleNamespace(size=10)

    monkeypatch.setattr(svc, "_stat", metadata)
    await svc.sync_tenant(1)
    assert not await rows(sessions)
    assert await svc.history_state(OWNER) == "syncing"
    await svc.sync_tenant(1)
    assert [x.name for x in await rows(sessions)] == ["new.zip"]


@pytest.mark.asyncio
async def test_worker_never_projects_another_tenant_or_owner(env):
    sessions, stat = env
    async with sessions() as db, db.begin():
        db.add(answer())
        msg = answer(2)
        msg.tenant_id = 2
        db.add(msg)
        other = answer(3)
        other.user_id = 8
        db.add(other)
    await repo.scan_page(1, "answer")
    await svc.sync_tenant(2)
    assert not await rows(sessions)
    stat.assert_not_called()
    await svc.sync_tenant(1)
    assert [x.source_id for x in await rows(sessions)] == ["1"]
    stat.assert_called_once_with("test", KEY)


def test_notification_tenant_header_and_missing_header_rejection(monkeypatch):
    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.worker import library
    from bisheng.workstation.application import library_notifications as notify

    before = get_current_tenant_id()
    publish = Mock()
    monkeypatch.setattr(library.project_delivery, "apply_async", publish)
    notify._send(2, "job-id")
    publish.assert_called_once_with(args=("job-id",), headers={"tenant_id": 2}, retry=False)
    assert get_current_tenant_id() == before
    task = SimpleNamespace(request=SimpleNamespace(headers={}))
    import asyncio

    monkeypatch.setattr(library, "run_async_task", lambda call: asyncio.run(call()))
    with pytest.raises(ValueError):
        library.project_delivery.run(task, "job-id")
    task.request.headers = {"tenant_id": 2}
    projected = []

    async def project(tenant_id, job_id):
        projected.append((get_current_tenant_id(), tenant_id, job_id))

    monkeypatch.setattr(svc, "sync_tenant", project)
    library.project_delivery.run(task, "job-id")
    assert projected == [(2, 2, "job-id")]
    assert get_current_tenant_id() == before


@pytest.mark.asyncio
async def test_metadata_outage_keeps_index_and_latest_success_clears_prior_attempts(env):
    sessions, stat = env
    async with sessions() as db, db.begin():
        db.add(answer())
    await svc.sync_tenant(1)
    (item,) = await rows(sessions)
    stat.side_effect = TimeoutError()

    def event_row():
        return LibraryPending(tenant_id=1, user_id=7, source_kind="answer", source_id="1")

    async with sessions() as db, db.begin():
        db.add(event_row())
    await svc.sync_tenant(1)
    assert await svc.history_state(OWNER) == "partial"
    assert [row.item_id for row in await rows(sessions)] == [item.item_id]
    stat.side_effect = None
    async with sessions() as db, db.begin():
        db.add(event_row())
    await svc.sync_tenant(1)
    assert await svc.history_state(OWNER) == "complete"
    assert [row.item_id for row in await rows(sessions)] == [item.item_id]


@pytest.mark.asyncio
async def test_beat_duplicate_is_coalesced_per_tenant(monkeypatch):
    import asyncio

    from bisheng.worker import library

    active = set()
    entered, resume = asyncio.Event(), asyncio.Event()
    calls = []

    class Lock:
        def __init__(self, key, **kwargs):
            self.key = key
            assert kwargs["blocking"] is False
            assert kwargs["timeout"] > 0

        async def acquire(self):
            if self.key in active:
                return False
            active.add(self.key)
            return True

        async def release(self):
            active.remove(self.key)

    async def sync(tenant):
        calls.append(tenant)
        if tenant == 1:
            entered.set()
            await resume.wait()

    redis = SimpleNamespace(async_connection=SimpleNamespace(lock=Lock))
    monkeypatch.setattr(library, "get_redis_client", AsyncMock(return_value=redis))
    monkeypatch.setattr(svc, "sync_tenant", sync)
    first = asyncio.create_task(library._scan_once(1))
    await asyncio.wait_for(entered.wait(), timeout=2)
    await asyncio.gather(library._scan_once(1), library._scan_once(2))
    assert calls == [1, 2]
    resume.set()
    await first
    await library._scan_once(1)
    assert calls == [1, 2, 1]
    assert not active


@pytest.mark.asyncio
async def test_competing_first_scan_observes_winner_after_full_rollback(env, monkeypatch):
    """Simulate an absent first read, then another writer committing the PK before our INSERT."""
    sessions, _ = env
    async with sessions() as db, db.begin():
        db.add(LibrarySync(tenant_id=1, source_kind="answer", initial_done=True, scanned=31))
    original = AsyncSession.get
    reads = []

    async def racing_get(db, model, identity, **kwargs):
        if model is LibrarySync:
            reads.append(kwargs.get("with_for_update", False))
            if len(reads) == 1:
                return None
            assert not db.in_transaction()
        return await original(db, model, identity, **kwargs)

    monkeypatch.setattr(AsyncSession, "get", racing_get)
    await repo.scan_page(1, "answer")
    assert reads == [False, False]
    (winner,) = await rows(sessions, LibrarySync)
    assert winner.scanned == 31 and winner.initial_done


@pytest.mark.asyncio
async def test_later_blocked_turn_does_not_revoke_valid_earlier_deliveries(env):
    sessions, _ = env
    async with sessions() as db, db.begin():
        session = await db.get(MessageSession, "session")
        session.sensitive_status = 2
        blocked = answer(2)
        blocked.sensitive_status = 2
        filtered = answer(3)
        filtered.extra = json.dumps({"content_safety": True})
        research = Research(
            id="v1",
            tenant_id=1,
            user_id=7,
            session_id="session",
            question="initial question",
            status="completed",
            output_result={"final_files": [{"file_id": "12345678", "file_name": "report.md", "file_url": RESEARCH}]},
        )
        db.add_all([answer(), blocked, filtered, research])
    await svc.sync_tenant(1)
    items = await rows(sessions)
    assert {(row.source_kind, row.source_id) for row in items} == {("answer", "1"), ("research", "v1")}
    assert set((await svc.resolve_chat_items(OWNER, items)).values()) == {KEY, RESEARCH}
    async with sessions() as db, db.begin():
        old_answer = await db.get(ChatMessage, 1)
        old_answer.extra = json.dumps({"content_safety": True})
    assert list((await svc.resolve_chat_items(OWNER, items)).values()) == [RESEARCH]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["delete", "hide", "owner", "tenant", "blocked", "replace"])
async def test_download_rechecks_live_answer_after_stat(env, change):
    sessions, _ = env
    async with sessions() as db, db.begin():
        db.add(answer())
    await svc.sync_tenant(1)
    (item,) = await rows(sessions)

    async def stat(key):
        assert key == KEY
        async with sessions() as db, db.begin():
            session = await db.get(MessageSession, "session")
            source = await db.get(ChatMessage, 1)
            if change == "delete":
                await db.delete(session)
            elif change == "hide":
                session.is_delete = True
            elif change == "owner":
                session.user_id = 8
            elif change == "tenant":
                session.tenant_id = 2
            elif change == "blocked":
                source.sensitive_status = 2
            else:
                source.files = answer(object_name="chat/7/" + "b" * 32 + ".zip").files
        return True

    objects = SimpleNamespace(exists=stat, sign=AsyncMock(return_value="/signed"))
    service = LibraryService(OWNER, LibraryRepository(OWNER, sessions), objects, 0)
    with pytest.raises(HTTPException) as error:
        await service.download("c_" + item.item_id, item.revision)
    assert error.value.status_code == 404
    objects.sign.assert_not_awaited()


def research(entries):
    return Research(
        id="v1",
        tenant_id=1,
        user_id=7,
        session_id="session",
        question="x",
        status="completed",
        output_result={"final_files": entries},
    )


@pytest.mark.asyncio
async def test_research_literal_keys_round_trip_without_url_decoding(env):
    sessions, stat = env
    keys = {name: f"linsight/final_result/v1/{name}" for name in ("100% growth.xlsx", "report#1.md", "v?2%20.md")}
    async with sessions() as db, db.begin():
        db.add(research([{"file_name": name, "file_url": "/test/" + key} for name, key in keys.items()]))
    await svc.sync_tenant(1)
    assert await svc.history_state(OWNER) == "complete"
    assert {call.args[1] for call in stat.call_args_list} == set(keys.values())
    items = await rows(sessions)
    assert len(items) == len(keys)
    objects = SimpleNamespace(exists=AsyncMock(return_value=True), sign=AsyncMock(return_value="/signed"))
    service = LibraryService(OWNER, LibraryRepository(OWNER, sessions), objects, 0)
    for item in items:
        await service.download("c_" + item.item_id, item.revision)
        objects.sign.assert_awaited_with(keys[item.name], 300)


@pytest.mark.parametrize(
    "key",
    [
        "https://external.example/test/" + RESEARCH,
        "//test/" + RESEARCH,
        "linsight/final_result/v2/report#1.md",
        "linsight/final_result/v1/../report#1.md",
        "linsight/final_result/v1/%2e%2e/report#1.md",
    ],
)
def test_research_rejects_non_owned_or_ambiguous_keys(key):
    source = research([{"file_name": "report#1.md", "file_url": key}])
    assert svc._manifest(source, "research", "test") == ({}, True)


async def test_completed_bootstrap_does_not_requeue_unchanged_sources(env, monkeypatch):
    sessions, stat = env
    now = int(repo.time())
    monkeypatch.setattr(repo, "time", lambda: now)
    async with sessions() as db, db.begin():
        db.add_all(answer(i + 1) for i in range(30))
    engine = sessions.kw["bind"].sync_engine
    statements = []

    def count(_conn, _cursor, sql, *_args):
        statements.append(sql)

    event.listen(engine, "before_cursor_execute", count)
    try:
        await svc.sync_tenant(1)
        assert stat.call_count == 30
        stat.reset_mock()
        statements.clear()
        now += 86401
        await svc.sync_tenant(1)
        assert stat.call_count == 0
        assert len(statements) <= 20
        assert len(await rows(sessions)) == 30
        # A missed event and a newly committed older source must both be repairable.
        async with sessions() as db, db.begin():
            original = await db.get(ChatMessage, 1)
            original.files = answer(file_name="changed.zip").files
            db.add(answer(31))
        now += 86401
        await svc.sync_tenant(1)
        assert stat.call_count == 2
        assert len(await rows(sessions)) == 31
        assert any(x.name == "changed.zip" for x in await rows(sessions))
    finally:
        event.remove(engine, "before_cursor_execute", count)


async def test_history_rollout_pause_resume_and_expired_storage(env, monkeypatch):
    sessions, stat = env
    now = int(repo.time())
    monkeypatch.setattr(repo, "time", lambda: now)
    async with sessions() as db, db.begin():
        db.add_all([answer(), answer(2), answer(3)])
    monkeypatch.setenv("BS_LIBRARY_HISTORY_TENANTS", "2, 3")
    await svc.sync_tenant(1)
    assert not await rows(sessions, LibrarySync)
    monkeypatch.setenv("BS_LIBRARY_HISTORY_TENANTS", "1, 2")
    assert await repo.scan_page(1, "answer", limit=1)
    monkeypatch.setenv("BS_LIBRARY_HISTORY_PAUSED_TENANTS", "1")
    await svc.sync_tenant(1)
    assert [item.source_id for item in await rows(sessions)] == ["1"]
    # New delivery remains live while initial history progress is paused.
    async with sessions() as db, db.begin():
        job = LibraryPending(tenant_id=1, user_id=7, source_kind="answer", source_id="3")
        db.add(job)
    await svc.sync_tenant(1, job.id)
    assert sorted(item.source_id for item in await rows(sessions)) == ["1", "3"]
    monkeypatch.delenv("BS_LIBRARY_HISTORY_PAUSED_TENANTS")
    await svc.sync_tenant(1)
    entries = await rows(sessions)
    assert sorted(item.source_id for item in entries) == ["1", "2", "3"]
    assert all(item.storage_key for item in entries)
    stat.reset_mock()
    async with sessions() as db, db.begin():
        await db.delete(await db.get(ChatMessage, 2))
    now += 8 * 86400
    monkeypatch.setattr(svc, "_stat", AsyncMock(return_value=None))
    await svc.sync_tenant(1)
    assert not await rows(sessions)
    assert not await rows(sessions, LibraryPending)
    assert svc._stat.await_count == 2


async def test_dispatch_selects_only_due_active_tenants(env):
    from bisheng.database.models.tenant import Tenant

    sessions, _ = env
    async with sessions.kw["bind"].begin() as conn:
        await conn.run_sync(Tenant.__table__.create)
    async with sessions() as db, db.begin():
        for tenant_id in (1, 2, 3):
            db.add(
                Tenant(
                    id=tenant_id,
                    tenant_code=str(tenant_id),
                    tenant_name=str(tenant_id),
                    status="inactive" if tenant_id == 3 else "active",
                )
            )
    assert await repo.due_tenants() == [(1, 0), (2, 0)]
    await svc.sync_tenant(1)
    assert await repo.due_tenants() == [(2, 0)]
    async with sessions() as db, db.begin():
        db.add(LibraryPending(tenant_id=1, user_id=7, source_kind="answer", source_id="7"))
    assert await repo.due_tenants() == [(1, 1), (2, 0)]
    assert await repo.due_tenants(after=1) == [(2, 0)]


def test_continuation_runs_with_tenant_proof_and_stops_at_last_page(monkeypatch):
    import asyncio

    from bisheng.core.context.tenant import tenant_execution_scope
    from bisheng.dsh.domain.repositories.operations_identity import OperationsIdentityRecords
    from bisheng.worker import library

    monkeypatch.setattr(library, "run_async_task", lambda call: asyncio.run(call()))
    active = AsyncMock(return_value=True)
    monkeypatch.setattr(OperationsIdentityRecords, "active_tenant", active)
    scan = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(library, "_scan_once", scan)
    publish = Mock()
    monkeypatch.setattr(library.scan_library_tenant, "apply_async", publish)
    task = SimpleNamespace(request=SimpleNamespace(headers={"tenant_id": 2}))
    with tenant_execution_scope(2):
        with pytest.raises(ValueError):
            library.scan_library_tenant.run(task, 1)
        library.scan_library_tenant.run(task, 2)
        library.scan_library_tenant.run(task, 2)
        active.return_value = False
        library.scan_library_tenant.run(task, 2)
    assert scan.await_count == 2
    publish.assert_called_once_with(args=(2,), headers={"tenant_id": 2}, countdown=1)


def test_dispatch_skips_paused_history_without_losing_due_events_or_later_tenants(monkeypatch):
    import asyncio
    from unittest.mock import call

    from bisheng.worker import library

    monkeypatch.setenv("BS_LIBRARY_HISTORY_TENANTS", "4")
    monkeypatch.setattr(library, "run_async_task", lambda fn: asyncio.run(fn()))
    due = AsyncMock(side_effect=[[(1, 0), (2, 0)], [(3, 1), (4, 0)], []])
    monkeypatch.setattr(repo, "due_tenants", due)
    send = Mock()
    monkeypatch.setattr(library.scan_library_tenant, "apply_async", send)
    library.sync_library.run()
    assert due.await_args_list == [call(0), call(2), call(4)]
    assert send.call_args_list == [call(args=(i,), headers={"tenant_id": i}) for i in (3, 4)]
