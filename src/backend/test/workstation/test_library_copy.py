from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.models.approval_request import ApprovalRequest
from bisheng.dsh.domain.models.work_files import WorkFile, WorkTask, WorkVersion
from bisheng.dsh.domain.repositories.work_files import WorkFiles
from bisheng.dsh.domain.services.work_files import clean_tenant
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryHidden
from bisheng.workstation.domain.services import library_copy as copies


@pytest.fixture
async def env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE tenant (id INTEGER PRIMARY KEY)"))
        await conn.execute(text("INSERT INTO tenant VALUES(1),(2)"))
        for model in (WorkFile, WorkTask, WorkVersion, KnowledgeFile, ApprovalRequest, LibraryChatItem, LibraryHidden):
            await conn.run_sync(model.__table__.create)
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    for name in ("WorkFiles", "ChatCopyFiles"):
        monkeypatch.setattr(copies, name, partial(getattr(copies, name), sessions=sessions))
    objects = SimpleNamespace(bucket="fixture", remove=AsyncMock())
    monkeypatch.setattr(copies, "get_minio_storage", AsyncMock(return_value=objects))
    item = LibraryChatItem(
        item_id="c" * 32,
        tenant_id=1,
        user_id=1,
        identity_key="d" * 64,
        source_kind="chat",
        source_id="123",
        chat_id="session",
        source_file_id="f",
        name="report.md",
        size=100,
        modified_at_ms=1000,
        revision="e" * 32,
    )
    repo = WorkFiles(1, 1, sessions)
    async with repo.transaction(write=True) as rows:
        rows.db.add(item)
    user = SimpleNamespace(tenant_id=1, user_id=1)
    space = SimpleNamespace(
        login_user=user,
        _require_container_read_permission=AsyncMock(),
        _require_action=AsyncMock(),
        _upload_execution_guard=None,
        add_file=AsyncMock(),
        upload_may_have_written=False,
    )
    recheck = AsyncMock(return_value=(item, "chat/1/answers/report.md"))
    body = SimpleNamespace(space_id=42, parent_id=None, request_id="test", revision=item.revision)
    yield SimpleNamespace(
        copy=partial(copies.copy_chat_file, user, space, body, recheck),
        user=user,
        body=body,
        repo=repo,
        space=space,
        objects=objects,
        recheck=recheck,
        item=item,
    )
    await engine.dispose()


def knowledge_file():
    return KnowledgeFile(id=74, knowledge_id=42, user_id=1, tenant_id=1, file_name="report.md", status=2)


async def hide(env):
    async with env.repo.transaction(write=True) as rows:
        rows.add(LibraryHidden, identity_key=env.item.identity_key, hidden_at=1234)


async def test_register_once_and_preserve_original_and_independent_copy(env):
    async def register(**kwargs):
        (source,) = kwargs["trusted_sources"]
        assert (source.bucket, source.object_name, source.file_name) == (
            "fixture",
            "chat/1/answers/report.md",
            "report.md",
        )
        async with env.repo.transaction() as rows:
            file = knowledge_file()
            rows.db.add(file)
            await env.space._upload_registration_hook(rows.db, file.id)
        return [file]

    env.space.add_file.side_effect = register
    first = await env.copy()
    task = first["task_id"]
    assert len(task) == 59 and first == {"task_id": task, "status": "committed", "processing_status": 2}
    env.body.request_id = "again"
    assert await env.copy() == first
    env.space.add_file.assert_awaited_once()
    env.body.request_id = "test"
    env.body.parent_id = 17
    with pytest.raises(HTTPException) as conflict:
        await env.copy()
    assert conflict.value.status_code == 409
    env.space._require_action.assert_awaited_with("folder", 17, "upload_file")
    await hide(env)
    assert await copies.chat_copy_task(env.user, task) == first
    for tenant, user in [(2, 1), (1, 2)]:
        with pytest.raises(HTTPException) as missing:
            await copies.chat_copy_task(SimpleNamespace(tenant_id=tenant, user_id=user), task)
        assert missing.value.status_code == 404
    await clean_tenant(env.repo, env.objects, clock=lambda: 2**31)
    env.objects.remove.assert_not_awaited()
    async with env.repo.transaction() as rows:
        assert await rows.one(WorkVersion) is None and await rows.one(WorkFile) is None
        assert await rows.one(KnowledgeFile, id=74) and await rows.one(LibraryChatItem)
    assert env.space._upload_execution_guard is None and env.space._upload_registration_hook is None


