"""Work search snapshots. No message rows, anonymous grants or ordinary citation cache fallback."""

import asyncio
import hashlib
import json
import re
import secrets
from collections import defaultdict
from contextvars import ContextVar
from time import time
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID, uuid4

from loguru import logger

from bisheng.citation.domain.services.citation_handle_service import (
    HANDLE_TTL_SECONDS,
    _has_layout_boxes,
    assign_handles,
)
from bisheng.citation.domain.services.citation_registry_service import CitationRegistryService as Registry
from bisheng.citation.domain.services.daily_citation_scope import DailyCitationScope
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.knowledge.domain.services import work_citation_access as access

active_search: ContextVar["WorkCitations | None"] = ContextVar("work_knowledge_search", default=None)


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:32]


def principal(user):
    tenant = get_current_tenant_id()
    if not user or type(tenant) is not int or tenant != user.tenant_id or tenant <= 0 or user.user_id <= 0:
        return None
    return digest(tenant, user.user_id)


def safe_url(value):
    if not isinstance(value, str) or re.search(r"[\s\\\x00-\x1f\x7f]", value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
            return None
        if parsed.port == 0 or "%" in parsed.hostname:
            return None
        # Scope snapshots must not persist signed download links or bearer tokens.
        private = {
            "token",
            "access_token",
            "signature",
            "x-amz-signature",
            "x-amz-credential",
            "x-goog-signature",
            "api_key",
        }
        params = (parsed.query, parsed.fragment, parsed.fragment.partition("?")[2])
        if len(value) > 4096 or any(
            k.lower() in private for part in params for k, _ in parse_qsl(part, keep_blank_values=True)
        ):
            return None
        return value
    except ValueError:
        return None


def web_identity(url):
    # Ordinary anchors share a page, but hash routers select distinct resources.
    fragment = urlsplit(url).fragment
    route = fragment if fragment.startswith(("/", "!/")) else ""
    return Registry.normalize_url(url), route


def display_passage(content: str) -> str:
    """Unwrap KnowledgeUtils.aggregate_chunk_metadata only in the displayed copy."""
    if not content.lstrip().startswith("{<file_title>"):
        return content
    header, _, body = content.partition("<paragraph_content>")
    passage, closing, _ = body.rpartition("</paragraph_content>")
    if closing and "</file_title>" in header:
        return passage.strip()
    return content


def rag_payloads(groups):
    docs = [doc for group in groups.values() for _, doc in group]
    names = Registry._load_knowledge_names(docs)
    paths = Registry._load_folder_paths(docs)
    return {
        key: Registry._build_rag_payload_with_knowledge_names([doc for _, doc in group], names, paths)
        for key, group in groups.items()
    }


class WorkCitations:
    def __init__(self, user, namespace):
        self.user = user
        self.namespace = namespace
        self.manifest = None

    @classmethod
    def from_headers(cls, user, headers):
        if headers.get("X-Bisheng-Work-Citations") != "1":
            return None
        owner = principal(user)
        scope = headers.get("X-Bisheng-Work-Scope", "")
        if not owner or not re.fullmatch("[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}", scope):
            return None
        return cls(user, digest(owner, UUID(scope).hex))

    def key(self, cid):
        return f"citation:work:{{{self.namespace}}}:{cid}"

    async def rag(self, results, chunks):
        self.manifest = None
        try:
            async with asyncio.timeout(1):
                groups = defaultdict(list)
                for index, (space, doc) in enumerate(results):
                    fid = Registry._parse_optional_int(doc.metadata.get("document_id"))
                    if fid:
                        groups[space, fid].append(
                            (index, doc.model_copy(update={"metadata": {**doc.metadata, "knowledge_id": space}}))
                        )
                if not groups:
                    return chunks
                files = await access.load_files(self.user, {fid for _, fid in groups})
                payloads = await asyncio.to_thread(rag_payloads, groups)
                batch = []
                for (space, fid), payload in payloads.items():
                    if fid not in files:
                        continue
                    file, version = files[fid]
                    if file.knowledge_id != space:
                        continue
                    rows = groups[space, fid]
                    if any(
                        doc.metadata.get("document_update_time")
                        and (
                            not file.update_time
                            or doc.metadata["document_update_time"] != file.update_time.strftime("%Y-%m-%d %H:%M:%S")
                        )
                        for _, doc in rows
                    ):
                        continue
                    if not all(doc.metadata.get("document_update_time") for _, doc in rows):
                        version = {**version, "updated": None}
                    payload.documentName = file.file_name
                    payload.previewUrl = payload.downloadUrl = payload.sourceUrl = None
                    for item in payload.items:
                        # The browser limits each locator to 256 UTF-16 code units.
                        if len(item.itemId.encode("utf-16-le")) > 512:
                            item.itemId = digest(item.itemId)
                        if item.bbox and len(item.bbox) > 65536:
                            item.bbox = None
                    batch.append((payload, version, [i for i, _ in rows]))
                return await self._publish(chunks, batch)
        except Exception as exc:
            logger.warning("Work citation registration skipped kind=rag reason={}", type(exc).__name__)
            return chunks

    async def web(self, result):
        self.manifest = None
        try:
            async with asyncio.timeout(1):
                data = json.loads(result) if isinstance(result, str) else result
                rows = data.get("web_results") if isinstance(data, dict) else data
                if not isinstance(rows, list):
                    return result
                by_url = {}
                for i, row in enumerate(rows[:32]):
                    url = safe_url(row.get("url")) if isinstance(row, dict) else None
                    if url:
                        by_url.setdefault(web_identity(url), []).append(i)
                batch = []
                for indices in by_url.values():
                    row = {
                        k: v[:12000]
                        for k, v in rows[indices[0]].items()
                        if k
                        in {
                            "title",
                            "name",
                            "snippet",
                            "summary",
                            "source",
                            "siteName",
                            "site_name",
                            "datePublished",
                            "publishedAt",
                            "published_at",
                        }
                        and isinstance(v, str)
                    }
                    payload = Registry._build_web_payload(rows[indices[0]]["url"], [row])
                    batch.append((payload, None, indices))
                if not batch:
                    return result
                updated = await self._publish(rows, batch)
                value = {**data, "web_results": updated} if isinstance(data, dict) else updated
                return json.dumps(value, ensure_ascii=False) if isinstance(result, str) else value
        except Exception as exc:
            self.manifest = None
            logger.warning("Work citation registration skipped kind=web reason={}", type(exc).__name__)
            return result

    async def _publish(self, rows, batch):
        if not batch:
            return rows
        snapshots = {}
        entries = {}
        identities = {}
        items = []
        positions = {}
        # Display identities survive forks. Snapshot lookup and handle allocation stay scope-bound.
        owner = principal(self.user)
        if not owner:
            return rows
        created = int(time())
        for payload, version, indices in batch:
            cid = "work_" + uuid4().hex
            if version is None:
                kind = "web"
                group = digest(owner, kind, web_identity(payload.url))
                flat = Registry._flatten_web_payload(cid, payload)
                positions.update(dict.fromkeys(indices, flat[0].key))
            else:
                kind = "rag"
                group = digest(owner, kind, payload.knowledgeId, payload.documentId)
                flat = Registry._flatten_rag_payload(cid, payload)
                positions.update({i: item.key for i, item in zip(indices, flat, strict=True)})
            unique = {}
            for item in flat:
                if item.key in unique:
                    if unique[item.key] != item.sourcePayload.items[0]:
                        raise ValueError("ambiguous chunk identity")
                    continue
                unique[item.key] = item.sourcePayload.items[0]
                source = digest(group, version, item.itemId, item.sourcePayload.snippet if version else None)
                identities[item.key] = "s_" + source
                entries[item.key] = {
                    "kind": kind,
                    "citationId": cid,
                    "itemId": item.itemId,
                    "groupKey": "g_" + group,
                    "sourceKey": identities[item.key],
                }
                items.append(item)
            payload.items = list(unique.values())
            snapshots[cid] = {
                "cid": cid,
                "scope": self.namespace,
                "kind": kind,
                "created": created,
                "expires": created + HANDLE_TTL_SECONDS,
                "version": version,
                "payload": payload.model_dump(exclude_none=True),
            }
        handles = await assign_handles(DailyCitationScope("work:" + self.namespace), items, identities=identities)
        if any(not re.fullmatch(r"S[1-9]\d{0,3}", handles.get(k, "")) for k in entries):
            raise ValueError("missing handle")
        redis = await get_redis_client()
        await asyncio.gather(
            *(redis.aset(self.key(cid), snapshot, expiration=HANDLE_TTL_SECONDS) for cid, snapshot in snapshots.items())
        )
        annotated = [
            {k: v for k, v in row.items() if k not in {"ref", "workCitations"}} if isinstance(row, dict) else row
            for row in rows
        ]
        for i, key in positions.items():
            annotated[i]["ref"] = handles[key]
        self.manifest = {"version": 1, "entries": [{**entry, "ref": handles[key]} for key, entry in entries.items()]}
        return annotated

    async def resolve(self, wanted, *, preview=False):
        redis = await get_redis_client()
        records = await redis.amget([self.key(cid) for cid in wanted])
        # amget drops absent keys. Never rely on positional correspondence.
        snapshots = {
            s["cid"]: s
            for s in records
            if s["scope"] == self.namespace and s["expires"] > time() and s["cid"] in wanted
        }
        groups = defaultdict(set)
        for s in snapshots.values():
            if s["kind"] == "rag":
                p = s["payload"]
                groups[p["knowledgeId"]].add(p["documentId"])
        files = {}
        allowed = {}
        for space, ids in groups.items():
            try:
                allowed[space] = await access.visible_files(self.user, space, ids)
                if allowed[space]:
                    files.update(await access.load_files(self.user, ids))
            except Exception as exc:
                logger.warning("Work citation verification failed reason={}", type(exc).__name__)
                allowed[space] = "retry"
        result = {"items": [], "unresolved": [], "retryableIds": []}
        previews = {}
        for cid, ids in wanted.items():
            s = snapshots.get(cid)
            if not s:
                result["unresolved"].append({"citationId": cid, "reason": "expired"})
                continue
            payload = s["payload"].copy()
            selected = {i["itemId"]: i for i in payload["items"]}
            if not ids or not set(ids) <= selected.keys():
                result["unresolved"].append({"citationId": cid, "reason": "expired"})
                continue
            payload["items"] = [selected[i].copy() for i in ids]
            detail = {"citationId": cid, "type": s["kind"], "sourcePayload": payload}
            if s["kind"] == "rag":
                space, fid = payload["knowledgeId"], payload["documentId"]
                grant = allowed[space]
                if grant == "retry":
                    result["retryableIds"].append(cid)
                    continue
                if grant and fid not in files:
                    result["unresolved"].append({"citationId": cid, "reason": "expired"})
                    continue
                if not grant or fid not in grant[1] or files[fid][0].knowledge_id != space:
                    result["unresolved"].append({"citationId": cid, "reason": "forbidden"})
                    continue
                file, current = files[fid]
                state, can_preview = access.file_state(file, current, s["version"], grant[0])
                detail.update(versionState=state, canPreview=False)
                if can_preview:
                    previews.setdefault(fid, []).append(detail)
                for item in payload["items"]:
                    if item.get("content"):
                        item["content"] = display_passage(item["content"])
                    if state != "same":
                        item.pop("bbox", None)
                        item.pop("page", None)
                payload["snippet"] = payload["items"][0].get("content")
            result["items"].append(detail)

        async def check_preview(fid, details):
            try:
                async with asyncio.timeout(5):
                    resource = await access.preview_resource(files[fid][0], sign=preview)
            except Exception as exc:
                logger.warning("Work preview check failed reason={}", type(exc).__name__)
                result["retryableIds"].extend(d["citationId"] for d in details)
                return
            for detail in details:
                detail["canPreview"] = bool(resource)
                if resource and preview:
                    detail["previewUrl"] = resource

        await asyncio.gather(*(check_preview(fid, details) for fid, details in previews.items()))
        if result["retryableIds"]:
            result["items"] = [d for d in result["items"] if d["citationId"] not in result["retryableIds"]]
        return result

    async def issue(self, cid, item):
        batch = await self.resolve({cid: [item]})
        if not batch["items"] or not batch["items"][0].get("canPreview"):
            return failure(batch)
        ticket = secrets.token_urlsafe(32)
        redis = await get_redis_client()
        await redis.aset(
            ticket_key(self.user, ticket), {"namespace": self.namespace, "cid": cid, "item": item}, expiration=60
        )
        return {"ticket": ticket, "expiresIn": 60}


def failure(batch):
    if batch["retryableIds"]:
        return {"reason": "retryable"}
    return {"reason": batch["unresolved"][0]["reason"] if batch["unresolved"] else "unavailable"}


def ticket_key(user, ticket):
    return "citation:work:ticket:" + digest(principal(user), ticket)


async def redeem(user, ticket):
    if not principal(user):
        return {"reason": "forbidden"}
    redis = await get_redis_client()
    key = ticket_key(user, ticket)
    record = await redis.aget(key)
    # DEL returns 1 to exactly one caller, even if multiple readers raced.
    if not record or not await redis.adelete(key):
        return {"reason": "expired"}
    scope = WorkCitations(user, record["namespace"])
    batch = await scope.resolve({record["cid"]: [record["item"]]}, preview=True)
    if not batch["items"] or not batch["items"][0].get("previewUrl"):
        return failure(batch)
    detail = batch["items"][0]
    item = detail["sourcePayload"]["items"][0]
    page = item.get("page")
    if page is not None and page >= 0 and _has_layout_boxes(item.get("bbox")):
        page += 1
    return {
        "detail": detail,
        "itemId": record["item"],
        "versionState": detail["versionState"],
        "previewUrl": detail.pop("previewUrl"),
        "page": page if page and page > 0 else None,
    }
