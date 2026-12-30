import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.models.approval_request import ApprovalRequest
from bisheng.dsh.domain.models.work_files import WorkFile, WorkTask, WorkVersion
from bisheng.dsh.domain.repositories.work_files import WorkFiles
from bisheng.dsh.domain.schemas.work_files import Copy, Source, Upload
from bisheng.dsh.domain.services.profile import profile_scope
from bisheng.dsh.domain.services.work_files import WorkFileService, clean_tenant
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryHidden


class Objects:
    bucket = "fixture"

    def __init__(self):
        self.data = {}

    async def put(self, key, stream, length):
        self.data[key] = stream.read()
        assert len(self.data[key]) == length

    async def sign(self, key, ttl):
        assert key in self.data
        return f"/private/{key}?ttl={ttl}"

    async def remove(self, key):
        self.data.pop(key, None)


@pytest.fixture
async def env():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE tenant (id INTEGER PRIMARY KEY, parent_tenant_id INTEGER, quota_config TEXT, status VARCHAR(16) DEFAULT 'active')"
            )
        )
        await conn.execute(text("INSERT INTO tenant (id) VALUES(1),(2)"))
        for model in [WorkFile, WorkTask, WorkVersion, KnowledgeFile, ApprovalRequest, LibraryChatItem, LibraryHidden]:
            await conn.run_sync(model.__table__.create)
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    ctx = SimpleNamespace(now=1000, objects=Objects(), engine=engine)

    def service(tenant=1, user=1):
        files = WorkFileService(
            WorkFiles(tenant, user, sessions), ctx.objects, tenant_limit=1024**3, clock=lambda: ctx.now
        )
        files.personal_limit = AsyncMock(return_value=1024**3)
        return files

    ctx.service = service
    ctx.files = ctx.service()
    yield ctx
    await engine.dispose()


def upload(data=b"test", req="req", expected=None, **kwargs):
    return Upload(
        request_id=req,
        desktop_id="d" * 36,
        session_id="session",
        source_id="source",
        source_version=req,
        expected_version=expected,
        confirmed=True,
        kind="work",
        filename="report.docx",
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        **kwargs,
    )


async def chunks(data=b"test"):
    yield data[:2]
    yield data[2:]


async def create(files):
    task = await files.reserve(upload())
    return await files.content(task["task_id"], chunks())


async def test_owner_and_idempotency(env, isolated_tenant_events):
    files = env.files
    result = await create(files)
    assert await files.reserve(upload()) == result
    assert await files.task(result["task_id"]) == result
    assert (await files.list_files("", 10))["items"][0]["filename"] == "report.docx"
    for other in [env.service(user=2), env.service(tenant=2)]:
        with profile_scope(other.repo.tenant_id):
            assert not (await other.list_files("", 10))["items"]
            with pytest.raises(HTTPException) as err:
                await other.download(result["file_id"], result["version_id"])
            assert err.value.status_code == 404
            with pytest.raises(HTTPException):
                await other.task(result["task_id"])
    env.now += 30 * 86400 - 15
    assert (await files.download(result["file_id"], result["version_id"]))["url"].endswith("ttl=15")
    env.now += 15
    with pytest.raises(HTTPException) as err:
        await files.download(result["file_id"], result["version_id"])
    assert err.value.status_code == 410


async def test_work_list_modified_at_matches_library_commit_or_legacy_creation(env):
    reserved_at = env.now
    task = await env.files.reserve(upload())
    env.now += 17
    result = await env.files.content(task["task_id"], chunks())
    (row,) = (await env.files.list_files("", 10))["items"]
    assert row["modified_at_ms"] == env.now * 1000

    async with env.files.repo.transaction(write=True) as rows:
        version = await rows.one(WorkVersion, version_id=result["version_id"])
        version.committed_at = None
    (legacy,) = (await env.files.list_files("", 10))["items"]
    assert legacy["modified_at_ms"] == reserved_at * 1000


async def test_checksum_conflict_and_removal_during_upload(env):
    files = env.files
    first = await create(files)
    fid, v = first["file_id"], first["version_id"]
    assert (await files.reserve(upload(req="same", expected=v)))["version_id"] == v
    bad = await files.reserve(upload(b"edit", "bad", v))
    with pytest.raises(HTTPException) as err:
        await files.content(bad["task_id"], chunks())
    assert err.value.status_code == 422
    assert (await files.detail(fid))["version_id"] == v
    good = await files.reserve(upload(b"edit", "new", v))
    v2 = (await files.content(good["task_id"], chunks(b"edit")))["version_id"]
    assert v2 != v
    with pytest.raises(HTTPException):
        await files.remove(fid, v, "stale")
    late = await files.reserve(upload(b"late", "late", v2))
    removed = await files.remove(fid, v2, "remove")
    assert await files.remove(fid, v2, "remove") == removed
    with pytest.raises(HTTPException):
        await files.content(late["task_id"], chunks(b"late"))
    assert not (await files.list_files("", 10))["items"]


async def test_mobile_grant_and_offline(env):
    files = env.files
    source = Source.model_validate(upload().model_dump(include=set(Source.model_fields)))

    async def relay(device, body):
        assert device == source.desktop_id
        with pytest.raises(HTTPException):
            await files.reserve(upload(grant="invalid"))
        await files.reserve(upload(grant=body["payload"]["grant"]))

    accepted = await files.mobile(source, relay)
    assert accepted["grant_verified"] and accepted["status"] == "reserved"
    assert (await files.content(accepted["task_id"], chunks()))["status"] == "committed"

    async def offline(*args):
        return None

    with pytest.raises(HTTPException) as err:
        await files.mobile(source.model_copy(update={"request_id": "offline"}), offline)
    assert err.value.status_code == 503


