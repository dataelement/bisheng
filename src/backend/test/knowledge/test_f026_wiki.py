"""T027: local permission decisions; WeKnora read responses at its GET boundary."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from bisheng.knowledge.application.provider_wiki import (
    WikiApplication,
    observe_revision,
)
from bisheng.knowledge.domain.repositories.provider_wiki_repository import (
    WikiControl,
    WikiScope,
    WikiUnavailable,
    read_proof,
)


@pytest.fixture(autouse=True)
def _fresh_wiki_caches():
    """The legacy-build verdicts are process-wide; keep tests independent."""
    from bisheng.knowledge.application import provider_wiki as wiki_module

    wiki_module._proof_absent.clear()
    wiki_module._legacy_state.clear()
    yield
    wiki_module._proof_absent.clear()
    wiki_module._legacy_state.clear()


@pytest.fixture
def wiki():
    scope = WikiScope(7, 11, 1, 2, "tenant", "library", 4, 5, 5, None, "ready")
    control = AsyncMock()
    control.scope.return_value = scope
    control.still.return_value = True
    control.source.side_effect = lambda scope, remote: 12 if remote == "doc" else None
    control.sources.side_effect = lambda scope, remotes: {"doc": 12} if "doc" in remotes else {}

    async def allow(user, *, resource_type, resource_id, action):
        return user != "OUT" if resource_type == "knowledge_space" else user == "LIN" and resource_id == 12

    async def get(scope, path, params):
        assert params["min_revision"] == 5
        if path == "source-revision":
            return {
                "success": True,
                "data": {"ready": True, "target_revision": 5, "applied_revision": 5, "empty": False},
            }
        if path == "pages/entity/a":
            return {
                "knowledge_base_id": "library",
                "slug": "entity/a",
                "title": "A",
                "page_type": "entity",
                "summary": "shared",
                "content": "shared body",
                "in_links": [],
                "out_links": ["concept/b"],
                "source_refs": ["doc|secret title", "unknown|hidden"],
            }
        if path == "graph":
            return {
                "nodes": [{"slug": "entity/a", "title": "A", "page_type": "entity", "link_count": 1}],
                "edges": [{"source": "entity/a", "target": "concept/b"}],
                "meta": {"mode": "overview", "total": 1, "returned": 1, "truncated": False},
            }
        raise AssertionError(path)

    port = AsyncMock(side_effect=get)
    return WikiApplication(control=control, get=port, allowed=allow), control, port, scope


async def test_graph_overview_returns_a_bounded_slice_with_meta(wiki):
    """The opening picture states how much of the wiki it left out."""
    app, _control, _port, _scope = wiki
    seen = []

    async def get(scope, path, params):
        if path == "source-revision":
            return {
                "success": True,
                "data": {"ready": True, "target_revision": 5, "applied_revision": 5, "empty": False},
            }
        if path == "graph":
            seen.append(dict(params))
            return {
                "nodes": [
                    {"slug": "entity/a", "title": "A", "page_type": "entity", "link_count": 3},
                    {"slug": "concept/b", "title": "B", "page_type": "concept"},
                ],
                "edges": [{"source": "entity/a", "target": "concept/b"}],
                "meta": {"mode": "overview", "total": 900, "returned": 2, "truncated": True},
            }
        raise AssertionError(path)

    app.get = AsyncMock(side_effect=get)
    result = await app.graph("LIN", 11)
    assert seen == [{"mode": "overview", "limit": 500, "min_revision": 5}]
    assert result["meta"] == {"mode": "overview", "total": 900, "returned": 2, "truncated": True}
    # A page without the degree hint stays readable; it just has no expand ring.
    assert [node["link_count"] for node in result["nodes"]] == [3, 0]


async def test_graph_ego_forwards_the_center(wiki):
    app, _control, _port, _scope = wiki
    seen = []

    async def get(scope, path, params):
        if path == "source-revision":
            return {
                "success": True,
                "data": {"ready": True, "target_revision": 5, "applied_revision": 5, "empty": False},
            }
        if path == "graph":
            seen.append(dict(params))
            return {
                "nodes": [{"slug": "entity/a", "title": "A", "page_type": "entity", "link_count": 3}],
                "edges": [],
                "meta": {
                    "mode": "ego",
                    "total": 900,
                    "returned": 1,
                    "truncated": True,
                    "center": "entity/a",
                    "depth": 1,
                },
            }
        raise AssertionError(path)

    app.get = AsyncMock(side_effect=get)
    result = await app.graph("LIN", 11, mode="ego", center="entity/a", depth=1, limit=200)
    assert seen == [{"mode": "ego", "center": "entity/a", "depth": 1, "limit": 200, "min_revision": 5}]
    assert result["meta"]["mode"] == "ego"
    assert result["meta"]["center"] == "entity/a"


async def test_graph_refuses_an_upstream_that_ignores_ego_mode(wiki):
    """A build that answers overview for an ego request must not be merged as neighbors."""
    app, _control, _port, _scope = wiki

    async def get(scope, path, params):
        if path == "source-revision":
            return {
                "success": True,
                "data": {"ready": True, "target_revision": 5, "applied_revision": 5, "empty": False},
            }
        if path == "graph":
            # Ignored `mode`/`center`: the slice is the global overview.
            return {
                "nodes": [{"slug": "entity/z", "title": "Z", "page_type": "entity"}],
                "edges": [],
                "meta": {"mode": "overview", "total": 9, "returned": 1, "truncated": True},
            }
        raise AssertionError(path)

    app.get = AsyncMock(side_effect=get)
    with pytest.raises(WikiUnavailable):
        await app.graph("LIN", 11, mode="ego", center="entity/a")

    # Without meta there is no way to prove the slice is the asked-for ego BFS.
    async def no_meta(scope, path, params):
        if path == "source-revision":
            return {
                "success": True,
                "data": {"ready": True, "target_revision": 5, "applied_revision": 5, "empty": False},
            }
        return {"nodes": [], "edges": []}

    app.get = AsyncMock(side_effect=no_meta)
    with pytest.raises(WikiUnavailable):
        await app.graph("LIN", 11, mode="ego", center="entity/a")


async def test_graph_rejects_an_unknown_mode(wiki):
    app, _control, port, _scope = wiki
    with pytest.raises(WikiUnavailable):
        await app.graph("LIN", 11, mode="neighbours")
    port.assert_not_awaited()


async def test_shared_graph_body_but_independent_original(wiki):
    app, _, _, _ = wiki
    pages = [await app.page(user, 11, generation=2, slug="entity/a") for user in ("LIN", "ZHOU")]
    assert pages[0]["sources"] == [{"file_id": 12}, {"restricted": True}]
    assert pages[1]["sources"] == [{"restricted": True}] * 2
    assert pages[0]["content"] == pages[1]["content"] == "shared body"
    assert "secret title" not in str(pages)
    assert await app.graph("LIN", 11) == await app.graph("ZHOU", 11)
    assert await app.source("LIN", 11, generation=2, remote_id="doc", action="download") == 12
    for user, remote in [("ZHOU", "doc"), ("LIN", "unknown")]:
        with pytest.raises(WikiUnavailable):
            await app.source(user, 11, generation=2, remote_id=remote, action="download")


async def test_outside_old_slug_and_pending_no_content(wiki):
    app, control, port, scope = wiki
    for call in [
        app.page("OUT", 11, generation=2, slug="entity/a"),
        app.search("OUT", 11, "A"),
        app.source("OUT", 11, generation=2, remote_id="doc", action="visible"),
        app.page("LIN", 11, generation=1, slug="entity/a"),
        app.page("LIN", 11, generation=2, slug="../secret"),
    ]:
        with pytest.raises(WikiUnavailable):
            await call
    port.assert_not_awaited()
    control.scope.return_value = replace(scope, pending="delete-op")
    assert await app.status("LIN", 11) == "updating"
    with pytest.raises(WikiUnavailable):
        await app.graph("LIN", 11)
    control.release.assert_not_awaited()
    assert all(c.args[1] == "source-revision" for c in port.await_args_list)


async def test_delete_arriving_during_page_read_discards_result(wiki):
    app, control, _, _scope = wiki
    # The binding snapshot moved between the gate and the finish (delete/detach).
    control.still.return_value = False
    with pytest.raises(WikiUnavailable):
        await app.page("LIN", 11, generation=2, slug="entity/a")
    control.still.assert_awaited()


@pytest.mark.parametrize(
    "target,applied,minimum,empty,ready,allows",
    [
        (5, 5, 5, False, True, True),
        (6, 5, 5, False, True, False),
        (4, 4, 5, False, True, False),
        (0, 0, 0, False, True, False),
        (0, 0, 0, True, True, True),
        (True, True, 0, False, True, False),
        (5, 5, 5, False, False, False),
    ],
)
def test_exact_read_only_proof(target, applied, minimum, empty, ready, allows):
    wire = {
        "success": True,
        "data": {"target_revision": target, "applied_revision": applied, "empty": empty, "ready": ready},
    }
    assert read_proof(wire, minimum) is allows


async def test_writer_cas_release_only_for_pinned_library_and_delete(wiki):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from bisheng.common.errcode.knowledge import KnowledgeOperationPlanConflictError
    from bisheng.core.context.tenant import current_tenant_id
    from bisheng.knowledge.domain.models.provider_control import KnowledgeProviderBinding as Binding

    _, _, _, scope = wiki
    token = current_tenant_id.set(scope.tenant_id)
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    control = WikiControl(sessions)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Binding.__table__.create)
        async with sessions.begin() as session:
            session.add(
                Binding(
                    tenant_id=7,
                    space_id=11,
                    provider_key="weknora",
                    active_generation=2,
                    state="ready",
                    revision=4,
                    wiki_target_revision=5,
                    wiki_applied_revision=5,
                )
            )
        async with sessions.begin() as session:
            with pytest.raises(KnowledgeOperationPlanConflictError):
                await control.require_provider_safe_deletion(session, 11, "knowledge_space_clear")
            assert await control.begin(session, scope, "delete1")
            assert not await control.begin(session, scope, "delete2")
            pending = replace(scope, pending="delete1", revision=5)
            assert not await control.pin(session, pending, "delete1", 5)
            assert await control.pin(session, pending, "delete1", 8)
            pinned = replace(pending, revision=6, target=8)
            get = AsyncMock(
                return_value={
                    "success": True,
                    "data": {"target_revision": 8, "applied_revision": 8, "empty": False, "ready": True},
                }
            )
            proof = await observe_revision(get, pinned)
            assert not await control.release(
                session, pinned, "delete1", replace(proof, scope=replace(pinned, remote_kb_id="other"))
            )
            assert not await control.release(session, pinned, "other", proof)
            assert await control.release(session, pinned, "delete1", proof)
            released = replace(pinned, revision=7, pending=None, applied=8)
            assert await control.begin(session, released, "delete2")
            assert not await control.release(session, pinned, "delete1", proof)
    finally:
        current_tenant_id.reset(token)
        await engine.dispose()


@pytest.mark.parametrize(
    "status,content_type,absent",
    [
        (404, "text/plain", True),
        (404, "text/plain; charset=utf-8", True),
        (404, "application/json; charset=utf-8", False),
        (409, "text/plain", False),
        (500, "text/plain", False),
    ],
)
def test_only_a_plain_text_404_means_the_proof_route_is_missing(status, content_type, absent):
    """A BiSheng-provisioned build answers JSON for every refusal, so a JSON body
    must stay ``query_failed`` rather than be read as 'this build lacks the route'."""
    import httpx as httpx_module

    from bisheng.knowledge.application.provider_wiki import _route_absent

    response = httpx_module.Response(status, headers={"content-type": content_type})
    assert _route_absent(response) is absent


def _unproven_app(stats):
    """A space bound to a WeKnora build without ``wiki/source-revision``."""
    from bisheng.knowledge.application.provider_wiki import WikiProofUnsupported

    scope = WikiScope(7, 11, 1, 2, "tenant", "library", 4, 5, 5, None, "ready")
    control = AsyncMock()
    control.scope.return_value = scope
    control.still.return_value = True
    calls = []

    async def get(scope, path, params):
        calls.append(path)
        if path == "source-revision":
            raise WikiProofUnsupported()
        if path == "stats":
            if isinstance(stats, Exception):
                raise stats
            return stats
        if path in {"graph", "pages/entity/a"}:
            return {
                "knowledge_base_id": "library",
                "slug": "entity/a",
                "title": "A",
                "page_type": "entity",
                "summary": "s",
                "content": "c",
                "in_links": [],
                "out_links": [],
                "source_refs": [],
                "nodes": [],
                "edges": [],
            }
        raise AssertionError(path)

    async def allow(user, *, resource_type, resource_id, action):
        return True

    app = WikiApplication(control=control, get=AsyncMock(side_effect=get), allowed=allow)
    app.calls = calls  # type: ignore[attr-defined]
    return app


async def test_build_without_proof_route_reads_the_published_wiki():
    app = _unproven_app({"total_pages": 22, "pages_by_type": {"concept": 12}})
    assert await app.status("LIN", 11) == "ready"
    # A build that answers no per-request meta still opens the graph; the client
    # just gets no total and therefore shows no truncation hint.
    assert await app.graph("LIN", 11) == {
        "nodes": [],
        "edges": [],
        "meta": {"mode": "overview", "total": 0, "returned": 0, "truncated": False},
    }


async def test_build_without_proof_route_and_no_pages_is_empty():
    app = _unproven_app({"total_pages": 0})
    assert await app.status("LIN", 11) == "empty"


async def test_legacy_readiness_is_probed_once_then_cached():
    """Clicking through the graph must not re-probe the provider per node."""
    app = _unproven_app({"total_pages": 22})
    for _ in range(4):
        assert await app.status("LIN", 11) == "ready"
    assert app.calls.count("stats") == 1
    assert "source-revision" in app.calls


async def test_legacy_page_read_costs_one_provider_call_after_warmup():
    app = _unproven_app({"total_pages": 22})
    await app.status("LIN", 11)  # the panel's status poll warms the verdict
    app.calls.clear()
    page = await app.page("LIN", 11, generation=2, slug="entity/a")
    assert page["slug"] == "entity/a"
    assert app.calls == ["pages/entity/a"]


async def test_cached_proof_miss_skips_the_provider_round_trip():
    """A remembered 'this build has no proof route' must not be re-probed."""
    import time

    from bisheng.knowledge.application import provider_wiki as wiki_module
    from bisheng.knowledge.application.provider_v1_runtime import instance_client
    from bisheng.knowledge.application.provider_wiki import WikiProofUnsupported, scoped_wiki_get

    scope = WikiScope(7, 11, 1, 2, "tenant", "library", 4, 5, 5, None, "ready")
    wiki_module._cache_put(wiki_module._proof_absent, wiki_module._library_key(scope), True, 60.0, time.monotonic())

    def _boom(*args, **kwargs):
        raise AssertionError("the provider must not be contacted")

    import bisheng.knowledge.application.provider_v1_runtime as runtime_module

    original = runtime_module.instance_client
    runtime_module.instance_client = _boom
    try:
        with pytest.raises(WikiProofUnsupported):
            await scoped_wiki_get(scope, "source-revision", {"min_revision": 0})
    finally:
        runtime_module.instance_client = original
        assert instance_client is original


@pytest.mark.parametrize(
    "stats",
    [WikiUnavailable(), {"total_pages": "22"}, {"total_pages": -1}, {"pages": []}, {}],
)
async def test_build_without_proof_route_fails_closed_on_unreadable_counts(stats):
    app = _unproven_app(stats)
    assert await app.status("LIN", 11) == "query_failed"


async def test_missing_proof_route_is_never_a_watermark():
    """``observe_revision`` must not turn 'route absent' into a valid proof."""
    from bisheng.knowledge.application.provider_wiki import WikiProofUnsupported

    scope = WikiScope(7, 11, 1, 2, "tenant", "library", 4, 5, 5, None, "ready")

    async def get(scope, path, params):
        raise WikiProofUnsupported()

    observation = await observe_revision(get, scope)
    assert observation.wire == {}
    assert read_proof(observation.wire, scope.target) is False


async def test_json_proof_refusal_stays_query_failed(wiki):
    """A patched build that refuses the proof (JSON 404/409) is not a legacy build."""
    app, control, _port, _scope = wiki

    async def get(scope, path, params):
        if path == "source-revision":
            return {"success": False, "error": "No managed Wiki revision"}
        raise AssertionError(path)

    app.get = AsyncMock(side_effect=get)
    assert await app.status("LIN", 11) == "query_failed"
    control.release.assert_not_awaited()
