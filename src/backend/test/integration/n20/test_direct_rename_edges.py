"""Direct rename edges on the owned real DB; frozen competition tests stay intact."""

import asyncio
import os
from datetime import datetime
from types import SimpleNamespace

import pytest

if os.environ.get("BISHENG_RUN_N20_DB_TESTS") != "1":
    pytest.skip("N20 real DB tests require explicit opt-in", allow_module_level=True)

from conftest import BOUND_REQUEST
from sqlmodel import select
from test_real_mysql_rename import seed


async def load(db, resource_id=111):
    async with db.factory() as session:
        return (await session.exec(select(db.File).where(db.File.id == resource_id))).one()


async def prepare(db, monkeypatch, kind):
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao

    await seed(db, kind)
    service = db.Service(None, SimpleNamespace(user_id=20, tenant_id=1, user_name="synthetic"))

    async def authorize(resource_type, resource_id, action):
        assert (resource_type, resource_id, action) == (
            "folder" if kind == "folder" else "knowledge_file",
            111,
            "rename",
        )

    async def timestamp(*args, **kwargs):
        return None

    monkeypatch.setattr(service, "_require_action", authorize)
    monkeypatch.setattr(service, "update_folder_update_time", timestamp)
    monkeypatch.setattr(KnowledgeDao, "async_update_knowledge_update_time_by_id", timestamp)
    return service


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize("variant", ["normal", "noop", "no_suffix", "web", "legacy_long", "tenant_context_none"])
async def test_direct_success_preserves_fields(real_db, monkeypatch, kind, variant):
    from bisheng.core.context.tenant import current_tenant_id

    db = real_db
    service = await prepare(db, monkeypatch, kind)
    name = "n20-next.txt" if kind == "file" else "n20-next"
    async with db.factory() as session:
        row = (await session.exec(select(db.File).where(db.File.id == 111))).one()
        row.remark = "preserved"
        row.user_metadata = {"synthetic": "preserved"}
        if variant == "noop":
            name = row.file_name
        elif variant == "no_suffix":
            row.file_name = "n20-original"
            name = "n20-extensionless"
        elif variant == "web":
            row.file_source = "web_link"
            name = " n20:new title "
        elif variant == "legacy_long":
            name = "n" * 200 + (".txt" if kind == "file" else "")
        session.add(row)
        await session.commit()
    token = current_tenant_id.set(None) if variant == "tenant_context_none" else None
    try:
        result = await getattr(service, "rename_" + kind)(111, name)
    finally:
        if token is not None:
            current_tenant_id.reset(token)
    expected = service._normalize_web_link_display_name(name) if kind == "file" and variant == "web" else name
    assert result.file_name == (await load(db)).file_name == expected
    assert result.id == 111 and result.remark == "preserved"
    assert result.user_metadata["synthetic"] == "preserved"
    if kind == "file" and variant == "web":
        assert result.user_metadata["web_title"] == expected
    else:
        assert "web_title" not in result.user_metadata


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize(
    "variant", ["visible_same", "other_parent", "other_space", "other_kind", "hidden", "null_root"]
)
async def test_legacy_name_scope(real_db, monkeypatch, kind, variant):
    from bisheng.common.errcode.knowledge_space import SpaceFileNameDuplicateError, SpaceFolderDuplicateError
    from bisheng.knowledge.domain.models.knowledge_space_recycle import (
        KnowledgeSpaceRecycleEntry as Entry,
    )
    from bisheng.knowledge.domain.models.knowledge_space_recycle import (
        KnowledgeSpaceRecycleMember as Member,
    )

    db = real_db
    service = await prepare(db, monkeypatch, kind)
    target = "n20-target.txt" if kind == "file" else "n20-target"
    async with db.factory() as session:
        row = (await session.exec(select(db.File).where(db.File.id == 112))).one()
        row.file_name = target
        if variant == "other_parent":
            row.file_level_path = "/999"
        elif variant == "other_space":
            row.knowledge_id = 102
        elif variant == "other_kind":
            row.file_type = 0 if kind == "file" else 1
        elif variant == "null_root":
            row.file_level_path = None
        elif variant == "hidden":
            session.add(
                Entry(
                    id=901,
                    tenant_id=1,
                    space_id=101,
                    resource_id=112,
                    file_type=row.file_type,
                    file_name=target,
                    deleter_id=20,
                    operation_key="n20-hidden",
                    state="trashed",
                    created_at=datetime(2026, 1, 1),
                )
            )
            session.add(Member(tenant_id=1, resource_id=112, space_id=101, entry_id=901, file_type=row.file_type))
        session.add(row)
        await session.commit()
    conflict = variant in {"visible_same", "null_root"} or (kind == "file" and variant in {"hidden", "other_parent"})
    if conflict:
        with pytest.raises(SpaceFileNameDuplicateError if kind == "file" else SpaceFolderDuplicateError):
            await getattr(service, "rename_" + kind)(111, target)
        assert (await load(db)).file_name.startswith("n20-original")
    else:
        assert (await getattr(service, "rename_" + kind)(111, target)).file_name == target


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize(
    "variant",
    ["missing", "wrong_kind", "permission", "stale_missing", "stale_kind", "stale_space", "missing_space", "tenant"],
)
async def test_direct_rejects_without_rename(real_db, monkeypatch, kind, variant):
    from bisheng.common.errcode.knowledge_space import (
        SpaceFileNotFoundError,
        SpaceFolderNotFoundError,
        SpaceNotFoundError,
    )

    db = real_db
    service = await prepare(db, monkeypatch, kind)
    not_found = SpaceFolderNotFoundError if kind == "folder" else SpaceFileNotFoundError
    expected = not_found
    target = "n20-next.txt" if kind == "file" else "n20-next"

    async def change():
        async with db.factory() as session:
            row = (await session.exec(select(db.File).where(db.File.id == 111))).one()
            if variant in {"missing", "stale_missing"}:
                await session.delete(row)
            elif variant in {"wrong_kind", "stale_kind"}:
                row.file_type = 0 if kind == "file" else 1
            elif variant == "stale_space":
                row.knowledge_id = 102
            elif variant == "tenant":
                row.tenant_id = 2
            elif variant == "missing_space":
                space = (await session.exec(select(db.Knowledge).where(db.Knowledge.id == 101))).one()
                await session.delete(space)
            await session.commit()

    if variant.startswith("stale_"):

        async def authorize(*args):
            await change()

        monkeypatch.setattr(service, "_require_action", authorize)
    elif variant == "permission":
        expected = PermissionError

        async def denied(*args):
            raise PermissionError("synthetic-denied")

        monkeypatch.setattr(service, "_require_action", denied)
    else:
        await change()
    if variant == "missing_space":
        expected = SpaceNotFoundError
    with pytest.raises(expected):
        await getattr(service, "rename_" + kind)(111, target)
    async with db.factory() as session:
        rows = (await session.exec(select(db.File).where(db.File.file_name == target))).all()
        assert not rows


