"""Managed Wiki. The injected GET port is bound to the frozen provider instance/KB.

GET never acknowledges a write. Only a writer with its operation-specific target
revision may checkpoint convergence in the transaction that finishes the write.
"""

from urllib.parse import quote

from bisheng.knowledge.domain.repositories.provider_wiki_repository import (
    WikiControl,
    WikiObservation,
    WikiUnavailable,
    read_proof,
)
from bisheng.permission.application.business_authorization import check_business_action


class WikiProofUnsupported(Exception):
    """The bound WeKnora build has no ``wiki/source-revision`` route.

    Stock WeKnora (v0.9.0 upstream) serves pages/graph/search but not the
    managed-library revision proof. It is not an error the user can fix, and it
    is not a refusal either: the read paths are answered from the published page
    count instead, while every write path keeps requiring the proof (``release``
    can only succeed with a real observation).
    """


def _route_absent(response) -> bool:
    """A route that this build never registered answers with its plain-text 404.

    The managed-Wiki proof route exists in BiSheng-provisioned builds and answers
    JSON for every real refusal (unknown KB, unmanaged library, not converged).
    A JSON body must therefore stay ``query_failed`` instead of being read as
    "this build has no proof".
    """
    content_type = (response.headers.get("content-type") or "").lower()
    return response.status_code == 404 and "application/json" not in content_type


# A read used to cost three upstream round trips per click on a legacy build:
# the proof probe (404), the readiness probe (stats), then the page itself. Each
# one also re-resolves the binding and opens a transport, so the two probes were
# the larger half of a ~6 s page read. Both answers are per (instance, library)
# and change only when the build or the Wiki changes, so they are cached briefly:
# long enough that a click never re-probes, short enough that an upgraded build
# or a freshly generated Wiki is picked up without a restart.
_PROOF_ABSENT_TTL = 300.0
_LEGACY_STATE_TTL = 10.0
_MAX_CACHED_LIBRARIES = 512
_proof_absent: dict[tuple[int | None, str | None], float] = {}
_legacy_state: dict[tuple[int | None, str | None], tuple[str, float]] = {}


def _library_key(scope) -> tuple[int | None, str | None]:
    return scope.instance_id, scope.remote_kb_id


def _cache_get(cache, key, now):
    entry = cache.get(key)
    if entry is None:
        return None
    value, expires_at = entry if isinstance(entry, tuple) else (True, entry)
    if expires_at <= now:
        cache.pop(key, None)
        return None
    return value


def _cache_put(cache, key, value, ttl, now):
    if len(cache) >= _MAX_CACHED_LIBRARIES:
        for stale in [k for k, entry in cache.items() if (entry[1] if isinstance(entry, tuple) else entry) <= now]:
            cache.pop(stale, None)
        if len(cache) >= _MAX_CACHED_LIBRARIES:
            cache.clear()
    cache[key] = (value, now + ttl) if value is not True else now + ttl


async def scoped_wiki_get(scope, path, params):
    import time

    import httpx

    from bisheng.knowledge.application.provider_v1_runtime import instance_client
    from bisheng.knowledge.infrastructure.providers.registry import PortContext

    kb = scope.remote_kb_id
    if not kb or kb in (".", "..") or any(c in kb for c in "/\\%?#"):
        raise WikiUnavailable()
    key = _library_key(scope)
    if path == "source-revision" and _cache_get(_proof_absent, key, time.monotonic()) is not None:
        raise WikiProofUnsupported()
    ctx = PortContext(
        scope.tenant_id,
        scope.space_id,
        "weknora",
        "wiki_read",
        scope.instance_id,
        scope.generation,
        scope.remote_scope_id,
        kb,
    )
    async with instance_client(ctx) as client:
        try:
            response = await client.get("knowledgebase/" + quote(kb, safe="") + "/wiki/" + path, params=params)
            response.raise_for_status()
            row = response.json()
        except httpx.HTTPStatusError as exc:
            if path == "source-revision" and _route_absent(exc.response):
                _cache_put(_proof_absent, key, True, _PROOF_ABSENT_TTL, time.monotonic())
                raise WikiProofUnsupported() from None
            if path == "source-revision":
                return {}  # an unreadable proof is query_failed, never an empty or ready Wiki
            raise WikiUnavailable() from None
        except (httpx.HTTPError, ValueError):
            if path == "source-revision":
                return {}
            raise WikiUnavailable() from None
        if not isinstance(row, dict):
            raise WikiUnavailable()
    if path == "source-revision":
        # A build that answers the proof at all is not the legacy one; drop a stale verdict.
        _proof_absent.pop(key, None)
    return row