async def test_cleanup_is_tenant_bound_and_releases_the_quota(env, isolated_tenant_events):
    other = env.service(tenant=2)
    with profile_scope(1):
        await create(env.files)
    with profile_scope(2):
        await create(other)
    env.now += 30 * 86400
    with profile_scope(1):
        await clean_tenant(env.files.repo, env.objects, lambda: env.now)
        async with env.files.repo.transaction() as rows:
            assert await rows.usage(env.now) == (0, 0, 0)
    assert len(env.objects.data) == 1
    assert next(iter(env.objects.data)).startswith("work-files/2/")
    with profile_scope(2):
        async with other.repo.transaction() as rows:
            assert await rows.usage(env.now) == (4, 4, 0)
        await clean_tenant(other.repo, env.objects, lambda: env.now)
        async with other.repo.transaction() as rows:
            assert await rows.usage(env.now) == (0, 0, 0)
    assert not env.objects.data


async def test_space_permissions_and_independent_registration(env):
    first = await create(env.files)
    request = Copy(request_id="add", version_id=first["version_id"], space_id=42, parent_id=8)
    space = SimpleNamespace(
        _require_container_read_permission=AsyncMock(),
        _require_action=AsyncMock(),
        _upload_execution_guard=None,
        add_file=AsyncMock(
            return_value=[KnowledgeFile(id=74, tenant_id=1, user_id=1, knowledge_id=42, file_name="report.docx")]
        ),
    )
    space._require_action.side_effect = HTTPException(403)
    with pytest.raises(HTTPException):
        await env.files.copy(first["file_id"], request, space)
    space.add_file.assert_not_called()
    space._require_action.side_effect = None
    result = await env.files.copy(first["file_id"], request, space)
    assert result["file_id"] == 74 and not result["pending_approval"]
    assert result["processing_status"] == space.add_file.return_value[0].status
    space._require_action.assert_called_with("folder", 8, "upload_file")
    source = space.add_file.call_args.kwargs["trusted_sources"][0]
    assert source.file_name == "report.docx" and source.object_name in env.objects.data
    assert source.share_url == ""
    assert space._upload_execution_guard is None


@pytest.mark.parametrize("retry_id", ["first", "new"])
async def test_copy_retries_only_before_registration(env, retry_id):
    first = await create(env.files)
    file_id = first["file_id"]
    request = Copy(request_id="first", version_id=first["version_id"], space_id=42)
    row = KnowledgeFile(id=74, tenant_id=1, user_id=1, knowledge_id=42, file_name="report.docx")
    space = SimpleNamespace(
        _require_container_read_permission=AsyncMock(),
        _require_action=AsyncMock(side_effect=[None, HTTPException(403)]),
        _upload_execution_guard=None,
        add_file=AsyncMock(return_value=[row]),
    )
    with pytest.raises(HTTPException) as rejected:
        await env.files.copy(file_id, request, space)
    assert rejected.value.status_code == 403
    space.add_file.assert_not_awaited()
    space._require_action.side_effect = None
    result = await env.files.copy(file_id, request.model_copy(update={"request_id": retry_id}), space)
    async with env.files.repo.transaction(write=True) as rows:
        rows.db.add(row)
    assert await env.files.copy(file_id, request.model_copy(update={"request_id": "again"}), space) == result
    space.add_file.assert_awaited_once()


@pytest.mark.parametrize("uncertain", [True, False])
async def test_registration_failure_retries_only_after_confirmed_rollback(env, uncertain):
    first = await create(env.files)
    request = Copy(request_id="first", version_id=first["version_id"], space_id=42)
    space = SimpleNamespace(
        _require_container_read_permission=AsyncMock(),
        _require_action=AsyncMock(),
        _upload_execution_guard=None,
        upload_may_have_written=uncertain,
        add_file=AsyncMock(side_effect=HTTPException(403)),
    )
    with pytest.raises(HTTPException) as failed:
        await env.files.copy(first["file_id"], request, space)
    assert failed.value.status_code == 403
    retry = request.model_copy(update={"request_id": "retry"})
    space.add_file.side_effect = None
    space.add_file.return_value = [
        KnowledgeFile(id=74, tenant_id=1, user_id=1, knowledge_id=42, file_name="report.docx")
    ]
    if uncertain:
        with pytest.raises(HTTPException) as blocked:
            await env.files.copy(first["file_id"], retry, space)
        assert blocked.value.status_code == 409
        space.add_file.assert_awaited_once()
    else:
        assert (await env.files.copy(first["file_id"], retry, space))["file_id"] == 74


async def test_copy_lost_ack_does_not_resubmit(env):
    first = await create(env.files)
    request = Copy(request_id="first", version_id=first["version_id"], space_id=42)
    space = SimpleNamespace(
        _require_container_read_permission=AsyncMock(),
        _require_action=AsyncMock(),
        _upload_execution_guard=None,
        add_file=AsyncMock(side_effect=TimeoutError),
    )
    with pytest.raises(TimeoutError):
        await env.files.copy(first["file_id"], request, space)
    with pytest.raises(HTTPException) as blocked:
        await env.files.copy(first["file_id"], request.model_copy(update={"request_id": "again"}), space)
    assert blocked.value.status_code == 409
    space.add_file.assert_awaited_once()


