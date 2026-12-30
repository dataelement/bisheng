"""Real SQL keysets and Work records, isolated object store and chat authorization."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.database.models.session import MessageSession
from bisheng.dsh.domain.models.work_files import WorkFile, WorkTask, WorkVersion
from bisheng.workstation.domain.models.library import LibraryChatItem, LibraryHidden
from bisheng.workstation.domain.repositories.library import LibraryRepository
from bisheng.workstation.domain.services import library

C = "c_" + "a" * 32
W = "w_" + "b" * 32
REV = "d" * 32


def item(key, tenant=1, user=1, when=100000, name="report.xlsx"):
    return LibraryChatItem(
        tenant_id=tenant,
        user_id=user,
        item_id=key * 32,
        identity_key=key * 64,
        source_kind="answer",
        source_id=key,
        source_file_id=key,
        chat_id="session-" + key,
        revision=REV,
        size=8,
        name=name,
        modified_at_ms=when,
    )


@pytest.fixture
async def env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.execute(text("CREATE TABLE tenant (id INTEGER PRIMARY KEY)"))
        await conn.execute(text("INSERT INTO tenant VALUES (1),(2)"))
        for model in [MessageSession, WorkFile, WorkVersion, WorkTask, LibraryChatItem, LibraryHidden]:
            await conn.run_sync(model.__table__.create)
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with sessions() as db, db.begin():
        for key in ("a", "3", "8"):
            db.add(MessageSession(tenant_id=1, user_id=1, chat_id="session-" + key, flow_type=15))
        db.add_all([item("a"), item("e", user=2), item("f", tenant=2), item("3", when=200000, name="1%_notes.md")])
        db.add(
            WorkFile(
                tenant_id=1,
                user_id=1,
                file_id=W[2:],
                desktop_id="d",
                session_id="w",
                source_id="s",
                state="ready",
                current_version=REV,
                expires_at=500,
            )
        )
        db.add(
            WorkVersion(
                tenant_id=1,
                user_id=1,
                file_id=W[2:],
                version_id=REV,
                source_version="v",
                filename="report.xlsx",
                sha256="d" * 64,
                size=9,
                created_at=90,
                committed_at=100,
                state="ready",
            )
        )
    revoked = set()

    async def resolve(user, items, *, lock_db=None):
        return {i.item_id: "chat/" + i.item_id for i in items if i.item_id not in revoked}

    monkeypatch.setattr(library, "resolve_chat_items", resolve)
    monkeypatch.setattr(library, "history_state", AsyncMock(return_value="complete"))
    objects = SimpleNamespace(sign=AsyncMock(return_value="/signed"), exists=AsyncMock(return_value=True))

    def service(tenant=1, user=1, capacity=1000, now=220):
        actor = SimpleNamespace(tenant_id=tenant, user_id=user)
        return library.LibraryService(actor, LibraryRepository(actor, sessions), objects, capacity, clock=lambda: now)

    yield SimpleNamespace(service=service, files=service(), revoked=revoked, objects=objects, sessions=sessions)
    await engine.dispose()


async def test_mixed_keyset_order_and_cursor_scope(env):
    files = env.files
    for order in ("asc", "desc"):
        cursor = None
        result = []
        for _ in range(4):
            page = await files.list_items(limit=1, order=order, cursor=cursor)
            result.extend(x["entry_id"] for x in page["items"])
            cursor = page["next_cursor"]
            if not cursor:
                break
        assert result == ([C, W, "c_" + "3" * 32] if order == "asc" else ["c_" + "3" * 32, W, C])
    cursor = (await files.list_items(limit=1))["next_cursor"]
    for owner, kw in [
        (env.service(2), {}),
        (files, {"q": "x"}),
        (files, {"source": "chat"}),
        (files, {"order": "asc"}),
    ]:
        with pytest.raises(HTTPException) as exc:
            await owner.list_items(cursor=cursor, **kw)
        assert exc.value.status_code == 400
    for bad in ["bad", "W10", "bnVsbA"]:
        with pytest.raises(HTTPException):
            await files.list_items(cursor=bad)


async def test_search_expiration_disabled_work_and_revocation(env):
    assert [x["entry_id"] for x in (await env.files.list_items(q="REPORT", source="chat"))["items"]] == [C]
    assert not (await env.files.list_items(q="%_missing"))["items"]
    assert len((await env.files.list_items(q="%_"))["items"]) == 1
    assert not (await env.service(now=500).list_items(source="work"))["items"]
    assert len((await env.service(capacity=0).list_items())["items"]) == 2
    env.revoked.add("3" * 32)
    assert [i["entry_id"] for i in (await env.files.list_items(limit=1))["items"]] == [W]
    env.objects.exists.return_value = False
    assert (await env.files.list_items())["items"] == []


async def test_removal_retains_original_and_is_idempotent(env):
    assert (await env.files.download(C, REV))["url"] == "/signed"
    env.objects.sign.assert_awaited_once_with("chat/" + C[2:], 300)
    for _ in range(2):
        await env.files.remove(C, REV, "request")
    assert not (await env.files.list_items(q="report", source="chat"))["items"]
    async with env.sessions() as db:
        assert (await db.get(LibraryChatItem, C[2:])).availability == "ready"
        assert await db.get(LibraryHidden, (1, 1, "a" * 64))
    with pytest.raises(HTTPException):
        await env.files.download(C, REV)
    assert env.objects.sign.await_count == 1


@pytest.mark.parametrize(
    ("name", "supported"),
    [("backup.zip", False), ("README", False), (".gitignore", False), ("notes.md", True), ("report.PPTX", True)],
)
async def test_work_copy_capability_matches_on_web_and_desktop(env, name, supported):
    async with env.sessions() as db, db.begin():
        version = await db.get(WorkVersion, REV)
        version.filename = name

    (work,) = (await env.files.list_items(source="work"))["items"]
    (desktop,) = (await env.files.work.list_files("", 10))["items"]
    assert work["name"] == desktop["filename"] == name
    assert work["actions"] == (["download", "copy", "remove"] if supported else ["download", "remove"])
    assert desktop["supports_knowledge_copy"] is supported
    assert await env.files.work.detail(W[2:]) == desktop
    assert (await env.files.work.download(W[2:], REV))["supports_knowledge_copy"] is supported
    assert all("copy" in item["actions"] for item in (await env.files.list_items(source="chat"))["items"])


async def test_work_delegation(env):
    result = await env.files.download(W, REV)
    assert result == {"url": "/signed", "expires_at": "500"}
    await env.files.remove(W, REV, "request")
    await env.files.remove(W, REV, "request")
    assert not (await env.files.list_items(source="work"))["items"]
    with pytest.raises(HTTPException):
        await env.files.download(W, REV)


@pytest.mark.parametrize("entry", [C, W])
async def test_reject_cross_user_tenant_and_stale_revision(env, entry):
    for service, revision in [(env.service(user=2), REV), (env.service(tenant=2), REV), (env.files, "1" * 32)]:
        with pytest.raises(HTTPException):
            await service.download(entry, revision)
        with pytest.raises(HTTPException):
            await service.remove(entry, revision, "other")
    env.objects.sign.assert_not_awaited()
    assert len((await env.files.list_items())["items"]) == 3


async def test_long_revoked_prefix_does_not_block_accessible_history(env):
    async with env.sessions() as db, db.begin():
        for digit in range(75):
            key = f"{digit:032x}"
            row = item("8", when=300000 + digit)
            row.item_id, row.identity_key = key, key * 2
            db.add(row)
            env.revoked.add(key)
    assert (await env.files.list_items(limit=1))["items"][0]["entry_id"] == "c_" + "3" * 32


async def test_personal_routes_with_browser_admission(env, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from bisheng.admin.application import request_admission
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.request_scope import RequestScope, inherit_scope
    from bisheng.dsh.api.endpoints import work_files as work_api
    from bisheng.workstation.api.endpoints import library as api

    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.include_router(api.router, prefix="/api/v1/workstation")
    app.include_router(work_api.router, prefix="/api/v1")
    app.dependency_overrides[work_api.work_objects] = lambda: env.objects
    inherit_scope(app, RequestScope.TENANT)
    request_admission.install_request_admission(app)
    actor = UserPayload(user_id=1, tenant_id=1, user_role=[])
    flags = AsyncMock(return_value=(True, False))
    monkeypatch.setattr(UserPayload, "effective_workbench_admin_flags", flags)
    auth = AsyncMock(return_value=actor)
    monkeypatch.setattr("bisheng.user.domain.services.jwt_secret.resolve_jwt_secret", lambda: "isolated-test-only")
    monkeypatch.setattr(request_admission, "authenticate_browser", auth)
    monkeypatch.setattr(
        request_admission,
        "request_target",
        AsyncMock(return_value=request_admission.EffectiveManagementScope(2, "explicit", None)),
    )
    monkeypatch.setattr(api, "get_minio_storage", AsyncMock(return_value=None))
    monkeypatch.setattr(api, "LibraryObjects", lambda store: env.objects)
    monkeypatch.setattr(api, "LibraryRepository", lambda user: LibraryRepository(user, env.sessions))
    monkeypatch.setattr(api, "tenant_capacity", lambda: 0)
    base = "/api/v1/workstation/library/items"
    download = f"{base}/{C}/download-url"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        page = await client.get(base)
        assert page.status_code == 200, page.text
        assert len(page.json()["data"]["items"]) == 2
        assert "no-store" in page.headers["cache-control"]
        assert "Cookie" in page.headers["vary"]
        assert (await client.get(base, params={"source": "desktop"})).status_code == 422
        assert (await client.post(download, json={"revision": REV, "object_key": "other"})).status_code == 422
        assert (await client.post(download, json={"revision": REV})).json()["data"]["url"] == "/signed"
        actor.user_id = 2
        assert (await client.post(download, json={"revision": REV})).status_code == 404
        actor.user_id = 1
        different = {"X-Management-Tenant": "2"}
        assert (await client.get(base, headers=different)).status_code == 409
        flags.return_value = (False, True)
        assert (await client.get(base)).status_code == 403
        flags.return_value = (True, True)
        actor.is_global_super = True
        assert (await client.get(base, headers=different)).status_code == 403
        assert (await client.get("/api/v1/dsh/work-files", headers=different)).status_code == 403
        auth.side_effect = HTTPException(401, "Login required")
        assert (await client.get(base)).status_code == 401
        env.objects.sign.assert_awaited_once()


def test_approval_pending_is_not_an_import_success():
    assert library.LibraryService._task(
        "w_", {"task_id": "example", "status": "committed", "pending_approval": True}
    ) == {"status": "approving", "task_id": "w_example"}


async def test_retry_after_hidden_projection_is_compacted(env):
    result = await env.files.remove(C, REV, "retry")
    async with env.sessions() as db, db.begin():
        await db.delete(await db.get(LibraryChatItem, C[2:]))
    assert await env.files.remove(C, REV, "retry") == result
    for files in [env.service(user=2), env.service(tenant=2)]:
        with pytest.raises(HTTPException) as error:
            await files.remove(C, REV, "retry")
        assert error.value.status_code == 404


@pytest.mark.parametrize("prefix", ["c_", "w_"])
def test_registered_copy_preserves_parse_failure_but_keeps_internal_ids_private(prefix):
    receipt = {"task_id": "task", "status": "committed", "file_id": 72, "processing_status": 3}
    assert library.LibraryService._task(prefix, receipt) == {
        "task_id": prefix + "task",
        "status": "committed",
        "processing_status": 3,
    }
    assert "processing_status" not in library.LibraryService._task(prefix, {**receipt, "pending_approval": True})


async def test_metadata_budget_and_opaque_empty_page_resume(env, monkeypatch):
    """A missing prefix must neither leak its last key nor force one unbounded request."""
    cache = {}

    async def save(name, value, expiration):
        assert 0 < expiration <= 3600
        cache[name] = value

    store = SimpleNamespace(aset=save, aget=AsyncMock(side_effect=cache.get))
    monkeypatch.setattr(library, "get_redis_client", AsyncMock(return_value=store), raising=False)
    async with env.sessions() as db, db.begin():
        for digit in range(1020):
            key = f"{digit:032x}"
            row = item("8", when=300000 + digit)
            row.item_id, row.identity_key = key, key * 2
            db.add(row)
    valid = {"chat/" + C[2:], "chat/" + "3" * 32}
    env.objects.exists.side_effect = lambda key: key in valid
    cursor = None
    seen = []
    checked = []
    for _ in range(25):
        env.objects.exists.reset_mock()
        page = await env.files.list_items(cursor=cursor, source="chat")
        calls = env.objects.exists.await_args_list
        assert len(calls) <= 50
        checked.extend(call.args[0] for call in calls)
        seen.extend(item["entry_id"] for item in page["items"])
        cursor = page["next_cursor"]
        if not cursor:
            break
        if not seen:
            assert cursor.startswith("resume.") and not any(key.split("/")[1] in cursor for key in checked)
            with pytest.raises(HTTPException) as exc:
                await env.service(user=2).list_items(cursor=cursor, source="chat")
            assert exc.value.status_code == 400
    assert cursor is None
    assert seen == ["c_" + "3" * 32, C]
    assert len(checked) == len(set(checked)) == 1022
    env.objects.exists.side_effect = None
    env.objects.exists.reset_mock()
    page = await env.files.list_items(source="chat")
    assert len(page["items"]) == env.objects.exists.await_count == 50


async def test_duplicate_references_probe_once_per_page_and_recheck_on_download(env, monkeypatch):
    async def same_object(user, items, **kwargs):
        return {item.item_id: "one-object" for item in items}

    monkeypatch.setattr(library, "resolve_chat_items", same_object)
    assert len((await env.files.list_items(source="chat"))["items"]) == 2
    env.objects.exists.assert_awaited_once_with("one-object")
    env.objects.exists.return_value = False
    with pytest.raises(HTTPException):
        await env.files.download(C, REV)
    env.objects.sign.assert_not_awaited()


async def test_candidates_require_a_current_owned_session(env):
    async with env.sessions() as db, db.begin():
        db.add(item("7"))
        db.add(MessageSession(tenant_id=1, user_id=2, chat_id="session-7", flow_type=15))
        db.add(item("9"))
    page = await env.files.list_items(source="chat")
    assert {row["entry_id"] for row in page["items"]} == {C, "c_" + "3" * 32}
    assert env.objects.exists.await_count == 2
