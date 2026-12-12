from typing import TypedDict
from uuid import uuid4

from bisheng.core.cache.redis_manager import get_redis_client

_KEY_PREFIX = "knowledge:space-download-cursor:"
_EXPIRATION_SECONDS = 7200


class DownloadCursor(TypedDict):
    context: str
    after_id: int
    has_entries: bool


async def read_download_cursor(token: str) -> DownloadCursor | None:
    cache = await get_redis_client()
    return await cache.aget(f"{_KEY_PREFIX}{token}")


async def write_download_cursor(context: str, after_id: int, *, has_entries: bool) -> str:
    token = uuid4().hex
    cache = await get_redis_client()
    await cache.aset(
        f"{_KEY_PREFIX}{token}",
        {"context": context, "after_id": after_id, "has_entries": has_entries},
        expiration=_EXPIRATION_SECONDS,
    )
    return token