async def test_pending_approval_replays_without_creating_a_second_application(env):
    from bisheng.knowledge.domain.schemas.knowledge_space_schema import KnowledgeSpaceFileResponse

    first = await create(env.files)
    request = Copy(request_id="first", version_id=first["version_id"], space_id=42)
    async with env.files.repo.transaction(write=True) as rows:
        rows.db.add(ApprovalRequest(id=1, tenant_id=1, applicant_user_id=1, space_id=42))
    pending = KnowledgeSpaceFileResponse(id=-1001, knowledge_id=42, file_name="report.docx", is_pending_approval=True)
    space = SimpleNamespace(
        _require_container_read_permission=AsyncMock(),
        _require_action=AsyncMock(),
        _upload_execution_guard=None,
        add_file=AsyncMock(return_value=[pending]),
    )
    result = await env.files.copy(first["file_id"], request, space)
    assert result["pending_approval"] and result["file_id"] == pending.id
    assert await env.files.copy(first["file_id"], request, space) == result
    assert result["status"] == "committed"
    space.add_file.assert_awaited_once()
    async with env.files.repo.transaction(write=True) as rows:
        (await rows.db.get(ApprovalRequest, 1)).status = "withdrawn"
    env.now += 3601
    await clean_tenant(env.files.repo, env.objects, clock=lambda: env.now)
    async with env.files.repo.transaction() as rows:
        assert (await rows.one(WorkTask, task_id=result["task_id"])).state == "rejected"


async def test_failed_delete_keeps_only_its_own_quota_and_retries(env):
    await create(env.files)
    env.now += 1
    await create(env.service(user=2))
    env.now += 30 * 86400
    remove = env.objects.remove

    async def fail_first(key):
        if key.startswith("work-files/1/1/"):
            raise OSError("unavailable")
        await remove(key)

    env.objects.remove = fail_first
    with pytest.raises(ExceptionGroup) as failures:
        await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    assert len(failures.value.exceptions) == 1
    assert len(env.objects.data) == 1
    async with env.files.repo.transaction() as rows:
        assert await rows.usage(env.now) == (4, 4, 0)
    env.objects.remove = remove
    env.now += 300
    await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    assert len(env.objects.data) == 1
    env.now += 300
    await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    assert not env.objects.data
    async with env.files.repo.transaction() as rows:
        assert await rows.usage(env.now) == (0, 0, 0)


@pytest.mark.parametrize("capacity", [0, 1000])
def test_worker_continues_after_a_tenant_failure(monkeypatch, capacity):
    import asyncio

    from bisheng.dsh import operations_runtime
    from bisheng.dsh.domain.services import work_files
    from bisheng.dsh.infrastructure import work_files as storage
    from bisheng.worker import _asyncio_utils
    from bisheng.worker.dsh.registry import register_dsh_tasks
    from test.dsh.test_task_request_context import ThreadLocalTaskApp

    class App(ThreadLocalTaskApp):
        def task(self, **options):
            if options.get("name") == "dsh.cleanup_work_files":
                return self.capture
            return super().task(**options)

        def capture(self, func):
            self.cleanup = func
            return func

    clean = AsyncMock(side_effect=[OSError("unavailable"), None])
    monkeypatch.setattr(work_files, "clean_tenant", clean)
    monkeypatch.setattr(operations_runtime, "active_tenant_ids", AsyncMock(return_value=[1, 2]))
    monkeypatch.setattr(storage, "tenant_capacity", lambda: capacity)
    monkeypatch.setattr(storage, "cleanup_objects", AsyncMock(return_value=Objects()))
    monkeypatch.setattr(_asyncio_utils, "run_async_task", lambda factory: asyncio.run(factory()))
    app = App()
    register_dsh_tasks(app)
    with pytest.raises(ExceptionGroup):
        app.cleanup()
    assert [call.args[0].tenant_id for call in clean.await_args_list] == [1, 2]


async def test_limits_and_old_grants(env):
    files = env.files
    await files.reserve(upload(req="a"))
    await files.reserve(upload(req="b"))
    with pytest.raises(HTTPException) as err:
        await files.reserve(upload(req="c"))
    assert err.value.status_code == 429
    other = env.service(user=2)
    other.tenant_limit = 10
    with pytest.raises(HTTPException) as err:
        await other.reserve(upload(req="d"))
    assert err.value.status_code == 413


@pytest.mark.parametrize(
    ("size", "used", "capacity", "code"),
    [
        (100 * 1024**2 + 1, 0, 1024**3, "file_too_large"),
        (4, 1024**3 - 1, 2 * 1024**3, "personal_quota"),
        (4, 0, 1, "tenant_quota"),
    ],
)
async def test_upload_limits_distinguish_scope_without_reserving(env, monkeypatch, size, used, capacity, code):
    from bisheng.dsh.domain.repositories import work_files as repository

    env.files.tenant_limit = capacity
    env.files.personal_limit.return_value = 1024**3 - used
    monkeypatch.setattr(repository.Records, "usage", AsyncMock(return_value=(used, used, 0)))
    with pytest.raises(HTTPException) as err:
        await env.files.reserve(upload().model_copy(update={"size": size}))
    assert err.value.status_code == 413
    assert err.value.detail["code"] == code
    async with env.files.repo.transaction() as rows:
        assert await rows.one(WorkTask, task_id=env.files.operation("req")) is None


