"""F034 — KnowledgeSpaceService.move_items unit tests (same-space + cross-space).

Strategy: DB-backed (async_db_session) for the validation matrix + same-space
cascade + cross-space version-chain effects; the permission boundary
(``_get_effective_actions``), the cross-space migrate dispatch, and tag I/O
are patched. See features/v2.6.0/034-knowledge-space-file-move/design.md.
"""

from contextlib import asynccontextmanager
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

from bisheng.common.errcode.knowledge_space import (
    SpacePermissionDeniedError,
    SpaceTenantMismatchError,
)
from bisheng.knowledge.domain.models.knowledge import Knowledge
from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile, KnowledgeFileStatus
from bisheng.knowledge.domain.models.knowledge_space_recycle import KnowledgeSpaceRecycleEntry, KnowledgeSpaceRecycleMember
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

FILE = 1
DIR = 0

_SVC = "bisheng.knowledge.domain.services.knowledge_space_service"


@pytest_asyncio.fixture(autouse=True)
async def _wire_service_db(async_db_session):
    """Route the service's `async with get_async_db_session()` block to the test
    in-memory session, and stub the post-commit KnowledgeDao update (it opens its
    own session). See test_add_file_creates_document_v1 for the pattern.
    """

    @asynccontextmanager
    async def _ctx():
        yield async_db_session

    for model in (KnowledgeSpaceRecycleEntry, KnowledgeSpaceRecycleMember):
        await async_db_session.run_sync(lambda session: model.__table__.create(session.connection()))
    with (
        patch(f"{_SVC}.get_async_db_session", new=_ctx),
        patch(f"{_SVC}.KnowledgeDao.async_update_knowledge_update_time_by_id", new_callable=AsyncMock),
        patch("bisheng.knowledge.domain.repositories.knowledge_space_recycle_repository.get_async_db_session", new=_ctx),
    ):
        yield


# ── seeding helpers ────────────────────────────────────────────────────────


async def _seed_spaces(session):
    """Two spaces in tenant 1, one space in tenant 2 (for the tenant-mismatch case)."""
    session.add(Knowledge(id=1, name="A", type=3, user_id=1, tenant_id=1))
    session.add(Knowledge(id=2, name="B", type=3, user_id=1, tenant_id=1, model="m2"))
    session.add(Knowledge(id=9, name="OtherTenant", type=3, user_id=1, tenant_id=2))
    await session.commit()


async def _add(session, **kw):
    kw.setdefault("status", KnowledgeFileStatus.SUCCESS.value)
    kw.setdefault("user_id", 1)
    f = KnowledgeFile(**kw)
    session.add(f)
    await session.commit()
    await session.refresh(f)
    return f


def _svc():
    svc = KnowledgeSpaceService(request=MagicMock(), login_user=MagicMock(user_id=1, user_name="u1", tenant_id=1))
    # Grant everything by default; individual tests override.
    svc._get_effective_actions = AsyncMock(
        return_value={"move", "upload_file"}
    )
    svc._require_read_permission = AsyncMock(return_value=MagicMock(id=1, tenant_id=1))
    svc._replace_resource_parent_tuple = AsyncMock(return_value=None)
    svc._ensure_space_async_task_tenant_consistency = MagicMock(return_value=None)
    svc._dispatch_knowledge_chat_rehome = MagicMock(return_value=1)
    return svc


@pytest.mark.asyncio
async def test_cross_space_folder_move_keeps_recycled_children_in_their_space(async_db_session):
    await _seed_spaces(async_db_session)
    await _add(async_db_session, id=50, knowledge_id=1, tenant_id=1, file_name="Folder", file_type=DIR, file_level_path="")
    await _add(async_db_session, id=51, knowledge_id=1, tenant_id=1, file_name="File", file_type=FILE, file_level_path="/50")
    async_db_session.add(KnowledgeSpaceRecycleEntry(
        id=1, tenant_id=1, space_id=1, resource_id=51, file_type=FILE, file_name="File", deleter_id=8,
        operation_key="trash:51", state="trashed", created_at=datetime(2026, 1, 1),
    ))
    async_db_session.add(KnowledgeSpaceRecycleMember(tenant_id=1, resource_id=51, space_id=1, entry_id=1, file_type=FILE))
    await async_db_session.commit()

    result = await _svc().move_items(1, [{"id": 50, "type": "folder"}], target_space_id=2)
    assert not result["moved"]
    assert result["invalid"][0]["reason"] == "recycle_conflict"
    assert (await async_db_session.get(KnowledgeFile, 51)).knowledge_id == 1