async def observe_revision(get, scope):
    """Read from the frozen library, with no local or remote write.

    A build without the proof route yields an empty observation, which is not a
    valid proof — so cutover keeps its read barrier rather than inferring one.
    """
    try:
        wire = await get(scope, "source-revision", {"min_revision": scope.target})
    except WikiProofUnsupported:
        wire = {}
    return WikiObservation(scope, wire)


def _slug(value):
    if (
        not isinstance(value, str)
        or len(value) > 255
        or any(p in ("", ".", "..") for p in value.split("/"))
        or any(c in value for c in "%?#\\")
        or not value.isprintable()
    ):
        raise WikiUnavailable()
    return value


def _acting_user_id(user) -> int | None:
    value = getattr(user, "user_id", None)
    return value if type(value) is int and value > 0 else None


# The provider slices its graph per request. ``overview`` is the opening picture
# (top pages by degree); ``ego`` is the per-node drill-down. There is no cursor
# that walks a large wiki, so the client grows the canvas one node at a time.
GRAPH_MODES = ("overview", "ego")
GRAPH_DEFAULT_LIMIT = 500
GRAPH_MAX_LIMIT = 2000
GRAPH_MAX_DEPTH = 3


def _link_count(node) -> int:
    """A hint for the expand affordance only; never a reason to reject a page."""
    value = node.get("link_count")
    if type(value) is not int or value < 0:
        return 0
    return value


def _graph_meta(row, *, mode, center, depth, returned):
    """Prove the slice is the one that was asked for.

    An upstream that ignores ``mode`` answers with an overview slice; merging
    that as "neighbors of this node" would redraw the graph around the wrong
    nodes without any visible error. So an ego response that does not name its
    own mode and center is refused rather than trusted.
    """
    raw = row.get("meta")
    if not isinstance(raw, dict):
        if mode == "ego":
            raise WikiUnavailable()
        # A build without per-request meta can still open the graph; the client
        # simply has no total to compare against, so it shows no truncation hint.
        return {"mode": mode, "total": returned, "returned": returned, "truncated": False}
    if raw.get("mode") != mode:
        raise WikiUnavailable()
    total, count, truncated = raw.get("total"), raw.get("returned"), raw.get("truncated")
    if type(total) is not int or type(count) is not int or total < 0 or count < 0 or type(truncated) is not bool:
        raise WikiUnavailable()
    meta = {"mode": mode, "total": total, "returned": count, "truncated": truncated}
    if mode == "ego":
        if raw.get("center") != center:
            raise WikiUnavailable()
        meta["center"] = center
        meta["depth"] = depth
    return meta