@pytest.mark.parametrize(
    "filename",
    [
        "report.docx",
        "测试文档.md",
        "Outline.MD",
        "报告.pdf",
        "图.png",
        "clip.mp4",
        "page.html",
        "data.tar.gz",
        "README",
        ".gitignore",
        "out.设计",
        "notes.md.exe",
        "custom.xyz123",
        "x" * 240,
        "文" * 85,
    ],
)
async def test_http_contract_for_desktop_and_mobile(env, filename):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from bisheng.dsh.api.endpoints.work_files import personal_files, router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[personal_files] = lambda: env.files
    base = "/api/v1/dsh/work-files"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        body = {**upload().model_dump(), "filename": filename}
        for invalid in [
            {"confirmed": False},
            {"kind": "chat"},
            {"path": "/private"},
            {"filename": "../draft.docx"},
            {"filename": "../reference.md"},
            {"filename": ".."},
            {"filename": "."},
            {"filename": "disk:stream"},
            {"filename": "x" * 241},
            {"filename": "文" * 86},
            {"filename": " draft.md"},
            {"filename": "report.md "},
            {"filename": "abc\n.md"},
        ]:
            assert (await client.post(base + "/uploads", json={**body, **invalid})).status_code == 422
        response = await client.post(base + "/uploads", json=body)
        assert response.status_code == 200
        task = response.json()["data"]
        committed = await client.put(base + "/uploads/" + task["task_id"] + "/content", content=b"test")
        assert committed.json()["data"]["status"] == "committed"
        row = (await client.get(base)).json()["data"]["items"][0]
        assert row["filename"] == filename
        assert list(env.objects.data.values()) == [b"test"]
        key = next(iter(env.objects.data))
        if filename == "report.docx":
            assert key.endswith(f"/{row['version_id']}.docx")
        if filename in ("README", "out.设计"):
            assert key.endswith(f"/{row['version_id']}.bin")
        assert not {"url", "path", "object_key"}.intersection(row)
        path = base + "/" + row["file_id"]
        version = {"version_id": row["version_id"]}
        assert (await client.post(path + "/download-url", json=version)).json()["data"]["url"].endswith("ttl=300")
        headers = {"If-Match": row["version_id"], "Idempotency-Key": "del"}
        assert (await client.delete(path, headers=headers)).json()["data"]["status"] == "committed"
        assert (await client.post(path + "/download-url", json=version)).status_code == 410
        await clean_tenant(env.files.repo, env.objects, clock=lambda: env.now)
        assert not env.objects.data


def copy_space():
    return SimpleNamespace(
        _require_container_read_permission=AsyncMock(),
        _require_action=AsyncMock(),
        _upload_execution_guard=None,
        add_file=AsyncMock(
            return_value=[KnowledgeFile(id=74, tenant_id=1, user_id=1, knowledge_id=42, file_name="report.docx")]
        ),
    )


@pytest.mark.parametrize("outcome", ["finalized", "rejected", "sensitive_rejected", "withdrawn", "approved"])
async def test_copy_reads_current_approval_and_only_reapplies_after_rejection(env, outcome):
    first = await create(env.files)
    req = Copy(request_id="add", version_id=first["version_id"], space_id=42)
    space = copy_space()
    pending = SimpleNamespace(id=-1001, is_pending_approval=True, approval_request_id=1, status=5)
    space.add_file.side_effect = [[pending], space.add_file.return_value]
    async with env.files.repo.transaction(write=True) as rows:
        rows.db.add(ApprovalRequest(id=1, tenant_id=1, applicant_user_id=1, space_id=42))
    cached = await env.files.copy(first["file_id"], req, space)
    assert cached["pending_approval"]
    async with env.files.repo.transaction(write=True) as rows:
        approval = await rows.db.get(ApprovalRequest, 1)
        approval.status = outcome
        if outcome == "finalized":
            approval.payload_json = {"finalized_file_ids": [82]}
            rows.db.add(
                KnowledgeFile(id=82, tenant_id=1, user_id=1, knowledge_id=42, file_name="report.docx", status=2)
            )
    again = req.model_copy(update={"request_id": "next"})
    if outcome == "approved":
        assert (await env.files.task(cached["task_id"]))["status"] == "finalizing"
        with pytest.raises(HTTPException):
            await env.files.copy(first["file_id"], again, space)
        space.add_file.assert_awaited_once()
        async with env.files.repo.transaction(write=True) as rows:
            approval = await rows.db.get(ApprovalRequest, 1)
            approval.status = "finalized"
            approval.payload_json = {"finalized_file_ids": [82]}
            rows.db.add(
                KnowledgeFile(id=82, tenant_id=1, user_id=1, knowledge_id=42, file_name="report.docx", status=2)
            )
        env.now += 3601
        await clean_tenant(env.files.repo, env.objects, clock=lambda: env.now)
        async with env.files.repo.transaction() as rows:
            assert (await rows.one(WorkTask, task_id=cached["task_id"])).state == "committed"
        assert (await env.files.task(cached["task_id"]))["file_id"] == 82
        return
    result = await env.files.copy(first["file_id"], again, space)
    assert not result["pending_approval"]
    if outcome == "finalized":
        assert result["file_id"] == 82 and result["processing_status"] == 2
        assert await env.files.task(cached["task_id"]) == result
        space.add_file.assert_awaited_once()
    else:
        assert result["file_id"] == 74 and space.add_file.await_count == 2
        assert (await env.files.task(cached["task_id"]))["status"] == "rejected"
        with pytest.raises(HTTPException):
            await env.files.copy(first["file_id"], req, space)


@pytest.mark.parametrize(
    "wrong", [{"tenant_id": 2}, {"applicant_user_id": 2}, {"space_id": 41}, {"parent_folder_id": 5}]
)
async def test_approval_cannot_release_another_target(env, wrong):
    first = await create(env.files)
    req = Copy(request_id="add", version_id=first["version_id"], space_id=42)
    space = copy_space()
    space.add_file.return_value = [SimpleNamespace(id=-1001, status=5, is_pending_approval=True)]
    cached = await env.files.copy(first["file_id"], req, space)
    async with env.files.repo.transaction(write=True) as rows:
        values = {"id": 1, "tenant_id": 1, "applicant_user_id": 1, "space_id": 42, **wrong}
        rows.db.add(ApprovalRequest(status="rejected", **values))
    assert (await env.files.task(cached["task_id"]))["status"] == "reconcile"
    with pytest.raises(HTTPException):
        await env.files.copy(first["file_id"], req.model_copy(update={"request_id": "next"}), space)
    space.add_file.assert_awaited_once()