# ── same-space: happy path + cascade ───────────────────────────────────────


@pytest.mark.asyncio
async def test_same_space_move_file_updates_path_and_parent_tuple(async_db_session):
    await _seed_spaces(async_db_session)
    await _add(async_db_session, id=10, knowledge_id=1, file_name="dst", file_type=DIR, level=0, file_level_path="")
    await _add(async_db_session, id=20, knowledge_id=1, file_name="a.pdf", file_type=FILE, level=0, file_level_path="")

    svc = _svc()
    res = await svc.move_items(1, [{"id": 20, "type": "file"}], target_space_id=1, target_folder_id=10)

    assert [m["id"] for m in res["moved"]] == [20]
    assert res["moved"][0]["cross_space"] is False
    fresh = await async_db_session.get(KnowledgeFile, 20)
    assert fresh.file_level_path == "/10"
    assert fresh.level == 1
    assert fresh.knowledge_id == 1  # same space
    svc._replace_resource_parent_tuple.assert_awaited()
    svc._dispatch_knowledge_chat_rehome.assert_not_called()


@pytest.mark.asyncio
async def test_same_space_move_folder_cascades_subtree(async_db_session):
    await _seed_spaces(async_db_session)
    # dst (id=10) at root; src folder (id=30) at root with child file (id=31) and sub-folder (id=32)
    await _add(async_db_session, id=10, knowledge_id=1, file_name="dst", file_type=DIR, level=0, file_level_path="")
    await _add(async_db_session, id=30, knowledge_id=1, file_name="src", file_type=DIR, level=0, file_level_path="")
    await _add(
        async_db_session, id=31, knowledge_id=1, file_name="c.pdf", file_type=FILE, level=1, file_level_path="/30"
    )
    await _add(async_db_session, id=32, knowledge_id=1, file_name="sub", file_type=DIR, level=1, file_level_path="/30")

    svc = _svc()
    res = await svc.move_items(1, [{"id": 30, "type": "folder"}], target_space_id=1, target_folder_id=10)

    assert [m["id"] for m in res["moved"]] == [30]
    src = await async_db_session.get(KnowledgeFile, 30)
    child = await async_db_session.get(KnowledgeFile, 31)
    sub = await async_db_session.get(KnowledgeFile, 32)
    assert src.file_level_path == "/10" and src.level == 1
    assert child.file_level_path == "/10/30" and child.level == 2
    assert sub.file_level_path == "/10/30" and sub.level == 2


# ── validation matrix ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_invalid_reasons_into_self_subtree_current_parent(async_db_session):
    await _seed_spaces(async_db_session)
    # src folder 30 at root; sub-folder 32 under 30
    await _add(async_db_session, id=30, knowledge_id=1, file_name="src", file_type=DIR, level=0, file_level_path="")
    await _add(async_db_session, id=32, knowledge_id=1, file_name="sub", file_type=DIR, level=1, file_level_path="/30")

    svc = _svc()
    # into_self: move 30 into 30
    r1 = await svc.move_items(1, [{"id": 30, "type": "folder"}], target_space_id=1, target_folder_id=30)
    assert r1["invalid"][0]["reason"] == "into_self"
    # into_subtree: move 30 into its child 32
    r2 = await svc.move_items(1, [{"id": 30, "type": "folder"}], target_space_id=1, target_folder_id=32)
    assert r2["invalid"][0]["reason"] == "into_subtree"
    # into_current_parent: move 30 (already at root) to root
    r3 = await svc.move_items(1, [{"id": 30, "type": "folder"}], target_space_id=1, target_folder_id=None)
    assert r3["invalid"][0]["reason"] == "into_current_parent"


@pytest.mark.asyncio
async def test_invalid_depth_exceeded_empty_folder(async_db_session):
    """Depth counts FOLDER layers (UI 第1层 = level 0 ⇒ deepest folder level 9):
    even an EMPTY folder moved into a deepest-level folder must be rejected.
    """
    await _seed_spaces(async_db_session)
    # target folder at level 9 = 第10层 (deepest allowed); a folder moved under it → level 10
    await _add(
        async_db_session,
        id=40,
        knowledge_id=1,
        file_name="deep",
        file_type=DIR,
        level=9,
        file_level_path="/1/2/3/4/5/6/7/8/9",
    )
    await _add(async_db_session, id=41, knowledge_id=1, file_name="mv", file_type=DIR, level=0, file_level_path="")

    svc = _svc()
    res = await svc.move_items(1, [{"id": 41, "type": "folder"}], target_space_id=1, target_folder_id=40)
    assert res["invalid"][0]["reason"] == "depth_exceeded"


