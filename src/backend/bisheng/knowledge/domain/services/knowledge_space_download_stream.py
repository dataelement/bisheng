from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

import anyio
from starlette.concurrency import run_in_threadpool

from bisheng.common.errcode.knowledge_space import SpaceFileNotFoundError
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync


@dataclass(frozen=True)
class DownloadStream:
    chunks: AsyncIterator[bytes]
    content_length: str | None
    close: Callable[[], Awaitable[None]]


async def open_download_stream(object_name: str) -> DownloadStream:
    try:
        source = await run_in_threadpool(get_minio_storage_sync().download_object_sync, object_name=object_name)
    except Exception as exc:
        raise SpaceFileNotFoundError() from exc

    async def chunks():
        while chunk := await run_in_threadpool(source.read, 65536, decode_content=False):
            yield chunk

    async def close() -> None:
        with anyio.CancelScope(shield=True):
            try:
                await run_in_threadpool(source.close)
            finally:
                await run_in_threadpool(source.release_conn)

    content_length = source.headers.get("Content-Length")
    return DownloadStream(chunks(), content_length if content_length and content_length.isdigit() else None, close)
