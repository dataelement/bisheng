"""Desktop citations exercise the actual registry, short handles, and HTTP contracts."""

import asyncio
import json
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from bisheng.citation.api.endpoints import citation as api
from bisheng.citation.domain.services import citation_handle_service as handles
from bisheng.citation.domain.services import work_citations as work
from bisheng.knowledge.domain.services import work_citation_access as access
from bisheng.knowledge.domain.services.work_retrieval import retrieve_workspace_chunks
from test.citation.test_citation_handle_service import FakeRedis

USER = SimpleNamespace(user_id=7, tenant_id=4)
HEADERS = {"X-Bisheng-Work-Citations": "1", "X-Bisheng-Work-Scope": str(uuid4())}


class Cache(FakeRedis):
    async def aset(self, key, value, expiration):
        assert expiration in (60, 2592000)
        self.store[key] = deepcopy(value)

    async def amget(self, keys):
        return [deepcopy(self.store[k]) for k in keys if k in self.store]

    async def aget(self, key):
        return self.store.get(key)

    async def adelete(self, key):
        return int(self.store.pop(key, None) is not None)


@pytest.fixture
def env(monkeypatch):
    cache = Cache()
    for mod in (handles, work):
        monkeypatch.setattr(mod, "get_redis_client", AsyncMock(return_value=cache))
    monkeypatch.setattr(work, "get_current_tenant_id", lambda: 4)
    file = SimpleNamespace(
        tenant_id=4,
        id=12,
        knowledge_id=8,
        file_name="rules.pdf",
        md5="abc",
        update_time=datetime(2026, 1, 1),
        status=2,
        preview_file_object_name="pdf",
        object_name="original",
        parse_type=None,
    )
    monkeypatch.setattr(access.KnowledgeFileDao, "aget_file_by_ids", AsyncMock(return_value=[file]))
    monkeypatch.setattr(access, "primary_versions", AsyncMock(return_value={12: [93, 1]}))
    monkeypatch.setattr(
        access.KnowledgeDao,
        "aquery_by_id",
        AsyncMock(return_value=SimpleNamespace(id=8, type=3, tenant_id=4, user_id=1)),
    )
    monkeypatch.setattr(access.KnowledgeFileVisibilityService, "is_space_visible", AsyncMock(return_value=True))
    visible = AsyncMock(return_value={12})
    monkeypatch.setattr(access.KnowledgeFileVisibilityService, "post_filter_visible_files", visible)
    storage = SimpleNamespace(
        object_exists=AsyncMock(return_value=True), get_share_link=AsyncMock(return_value="/signed-preview")
    )
    monkeypatch.setattr(access, "get_minio_storage", AsyncMock(return_value=storage))
    monkeypatch.setattr(work.Registry, "_load_knowledge_names", lambda docs: {8: "Space"})
    monkeypatch.setattr(work.Registry, "_load_folder_paths", lambda docs: {12: ["Policy"]})
    return SimpleNamespace(
        cache=cache, storage=storage, file=file, visible=visible, scope=work.WorkCitations.from_headers(USER, HEADERS)
    )


async def search(scope, updated="2026-01-01 00:00:00", *, passages=("part 0", "part 1")):
    docs = [
        (
            8,
            Document(
                page_content=passages[i],
                metadata={
                    "document_name": "rules.pdf",
                    "document_id": 12,
                    "chunk_index": i,
                    "page": i,
                    "bbox": json.dumps({"chunk_bboxes": [[i, 1, 2, 3, 4]]}),
                    "preview_url": "never-cache",
                    "document_update_time": updated,
                },
            ),
        )
        for i in [0, 1, 0]
    ]
    svc = SimpleNamespace(login_user=USER, aretrieve_chunks=AsyncMock(return_value=docs))
    return await retrieve_workspace_chunks(svc, SimpleNamespace(query="test", space_ids=[8]), scope)


def test_work_passage_preserves_literal_tags_and_plain_text():
    example = "Example: <file_title>demo</file_title><paragraph_content>code</paragraph_content>"
    wrapped = f"{{<file_title>notes.txt</file_title>\n<paragraph_content>{example}</paragraph_content>}}"
    assert work.display_passage(example) == example
    assert work.display_passage(wrapped + "\n\ncitation_key: old") == example
    assert work.display_passage("plain text") == "plain text"


