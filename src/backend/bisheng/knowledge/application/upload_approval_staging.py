"""Object-storage staging for upload batches awaiting approval (F027).

Why object storage and not a temp file (constitution C8): the approval is
asynchronous — an outbox row picks the batch up inside a Celery process, which
cannot see the API process's temporary files, and an API restart must not lose
bytes a user already sent.

Keys are prefixed with the *batch id* (``knowledge_upload_approval.id``), never
the approval instance id: staging is written before the gate creates the
instance (design decision 10), so the instance may not exist yet.

Nothing here decides permissions or lifecycle: the caller writes the manifest
row, and only a terminal approval state deletes a batch.
"""

import asyncio
import hashlib
import logging
import re
import tempfile
import unicodedata
from collections.abc import AsyncIterator, Iterable
from typing import Any

from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync

logger = logging.getLogger(__name__)

STAGING_PREFIX = "approval-staging"
_SAFE_NAME_MAX = 80
_UNSAFE = re.compile(r"[^\w.\-]+", re.UNICODE)
_SPOOL_MEMORY_BYTES = 8 * 1024 * 1024


class StagedItemMismatch(ValueError):
    """The received bytes do not match what the client declared."""


class StagedItemMissing(LookupError):
    """A manifest item points at an object that is not in the bucket."""


def _storage():
    """Indirection so tests can install a fake bucket without MinIO."""
    return get_minio_storage_sync()


def sanitize_object_name(name: str) -> str:
    """Keep a human-readable tail without letting the name escape the prefix.

    Path separators, spaces and control characters collapse to ``_``; the
    relative path itself is carried by the manifest, never by the key.
    """
    normalized = unicodedata.normalize("NFKC", str(name or ""))
    cleaned = _UNSAFE.sub("_", normalized).strip("._") or "file"
    if len(cleaned) <= _SAFE_NAME_MAX:
        return cleaned
    stem, dot, ext = cleaned.rpartition(".")
    if dot and 0 < len(ext) <= 12:
        keep = _SAFE_NAME_MAX - len(ext) - 1
        return f"{stem[:keep]}.{ext}"
    return cleaned[:_SAFE_NAME_MAX]


def object_key(*, tenant_id: int, request_id: int, index: int, file_name: str, sha256: str) -> str:
    """Deterministic per-item key; ``index`` keeps duplicate names apart."""
    return (
        f"{STAGING_PREFIX}/{int(tenant_id)}/{int(request_id)}/"
        f"{int(index)}-{str(sha256 or '')[:8]}-{sanitize_object_name(file_name)}"
    )


def batch_prefix(*, tenant_id: int, request_id: int) -> str:
    return f"{STAGING_PREFIX}/{int(tenant_id)}/{int(request_id)}/"


async def put_item(
    *,
    tenant_id: int,
    request_id: int,
    index: int,
    file_name: str,
    sha256: str,
    size: int,
    chunks: AsyncIterator[bytes],
    content_type: str = "application/octet-stream",
) -> str:
    """Stream one item into staging, verifying the declared size and digest.

    The bytes are buffered to a spooled temp file (memory until 8 MiB) so a
    large upload is never held whole in RAM, then handed to MinIO in a worker
    thread with an explicit length. A mismatch deletes the object and raises —
    a partially verified object must never become replayable.
    """
    if type(size) is not int or size < 0:
        raise StagedItemMismatch("declared size must be a non-negative int")
    key = object_key(tenant_id=tenant_id, request_id=request_id, index=index, file_name=file_name, sha256=sha256)
    digest = hashlib.sha256()
    received = 0
    spool = tempfile.SpooledTemporaryFile(max_size=_SPOOL_MEMORY_BYTES)
    try:
        async for chunk in chunks:
            if not chunk:
                continue
            received += len(chunk)
            if received > size:
                raise StagedItemMismatch(f"received more than declared {size} bytes")
            digest.update(chunk)
            spool.write(chunk)
        if received != size:
            raise StagedItemMismatch(f"received {received} bytes, declared {size}")
        if sha256 and digest.hexdigest().lower() != str(sha256).lower():
            raise StagedItemMismatch("sha256 does not match the declared digest")
        spool.seek(0)
        storage = _storage()
        await asyncio.to_thread(
            storage.put_object_sync,
            bucket_name=storage.bucket,
            object_name=key,
            file=spool,
            content_type=content_type,
            length=received,
        )
        return key
    except BaseException:
        try:
            storage = _storage()
            await asyncio.to_thread(storage.remove_object_sync, bucket_name=storage.bucket, object_name=key)
        except Exception:
            logger.warning("upload approval: failed to clean partial staging object %s", key, exc_info=True)
        raise
    finally:
        spool.close()


async def open_item(manifest_row: dict[str, Any]) -> bytes:
    """Read a staged item back for replay (provider paths need the raw bytes)."""
    return await _read_bytes(_object_of(manifest_row))


async def download_to_path(manifest_row: dict[str, Any], path: str) -> None:
    """Materialise one staged item into a worker-local file for ``add_file``.

    The path lives only for the duration of one execution step; it is never a
    cross-process handoff (C8).
    """

    def _write() -> None:
        storage = _storage()
        response = storage.download_object_sync(bucket_name=storage.bucket, object_name=_object_of(manifest_row))
        try:
            with open(path, "wb") as handle:
                for block in iter(lambda: response.read(1024 * 1024), b""):
                    handle.write(block)
        finally:
            response.close()
            response.release_conn()

    try:
        await asyncio.to_thread(_write)
    except Exception as error:
        raise StagedItemMissing(_object_of(manifest_row)) from error


async def delete_batch(*, tenant_id: int, request_id: int, manifest: Iterable[dict[str, Any]]) -> int:
    """Delete every staged object of one batch. Safe to call twice."""
    deleted = 0
    storage = _storage()
    for row in manifest or ():
        key = _object_of(row, required=False)
        if not key:
            continue
        try:
            await asyncio.to_thread(storage.remove_object_sync, bucket_name=storage.bucket, object_name=key)
            deleted += 1
        except Exception:
            logger.warning("upload approval: staging delete failed tenant=%s key=%s", tenant_id, key, exc_info=True)
    logger.info("upload approval: staged batch cleared tenant=%s request=%s objects=%s", tenant_id, request_id, deleted)
    return deleted


async def _read_bytes(key: str) -> bytes:
    storage = _storage()
    try:
        data = await asyncio.to_thread(storage.get_object_sync, bucket_name=storage.bucket, object_name=key)
    except Exception as error:
        raise StagedItemMissing(key) from error
    if data is None:
        raise StagedItemMissing(key)
    return data


def _object_of(manifest_row: dict[str, Any], *, required: bool = True) -> str:
    key = (manifest_row or {}).get("staged_object")
    if not key:
        if required:
            raise StagedItemMissing("manifest row has no staged_object")
        return ""
    return str(key)