@pytest.mark.parametrize("stage", ["before", "registered", "processed"])
async def test_interrupted_copy_recovers_without_removing_personal_file(env, stage):
    import asyncio

    first = await create(env.files)
    req = Copy(request_id="add", version_id=first["version_id"], space_id=42)
    space = copy_space()
    entered, release = asyncio.Event(), asyncio.Event()

    async def pause(**kwargs):
        hook = getattr(space, "_upload_registration_hook", None)
        if stage != "before":
            async with env.files.repo.sessions() as session, session.begin():
                row = KnowledgeFile(
                    id=82,
                    tenant_id=1,
                    user_id=1,
                    knowledge_id=42,
                    file_name="report.docx",
                    status=2 if stage == "processed" else 5,
                )
                session.add(row)
                if hook:
                    await hook(session, row.id)
        entered.set()
        await release.wait()
        if stage == "before" and hook:
            async with env.files.repo.sessions() as session, session.begin():
                await hook(session, 82)
        return [KnowledgeFile(id=82, knowledge_id=42, file_name="report.docx")]

    space.add_file.side_effect = pause
    original = asyncio.create_task(env.files.copy(first["file_id"], req, space))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        env.now += 86401
        await clean_tenant(env.files.repo, env.objects, clock=lambda: env.now)
        assert len(env.objects.data) == 1
        old = await env.files.task(env.files.operation("add"))
        assert old["status"] == {"before": "expired", "registered": "reconcile", "processed": "committed"}[stage]
        space.add_file.side_effect = None
        again = req.model_copy(update={"request_id": "retry"})
        if stage == "registered":
            with pytest.raises(HTTPException):
                await env.files.copy(first["file_id"], again, space)
            async with env.files.repo.transaction(write=True) as rows:
                (await rows.db.get(KnowledgeFile, 82)).status = 2
            env.now += 3601
            await clean_tenant(env.files.repo, env.objects, clock=lambda: env.now)
            async with env.files.repo.transaction() as rows:
                assert (await rows.one(WorkTask, task_id=old["task_id"])).state == "committed"
        result = await env.files.copy(first["file_id"], again, space)
        assert result["file_id"] == (74 if stage == "before" else 82)
        assert space.add_file.await_count == (2 if stage == "before" else 1)
    finally:
        release.set()
        settled = (await asyncio.gather(original, return_exceptions=True))[0]
    if stage == "before":
        assert isinstance(settled, HTTPException) and settled.status_code == 409
    else:
        assert settled == result