@pytest.mark.asyncio
async def test_work_excerpt_unwraps_only_displayed_knowledge_content(env):
    scope = env.scope
    paragraph = "星桥联调计划\n验收代号为松青七号\n保留 <b>原文</b>"
    wrapped = (
        "{<file_title>rules.pdf</file_title>\n<file_abstract>文件摘要</file_abstract>\n"
        f"<paragraph_content>{paragraph}</paragraph_content>}}"
    )
    plain = "无标签的第二段\n----------\n保留分隔线"
    result = await search(scope, passages=[wrapped, plain])
    cid = scope.manifest["entries"][0]["citationId"]
    assert result["chunks"][0]["content"] == wrapped
    batch = await scope.resolve({cid: ["1", "0"]})
    payload = batch["items"][0]["sourcePayload"]
    assert [item["content"] for item in payload["items"]] == [plain, paragraph]
    assert payload["snippet"] == plain
    assert payload["documentName"] == "rules.pdf"
    assert payload["items"][1]["page"] == 0

    env.file.md5 = "changed"
    ticket = (await scope.issue(cid, "0"))["ticket"]
    preview = await work.redeem(USER, ticket)
    assert preview["versionState"] == "changed"
    display = preview["detail"]["sourcePayload"]
    assert display["snippet"] == display["items"][0]["content"] == paragraph
    assert "bbox" not in display["items"][0]
    assert env.cache.store[scope.key(cid)]["payload"]["items"][0]["content"] == wrapped


@pytest.mark.asyncio
async def test_selection_version_and_ticket(env):
    scope = env.scope
    assert "ref" not in (await search(None))["chunks"][0]
    assert [c["ref"] for c in (await search(scope))["chunks"]] == ["S1", "S2", "S1"]
    a, b = scope.manifest["entries"]
    assert a["groupKey"] == b["groupKey"] and a["sourceKey"] != b["sourceKey"] and a["itemId"] == "0"
    assert "never-cache" not in str(env.cache.store)
    cid = b["citationId"]
    batch = await scope.resolve({cid: ["1"]})
    assert "part 0" not in str(batch)
    assert batch["items"][0]["sourcePayload"]["snippet"] == "part 1"
    assert batch["items"][0]["versionState"] == "same"
    ticket = (await scope.issue(cid, "1"))["ticket"]
    assert "reason" in await work.redeem(SimpleNamespace(user_id=8, tenant_id=4), ticket)
    both = await asyncio.gather(work.redeem(USER, ticket), work.redeem(USER, ticket))
    assert sum(x.get("page") == 2 for x in both) == 1
    assert {"reason": "expired"} in both
    env.file.md5 = "different"
    assert (await search(scope))["chunks"][0]["ref"] == "S3"
    changed = await scope.resolve({cid: ["0"]})
    assert changed["items"][0]["versionState"] == "changed"
    assert "bbox" not in str(changed)
    ticket = (await scope.issue(cid, "0"))["ticket"]
    env.visible.return_value = set()
    assert await work.redeem(USER, ticket) == {"reason": "forbidden"}
    assert (await scope.resolve({cid: ["1"]}))["items"] == []


@pytest.mark.asyncio
async def test_web_compatibility_and_expiry(env, monkeypatch):
    rows = [
        {"url": url, "title": "Headline", "snippet": "News", "siteIcon": "never-cache"}
        for url in (
            "https://a.test/a#b",
            "https://A.test/a/",
            "javascript:abc",
            "https://u:p@a.test",
            "//host",
            "https://b.test",
        )
    ]
    original = json.dumps({"web_results": rows, "response": "ok"})
    output = json.loads(await env.scope.web(original))
    assert [r.get("ref") for r in output["web_results"]] == ["S1", "S1", None, None, None, "S2"]
    assert output["response"] == "ok"
    a, b = env.scope.manifest["entries"]
    assert "never-cache" not in str(env.cache.store)
    cid = a["citationId"]
    batch = {cid: ["1"], b["citationId"]: ["1"]}
    assert len((await env.scope.resolve(batch))["items"]) == 2
    assert "ticket" not in await env.scope.issue(cid, "1")
    other = work.WorkCitations.from_headers(USER, {**HEADERS, "X-Bisheng-Work-Scope": str(uuid4())})
    assert not (await other.resolve(batch))["items"]
    monkeypatch.setattr(work, "time", lambda: 9999999999)
    assert (await env.scope.resolve(batch))["unresolved"][0]["reason"] == "expired"
    monkeypatch.setattr(env.cache, "aset", AsyncMock(side_effect=TimeoutError))
    assert await env.scope.web(original) == original and not env.scope.manifest
    assert await env.scope.web("raw") == "raw"


