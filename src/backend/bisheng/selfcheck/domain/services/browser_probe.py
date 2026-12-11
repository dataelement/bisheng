"""The small object the admin's browser downloads through ``/object/`` (F001 decision 6, WS-005).

The worker uploads it when a run starts and deletes it in the run cleanup. While the run is
running, ``GET /runs/{id}`` hands the page a signed link to it. Every object of a run lives
under ``selfcheck_<run_no>/`` in the public bucket, so one sweeper removes the leftovers of
earlier runs (INF-040 and INF-024 put their objects there too).
"""

import asyncio

from loguru import logger

from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.selfcheck.domain.services.cleanup import PREFIX, Cleanup, Retained, running_prefixes, stale

KIND = "minio_object"
CONTENT = b"bisheng selfcheck browser download probe\n"
LINK_DAYS = 1


def object_name(run_no: str) -> str:
    return f"{PREFIX}{run_no}/browser_probe.txt"


async def upload(run_no: str) -> str:
    storage = await get_minio_storage()
    name = object_name(run_no)
    await storage.put_object(object_name=name, file=CONTENT, content_type="text/plain")
    return name


async def remove(name: str) -> None:
    storage = await get_minio_storage()
    await storage.remove_object(object_name=name)


async def link(run_no: str) -> str | None:
    """Signed ``/object/`` link for the page, or None until the worker has uploaded the object."""
    try:
        storage = await get_minio_storage()
        name = object_name(run_no)
        if not await storage.object_exists(object_name=name):
            return None
        return await storage.get_share_link(name, expire_days=LINK_DAYS)
    except Exception:
        # The page retries on its next poll; the run itself does not depend on this.
        logger.opt(exception=True).warning("[selfcheck] browser probe link unavailable")
        return None


async def sweep() -> list[Retained]:
    """Delete objects under ``selfcheck_*/`` that no running run owns."""
    keep = await running_prefixes()
    storage = await get_minio_storage()
    client = storage.minio_client_sync
    bucket = storage.bucket

    def _sweep() -> list[Retained]:
        retained = []
        for obj in client.list_objects(bucket, prefix=PREFIX, recursive=True):
            if not stale(obj.object_name, keep):
                continue
            try:
                client.remove_object(bucket, obj.object_name)
            except Exception as exc:
                reason = f"删除失败（{type(exc).__name__}）"  # noqa: RUF001
                retained.append(Retained(kind=KIND, ref=obj.object_name, reason=reason))
        return retained

    return await asyncio.to_thread(_sweep)


Cleanup.add_sweeper(KIND, sweep)