@pytest.mark.asyncio
async def test_file_into_deepest_folder_allowed(async_db_session):
    """Files don't count as a layer: moving a FILE into a 第10层 (level 9)
    folder is allowed even though the file lands at level 10.
    """
    await _seed_spaces(async_db_session)
    await _add(
        async_db_session,
        id=40,
        knowledge_id=1,
        file_name="deep",
        file_type=DIR,
        level=9,
        file_level_path="/1/2/3/4/5/6/7/8/9",
    )
    await _add(async_db_session, id=42, knowledge_id=1, file_name="f.pdf", file_type=FILE, level=0, file_level_path="")

    svc = _svc()
    res = await svc.move_items(1, [{"id": 42, "type": "file"}], target_space_id=1, target_folder_id=40)
    assert res["invalid"] == []
    assert res["moved"][0]["id"] == 42


@pytest.mark.asyncio
async def test_depth_ignores_files_in_subtree(async_db_session):
    """A folder whose deepest node is a FILE is limited by its folders only:
    moving it so its deepest folder lands exactly at level 9 is allowed,
    even though the file inside lands at level 10.
    """
    await _seed_spaces(async_db_session)
    # target at level 8 = 第9层
    await _add(
        async_db_session,
        id=40,
        knowledge_id=1,
        file_name="deep",
        file_type=DIR,
        level=8,
        file_level_path="/1/2/3/4/5/6/7/8",
    )
    await _add(async_db_session, id=41, knowledge_id=1, file_name="mv", file_type=DIR, level=0, file_level_path="")
    await _add(
        async_db_session, id=43, knowledge_id=1, file_name="in.pdf", file_type=FILE, level=1, file_level_path="/41"
    )

    svc = _svc()
    res = await svc.move_items(1, [{"id": 41, "type": "folder"}], target_space_id=1, target_folder_id=40)
    assert res["invalid"] == []
    assert {m["id"] for m in res["moved"]} == {41}


@pytest.mark.asyncio
async def test_invalid_name_conflict_folder_same_dir(async_db_session):
    await _seed_spaces(async_db_session)
    # dst folder 10 already contains a folder named "dup"; moving another "dup" into it → conflict
    await _add(async_db_session, id=10, knowledge_id=1, file_name="dst", file_type=DIR, level=0, file_level_path="")
    await _add(async_db_session, id=11, knowledge_id=1, file_name="dup", file_type=DIR, level=1, file_level_path="/10")
    await _add(async_db_session, id=12, knowledge_id=1, file_name="dup", file_type=DIR, level=0, file_level_path="")

    svc = _svc()
    res = await svc.move_items(1, [{"id": 12, "type": "folder"}], target_space_id=1, target_folder_id=10)
    assert res["invalid"][0]["reason"] == "name_conflict"


@pytest.mark.asyncio
async def test_cross_space_folder_name_conflict_rejected(async_db_session):
    """AC-12 (2026-06-11): cross-space FOLDER move also checks same-level folder
    name conflict in the TARGET space."""
    await _seed_spaces(async_db_session)
    # target space 2: folder "dst"(200) already contains folder "dup"(201)
    await _add(async_db_session, id=200, knowledge_id=2, file_name="dst", file_type=DIR, level=0, file_level_path="")
    await _add(
        async_db_session, id=201, knowledge_id=2, file_name="dup", file_type=DIR, level=1, file_level_path="/200"
    )
    # source space 1: folder "dup"(202) being moved into space-2 folder 200
    await _add(async_db_session, id=202, knowledge_id=1, file_name="dup", file_type=DIR, level=0, file_level_path="")

    svc = _svc()
    res = await svc.move_items(1, [{"id": 202, "type": "folder"}], target_space_id=2, target_folder_id=200)
    assert res["invalid"][0]["reason"] == "name_conflict"
    assert res["moved"] == []