def test_authenticated_routes(env):
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides.update(
        {
            api.get_optional_login_user: lambda: USER,
            api.UserPayload.get_login_user: lambda: USER,
            api.get_optional_share_link: lambda: None,
            api.get_citation_resolve_service: lambda: None,
        }
    )
    client = TestClient(app)
    asyncio.run(search(env.scope))
    cid = env.scope.manifest["entries"][0]["citationId"]
    body = {"citationIds": [cid], "workItems": [{"citationId": cid, "itemIds": ["0"]}]}
    assert client.post("/resolve", json=body).status_code == 403
    assert client.post("/resolve", json={**body, "citationIds": [cid, "ordinary"]}, headers=HEADERS).status_code == 422
    response = client.post("/resolve", json=body, headers=HEADERS)
    assert response.headers["cache-control"] == "no-store" and response.json()["data"]["items"]
    ticket = client.post("/work-preview", json={"citationId": cid, "itemId": "0"}, headers=HEADERS).json()["data"][
        "ticket"
    ]
    data = client.post("/work-preview/redeem", json={"ticket": ticket}).json()["data"]
    assert data["page"] == 1 and data["previewUrl"] == "/signed-preview"
    app.dependency_overrides[api.get_optional_share_link] = lambda: object()
    assert client.post("/resolve", json=body, headers=HEADERS).status_code == 403


@pytest.mark.asyncio
async def test_mcp_real_transport_keeps_private_manifest_out_of_text(env, monkeypatch):
    import httpx
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.applications import Starlette
    from starlette.routing import Route

    from bisheng.dsh.work_mcp import WorkMcpResponse, create_work_mcp_runtime
    from test.dsh.test_work_capabilities import service

    svc = service()
    svc.user = USER
    tool = svc._tools.return_value[7]
    executor = svc._executor.return_value
    monkeypatch.setattr("bisheng.dsh.work_mcp.WorkCapabilitiesService", lambda user: svc)
    manager = create_work_mcp_runtime(
        TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=["localhost"])
    )

    async def endpoint(request):
        return WorkMcpResponse(manager, USER, connection=request)

    app = Starlette(routes=[Route("/mcp", endpoint, methods=["POST"])])
    async with (
        manager.run(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://localhost",
            headers={"accept": "application/json, text/event-stream", "mcp-protocol-version": "2025-11-25"},
        ) as client,
    ):

        async def call(name, headers=HEADERS):
            rpc = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": {"query": "test"}},
            }
            r = (await client.post("/mcp", headers=headers, json=rpc)).json()["result"]
            assert not r["isError"]
            assert "workCitations" not in r["content"][0]["text"]
            assert json.loads(r["content"][0]["text"]) == r["structuredContent"]["result"]
            return r["structuredContent"]

        tool.tool_key = "web_search"
        original = json.dumps([{"url": "https://example.org", "snippet": "context"}])
        executor.ainvoke.return_value = original
        assert await call(tool.tool_key, {}) == {"result": original}
        web = await call(tool.tool_key)
        assert json.loads(web["result"])[0]["ref"] == web["workCitations"]["entries"][0]["ref"] == "S1"
        tool.tool_key = "bisheng_knowledge_search"

        async def inner(_args):
            return await search(None)

        executor.ainvoke.side_effect = inner
        rag = await call(tool.tool_key)
        assert rag["result"]["chunks"][0]["ref"] == "S2"
        assert rag["workCitations"]["entries"][0]["kind"] == "rag"
        assert "ref" not in (await call(tool.tool_key, {}))["result"]["chunks"][0]
        # A custom endpoint with the same public alias is never a preset.
        tool.is_preset = 0
        tool.tool_key = "b" * 32
        tool.extra = {"operationId": "web_search"}
        executor.ainvoke.side_effect = None
        assert await call("web_search") == {"result": original}
        assert work.active_search.get() is None


