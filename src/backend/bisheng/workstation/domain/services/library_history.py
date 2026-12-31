"""Index only persisted personal deliverables; live reads repeat the source authorization."""

import asyncio
import json
import os
import re
from collections import defaultdict
from hashlib import sha256
from urllib.parse import unquote
from uuid import uuid4

from loguru import logger
from minio.error import S3Error

from bisheng.core.storage.chat_attachment import answer_file_id, build_answer_file_object_name, chat_object_prefix
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.linsight.domain.models.linsight_session_version import SessionVersionStatusEnum
from bisheng.linsight.domain.services.file_events import is_deliverable_path
from bisheng.linsight.domain.services.unattended_run import is_unattended_run
from bisheng.workstation.domain.models.library import LibraryChatItem
from bisheng.workstation.domain.repositories import library_history as repo


def _digest(*values):
    return sha256(json.dumps(values, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def _answer_key(source, entry, name, run_id):
    key = entry.get("object_name")
    if not isinstance(key, str) or not key.startswith(chat_object_prefix(source.user_id)):
        return None
    path = entry.get("path")
    if path and (not isinstance(path, str) or not is_deliverable_path(path) or "." in path.split("/")):
        return None
    # Legacy answer copies use a fresh uuid, not the display name or temporary URL.
    leaf = key.removeprefix(chat_object_prefix(source.user_id))
    if re.fullmatch(r"[a-f0-9]{32}(?:\.\w{1,9})?", leaf):
        return key
    workspace_id = entry.get("workspace_file_id")
    if run_id and workspace_id and entry.get("file_id") == answer_file_id(key):
        if key == build_answer_file_object_name(source.user_id, run_id, workspace_id, name):
            return key
    return None


def _research_key(source, entry, bucket):
    from bisheng.linsight.domain.services.artifact_preview_service import LinsightArtifactPreviewService
    from bisheng.linsight.domain.services.deliverable_download_service import find_deliverable

    url = entry.get("file_url")
    if not isinstance(url, str) or url.startswith("//"):
        return None
    key = url.removeprefix("/").removeprefix(bucket + "/")
    # Legacy names can contain literal %, # and ?. Only inspect escapes for unsafe paths;
    # manifest lookup, object stat and signing must all use the exact stored key.
    if not key.startswith(f"linsight/final_result/{source.id}/"):
        return None
    for part in unquote(key).split("/"):
        if part in ("", ".", "..") or "\\" in part or "\x00" in part:
            return None
    if find_deliverable(source, key, bucket) != entry:
        return None
    return LinsightArtifactPreviewService.owned_file_key(source, url, bucket)


def _manifest(source, kind, bucket):
    """Return verified identities and flag ambiguous legacy rows for later reconciliation."""
    if kind == "research":
        if is_unattended_run(source) or source.status != SessionVersionStatusEnum.COMPLETED:
            return {}, False
        if not isinstance(source.output_result, dict):
            return {}, bool(source.output_result)
        entries = source.output_result.get("final_files") or []
        chat = source.session_id
    else:
        try:
            entries = json.loads(source.files or "[]")
        except (ValueError, TypeError):
            return {}, True
        try:
            extra = json.loads(source.extra or "{}")
        except (ValueError, TypeError):
            # Legacy UUID copies predate structured run metadata. A run-bound key still requires a valid run_id.
            extra = {}
        if isinstance(extra, dict) and extra.get("content_safety") is True:
            return {}, False
        run_id = extra.get("run_id") if isinstance(extra, dict) else None
        chat = source.chat_id
    if not isinstance(entries, list):
        return {}, True
    result = {}
    by_file_id = {}
    ambiguous = set()
    unknown = False
    for entry in entries:
        if not isinstance(entry, dict):
            unknown = True
            continue
        if kind == "answer" and (entry.get("source") != "code_interpreter" or not entry.get("object_name")):
            continue
        name = entry.get("file_name") or entry.get("filename")
        if not isinstance(name, str) or not name.strip() or len(name) > 1024 or re.search(r"[/\\\x00-\x1f]", name):
            unknown = True
            continue
        try:
            key = _answer_key(source, entry, name, run_id) if kind == "answer" else _research_key(source, entry, bucket)
        except (ValueError, TypeError):
            key = None
        if not key:
            unknown = True
            continue
        file_id = str(entry.get("file_id") or _digest(key))
        if len(file_id) > 128:
            file_id = _digest(file_id)
        # Retain the binding when legacy IDs are filled in later. A server-owned
        # answer copy or final-result key denotes one file within this source.
        identity = _digest(source.tenant_id, source.user_id, kind, chat, str(source.id), key)
        previous = by_file_id.setdefault(file_id, identity)
        if previous != identity:
            ambiguous.update((identity, previous))
        if identity in result and result[identity] != (key, name, file_id, entry):
            ambiguous.add(identity)
        result[identity] = (key, name, file_id, entry)
    for identity in ambiguous:
        del result[identity]
    return result, unknown or bool(ambiguous)


def _revision(identity, key, name, entry, size):
    return _digest(identity, key, name, entry.get("file_md5"), entry.get("size"), size)[:32]


async def resolve_chat_items(user, items, *, lock_db=None) -> dict[str, str]:
    ids = defaultdict(set)
    scoped = []
    for item in items:
        if (item.tenant_id, item.user_id) != (user.tenant_id, user.user_id) or item.availability != "ready":
            continue
        if item.source_kind not in repo.SOURCES:
            continue
        scoped.append(item)
        ids[item.source_kind].add(item.source_id)
    if not scoped:
        return {}
    sources = await repo.read_sources(user, ids, lock_db=lock_db)
    bucket = (await get_minio_storage()).bucket if "research" in ids else ""
    manifests = {pair: _manifest(source, pair[0], bucket)[0] for pair, source in sources.items()}
    resolved = {}
    for item in scoped:
        pair = item.source_kind, item.source_id
        source = sources.get(pair)
        record = manifests.get(pair, {}).get(item.identity_key)
        if not source or not record or item.chat_id != (source.chat_id if pair[0] == "answer" else source.session_id):
            continue
        key, name, file_id, entry = record
        if (
            item.name == name
            and file_id == item.source_file_id
            and item.revision == _revision(item.identity_key, key, name, entry, item.size)
        ):
            resolved[item.item_id] = key
    return resolved


async def history_state(user) -> str:
    return await repo.state(user)


async def _stat(storage, key):
    try:
        return await asyncio.to_thread(storage.minio_client_sync.stat_object, storage.bucket, key)
    except S3Error as exc:
        if exc.code in ("NoSuchKey", "NoSuchObject"):
            return None
        raise


async def _project(job):
    if job.source_kind == "deleted":
        await repo.reconcile(job, None, [])
        return
    sources = await repo.read_sources(job, {job.source_kind: [job.source_id]})
    source = sources.get((job.source_kind, job.source_id))
    if not source:
        await repo.reconcile(job, None, [])
        return
    storage = await get_minio_storage()
    manifest, unknown = _manifest(source, job.source_kind, storage.bucket)
    items = []
    unavailable = set()
    for identity, (key, name, file_id, entry) in manifest.items():
        try:
            stat = await _stat(storage, key)
        except Exception as exc:
            logger.warning("Library metadata deferred ({})", type(exc).__name__)
            unavailable.add(identity)
            continue
        if not stat:
            continue
        modified = entry.get("file_mtime")
        estimated = False
        if not isinstance(modified, (float, int)) or not 0 < modified < 253402300800:
            original = stat.last_modified if job.source_kind == "research" else None
            estimated = job.source_kind == "research" and original is None
            modified = (original or source.create_time).timestamp()
        items.append(
            LibraryChatItem(
                item_id=uuid4().hex,
                tenant_id=job.tenant_id,
                user_id=job.user_id,
                identity_key=identity,
                storage_key=_digest(storage.bucket, key),
                source_kind=job.source_kind,
                source_id=job.source_id,
                chat_id=source.chat_id if job.source_kind == "answer" else source.session_id,
                source_file_id=file_id,
                name=name,
                size=stat.size,
                modified_at_ms=int(modified * 1000),
                modified_estimated=estimated,
                revision=_revision(identity, key, name, entry, stat.size),
            )
        )
    retry = "unavailable" if unavailable else "unrecognized" if unknown else None
    await repo.reconcile(job, source.model_dump(), items, retry, unavailable)


def history_enabled(tenant_id):
    # Operators can roll out or suspend backfill without losing new delivery notifications.
    include = os.environ.get("BS_LIBRARY_HISTORY_TENANTS", "*").split(",")
    exclude = os.environ.get("BS_LIBRARY_HISTORY_PAUSED_TENANTS", "").split(",")
    tenant = str(tenant_id)
    return any(v.strip() in ("*", tenant) for v in include) and not any(v.strip() in ("*", tenant) for v in exclude)


def _projection_matches(source, kind, indexed, bucket):
    if not source:
        return not indexed
    manifest, unknown = _manifest(source, kind, bucket)
    if unknown or len(indexed) != len(manifest):
        return False
    for item in indexed:
        if item.user_id != source.user_id or item.identity_key not in manifest:
            return False
        key, name, file_id, entry = manifest[item.identity_key]
        modified = entry.get("file_mtime")
        if (
            not item.storage_key
            or item.availability != "ready"
            or item.source_file_id != file_id
            or item.revision != _revision(item.identity_key, key, name, entry, item.size)
            or (
                isinstance(modified, (float, int))
                and 0 < modified < 253402300800
                and int(modified * 1000) != item.modified_at_ms
            )
        ):
            return False
    return True


async def sync_tenant(tenant_id, job_id=None):
    more = False
    budget = repo.BOOTSTRAP_PAGE * len(repo.SOURCES)
    if not job_id and history_enabled(tenant_id):
        for kind in repo.SOURCES:
            bucket = (await get_minio_storage()).bucket if kind == "research" else ""
            if await repo.scan_page(
                tenant_id, kind, matches=lambda row, k, items, b=bucket: _projection_matches(row, k, items, b)
            ):
                more = True
    jobs = await repo.due(tenant_id, limit=budget + 1, job_id=job_id)
    for job in jobs[:budget]:
        try:
            await _project(job)
        except Exception as exc:
            logger.warning("Library source will be retried ({})", type(exc).__name__)
            await repo.defer(job, "unavailable")
    return more or len(jobs) > budget