@pytest.mark.parametrize(
    ("outcome", "status"), [("rejected", "rejected"), ("approved", "copying"), ("finalized", "committed")]
)
async def test_approval_receipts_and_duplicate_requests(env, outcome, status):
    async with env.repo.transaction(write=True) as rows:
        rows.db.add(ApprovalRequest(id=1, tenant_id=1, applicant_user_id=1, space_id=42))
    env.space.add_file.return_value = [
        SimpleNamespace(id=-1001, is_pending_approval=True, approval_request_id=1, status=5)
    ]
    first = await env.copy()
    assert first["status"] == "approving"
    env.body.request_id = "again"
    assert await env.copy() == first
    env.space.add_file.assert_awaited_once()
    async with env.repo.transaction(write=True) as rows:
        approval = await rows.db.get(ApprovalRequest, 1)
        approval.status = outcome
        if outcome == "finalized":
            approval.payload_json = {"finalized_file_ids": [74]}
            rows.db.add(knowledge_file())
    expected = {**first, "status": status}
    if outcome == "finalized":
        expected["processing_status"] = 2
    assert await copies.chat_copy_task(env.user, first["task_id"]) == expected


async def test_deny_hidden_source_during_space_registration(env):
    async def register(**kwargs):
        await hide(env)
        async with env.repo.transaction() as rows:
            rows.db.add(knowledge_file())
            await env.space._upload_registration_hook(rows.db, 74)

    env.space.add_file.side_effect = register
    with pytest.raises(HTTPException) as denied:
        await env.copy()
    assert denied.value.status_code == 409
    with pytest.raises(HTTPException) as missing:
        await env.copy()
    assert missing.value.status_code == 404
    async with env.repo.transaction() as rows:
        assert await rows.one(KnowledgeFile) is None
    env.space.add_file.assert_awaited_once()


@pytest.mark.parametrize("reason", ["revision", "actor", "destination", "source"])
async def test_deny_stale_or_unauthorized_copy(env, reason):
    if reason == "revision":
        env.body.revision = "0" * 32
    elif reason == "actor":
        env.space.login_user = SimpleNamespace(tenant_id=2, user_id=1)
    elif reason == "destination":
        env.space._require_action.side_effect = HTTPException(403)
    elif reason == "source":
        env.recheck.side_effect = [env.recheck.return_value, HTTPException(404)]
    with pytest.raises(HTTPException) as denied:
        await env.copy()
    assert denied.value.status_code == {"revision": 409, "actor": 403, "destination": 403, "source": 404}[reason]
    env.space.add_file.assert_not_awaited()


async def test_hiding_chat_after_registration_does_not_cancel_independent_dispatch(env):
    async def register(**kwargs):
        file = knowledge_file()
        async with env.repo.transaction() as rows:
            rows.db.add(file)
            await env.space._upload_registration_hook(rows.db, file.id)
        await hide(env)
        env.recheck.side_effect = HTTPException(404)
        await env.space._upload_ready_hook(file.id)
        await env.space._upload_execution_guard()
        return [file]

    env.space.add_file.side_effect = register
    result = await env.copy()
    assert result["status"] == "committed" and result["processing_status"] == 2
    assert await copies.chat_copy_task(env.user, result["task_id"]) == result
    with pytest.raises(HTTPException) as denied:
        await env.copy()
    assert denied.value.status_code == 404
    env.space.add_file.assert_awaited_once()
