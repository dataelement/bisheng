"""Real Service + DAO SQL interleaving RED; real Repository row-lock controls."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

if os.environ.get("BISHENG_RUN_N20_DB_TESTS") != "1":
    pytest.skip("N20 real DB tests require explicit opt-in", allow_module_level=True)

from conftest import BOUND_CONNECTION, BOUND_REQUEST
from sqlalchemy import event, text
from sqlmodel import select


async def seed(db, kind):
    async with db.factory() as session:
        session.add(
            db.Knowledge(id=101, tenant_id=1, user_id=20, name="n20-170-one", type=3, state=1, auth_type="approval")
        )
        session.add(
            db.Knowledge(id=102, tenant_id=1, user_id=20, name="n20-170-two", type=3, state=1, auth_type="approval")
        )
        for resource_id, user_id in ((111, 20), (112, 21)):
            session.add(
                db.File(
                    id=resource_id,
                    tenant_id=1,
                    knowledge_id=101,
                    user_id=user_id,
                    file_name="n20-original-" + str(resource_id) + (".txt" if kind == "file" else ""),
                    file_type=1 if kind == "file" else 0,
                    file_level_path="",
                    file_source="upload",
                    status=1,
                )
            )
        await session.commit()


@asynccontextmanager
async def request_connection(db, connection_ids, label):
    async with db.engine.connect() as connection:
        connection_ids.add(int(await connection.scalar(text("SELECT CONNECTION_ID()"))))
        await connection.rollback()
        token = BOUND_CONNECTION.set(connection)
        request_token = BOUND_REQUEST.set(label)
        try:
            yield
        finally:
            BOUND_REQUEST.reset(request_token)
            BOUND_CONNECTION.reset(token)


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize("concurrent", [False, True], ids=["sequential-control", "concurrent-contract"])
async def test_real_service_name_competition(real_db, monkeypatch, kind, concurrent):
    from bisheng.common.errcode.knowledge_space import SpaceFileNameDuplicateError, SpaceFolderDuplicateError
    from bisheng.knowledge.domain.models.knowledge_space_file import SpaceFileDao

    db = real_db
    await seed(db, kind)
    counts = []
    timeline = []
    original_count = getattr(SpaceFileDao, "count_file_by_name" if kind == "file" else "count_folder_by_name")

    async def count_after_real_sql(*args, **kwargs):
        # Observe the real DAO result. No fake count, query rewrite or fake session.
        count = await original_count(*args, **kwargs)
        counts.append(int(count))
        timeline.append("count")
        if concurrent:
            if len(counts) == 2:
                db.count_release.set()
            await asyncio.wait_for(db.count_release.wait(), 5)
        return count

    monkeypatch.setattr(
        SpaceFileDao, "count_file_by_name" if kind == "file" else "count_folder_by_name", count_after_real_sql
    )
    from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao

    actual_update = KnowledgeFileDao.async_update

    async def update_after_real_sql(row):
        timeline.append("update")
        return await actual_update(row)

    monkeypatch.setattr(KnowledgeFileDao, "async_update", update_after_real_sql)
    connection_ids = set()
    requests_ready = asyncio.Barrier(2)
    target = "n20-target.txt" if kind == "file" else "n20-target.folder"

    async def request(resource_id, user_id):
        service = db.Service(None, SimpleNamespace(user_id=user_id, tenant_id=1, user_name="synthetic"))

        async def authorize(resource_type, actual_id, action):
            assert (actual_id, user_id) in ((111, 20), (112, 21))
            assert action == "rename"

        # FGA is an external boundary; the real Service, DAO, DB and Repository are intact.
        monkeypatch.setattr(service, "_require_action", authorize)
        label = "request-a" if resource_id == 111 else "request-b"
        async with request_connection(db, connection_ids, label):
            if concurrent:
                await asyncio.wait_for(requests_ready.wait(), 5)
            return await getattr(service, "rename_" + kind)(resource_id, target)

    duplicate_type = SpaceFileNameDuplicateError if kind == "file" else SpaceFolderDuplicateError
    if concurrent:
        results = await asyncio.wait_for(asyncio.gather(request(111, 20), request(112, 21), return_exceptions=True), 15)
        unexpected = [
            value for value in results if isinstance(value, BaseException) and not isinstance(value, duplicate_type)
        ]
        assert not unexpected, "unexpected exception; not a valid behavior RED"
        assert all(isinstance(value, (db.File, duplicate_type)) for value in results), "unexpected service result"
        assert len(connection_ids) == 2, "two real physical MySQL connections required"
    else:
        winner = await request(111, 20)
        with pytest.raises(duplicate_type) as loser:
            await request(112, 21)
        results = [winner, loser.value]
    async with db.factory() as session:
        rows = list((await session.exec(select(db.File).where(db.File.knowledge_id == 101))).all())
    assert {row.id for row in rows} == {111, 112}
    successes = [index for index, value in enumerate(results) if isinstance(value, db.File)]
    duplicates = [index for index, value in enumerate(results) if isinstance(value, duplicate_type)]
    matches = [row for row in rows if row.file_name == target]
    diagnostic = {
        "event": "rename_behavior",
        "kind": kind,
        "concurrent": concurrent,
        "real_service_import": True,
        "real_mysql": True,
        "auth_type": "approval",
        "count_sql_diagnostic_only": sum(item["count_query"] for item in db.statements),
        "count_values_diagnostic_only": counts,
        "old_dao_events_diagnostic_only": timeline,
        "two_physical_connections": len(connection_ids) == 2,
        "target_count": len(matches),
        "success_count": len(successes),
        "duplicate_count": len(duplicates),
        "both_original_ids_preserved": True,
        "sql_session_trace": db.trace,
    }
    db.evidence(diagnostic)
    print(json.dumps({key: value for key, value in diagnostic.items() if key != "sql_session_trace"}))

    # Frozen behavior contract: these assertions must not change for a production fix.
    assert len(matches) == 1, "N20 behavior RED: shared service left more than one target name"
    assert len(successes) == 1 and len(duplicates) == 1, "exactly one winner and one existing Duplicate required"
    original_ids = (111, 112)
    winner_id, loser_id = original_ids[successes[0]], original_ids[duplicates[0]]
    assert matches[0].id == winner_id and results[successes[0]].id == winner_id
    expected_loser_name = "n20-original-" + str(loser_id) + (".txt" if kind == "file" else "")
    assert next(row for row in rows if row.id == loser_id).file_name == expected_loser_name
    if concurrent:
        assert_atomic_rename_evidence(db.trace, "request-a" if winner_id == 111 else "request-b")


def assert_atomic_rename_evidence(trace, winner_label):
    # Independent implementation evidence: actual space locks and one transaction for lock/update/commit.
    locks = [(index, item) for index, item in enumerate(trace) if item["event"] == "space_for_update"]
    assert {item["request"] for _, item in locks} == {"request-a", "request-b"}, (
        "both requests need real space FOR UPDATE"
    )
    assert len(locks) >= 2
    assert all(item["expected_fixture_space"] for _, item in locks), "both actors must lock fixture space 101"
    updates = [(index, item) for index, item in enumerate(trace) if item["event"] == "rename_update"]
    assert len(updates) == 1 and updates[0][1]["request"] == winner_label, "only the winner may execute rename UPDATE"
    update_index, update = updates[0]
    assert all(update[key] is not None for key in ("session", "transaction", "connection")), (
        "real Session/transaction trace required"
    )

    def same_uow(item):
        return all(item[key] == update[key] for key in ("request", "session", "transaction", "connection"))

    assert any(index < update_index and same_uow(item) for index, item in locks), (
        "space lock and UPDATE must share the same Session/transaction"
    )
    commits = [
        (index, item) for index, item in enumerate(trace) if item["event"] == "session_after_commit" and same_uow(item)
    ]
    assert any(index > update_index for index, _ in commits), (
        "actual Session after_commit must follow the same-transaction UPDATE"
    )


@pytest.mark.parametrize("release", ["commit", "rollback"])
async def test_real_repository_space_row_lock(real_db, release):
    db = real_db
    await seed(db, "folder")
    attempted = asyncio.Event()
    connection_ids = set()
    for_update_count = 0

    def observe(connection, cursor, statement, parameters, context, executemany):
        nonlocal for_update_count
        if "for update" in statement.lower():
            for_update_count += 1
            if for_update_count >= 3:
                attempted.set()

    event.listen(db.engine.sync_engine, "before_cursor_execute", observe)
    async with db.factory() as first:
        await first.begin()
        a = int((await first.exec(text("SELECT CONNECTION_ID()"))).scalar())
        connection_ids.add(a)
        assert await db.Repository(first).lock_space(tenant_id=1, space_id=101) is not None
        # Positive control: the other space isn't blocked by the held row lock.
        async with db.factory() as other:
            await other.begin()
            assert await asyncio.wait_for(db.Repository(other).lock_space(tenant_id=1, space_id=102), 2) is not None
            await other.rollback()

        async def contender():
            async with db.factory() as second:
                await second.begin()
                connection_ids.add(int((await second.exec(text("SELECT CONNECTION_ID()"))).scalar()))
                value = await db.Repository(second).lock_space(tenant_id=1, space_id=101)
                await second.rollback()
                return value is not None

        task = asyncio.create_task(contender())
        try:
            await asyncio.wait_for(attempted.wait(), 3)
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(task), 0.35)
            assert len(connection_ids) == 2
            await getattr(first, release)()
            assert await asyncio.wait_for(task, 3)
        finally:
            await first.rollback()
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
    event.remove(db.engine.sync_engine, "before_cursor_execute", observe)
    evidence = {
        "event": "repository_row_lock",
        "real_repository_import": True,
        "real_mysql": True,
        "two_physical_connections": True,
        "same_space_waited": True,
        "different_space_completed": True,
        "release": release,
        "released_then_completed": True,
    }
    db.evidence(evidence)
    print(json.dumps(evidence))