async def test_file_suffix_failure_rolls_back(real_db, monkeypatch):
    from bisheng.common.errcode.knowledge_space import SpaceFileExtensionError

    db = real_db
    service = await prepare(db, monkeypatch, "file")
    with pytest.raises(SpaceFileExtensionError):
        await service.rename_file(111, "n20-next.pdf")
    assert (await load(db)).file_name == "n20-original-111.txt"


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize("failure", ["error", "cancel"])
async def test_flush_failure_rolls_back_and_releases_space(real_db, monkeypatch, kind, failure):
    db = real_db
    service = await prepare(db, monkeypatch, kind)
    actual = db.Repository.apply_direct_rename
    expected = RuntimeError if failure == "error" else asyncio.CancelledError

    async def fail_after_flush(repository, **kwargs):
        await actual(repository, **kwargs)
        raise expected("synthetic-stop")

    monkeypatch.setattr(db.Repository, "apply_direct_rename", fail_after_flush)
    with pytest.raises(expected):
        await getattr(service, "rename_" + kind)(111, "n20-next.txt" if kind == "file" else "n20-next")
    assert (await load(db)).file_name.startswith("n20-original")
    async with db.factory() as session:
        assert await asyncio.wait_for(db.Repository(session).lock_space(tenant_id=1, space_id=101), 2)
        await session.rollback()


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize("fail_after_commit", [False, True])
async def test_sideeffects_follow_commit_and_lock_release(real_db, monkeypatch, kind, fail_after_commit):
    from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
    from bisheng.worker.knowledge.rebuild_knowledge_worker import rebuild_knowledge_file_chunk

    db = real_db
    service = await prepare(db, monkeypatch, kind)
    target = "n20-next.txt" if kind == "file" else "n20-next"
    async with db.factory() as session:
        row = (await session.exec(select(db.File).where(db.File.id == 111))).one()
        row.status = 2
        session.add(row)
        await session.commit()
    effects = []

    def dispatched(**kwargs):
        assert any(item["event"] == "session_after_commit" for item in db.trace)
        assert kwargs == {"file_id": 111}
        effects.append("worker")

    async def timestamp(*args, **kwargs):
        assert any(item["event"] == "session_after_commit" for item in db.trace)
        assert (await load(db)).file_name == target
        # A different real connection can acquire the row lock in this callback.
        async with db.factory() as session:
            assert await asyncio.wait_for(db.Repository(session).lock_space(tenant_id=1, space_id=101), 2)
            await session.rollback()
        effects.append("timestamp")
        if fail_after_commit:
            raise RuntimeError("synthetic-postcommit")

    monkeypatch.setattr(rebuild_knowledge_file_chunk, "delay", dispatched)
    monkeypatch.setattr(service, "update_folder_update_time", timestamp)
    monkeypatch.setattr(KnowledgeDao, "async_update_knowledge_update_time_by_id", timestamp)
    token = BOUND_REQUEST.set("edge-request")
    try:
        if fail_after_commit:
            with pytest.raises(RuntimeError, match="synthetic-postcommit"):
                await getattr(service, "rename_" + kind)(111, target)
        else:
            await getattr(service, "rename_" + kind)(111, target)
    finally:
        BOUND_REQUEST.reset(token)
    assert (await load(db)).file_name == target
    assert effects == (["worker"] if kind == "file" else []) + ["timestamp"] * (
        1 if fail_after_commit or kind == "folder" else 2
    )


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize("holder", ["direct", "approval"])
async def test_direct_and_approval_primitives_share_space_without_nested_direct(real_db, monkeypatch, kind, holder):
    from sqlalchemy import event

    from bisheng.knowledge.domain.services.knowledge_space_mutation_executor import KnowledgeSpaceMutationExecutor

    db = real_db
    service = await prepare(db, monkeypatch, kind)
    entered = asyncio.Event()
    release = asyncio.Event()
    attempted = asyncio.Event()
    contender_label = "approval" if holder == "direct" else "direct"
    original_apply = db.Repository.apply_direct_rename
    original_direct = db.Service._rename_direct_resource

    async def guarded_direct(self, *args, **kwargs):
        assert BOUND_REQUEST.get() != "approval", "approval must not enter a second direct UoW"
        return await original_direct(self, *args, **kwargs)

    async def direct_apply(repository, **kwargs):
        result = await original_apply(repository, **kwargs)
        if holder == "direct":
            entered.set()
            await asyncio.wait_for(release.wait(), 5)
        return result

    monkeypatch.setattr(db.Service, "_rename_direct_resource", guarded_direct)
    monkeypatch.setattr(db.Repository, "apply_direct_rename", direct_apply)

    def observe(connection, cursor, statement, parameters, context, executemany):
        if BOUND_REQUEST.get() == contender_label and "for update" in statement.lower():
            attempted.set()

    async def direct():
        token = BOUND_REQUEST.set("direct")
        try:
            return await getattr(service, "rename_" + kind)(111, "n20-direct.txt" if kind == "file" else "n20-direct")
        finally:
            BOUND_REQUEST.reset(token)

    async def approval():
        token = BOUND_REQUEST.set("approval")
        try:
            # Actual executor preparation and repository cutover primitives,
            # retaining one caller-owned Session. This is not the external saga.
            executor = KnowledgeSpaceMutationExecutor(session_factory=db.factory)
            request = SimpleNamespace(
                action="rename",
                tenant_id=1,
                space_id=101,
                resource_id=112,
                resource_type="knowledge_file" if kind == "file" else "folder",
                file_name="n20-original-112.txt" if kind == "file" else "n20-original-112",
                action_snapshot={"new_name": "n20-approved.txt" if kind == "file" else "n20-approved"},
            )
            async with db.factory() as session:
                async with session.begin():
                    repository = db.Repository(session)
                    manifest = await executor._build_non_upload_manifest(
                        mutation_repository=repository, request=request
                    )
                    if holder == "approval":
                        entered.set()
                        await asyncio.wait_for(release.wait(), 5)
                    await repository.apply_rename_cutover(
                        tenant_id=1, manifest=manifest, updater_user_id=21, updater_user_name="synthetic"
                    )
        finally:
            BOUND_REQUEST.reset(token)

    event.listen(db.engine.sync_engine, "before_cursor_execute", observe)
    tasks = []
    try:
        tasks.append(asyncio.create_task(direct() if holder == "direct" else approval()))
        await asyncio.wait_for(entered.wait(), 5)
        tasks.append(asyncio.create_task(approval() if holder == "direct" else direct()))
        await asyncio.wait_for(attempted.wait(), 3)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(tasks[1]), 0.2)
        release.set()
        await asyncio.wait_for(asyncio.gather(*tasks), 5)
    finally:
        release.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        event.remove(db.engine.sync_engine, "before_cursor_execute", observe)
    assert (await load(db, 111)).file_name.startswith("n20-direct")
    assert (await load(db, 112)).file_name.startswith("n20-approved")