async def test_disabled_storage_returns_v1_error_code(monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from bisheng.common.dependencies.personal_files import personal_file_user
    from bisheng.dsh.api.endpoints.work_files import router
    from bisheng.dsh.infrastructure import work_files as storage
    from bisheng.main import handle_http_exception

    monkeypatch.setattr(storage, "tenant_capacity", lambda: 0)
    app = FastAPI(exception_handlers={HTTPException: handle_http_exception})
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[personal_file_user] = lambda: SimpleNamespace(tenant_id=1, user_id=1)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/dsh/work-files")
    assert response.status_code == 200
    assert response.json()["status_code"] == 503
    assert response.json()["data"]["code"] == "work_storage_disabled"


async def test_disabled_feature_still_reclaims_old_objects(env, monkeypatch):
    from bisheng.dsh.infrastructure import work_files as storage

    await create(env.files)
    monkeypatch.setattr(storage, "tenant_capacity", lambda: 0)
    with pytest.raises(HTTPException) as denied:
        await storage.work_objects()
    assert denied.value.status_code == 503
    assert denied.value.detail["code"] == "work_storage_disabled"
    env.now += 31 * 86400
    await clean_tenant(env.files.repo, env.objects, clock=lambda: env.now)
    assert not env.objects.data


async def test_work_copy_dependency_binds_the_current_login():
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.dsh.api.endpoints.work_files import get_knowledge_space_service
    from bisheng.knowledge.application.space_upload import SpaceUploadApplication

    user = UserPayload(user_id=17, user_name="test", tenant_id=19, user_role=[])
    request = object()
    service = await get_knowledge_space_service(request, user)
    application = service.upload_application_factory()
    assert service.login_user is user and service.request is request
    assert isinstance(application, SpaceUploadApplication)
    assert application.user is user and application.admit == service._require_action


@pytest.mark.parametrize(
    "snapshot",
    [
        '{"pending_approval":true}',
        '{"pending_approval":true,"file_id":null}',
        '{"pending_approval":true,"_approval_id":"1","file_id":"-1001"}',
    ],
)
async def test_approval_invalid_legacy_receipt_is_not_replayed(env, snapshot):
    first = await create(env.files)
    req = Copy(request_id="add", version_id=first["version_id"], space_id=42)
    space = copy_space()
    cached = await env.files.copy(first["file_id"], req, space)
    async with env.files.repo.transaction(write=True) as rows:
        (await rows.one(WorkTask, task_id=cached["task_id"])).result = snapshot
        rows.db.add(ApprovalRequest(id=1, tenant_id=1, applicant_user_id=1, space_id=42, status="rejected"))
    assert (await env.files.task(cached["task_id"]))["status"] == "reconcile"
    with pytest.raises(HTTPException):
        await env.files.copy(first["file_id"], req.model_copy(update={"request_id": "next"}), space)
    space.add_file.assert_awaited_once()


@pytest.mark.parametrize("concurrent", [False, True])
async def test_cleanup_expired_first_reservation_respects_other_writers(env, concurrent):
    first = await env.files.reserve(upload())
    env.now += 250
    if concurrent:
        other = await env.files.reserve(upload(req="other"))
    env.now += 51
    await clean_tenant(env.files.repo, env.objects, clock=lambda: env.now)
    async with env.files.repo.transaction() as rows:
        task = await rows.one(WorkTask, task_id=first["task_id"])
        file = await rows.one(WorkFile, file_id=task.file_id)
        assert task.state == "expired"
        assert file.state == ("pending" if concurrent else "expired")
        assert bool(file.active_source) == concurrent
    if concurrent:
        assert (await env.files.content(other["task_id"], chunks()))["file_id"] == task.file_id


async def test_work_attachment_signing_keeps_chat_downloads_unchanged():
    from bisheng.dsh.infrastructure.work_files import WorkObjects

    sign = Mock(return_value="/signed")
    storage = SimpleNamespace(
        bucket="private",
        share_minio_client=SimpleNamespace(presigned_get_object=sign),
        clear_minio_share_host=lambda link: link,
    )
    objects = WorkObjects(storage)
    await objects.sign("work-files/1/1/entry/version.html", 300)
    assert sign.call_args.kwargs["response_headers"] == {
        "response-content-type": "application/octet-stream",
        "response-content-disposition": "attachment",
    }
    await objects.sign("chat/report.html", 300)
    assert sign.call_args.kwargs.get("response_headers") is None


async def test_cleanup_only_ignores_missing_object():
    from minio.error import S3Error

    from bisheng.dsh.infrastructure.work_files import WorkObjects

    def failure(code):
        return S3Error(
            response=None, code=code, message="storage error", resource="/test", request_id="req", host_id="host"
        )

    storage = SimpleNamespace(
        bucket="test", remove_object=AsyncMock(side_effect=[failure("NoSuchKey"), failure("AccessDenied")])
    )
    objects = WorkObjects(storage)
    await objects.remove("absent")
    with pytest.raises(S3Error, match="AccessDenied"):
        await objects.remove("denied")


async def test_unused_slots_expire_without_waiting_for_worker(env):
    first = await env.files.reserve(upload(req="abandoned"))
    await env.files.reserve(upload(req="offline"))
    env.now += 301
    fresh = await env.files.reserve(upload(req="again"))
    assert (await env.files.task(first["task_id"]))["status"] == "expired"
    for request in (env.files.reserve(upload(req="abandoned")), env.files.content(first["task_id"], chunks())):
        with pytest.raises(HTTPException) as err:
            await request
        assert err.value.status_code == 409
    assert (await env.files.content(fresh["task_id"], chunks()))["status"] == "committed"
    async with env.files.repo.transaction() as rows:
        assert await rows.usage(env.now) == (4, 4, 0)


async def test_started_transfer_has_its_own_deadline(env):
    task = await env.files.reserve(upload())
    env.now += 299

    async def slow():
        env.now += 301
        await clean_tenant(env.files.repo, env.objects, lambda: env.now)
        yield b"test"

    assert (await env.files.content(task["task_id"], slow()))["status"] == "committed"


@pytest.mark.parametrize("stage", ["stream", "put"])
async def test_late_upload_never_leaves_untracked_object(env, stage):
    task = await env.files.reserve(upload())
    put = env.objects.put

    async def sweep():
        env.now += 86401
        await clean_tenant(env.files.repo, env.objects, lambda: env.now)

    async def body():
        if stage == "stream":
            await sweep()
        yield b"test"

    async def delayed_put(*args):
        if stage == "put":
            await sweep()
        await put(*args)

    env.objects.put = AsyncMock(side_effect=delayed_put)
    with pytest.raises(HTTPException) as err:
        await env.files.content(task["task_id"], body())
    assert err.value.status_code == 409
    if stage == "stream":
        env.objects.put.assert_not_awaited()
    assert (await env.files.task(task["task_id"]))["status"] == "expired"
    await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    assert not env.objects.data
    async with env.files.repo.transaction() as rows:
        assert await rows.usage(env.now) == (0, 0, 0)


async def test_late_upload_survives_stale_cleanup_ack_until_second_delete(env):
    import asyncio

    task = await env.files.reserve(upload())
    removed, acknowledge = asyncio.Event(), asyncio.Event()
    put, remove = env.objects.put, env.objects.remove
    sweep = None

    async def delayed_remove(key):
        await remove(key)
        removed.set()
        await acknowledge.wait()

    async def race(*args):
        nonlocal sweep
        env.now += 86401
        sweep = asyncio.create_task(clean_tenant(env.files.repo, env.objects, lambda: env.now))
        await asyncio.wait_for(removed.wait(), 5)
        await put(*args)

    env.objects.put, env.objects.remove = race, delayed_remove
    try:
        with pytest.raises(HTTPException) as err:
            await env.files.content(task["task_id"], chunks())
        assert err.value.status_code == 409
    finally:
        acknowledge.set()
        if sweep is not None:
            await sweep
    assert len(env.objects.data) == 1
    async with env.files.repo.transaction() as rows:
        assert await rows.usage(env.now) == (4, 4, 0)
    await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    assert not env.objects.data


async def test_tenant_quota_ignores_other_members_expired_reservations_without_mutating_them(env):
    first = await env.files.reserve(upload(req="abandoned"))
    other = env.service(user=2)
    other.tenant_limit = 4
    env.now += 299
    with pytest.raises(HTTPException) as err:
        await other.reserve(upload(req="another"))
    assert err.value.status_code == 413 and err.value.detail["code"] == "tenant_quota"

    env.now += 1
    fresh = await other.reserve(upload(req="another"))
    assert (await other.content(fresh["task_id"], chunks()))["status"] == "committed"
    async with env.files.repo.transaction() as rows:
        assert (await rows.one(WorkTask, task_id=first["task_id"])).state == "reserved"
        assert await rows.usage(env.now) == (4, 0, 0)
    with pytest.raises(HTTPException) as err:
        await env.files.content(first["task_id"], chunks())
    assert err.value.status_code == 409
    env.objects.remove = AsyncMock()
    await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    env.objects.remove.assert_not_awaited()
    assert (await env.files.task(first["task_id"]))["status"] == "expired"
    assert len((await other.list_files("", 10))["items"]) == 1


def mobile_source():
    return Source.model_validate(upload().model_dump(include=set(Source.model_fields)))


async def test_mobile_version_survives_same_name_same_size_replacement(env):
    files = env.files
    first = await create(files)
    old = await files.detail(first["file_id"])
    replacement = upload(b"edit", "second", old["version_id"])
    task = await files.reserve(replacement)
    assert (await files.detail(first["file_id"]))["source_version"] == "req"
    await files.content(task["task_id"], chunks(b"edit"))
    (item,) = (await files.list_files("", 10))["items"]
    assert item == await files.detail(first["file_id"])
    assert (item["filename"], item["size"]) == (old["filename"], old["size"])
    assert item["source_version"] == replacement.source_version != old["source_version"]
    assert item["version_id"] != old["version_id"]
    assert item["sha256"] == replacement.sha256 != old["sha256"]
    # Reconfirming an identical file with a new mtime should not keep offering an update.
    same = await files.reserve(upload(b"edit", "touched", item["version_id"]))
    assert same["version_id"] == item["version_id"]
    assert (await files.detail(first["file_id"]))["source_version"] == "touched"


@pytest.mark.parametrize("claimed", [False, True])
async def test_mobile_deadline_without_cleanup_or_another_reservation(env, claimed):
    files, source = env.files, mobile_source()
    task_id = files.operation(source.request_id)

    async def delay(device, body):
        if claimed:
            await files.reserve(upload(grant=body["payload"]["grant"]))
        env.now += (300 if claimed else 60) - 1
        live = await files.task(task_id)
        assert live["status"] == ("reserved" if claimed else "waiting")
        env.now += 1
        assert await files.task(task_id) == {"task_id": task_id, "status": "expired"}
        assert await files.mobile(source, relay) == await files.task(task_id)

    relay = AsyncMock(side_effect=delay)
    expired = {"task_id": task_id, "status": "expired"}
    assert await files.mobile(source, relay) == expired
    assert await files.mobile(source, relay) == expired
    relay.assert_awaited_once()
    with pytest.raises(HTTPException) as rejected:
        await files.content(task_id, chunks())
    assert rejected.value.status_code == 409
    await clean_tenant(files.repo, env.objects, clock=lambda: env.now)
    assert await files.task(task_id) == expired


@pytest.mark.parametrize(
    "status,body,expected,code",
    [
        (503, {"error": "offline"}, 503, "offline"),
        (404, {"error": "not_found"}, 404, "not_found"),
        (400, '{"ok":false,"error":"source_changed"}', 409, "source_changed"),
        (400, '{"ok":false,"error":"version_conflict"}', 409, "version_conflict"),
        (400, '{"ok":false,"error":"source_unavailable"}', 404, "source_unavailable"),
        (400, '{"ok":false,"error":"file_too_large"}', 413, "file_too_large"),
        (504, {"error": "timeout"}, 504, "timeout"),
        (400, '{"ok":false,"error":"personal_quota"}', 413, "personal_quota"),
        (400, '{"ok":false,"error":"tenant_quota"}', 413, "tenant_quota"),
        (400, '{"ok":false,"error":"permission_denied"}', 403, "permission_denied"),
        (401, '{"error":"account_switched"}', 403, "permission_denied"),
        (503, '{"error":"busy"}', 429, "busy"),
        (400, '{"error":"/private/path"}', 503, "unavailable"),
        (400, '{"error":[]}', 503, "unavailable"),
        (400, "invalid", 503, "unavailable"),
        (200, '{"ok":true,"value":{"accepted":true}}', 503, "unavailable"),
    ],
)
async def test_mobile_relay_rejection_is_stable_and_sanitized(env, status, body, expected, code):
    from bisheng.dsh.domain.services.mobile_access import MobileResult

    relay = AsyncMock(return_value=MobileResult(status, body))
    source = mobile_source()
    for files in (env.files, env.service()):
        with pytest.raises(HTTPException) as err:
            await files.mobile(source, relay)
        assert err.value.status_code == expected
        assert err.value.detail["code"] == code
    relay.assert_awaited_once()
    task_id = env.files.operation(source.request_id)
    assert await env.files.task(task_id) == {"task_id": task_id, "status": "failed", "code": code}
    with pytest.raises(HTTPException) as err:
        await env.files.mobile(source.model_copy(update={"source_version": "other"}), relay)
    assert err.value.status_code == 409


@pytest.mark.parametrize("claimed", [False, True])
async def test_mobile_lost_ack_uses_database_claim_only(env, claimed):
    async def lost(device, body):
        if claimed:
            await env.files.reserve(upload(grant=body["payload"]["grant"]))
        raise TimeoutError

    relay = AsyncMock(side_effect=lost)
    source = mobile_source()
    for files in (env.files, env.service()):
        if claimed:
            result = await files.mobile(source, relay)
            assert result["status"] == "reserved" and result["grant_verified"]
        else:
            with pytest.raises(HTTPException) as err:
                await files.mobile(source, relay)
            assert err.value.status_code == 504 and err.value.detail["code"] == "timeout"
    relay.assert_awaited_once()


async def test_mobile_request_http_keeps_error_code_after_replay(env):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.dsh.api.endpoints.work_files import mobile_service, personal_files, router
    from bisheng.dsh.domain.services.mobile_access import MobileResult

    rpc = AsyncMock(return_value=MobileResult(400, '{"ok":false,"error":"version_conflict"}', raw=True))
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[personal_files] = lambda: env.files
    app.dependency_overrides[mobile_service] = lambda: SimpleNamespace(rpc=rpc)
    app.dependency_overrides[UserPayload.get_login_user] = lambda: SimpleNamespace(user_id=1, tenant_id=1)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(2):
            response = await client.post("/dsh/work-files/upload-requests", json=mobile_source().model_dump())
            assert response.status_code == 409
            assert response.json()["detail"]["code"] == "version_conflict"
    rpc.assert_awaited_once()


async def seed_garbage(env, count):
    async with env.files.repo.transaction() as rows:
        for n in range(count):
            rows.add(
                WorkVersion,
                version_id=f"{n:032d}",
                file_id="f" * 32,
                filename="private.docx",
                sha256="a" * 64,
                source_version="v1",
                size=1,
                created_at=n,
                state="garbage",
            )


async def test_poisoned_batch_does_not_starve_next_file(env):
    await seed_garbage(env, 101)
    deleted = []

    async def remove(key):
        if not key.endswith(f"{100:032d}.docx"):
            raise OSError("unavailable")
        deleted.append(key)

    env.objects.remove = AsyncMock(side_effect=remove)
    for seconds in (0, 300, 600, 900, 1200, 1500):
        env.now = 1000 + seconds
        if seconds in (0, 600):
            with pytest.raises(ExceptionGroup):
                await clean_tenant(env.files.repo, env.objects, lambda: env.now)
        else:
            await clean_tenant(env.files.repo, env.objects, lambda: env.now)
        assert len(deleted) == 1
    assert env.objects.remove.await_count == 201
    async with env.files.repo.transaction() as rows:
        assert await rows.usage(env.now) == (100, 100, 0)


async def test_successful_garbage_batch_and_signing_do_not_serialize_tenant(env):
    from sqlalchemy import event

    ready = await create(env.files)
    await seed_garbage(env, 100)
    statements = []

    @event.listens_for(env.engine.sync_engine, "before_cursor_execute")
    def count_sql(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement.lower())

    await env.files.download(ready["file_id"], ready["version_id"])
    await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    assert len(statements) < 25
    assert not any("from tenant " in stmt.replace("\n", " ") for stmt in statements)
    async with env.files.repo.transaction() as rows:
        assert await rows.usage(env.now) == (4, 4, 0)


async def test_cleanup_prunes_only_unreferenced_terminal_work_metadata(env, isolated_tenant_events):
    with profile_scope(2):
        other = await create(env.service(tenant=2))
    with profile_scope(1):
        first = await create(env.files)
        result = await env.files.remove(first["file_id"], first["version_id"], "removed")
        await clean_tenant(env.files.repo, env.objects, lambda: env.now)
        env.now += 31 * 86400
        await clean_tenant(env.files.repo, env.objects, lambda: env.now, metadata_retention_days=90)
        assert await env.files.task(result["task_id"]) == result
        async with env.files.repo.transaction() as rows:
            assert await rows.one(WorkVersion, version_id=first["version_id"])
            for task_id, state, data in [
                ("pending", "reconcile", "{}"),
                ("legacy", "committed", '{"pending_approval": true}'),
                ("chat:receipt", "committed", '{"pending_approval": false}'),
            ]:
                rows.add(
                    WorkTask,
                    task_id=task_id,
                    action="copy",
                    version_id="new",
                    state=state,
                    deadline=1000,
                    fingerprint="x",
                    result=data,
                )
        await clean_tenant(env.files.repo, env.objects, lambda: env.now)
        async with env.files.repo.transaction() as rows:
            assert not await rows.one(WorkVersion, version_id=first["version_id"])
            assert not await rows.one(WorkTask, task_id=result["task_id"])
            assert not await rows.one(WorkTask, task_id=first["task_id"])
            assert await rows.one(WorkTask, task_id="pending")
            assert await rows.one(WorkTask, task_id="legacy")
            assert await rows.one(WorkTask, task_id="chat:receipt")
        env.now += 30 * 86400
        await clean_tenant(env.files.repo, env.objects, lambda: env.now)
        async with env.files.repo.transaction() as rows:
            assert not await rows.one(WorkFile, file_id=first["file_id"])
    with profile_scope(2):
        async with env.service(tenant=2).repo.transaction() as rows:
            assert await rows.one(WorkFile, file_id=other["file_id"])
            assert await rows.one(WorkTask, task_id=other["task_id"])


async def test_cleanup_crash_reclaims_lease_without_duplicate_workers(env):
    await seed_garbage(env, 2)
    async with env.files.repo.transaction() as rows:
        assert len(await rows.claim_garbage(env.now, limit=100)) == 2
    env.objects.remove = AsyncMock()
    await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    env.objects.remove.assert_not_awaited()
    env.now += 600
    await clean_tenant(env.files.repo, env.objects, lambda: env.now)
    assert env.objects.remove.await_count == 2


@pytest.mark.parametrize("race", ["remove", "expire", "replace"])
async def test_signing_rechecks_source_before_issuing_url(env, race):
    item = await create(env.files)
    file_id, version_id = item["file_id"], item["version_id"]

    async def slow_sign(key, ttl):
        if race == "expire":
            env.now += ttl
        elif race == "remove":
            await env.files.remove(file_id, version_id, "retire")
        else:
            new = await env.files.reserve(upload(b"new", "next", version_id))
            await env.files.content(new["task_id"], chunks(b"new"))
        return "/stale-url"

    env.objects.sign = slow_sign
    with pytest.raises(HTTPException) as exc:
        await env.files.download(file_id, version_id)
    assert exc.value.status_code == (409 if race == "replace" else 410)
