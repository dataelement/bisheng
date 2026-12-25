import json
from contextlib import nullcontext
from datetime import datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.models.approval_request import ApprovalRequest
from bisheng.database.models.message import ChatMessage
from bisheng.database.models.session import MessageSession
from bisheng.dsh.domain.models.work_files import WorkFile, WorkTask, WorkVersion
from bisheng.dsh.domain.repositories.work_files import WorkFiles
from bisheng.dsh.domain.services.work_files import clean_tenant
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
from bisheng.knowledge.domain.services import knowledge_space_service as spaces
from bisheng.linsight.domain.models.linsight_session_version import LinsightSessionVersion as Research
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryHidden
from bisheng.workstation.domain.repositories import library_history as history_repo
from bisheng.workstation.domain.repositories.library import LibraryRepository
from bisheng.workstation.domain.services import library_copy as copies
from bisheng.workstation.domain.services import library_history as history
from bisheng.workstation.domain.services.library import LibraryService


def original(kind):
    if kind == "research":
        return Research(
            id="v1",
            tenant_id=1,
            user_id=1,
            session_id="session",
            question="x",
            status="completed",
            output_result={
                "final_files": [
                    {
                        "file_id": "12345678",
                        "file_name": "report.md",
                        "file_url": "linsight/final_result/v1/12345678.md",
                    }
                ]
            },
        )
    return ChatMessage(
        id=123,
        tenant_id=1,
        user_id=1,
        chat_id="session",
        flow_id="",
        is_bot=True,
        type="end",
        category="agent_answer",
        create_time=datetime(2023, 1, 2),
        files=json.dumps(
            [
                {
                    "source": "code_interpreter",
                    "file_name": "report.md",
                    "path": "output/report.md",
                    "file_id": "f",
                    "object_name": "chat/1/" + "a" * 32 + ".md",
                }
            ]
        ),
    )


