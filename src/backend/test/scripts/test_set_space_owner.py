"""Owner handover tests with real SQL sessions and in-memory permission snapshots."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import Column, MetaData, Table
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.permission.domain.services.grant_source_service import (
    GrantModelSnapshot,
    GrantSnapshot,
    GrantSourceService,
)
from scripts import set_space_owner as script


@pytest.fixture
async def db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    metadata = MetaData()
    for model in (
        script.Knowledge,
        script.KnowledgeFile,
        script.SpaceChannelMember,
        script.User,
        script.UserTenant,
        script.recycle.Entry,
        script.recycle.Member,
    ):
        # Avoid dialect-specific server defaults in the SQLite fixture.
        Table(
            model.__tablename__,
            metadata,
            *(Column(c.name, c.type, primary_key=c.primary_key) for c in model.__table__.columns),
        )
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)

    @asynccontextmanager
    async def session():
        async with AsyncSession(engine, expire_on_commit=False) as s:
            yield s

    async with session() as s:
        s.add(script.Knowledge(id=10, tenant_id=1, name="space", user_id=1, type=script.KnowledgeTypeEnum.SPACE.value))
        for i in (11, 12):
            s.add(
                script.KnowledgeFile(
                    id=i,
                    tenant_id=1,
                    knowledge_id=10,
                    user_id=1,
                    user_name="old",
                    file_name="folder",
                    file_type=0,
                    status=2,
                )
            )
        for i in (1, 2, 3, 4):
            s.add(script.User(user_id=i, user_name=f"u{i}", external_id=f"{i:05d}", password="x", delete=int(i == 3)))
            s.add(script.UserTenant(user_id=i, tenant_id=2 if i == 4 else 1, is_active=1, status="active"))
        for i, role in [(1, script.UserRoleEnum.CREATOR), (2, script.UserRoleEnum.MEMBER)]:
            s.add(
                script.SpaceChannelMember(
                    business_type=script.BusinessTypeEnum.SPACE,
                    business_id="10",
                    user_id=i,
                    user_role=role,
                    status=script.MembershipStatusEnum.ACTIVE,
                )
            )
        await s.commit()

    monkeypatch.setattr(script, "get_async_db_session", session)
    monkeypatch.setattr(script.DepartmentKnowledgeSpaceDao, "aget_by_space_id", AsyncMock(return_value=None))
    sources = GrantSourceService()
    project = AsyncMock()
    runtime = SimpleNamespace(_sources=sources, _grants=SimpleNamespace(_project_changes=project))

    async def context(kind, row, user_id):
        target = SimpleNamespace(resource_type=kind, resource_id=str(row.id), tenant_id=1, resource_version=3)
        source = sources.canonicalize_source(
            source_id=1,
            subject_type="user",
            subject_id=str(getattr(row, "user_id", 1)),
            source_type="CREATOR",
            source_ref=f"{kind}:{row.id}",
            protected=True,
        )
        owner = GrantSnapshot(
            "grant", 1, kind, str(row.id), GrantModelSnapshot("owner", True, ("manage_permission",)), True, (source,)
        )
        return runtime, SimpleNamespace(target=target, grants=(owner,))

    monkeypatch.setattr(script, "_context", context)
    yield session, project
    await engine.dispose()


async def test_folder_preview_and_handover(db):
    session, project = db
    await script.transfer("folder", 11, "00002", apply=False)
    project.assert_not_awaited()
    async with session() as s:
        assert (await s.get(script.KnowledgeFile, 11)).user_id == 1
    await script.transfer("folder", 11, "00002", apply=True)
    async with session() as s:
        folder = await s.get(script.KnowledgeFile, 11)
        assert (folder.user_id, folder.user_name) == (2, "u2")
        assert (await s.get(script.KnowledgeFile, 12)).user_id == 1
        assert (await s.get(script.Knowledge, 10)).user_id == 1
    _, grants, deltas, _, _ = project.await_args.args
    assert [src.subject_id for src in grants[0].sources] == ["2"]
    assert {(d.action, d.user, d.relation) for d in deltas} == {
        ("WRITE", "user:2", "protected_assignee"),
        ("DELETE", "user:1", "protected_assignee"),
    }


async def test_space_rolls_back_then_promotes_existing_member(db):
    session, project = db
    project.side_effect = RuntimeError("offline")
    with pytest.raises(RuntimeError, match="offline"):
        await script.transfer("knowledge_space", 10, "00002", apply=True)
    async with session() as s:
        assert (await s.get(script.Knowledge, 10)).user_id == 1
        assert len((await s.exec(select(script.SpaceChannelMember))).all()) == 2
    project.side_effect = None
    await script.transfer("knowledge_space", 10, "00002", apply=True)
    async with session() as s:
        assert (await s.get(script.Knowledge, 10)).user_id == 2
        member = (await s.exec(select(script.SpaceChannelMember))).one()
        assert (member.user_id, member.user_role) == (2, script.UserRoleEnum.CREATOR)


@pytest.mark.parametrize("employee_no", ["00003", "00004", "00099", "2"])
async def test_reject_invalid_user(db, employee_no):
    with pytest.raises(script.InvalidTarget):
        await script.transfer("folder", 11, employee_no, apply=True)
    db[1].assert_not_awaited()


async def test_department_space_preserves_audit_creator(db, monkeypatch):
    session, project = db
    binding = SimpleNamespace(id=7, space_id=10, admin_user_id=1)
    script.DepartmentKnowledgeSpaceDao.aget_by_space_id.return_value = binding
    from bisheng.knowledge.domain.services.department_knowledge_space_service import DepartmentKnowledgeSpaceService

    swap = AsyncMock(return_value=True)
    assign = AsyncMock()
    clean = AsyncMock()
    monkeypatch.setattr(script.DepartmentKnowledgeSpaceDao, "areplace_admin", swap)
    monkeypatch.setattr(DepartmentKnowledgeSpaceService, "_materialize_space_admin", assign)
    monkeypatch.setattr(DepartmentKnowledgeSpaceService, "_cleanup_replaced_space_admins", clean)
    await script.transfer("knowledge_space", 10, "00002", apply=False)
    swap.assert_not_awaited()
    await script.transfer("knowledge_space", 10, "00002", apply=True)
    swap.assert_awaited_once_with(row_id=7, expected_admin_user_id=1, new_admin_user_id=2)
    assign.assert_awaited_once_with(space_id=10, user_id=2)
    clean.assert_awaited_once_with(space_id=10)
    project.assert_not_awaited()
    async with session() as s:
        assert (await s.get(script.Knowledge, 10)).user_id == 1


async def test_same_owner_does_not_duplicate_permissions(db):
    await script.transfer("knowledge_space", 10, "00001", apply=True)
    db[1].assert_not_awaited()


async def test_refuse_files_and_deleting_folders(db):
    session, project = db
    async with session() as s:
        (await s.get(script.KnowledgeFile, 11)).file_type = 1
        (await s.get(script.KnowledgeFile, 12)).status = script.FolderStatus.DELETING
        await s.commit()
    for resource_id in (11, 12):
        with pytest.raises(script.InvalidTarget):
            await script.transfer("folder", resource_id, "00002", apply=True)
    project.assert_not_awaited()


async def test_round_trip_uses_distinct_source_identities(db):
    runtime, context = await script._context("folder", SimpleNamespace(id=11), 2)
    seen = set()
    for user_id in (2, 1, 2):
        await script._project(runtime, context, user_id)
        context.grants = db[1].await_args.args[1]
        context.target.resource_version += 1
        _, owner = script._creator(context)
        assert owner.subject_id == str(user_id)
        assert owner.source_id not in seen
        seen.add(owner.source_id)
        await script._project(runtime, context, user_id)
        assert db[1].await_count == len(seen)


async def test_ambiguous_employee_number_is_rejected(db):
    session, project = db
    async with session() as s:
        (await s.get(script.User, 1)).external_id = "00002"
        await s.commit()
    with pytest.raises(script.InvalidTarget):
        await script.transfer("folder", 11, "00002", apply=True)
    project.assert_not_awaited()


def test_cli_preserves_employee_number(monkeypatch):
    run = AsyncMock(return_value=0)
    monkeypatch.setattr(script, "_run", run)
    monkeypatch.setattr("sys.argv", ["set_space_owner.py", "space", "10", "00002"])
    assert script.main() == 0
    assert run.await_args.args[0].employee_no == "00002"
    assert not run.await_args.args[0].apply


@pytest.mark.parametrize("kind", ["space", "folder"])
async def test_preview_requests_business_resource_adapters(monkeypatch, kind):
    @asynccontextmanager
    async def maintenance_runtime(*, with_resource_adapters=False):
        assert with_resource_adapters
        yield

    monkeypatch.setattr(script, "maintenance_runtime", maintenance_runtime)
    monkeypatch.setattr(script, "transfer", AsyncMock())
    args = SimpleNamespace(
        kind=kind, resource_id=11, employee_no="00007", apply=False, recursive=True, previous_owner_id=1
    )
    assert await script._run(args) == 0
    assert script.transfer.await_args.kwargs["recursive"]
    assert script.transfer.await_args.kwargs["previous_owner_id"] == 1


@pytest.fixture
async def tree(db, monkeypatch):
    session, project = db
    runtime, _ = await script._context("folder", SimpleNamespace(id=11), 2)
    modes = {}

    def register(kind, rid, parent, mode="INHERIT"):
        modes[1, kind, str(rid)] = SimpleNamespace(
            resource_type=kind,
            resource_id=str(rid),
            tenant_id=1,
            projection_state="CURRENT",
            mode=mode,
            version=3,
            parent_type="knowledge_space" if parent == 10 else "folder",
            parent_id=str(parent),
        )

    register("knowledge_space", 10, None, "CUSTOM")
    register("folder", 11, 10, "CUSTOM")
    register("folder", 12, 10)
    async with session() as s:
        for rid, path, owner, is_dir, mode in [
            (13, "/11", 1, True, "INHERIT"),
            (14, "/11/13", 1, False, "INHERIT"),
            (15, "/11", 1, True, "CUSTOM"),
            (16, "/11/15", 1, False, "INHERIT"),
            (17, "/11", 1, False, "CUSTOM"),
            (18, "/11", 5, False, "INHERIT"),
            (19, "/11", 5, True, "INHERIT"),
            (20, "/11/19", 1, False, "INHERIT"),
            (21, "/11", 1, True, "INHERIT"),
            (22, "/11", 1, False, "INHERIT"),
        ]:
            register("folder" if is_dir else "knowledge_file", rid, int(path.split("/")[-1]), mode)
            s.add(
                script.KnowledgeFile(
                    id=rid,
                    tenant_id=1,
                    knowledge_id=10,
                    user_id=owner,
                    user_name="old",
                    file_name=str(rid),
                    file_level_path=path,
                    file_type=0 if is_dir else 1,
                    status=8 if rid == 21 else 2,
                    file_size=123,
                    file_source="space_upload",
                )
            )
        s.add(script.recycle.Entry(id=1, tenant_id=1, space_id=10, resource_id=22, state="trashed"))
        s.add(script.recycle.Member(entry_id=1, tenant_id=1, space_id=10, resource_id=22, file_type=1))
        await s.commit()

    async def snapshots(keys):
        return {key: modes[key] for key in keys if key in modes}

    runtime.get_permission_snapshots = snapshots
    monkeypatch.setattr(script.recycle, "get_async_db_session", session)
    return session, project, modes


async def test_recursive_inherited_chain_only(tree, capsys):
    session, project, modes = tree
    del modes[1, "knowledge_file", "16"]  # Never inspect a custom subtree.
    await script.transfer("folder", 11, "00002", recursive=True, apply=False)
    assert "folders=1 files=2 bytes=246 space_quota_bytes=246" in capsys.readouterr().out
    project.assert_not_awaited()
    async with session() as s:
        assert (await s.get(script.KnowledgeFile, 14)).user_id == 1
    await script.transfer("folder", 11, "00002", recursive=True, apply=True)
    assert project.await_count == 4
    assert project.await_args.args[0].target.resource_id == "11"
    async with session() as s:
        for rid in range(11, 23):
            row = await s.get(script.KnowledgeFile, rid)
            if rid in (11, 13, 14, 20):
                assert (row.user_id, row.user_name) == (2, "u2")
            else:
                assert row.user_id == (5 if rid in (18, 19) else 1)


async def test_recursive_space_stops_at_custom_root(tree):
    session, project, _ = tree
    await script.transfer("knowledge_space", 10, "00002", recursive=True, apply=True)
    assert project.await_count == 2
    async with session() as s:
        assert (await s.get(script.KnowledgeFile, 11)).user_id == 1
        assert (await s.get(script.KnowledgeFile, 12)).user_id == 2


async def test_already_transferred_root_requires_explicit_previous_owner(tree):
    _, project, _ = tree
    await script.transfer("folder", 11, "00002", apply=True)
    with pytest.raises(script.InvalidTarget):
        await script.transfer("folder", 11, "00002", recursive=True, apply=True)
    for _ in range(2):
        await script.transfer("folder", 11, "00002", recursive=True, previous_owner_id=1, apply=True)
    assert project.await_count == 4


async def test_no_write_on_missing_mode_or_wrong_owner(tree):
    _, project, modes = tree
    with pytest.raises(script.InvalidTarget):
        await script.transfer("folder", 11, "00002", recursive=True, previous_owner_id=5, apply=True)
    del modes[1, "knowledge_file", "14"]
    with pytest.raises(script.InvalidTarget):
        await script.transfer("folder", 11, "00002", recursive=True, apply=True)
    project.assert_not_awaited()


async def test_retry_after_partial_failure(tree):
    session, project, _ = tree
    project.side_effect = [None, RuntimeError("offline")]
    with pytest.raises(RuntimeError, match="stopped"):
        await script.transfer("folder", 11, "00002", recursive=True, apply=True)
    async with session() as s:
        assert (await s.get(script.KnowledgeFile, 11)).user_id == 1
        assert (await s.get(script.KnowledgeFile, 20)).user_id == 2
    project.side_effect = None
    await script.transfer("folder", 11, "00002", recursive=True, apply=True)
    assert project.await_count == 5


async def test_stop_when_parent_switches_to_custom_during_apply(tree, monkeypatch):
    _, project, modes = tree
    original = script._child

    async def switch_parent(*args, apply):
        if apply:
            key = (1, "folder", "19")
            modes[key] = SimpleNamespace(**{**vars(modes[key]), "mode": "CUSTOM", "version": 4})
        await original(*args, apply=apply)

    monkeypatch.setattr(script, "_child", switch_parent)
    with pytest.raises(RuntimeError, match="stopped"):
        await script.transfer("folder", 11, "00002", recursive=True, apply=True)
    project.assert_not_awaited()