@pytest.mark.asyncio
async def test_cross_space_file_name_conflict_allowed(async_db_session, monkeypatch):
    """AC-12 (2026-06-11): FILES are never name-checked on move — a same-named
    file in the target space does NOT block a cross-space file move."""
    await _seed_spaces(async_db_session)
    # target space 2 root already has a file "f.pdf"(300)
    await _add(async_db_session, id=300, knowledge_id=2, file_name="f.pdf", file_type=FILE, level=0, file_level_path="")
    # source space 1 has same-named file "f.pdf"(301)
    await _add(async_db_session, id=301, knowledge_id=1, file_name="f.pdf", file_type=FILE, level=0, file_level_path="")
    doc = KnowledgeDocument(knowledge_id=1, file_level_path="")
    async_db_session.add(doc)
    await async_db_session.commit()
    await async_db_session.refresh(doc)
    async_db_session.add(
        KnowledgeDocumentVersion(document_id=doc.id, knowledge_file_id=301, version_no=1, is_primary=True)
    )
    await async_db_session.commit()

    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.TagDao.aupdate_resource_tags",
        AsyncMock(),
    )
    svc = _svc()
    svc._dispatch_cross_space_migration = AsyncMock(return_value=None)
    res = await svc.move_items(1, [{"id": 301, "type": "file"}], target_space_id=2, target_folder_id=None)

    assert res["invalid"] == []
    assert res["moved"][0]["id"] == 301 and res["moved"][0]["cross_space"] is True
    svc._dispatch_knowledge_chat_rehome.assert_called_once_with(
        source_space_id=1,
        resources=[("knowledge_file", 301)],
        reason="cross_space_move",
    )


@pytest.mark.asyncio
async def test_no_permission_blocks_item(async_db_session):
    await _seed_spaces(async_db_session)
    await _add(async_db_session, id=10, knowledge_id=1, file_name="dst", file_type=DIR, level=0, file_level_path="")
    await _add(async_db_session, id=20, knowledge_id=1, file_name="a.pdf", file_type=FILE, level=0, file_level_path="")

    svc = _svc()
    # upload_file present so the target check (#5) passes; no move_file on the
    # item → it's rejected with no_permission by the per-item gate.
    svc._get_effective_actions = AsyncMock(return_value={"upload_file"})
    res = await svc.move_items(1, [{"id": 20, "type": "file"}], target_space_id=1, target_folder_id=10)
    assert res["moved"] == []
    assert res["invalid"][0]["reason"] == "no_permission"


@pytest.mark.asyncio
async def test_skip_invalid_two_step(async_db_session):
    await _seed_spaces(async_db_session)
    await _add(async_db_session, id=10, knowledge_id=1, file_name="dst", file_type=DIR, level=0, file_level_path="")
    await _add(async_db_session, id=20, knowledge_id=1, file_name="a.pdf", file_type=FILE, level=0, file_level_path="")
    # 30 = folder moved into itself → invalid
    await _add(async_db_session, id=30, knowledge_id=1, file_name="src", file_type=DIR, level=0, file_level_path="")

    svc = _svc()
    # skip_invalid=False + has invalid (30 into itself) → nothing committed
    r1 = await svc.move_items(
        1,
        [{"id": 20, "type": "file"}, {"id": 30, "type": "folder"}],
        target_space_id=1,
        target_folder_id=30,
        skip_invalid=False,
    )
    assert r1["moved"] == [] and r1["invalid"]
    f20 = await async_db_session.get(KnowledgeFile, 20)
    assert f20.file_level_path == ""  # untouched

    # skip_invalid=True → move the valid ones (20 into 10), report invalid (30)
    svc2 = _svc()
    r2 = await svc2.move_items(
        1,
        [{"id": 20, "type": "file"}, {"id": 30, "type": "folder"}],
        target_space_id=10 and 1,  # space 1
        target_folder_id=30,
        skip_invalid=True,
    )
    assert any(m["id"] == 20 for m in r2["moved"])
    assert any(iv["id"] == 30 for iv in r2["invalid"])