@pytest.fixture
async def env(monkeypatch, request):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE tenant (id INTEGER PRIMARY KEY)"))
        await conn.execute(text("INSERT INTO tenant VALUES(1),(2)"))
        for model in (
            ChatMessage,
            MessageSession,
            Research,
            WorkFile,
            WorkTask,
            WorkVersion,
            KnowledgeFile,
            ApprovalRequest,
            LibraryChatItem,
            LibraryHidden,
        ):
            await conn.run_sync(model.__table__.create)
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    for name in ("WorkFiles", "ChatCopyFiles"):
        monkeypatch.setattr(copies, name, partial(getattr(copies, name), sessions=sessions))
    objects = SimpleNamespace(bucket="fixture", remove=AsyncMock(), exists=AsyncMock(return_value=True))
    monkeypatch.setattr(copies, "get_minio_storage", AsyncMock(return_value=objects))
    monkeypatch.setattr(history_repo, "get_async_db_session", sessions)
    monkeypatch.setattr(history, "get_minio_storage", AsyncMock(return_value=objects))
    kind = getattr(request, "param", "answer")
    source = original(kind)
    manifest, _ = history._manifest(source, kind, objects.bucket)
    ((identity, (key, name, file_id, entry)),) = manifest.items()
    item = LibraryChatItem(
        item_id="c" * 32,
        tenant_id=1,
        user_id=1,
        identity_key=identity,
        storage_key=history._digest(objects.bucket, key),
        source_kind=kind,
        source_id=str(source.id),
        chat_id="session",
        source_file_id=file_id,
        name="report.md",
        size=100,
        modified_at_ms=1000,
        revision=history._revision(identity, key, name, entry, 100),
    )
    repo = WorkFiles(1, 1, sessions)
    async with repo.transaction(write=True) as rows:
        rows.db.add_all([item, source, MessageSession(tenant_id=1, user_id=1, chat_id="session", flow_type=15)])
    user = SimpleNamespace(tenant_id=1, user_id=1)
    space = SimpleNamespace(
        login_user=user,
        _require_container_read_permission=AsyncMock(),
        _require_action=AsyncMock(),
        _upload_execution_guard=None,
        add_file=AsyncMock(),
        upload_may_have_written=False,
    )
    library = LibraryService(user, LibraryRepository(user, sessions), objects, 0)
    recheck = AsyncMock(return_value=(item, key))
    body = SimpleNamespace(space_id=42, parent_id=None, request_id="test", revision=item.revision)
    yield SimpleNamespace(
        library=library,
        key=key,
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
            env.key,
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


@pytest.mark.parametrize(
    ("env", "change"),
    [
        ("answer", "session_deleted"),
        ("answer", "session_owner"),
        ("answer", "answer_blocked"),
        ("answer", "safety"),
        ("answer", "key"),
        ("answer", "revision"),
        ("answer", "index"),
        ("answer", "hidden"),
        ("research", "session_deleted"),
        ("research", "result_removed"),
    ],
    indirect=["env"],
)
async def test_revoke_between_last_guard_and_registration_rolls_back(env, change, monkeypatch):
    entry_id = "c_" + env.item.item_id

    async def register(knowledge, paths, *, staging_dir, **kwargs):
        Path(staging_dir, paths[0]).write_bytes(b"independent staging")
        await env.space._upload_execution_guard()
        async with env.repo.transaction() as rows:
            if change == "session_deleted":
                (await rows.db.get(MessageSession, "session")).is_delete = True
            elif change == "session_owner":
                (await rows.db.get(MessageSession, "session")).user_id = 2
            elif change == "answer_blocked":
                (await rows.db.get(ChatMessage, 123)).sensitive_status = 2
            elif change == "safety":
                (await rows.db.get(ChatMessage, 123)).extra = json.dumps({"content_safety": True})
            elif change in ("key", "revision"):
                answer = await rows.db.get(ChatMessage, 123)
                files = json.loads(answer.files)
                if change == "key":
                    files[0]["object_name"] = "chat/1/" + "b" * 32 + ".md"
                else:
                    files[0]["file_md5"] = "changed"
                answer.files = json.dumps(files)
            elif change == "index":
                (await rows.one(LibraryChatItem)).revision = "0" * 32
            elif change == "hidden":
                rows.add(LibraryHidden, identity_key=env.item.identity_key, hidden_at=1234)
            elif change == "result_removed":
                (await rows.db.get(Research, "v1")).output_result = {}
        async with env.repo.transaction() as rows:
            rows.db.add(knowledge_file())
            await rows.db.flush()
            await env.space._upload_registration_hook(rows.db, 74)
        pytest.fail("revoked registration committed")

    # Keep the real staging scope and the real registration transaction. Stub blob I/O and the space ACL.
    monkeypatch.setattr(
        spaces.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=spaces.Knowledge(id=42, tenant_id=1, type=3))
    )
    env.space._ensure_space_async_task_tenant_consistency = lambda *_: None
    env.space._upload_execution_scope = lambda _: nullcontext()
    env.space._add_files_in_execution_scope = AsyncMock(side_effect=register)
    env.space.add_file.side_effect = partial(spaces.KnowledgeSpaceService.add_file, env.space)
    with pytest.raises(HTTPException) as denied:
        await env.library.copy(entry_id, env.body, env.space)
    assert denied.value.status_code == 409
    env.space.add_file.assert_awaited_once()
    assert not Path(env.space._add_files_in_execution_scope.call_args.kwargs["staging_dir"]).exists()
    async with env.repo.transaction() as rows:
        assert await rows.one(KnowledgeFile) is None
        task = await rows.one(WorkTask)
        assert task.state == "failed" and task.target is None
    with pytest.raises(HTTPException):
        await env.library.download(entry_id, env.body.revision)


@pytest.mark.parametrize("env", ["answer", "research"], indirect=True)
async def test_hiding_chat_after_registration_does_not_cancel_independent_dispatch(env):
    async def register(**kwargs):
        file = knowledge_file()
        async with env.repo.transaction() as rows:
            rows.db.add(file)
            await env.space._upload_registration_hook(rows.db, file.id)
        await hide(env)
        async with env.repo.transaction() as rows:
            (await rows.db.get(MessageSession, "session")).is_delete = True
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