class WikiApplication:
    def __init__(self, *, get, control=None, allowed=check_business_action):
        self.get, self.control, self.allowed = get, control or WikiControl(), allowed

    def _bound_get(self, user_id):
        """Bind the acting user for the signed external-user token on each read."""

        from bisheng.knowledge.application.provider_external_token import provider_external_identity

        async def get(scope, path, params):
            with provider_external_identity(user_id):
                return await self.get(scope, path, params)

        return get

    @classmethod
    def from_runtime(cls, resolver):
        """Use only a capability-proven KB-bound port; the port prefixes the Wiki base path."""

        async def get(scope, path, params):
            binding = {
                "tenant_id": scope.tenant_id,
                "space_id": scope.space_id,
                "provider_key": "weknora",
                "state": scope.state,
                "generation": scope.generation,
                "instance_id": scope.instance_id,
                "remote_scope_id": scope.remote_scope_id,
                "remote_kb_id": scope.remote_kb_id,
            }
            port = resolver.resolve(
                tenant_id=scope.tenant_id,
                space_id=scope.space_id,
                provider_key="weknora",
                binding=binding,
                operation="wiki_read",
            )
            return await port.get(path, params=params)

        return cls(get=get)

    async def _scope(self, user, space, generation=None):
        if not await self.allowed(user, resource_type="knowledge_space", resource_id=space, action="visible"):
            raise WikiUnavailable()
        scope = await self.control.scope(space)
        if generation is not None and (type(generation) is not int or generation != scope.generation):
            raise WikiUnavailable()
        return scope

    async def _finish(self, user, scope):
        """Discard a read that raced a delete/detach of this space.

        The gate that authorized the request already ran (``_scope``); what can
        still change under a read is the binding itself. Re-reading its snapshot
        is one primary-key row instead of another permission resolution plus the
        four joins ``scope()`` does — that second full check was ~1 s per read.
        A revoked permission is enforced by the next request's gate.
        """
        if not await self.control.still(scope):
            raise WikiUnavailable()

    async def _state(self, scope, user_id):
        import time

        if scope.state != "ready":
            return "preparing"
        if scope.pending is not None or scope.target != scope.applied:
            return "updating"
        key = _library_key(scope)
        if _cache_get(_proof_absent, key, time.monotonic()) is not None:
            return await self._unproven_state(scope, user_id)
        try:
            wire = await self._bound_get(user_id)(scope, "source-revision", {"min_revision": scope.target})
        except WikiProofUnsupported:
            _cache_put(_proof_absent, key, True, _PROOF_ABSENT_TTL, time.monotonic())
            return await self._unproven_state(scope, user_id)
        if not read_proof(wire, scope.target):
            if (
                isinstance(wire, dict)
                and wire.get("success") is True
                and isinstance(row := wire.get("data"), dict)
                and row.get("ready") is False
            ):
                return "generating"
            return "query_failed"
        return "empty" if wire["data"]["empty"] else "ready"

    async def _unproven_state(self, scope, user_id):
        """Published Wiki on a build that has no revision-proof route.

        The watermark cannot be read there, so the read is admitted on the
        published page count alone: an empty Wiki is ``empty``, anything else is
        ``ready``. Nothing is acknowledged — a write still has to present a real
        proof in ``WikiControl.release``, which such a build can never supply.

        The count is cached for a few seconds so that clicking through the graph
        does not re-probe the provider on every node; ``status`` polls at 15 s,
        so a regeneration is still noticed by the panel that drives the view.
        """
        import time

        key = _library_key(scope)
        cached = _cache_get(_legacy_state, key, time.monotonic())
        if cached is not None:
            return cached
        try:
            row = await self._bound_get(user_id)(scope, "stats", {})
        except WikiUnavailable:
            return "query_failed"
        total = row.get("total_pages")
        if type(total) is not int or total < 0:
            return "query_failed"
        state = "ready" if total else "empty"
        _cache_put(_legacy_state, key, state, _LEGACY_STATE_TTL, time.monotonic())
        return state

    async def status_detail(self, user, space):
        scope = await self._scope(user, space)
        state = await self._state(scope, _acting_user_id(user))
        await self._finish(user, scope)
        return {"state": state, "generation": scope.generation}

    async def status(self, user, space):
        return (await self.status_detail(user, space))["state"]

    async def _read(self, scope, path, user_id, **params):
        if await self._state(scope, user_id) not in ("empty", "ready"):
            raise WikiUnavailable()
        return await self._bound_get(user_id)(scope, path, {"min_revision": scope.target, **params})

    async def _file(self, user, scope, remote_id, action):
        file_id = await self.control.source(scope, remote_id)
        if file_id is None or not await self.allowed(
            user, resource_type="knowledge_file", resource_id=file_id, action="visible"
        ):
            return None
        if action == "visible" or await self.allowed(
            user, resource_type="knowledge_file", resource_id=file_id, action=action
        ):
            return file_id
        return None

    async def _sources(self, user, scope, refs):
        """Resolve a page's cited sources to visible local files.

        One query for every ref, then one permission check per resolved file: the
        per-ref session and join were what made a page detail arrive seconds after
        the graph. An unresolved or unauthorized ref stays ``restricted``.
        """
        remotes = [ref.partition("|")[0] for ref in refs]
        resolved = await self.control.sources(scope, remotes)
        visible = {}
        for remote in dict.fromkeys(remotes):
            file_id = resolved.get(remote)
            if file_id is not None and await self.allowed(
                user, resource_type="knowledge_file", resource_id=file_id, action="visible"
            ):
                visible[remote] = file_id
        return [{"file_id": visible.get(remote)} if remote in visible else {"restricted": True} for remote in remotes]

    async def source(self, user, space, *, generation, remote_id, action):
        scope = await self._scope(user, space, generation)
        if generation is None or action not in ("visible", "download") or scope.state != "ready" or scope.pending:
            raise WikiUnavailable()
        file_id = await self._file(user, scope, remote_id, action)
        if file_id is None:
            raise WikiUnavailable()
        await self._finish(user, scope)
        return file_id  # local resource only, never a provider URL or a download credential

    def _summary(self, scope, row):
        if row["knowledge_base_id"] != scope.remote_kb_id:
            raise WikiUnavailable()
        return {"slug": _slug(row["slug"]), **{k: row[k] for k in ("title", "page_type", "summary")}}

    async def page(self, user, space, *, generation, slug):
        scope = await self._scope(user, space, generation)
        if generation is None:
            raise WikiUnavailable()
        row = await self._read(scope, "pages/" + quote(_slug(slug), safe="/"), _acting_user_id(user))
        page = self._summary(scope, row)
        if page["slug"] != slug:
            raise WikiUnavailable()
        page.update(
            content=row["content"],
            in_links=[_slug(s) for s in row.get("in_links") or ()],
            out_links=[_slug(s) for s in row.get("out_links") or ()],
            sources=await self._sources(user, scope, row.get("source_refs") or ()),
        )
        await self._finish(user, scope)
        return page

    async def graph(
        self,
        user,
        space,
        *,
        generation=None,
        mode="overview",
        center=None,
        depth=1,
        limit=GRAPH_DEFAULT_LIMIT,
    ):
        """One bounded slice of the wiki graph; never the whole library.

        ``overview`` opens the canvas with the top pages by degree, ``ego`` adds
        the neighbourhood around one node. The provider recomputes from the full
        page list on every call, so the client asks for the smallest slice that
        answers the interaction instead of paging through a large graph.
        """
        scope = await self._scope(user, space, generation)
        if mode not in GRAPH_MODES:
            raise WikiUnavailable()
        if mode == "ego":
            if not isinstance(center, str) or not center:
                raise WikiUnavailable()
            center = _slug(center)
            params = {"mode": mode, "center": center, "depth": depth, "limit": limit}
        else:
            params = {"mode": mode, "limit": limit}
        row = await self._read(scope, "graph", _acting_user_id(user), **params)
        nodes = [
            {
                "slug": _slug(n["slug"]),
                "page_type": n["page_type"],
                "title": n["title"],
                "link_count": _link_count(n),
            }
            for n in row["nodes"] or ()
        ]
        edges = [{k: _slug(e[k]) for k in ("source", "target")} for e in row["edges"] or ()]
        meta = _graph_meta(row, mode=mode, center=center, depth=depth, returned=len(nodes))
        await self._finish(user, scope)
        return {"nodes": nodes, "edges": edges, "meta": meta}

    async def search(self, user, space, query, *, generation=None):
        scope = await self._scope(user, space, generation)
        row = await self._read(scope, "search", _acting_user_id(user), q=query)
        result = [self._summary(scope, p) for p in row["pages"] or ()]
        await self._finish(user, scope)
        return result