# ── cross-space ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_cross_space_moves_version_chain_clears_tags_sets_rebuilding(async_db_session, monkeypatch):
    await _seed_spaces(async_db_session)
    # version chain in space 1: primary file 100 + history file 101 under one document
    await _add(
        async_db_session, id=100, knowledge_id=1, file_name="v2.pdf", file_type=FILE, level=0, file_level_path=""
    )
    await _add(
        async_db_session, id=101, knowledge_id=1, file_name="v1.pdf", file_type=FILE, level=0, file_level_path=""
    )
    doc = KnowledgeDocument(knowledge_id=1, file_level_path="")
    async_db_session.add(doc)
    await async_db_session.commit()
    await async_db_session.refresh(doc)
    async_db_session.add_all(
        [
            KnowledgeDocumentVersion(document_id=doc.id, knowledge_file_id=100, version_no=2, is_primary=True),
            KnowledgeDocumentVersion(document_id=doc.id, knowledge_file_id=101, version_no=1, is_primary=False),
        ]
    )
    await async_db_session.commit()

    cleared_tags, dispatched = [], []
    monkeypatch.setattr(
        "bisheng.knowledge.domain.services.knowledge_space_service.TagDao.aupdate_resource_tags",
        AsyncMock(side_effect=lambda *a, **k: cleared_tags.append(a)),
    )

    svc = _svc()
    # move_items reads the version chain directly via the (patched) session.
    svc._dispatch_cross_space_migration = AsyncMock(
        side_effect=lambda fid, source_space_id=None: dispatched.append((fid, source_space_id))
    )

    res = await svc.move_items(1, [{"id": 100, "type": "file"}], target_space_id=2, target_folder_id=None)

    assert res["moved"][0]["cross_space"] is True
    # both primary + history moved to space 2
    f100 = await async_db_session.get(KnowledgeFile, 100)
    f101 = await async_db_session.get(KnowledgeFile, 101)
    assert f100.knowledge_id == 2 and f101.knowledge_id == 2
    assert f100.status == KnowledgeFileStatus.REBUILDING.value
    # document anchor moved too
    fresh_doc = await async_db_session.get(KnowledgeDocument, doc.id)
    assert fresh_doc.knowledge_id == 2
    # tags cleared + migration dispatched for both files (source = old space 1)
    assert {a[1] for a in cleared_tags} == {"100", "101"}
    assert {fid for fid, _ in dispatched} == {100, 101}
    assert all(src == 1 for _, src in dispatched)
    # F068 intentionally freezes only direct move rows. Version-chain sibling
    # 101 moves with the document but is outside the online session flow set.
    svc._dispatch_knowledge_chat_rehome.assert_called_once_with(
        source_space_id=1,
        resources=[("knowledge_file", 100)],
        reason="cross_space_move",
    )


@pytest.mark.asyncio
async def test_cross_space_cross_tenant_rejected(async_db_session):
    await _seed_spaces(async_db_session)
    await _add(async_db_session, id=20, knowledge_id=1, file_name="a.pdf", file_type=FILE, level=0, file_level_path="")
    svc = _svc()
    with pytest.raises(SpaceTenantMismatchError):
        await svc.move_items(1, [{"id": 20, "type": "file"}], target_space_id=9, target_folder_id=None)


@pytest.mark.asyncio
async def test_cross_space_folder_name_conflict_at_target_root_null_path(async_db_session):
    """#2 fix: a same-name folder at the TARGET space root must be detected even
    when its file_level_path is NULL (historical rows), not "". Without root-path
    normalisation NULL == "" is false in SQL and the dup check silently passes."""
    await _seed_spaces(async_db_session)
    await _add(async_db_session, id=210, knowledge_id=2, file_name="dup", file_type=DIR, level=0, file_level_path=None)
    await _add(async_db_session, id=211, knowledge_id=1, file_name="dup", file_type=DIR, level=0, file_level_path="")

    svc = _svc()
    res = await svc.move_items(1, [{"id": 211, "type": "folder"}], target_space_id=2, target_folder_id=None)
    assert res["invalid"][0]["reason"] == "name_conflict"
    assert res["moved"] == []


@pytest.mark.asyncio
async def test_move_rejected_without_upload_file_on_target(async_db_session):
    """#5 (decision-8 reversal): moving into a target the user has no upload_file
    on is rejected server-side. The target check runs before per-item checks, so
    a missing upload_file raises outright."""
    await _seed_spaces(async_db_session)
    await _add(async_db_session, id=10, knowledge_id=1, file_name="dst", file_type=DIR, level=0, file_level_path="")
    await _add(async_db_session, id=20, knowledge_id=1, file_name="a.pdf", file_type=FILE, level=0, file_level_path="")

    svc = _svc()
    svc._get_effective_actions = AsyncMock(return_value={"move"})
    with pytest.raises(SpacePermissionDeniedError):
        await svc.move_items(1, [{"id": 20, "type": "file"}], target_space_id=1, target_folder_id=10)
