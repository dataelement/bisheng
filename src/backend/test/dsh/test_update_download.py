"""Preflight one chunk, verify the tail and close on every exit path."""

import base64
import hashlib
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from bisheng.dsh.api.endpoints.updates import download
from bisheng.dsh.domain.services.updates import UpdateService
from bisheng.dsh.infrastructure import update_storage


@pytest.fixture
def stream(monkeypatch):
    response = Mock()
    client = Mock()
    client.get_object.return_value = response
    storage = object.__new__(update_storage.UpdateStorage)
    storage.client = client
    storage.bucket = "test"
    monkeypatch.setattr(update_storage.UpdateStorage, "__init__", lambda self: vars(self).update(vars(storage)))
    metadata = {"size": 6, "sha512": base64.b64encode(hashlib.sha512(b"abcdef").digest()).decode()}
    release = SimpleNamespace(files={"setup.exe": metadata}, id="test", tenant_id="7")
    return storage, response, release


@pytest.mark.parametrize("tail", [b"def", b"xyz", b"de", b"defg"])
def test_tail_is_withheld_until_verified(stream, tail):
    storage, response, release = stream
    response.stream.return_value = iter([b"abc", tail])
    chunks = storage.verified_chunks("key", release.files["setup.exe"])
    assert next(chunks) == b"abc"
    if tail == b"def":
        assert b"".join(chunks) == tail
    else:
        delivered = []
        with pytest.raises(OSError):
            for chunk in chunks:
                delivered.append(chunk)
        assert sum(map(len, delivered)) < 3
    response.close.assert_called_once()
    response.release_conn.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect", ["http.response.start", "http.response.body", None])
async def test_first_chunk_before_next_read_and_disconnect_cleanup(stream, disconnect):
    _, response, release = stream
    events = []

    def read():
        yield b"abc"
        assert events[-1]["body"] == b"abc"
        yield b"def"

    async def send(message):
        events.append(message)
        if message["type"] == disconnect:
            raise OSError("peer closed")

    response.stream.return_value = read()
    result = await download(UpdateService(), release, "setup.exe")
    assert result.headers["content-length"] == "6"
    assert result.headers["x-accel-buffering"] == "no"
    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    if disconnect:
        from starlette.requests import ClientDisconnect

        with pytest.raises(ClientDisconnect):
            await result(scope, None, send)
    else:
        await result(scope, None, send)
        assert b"".join(event["body"] for event in events[1:]) == b"abcdef"
    response.close.assert_called_once()
    response.release_conn.assert_called_once()