@pytest.mark.asyncio
async def test_revocation_deletion_and_transient_failure_do_not_hide_other_sources(env, monkeypatch):
    scope = env.scope
    await search(scope)
    cid = scope.manifest["entries"][0]["citationId"]
    await scope.web([{"url": "https://test.example/1"}])
    web = scope.manifest["entries"][0]["citationId"]
    batch = {cid: ["0"], web: ["1"]}
    env.visible.side_effect = TimeoutError
    result = await scope.resolve(batch)
    assert result["retryableIds"] == [cid] and [r["citationId"] for r in result["items"]] == [web]
    env.visible.side_effect = None
    env.visible.return_value = set()
    assert (await scope.resolve(batch))["unresolved"] == [{"citationId": cid, "reason": "forbidden"}]
    access.KnowledgeFileDao.aget_file_by_ids.return_value = []
    assert (await scope.resolve(batch))["unresolved"] == [{"citationId": cid, "reason": "expired"}]
    env.cache.store.pop(scope.key(cid))
    assert (await scope.resolve(batch))["items"][0]["citationId"] == web
    assert work.WorkCitations.from_headers(SimpleNamespace(user_id=7, tenant_id=6), HEADERS) is None
    assert work.WorkCitations.from_headers(USER, {**HEADERS, "X-Bisheng-Work-Scope": "invalid"}) is None
    assert not (await work.WorkCitations.from_headers(SimpleNamespace(user_id=8, tenant_id=4), HEADERS).resolve(batch))[
        "items"
    ]


@pytest.mark.asyncio
async def test_normal_library_and_uncertain_version(env, monkeypatch):
    access.KnowledgeDao.aquery_by_id.return_value.type = 0
    permission = AsyncMock()
    monkeypatch.setattr(access.KnowledgeService.permission_service, "ensure_knowledge_use_async", permission)
    env.file.md5 = None
    await search(env.scope)
    cid = env.scope.manifest["entries"][0]["citationId"]
    batch = await env.scope.resolve({cid: ["0"]})
    permission.assert_awaited_once()
    assert batch["items"][0]["versionState"] == "unknown"
    ticket = (await env.scope.issue(cid, "0"))["ticket"]
    result = await work.redeem(USER, ticket)
    assert result["page"] is None and "bbox" not in str(result)
    permission.side_effect = access.UnAuthorizedError()
    assert not (await env.scope.resolve({cid: ["0"]}))["items"]


def test_direct_retrieval_requires_both_headers_and_existing_tool_permission(env, monkeypatch):
    from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService
    from bisheng.knowledge.api.endpoints import knowledge_space as space

    svc = SimpleNamespace(
        login_user=USER,
        aretrieve_chunks=AsyncMock(
            return_value=[
                (
                    8,
                    Document(
                        page_content="policy",
                        metadata={"document_id": 12, "document_name": "rules.pdf", "chunk_index": 0},
                    ),
                )
            ]
        ),
    )
    check = AsyncMock()
    monkeypatch.setattr(WorkCapabilitiesService, "ensure_tool_key_permitted", check)
    app = FastAPI()
    app.include_router(space.router)
    app.dependency_overrides[space.get_knowledge_space_chat_service] = lambda: svc
    app.dependency_overrides[space.get_knowledge_document_version_repository] = lambda: object()
    client = TestClient(app)

    def retrieve(headers):
        return client.post("/knowledge/space/retrieve", json={"query": "policy", "space_ids": [8]}, headers=headers)

    assert "workCitations" not in retrieve({"X-Bisheng-Work-Citations": "1"}).json()["data"]
    first = retrieve(HEADERS).json()["data"]
    assert first["chunks"][0]["ref"] == first["workCitations"]["entries"][0]["ref"] == "S1"
    check.side_effect = api.HTTPException(403, "denied")
    assert retrieve(HEADERS).status_code == 403
    assert svc.aretrieve_chunks.await_count == 2
    assert not work.safe_url("https://example.org/object?X-Amz-Signature=test")
    assert not work.safe_url("https://example.org/object?access_token=secret")


