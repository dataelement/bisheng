"""MinIO HTTP session lifecycle in async code and Celery threads."""

import asyncio
import threading

import pytest
from aiohttp import ClientSession
from aiohttp_retry import RetryClient

from bisheng.core.config.settings import MinioConf
from bisheng.core.storage.minio import minio_storage
from bisheng.utils.async_utils import set_preferred_bridge_loop


@pytest.fixture
def bridge_loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name="test-bridge-loop", daemon=True)
    thread.start()
    set_preferred_bridge_loop(loop)
    try:
        yield loop
    finally:
        set_preferred_bridge_loop(None)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
        loop.close()


def test_build_async_minio_session_without_running_loop(bridge_loop):
    """Sync Celery threads have no running loop but must still build aiohttp clients."""
    err: list[BaseException] = []

    def _target() -> None:
        try:
            session = minio_storage._build_async_minio_session(timeout_seconds=30, cert_check=False)
            asyncio.run_coroutine_threadsafe(session.close(), bridge_loop).result(timeout=5)
        except BaseException as exc:
            err.append(exc)

    t = threading.Thread(target=_target)
    t.start()
    t.join(timeout=10)
    assert not t.is_alive()
    assert err == [], err


async def test_storage_close_releases_http_session_and_is_repeatable(monkeypatch):
    monkeypatch.setattr(minio_storage.MinioStorage, "_init_bucket_conf", lambda self: None)
    async with ClientSession() as session:
        monkeypatch.setattr(minio_storage, "_build_async_minio_session", lambda *_: RetryClient(session))
        storage = minio_storage.MinioStorage(MinioConf())
        assert not session.closed
        await storage.close()
        assert session.closed
        await storage.close()