@pytest.mark.asyncio
async def test_registration_failure_keeps_search_and_cancellation_propagates(env, monkeypatch):
    monkeypatch.setattr(env.cache, "aset", AsyncMock(side_effect=TimeoutError))
    assert await search(env.scope) == await search(None)
    assert env.scope.manifest is None
    monkeypatch.setattr(env.cache, "aset", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await search(env.scope)


@pytest.mark.asyncio
@pytest.mark.parametrize("updated", ["", None])
async def test_missing_retrieval_version_never_highlights_current_file(env, updated):
    await search(env.scope, updated)
    cid = env.scope.manifest["entries"][0]["citationId"]
    detail = (await env.scope.resolve({cid: ["1"]}))["items"][0]
    assert detail["versionState"] == "unknown" and detail["sourcePayload"]["snippet"] == "part 1"
    assert "bbox" not in str(detail) and "page" not in str(detail)
    ticket = (await env.scope.issue(cid, "1"))["ticket"]
    grant = await work.redeem(USER, ticket)
    assert grant["versionState"] == "unknown" and grant["page"] is None


@pytest.mark.asyncio
async def test_web_hash_routes_preserve_navigation_and_isolate_summaries(env):
    urls = [
        "https://docs.example.org/#/alpha",
        "https://docs.example.org/#/beta",
        "https://docs.example.org/#!/beta",
        "https://docs.example.org/guide/#intro",
        "https://docs.example.org/guide#other",
    ]
    rows = await env.scope.web([{"url": url, "snippet": str(i)} for i, url in enumerate(urls)])
    assert [row["ref"] for row in rows] == ["S1", "S2", "S3", "S4", "S4"]
    wanted = {e["citationId"]: [e["itemId"]] for e in env.scope.manifest["entries"]}
    payloads = [row["sourcePayload"] for row in (await env.scope.resolve(wanted))["items"]]
    assert [p["url"] for p in payloads] == urls[:4]
    assert [p["snippet"] for p in payloads] == ["0", "1", "2", "3"]
    assert not work.safe_url("https://docs.example.org/#access_token=secret")
    assert not work.safe_url("https://docs.example.org/#/alpha?token=secret")


@pytest.mark.asyncio
async def test_display_keys_follow_account_but_resolve_stays_in_original_scope(env):
    async def keys(scope):
        await search(scope)
        rag = scope.manifest["entries"][0]
        await scope.web([{"url": "https://docs.example.org/#/alpha"}])
        return [rag, scope.manifest["entries"][0]]

    child = work.WorkCitations.from_headers(USER, {**HEADERS, "X-Bisheng-Work-Scope": str(uuid4())})
    other = work.WorkCitations.from_headers(SimpleNamespace(user_id=8, tenant_id=4), HEADERS)
    parent_entries, child_entries = await keys(env.scope), await keys(child)
    for a, b in zip(parent_entries, child_entries, strict=True):
        assert a["groupKey"] == b["groupKey"] and a["sourceKey"] == b["sourceKey"]
        assert not (await child.resolve({a["citationId"]: [a["itemId"]]}))["items"]
    await other.web([{"url": "https://docs.example.org/#/alpha"}])
    assert other.manifest["entries"][0]["groupKey"] != parent_entries[1]["groupKey"]


@pytest.mark.asyncio
async def test_preview_checks_objects_and_retries_transient_failures(env):
    await search(env.scope)
    cid = env.scope.manifest["entries"][0]["citationId"]
    env.storage.object_exists.return_value = False
    detail = (await env.scope.resolve({cid: ["0"]}))["items"][0]
    assert not detail["canPreview"] and detail["sourcePayload"]["snippet"] == "part 0"
    assert await env.scope.issue(cid, "0") == {"reason": "unavailable"}
    env.storage.object_exists.side_effect = TimeoutError
    assert await env.scope.issue(cid, "0") == {"reason": "retryable"}
    env.storage.object_exists.side_effect = lambda **kw: kw["object_name"] == "original"
    env.visible.side_effect = TimeoutError
    assert await env.scope.issue(cid, "0") == {"reason": "retryable"}
    env.visible.side_effect = None
    ticket = (await env.scope.issue(cid, "0"))["ticket"]
    env.storage.get_share_link.assert_not_awaited()
    env.storage.get_share_link.side_effect = TimeoutError
    assert await work.redeem(USER, ticket) == {"reason": "retryable"}
    assert await work.redeem(USER, ticket) == {"reason": "expired"}
    env.storage.get_share_link.side_effect = None
    grant = await work.redeem(USER, (await env.scope.issue(cid, "0"))["ticket"])
    assert grant["previewUrl"] == "/signed-preview"
    env.storage.get_share_link.assert_awaited_with("original")
