"""Sentinel discovery is stubbed here. Pool checkout, commands and replies use real Redis."""

import asyncio
import runpy
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import ConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from bisheng.core.cache import redis_manager
from bisheng.dsh.infrastructure.quota_topology import QuotaTopology, get_quota_redis

# The root conftest replaces redis_conn with a mock. Load the actual factory without changing other tests.
RedisClient = runpy.run_path(str(Path(__file__).parents[2] / "bisheng/core/cache/redis_conn.py"))["RedisClient"]


@pytest.mark.parametrize("tls", [False, True])
async def test_quota_borrows_public_sentinel_pool_without_changing_options(monkeypatch, tls):
    public = RedisClient(
        {
            "sentinel_hosts": ["('localhost', 26379)", ("localhost", 26380)],
            "sentinel_master": "quota",
            "db": 3,
            "ssl": tls,
            "sentinel_password": "sentinel-test",
            "password": "data-test",
        }
    )
    pool = public.async_connection.connection_pool
    before = dict(pool.connection_kwargs)
    monkeypatch.setattr(redis_manager, "get_redis_client", AsyncMock(return_value=public))
    client = await get_quota_redis()
    assert client.connection_pool is pool
    assert not client.single_connection_client and not client.auto_close_connection_pool
    assert pool.connection_kwargs == before and not before.get("decode_responses")
    assert pool.service_name == "quota" and pool.is_master and before["db"] == 3
    assert pool.sentinel_manager.sentinel_kwargs["password"] == "sentinel-test"
    assert before["password"] == "data-test"
    await client.aclose()
    await public.async_connection.aclose()


@pytest.fixture
async def sentinel(dsh_redis_url, monkeypatch):
    url = urlsplit(dsh_redis_url)
    if url.scheme != "redis":
        pytest.skip("Sentinel fixture uses a plaintext isolated Redis")
    public = RedisClient(
        {
            "sentinel_hosts": [("localhost", 26379)],
            "sentinel_master": "quota",
            "username": url.username,
            "password": url.password,
            "db": int(url.path.strip("/") or 0),
        }
    )
    monkeypatch.setattr(redis_manager, "get_redis_client", AsyncMock(return_value=public))
    pool = public.async_connection.connection_pool
    discover = AsyncMock(return_value=(url.hostname, url.port or 6379))
    monkeypatch.setattr(pool.sentinel_manager, "discover_master", discover)
    client = await get_quota_redis()
    try:
        yield public.async_connection, QuotaTopology(client, shared=True, automatic=True), discover
    finally:
        await client.aclose()
        await public.async_connection.aclose()


@pytest.mark.parametrize("case", ["demoted", "disconnected", "closed", "timeout", "stale", "unavailable", "healthy"])
async def test_quota_sentinel_recovery(sentinel, monkeypatch, case):
    public, topology, discover = sentinel
    client = topology.redis
    await topology.activate()
    previous = await public.client_id()
    if case == "disconnected":
        await public.connection_pool.disconnect(inuse_connections=False)
    elif case != "healthy":
        first = {"role": "slave"}
        if case == "closed":
            first = ConnectionError("Connection closed by server.")
        elif case == "timeout":
            first = RedisTimeoutError("Timed out reading INFO")
        parse = client.parse_response
        probes = 0

        async def simulate_primary(conn, command, **options):
            nonlocal probes
            response = await parse(conn, command, **options)
            if command == "INFO":
                probes += 1
                if probes == 1 or case == "stale":
                    if isinstance(first, Exception):
                        raise first
                    return first
            return response

        monkeypatch.setattr(client, "parse_response", simulate_primary)
        if case == "unavailable":
            discover.side_effect = ConnectionError("no primary")
    if case in {"stale", "unavailable"}:
        with pytest.raises(ConnectionError):
            await topology.activate()
        assert not topology.ready
    else:
        async with topology.lock:
            await topology.check()
            assert topology.ready
            assert (await client.client_id() == previous) == (case == "healthy")
    assert discover.await_count == (1 if case == "healthy" else 2)
    assert not public.connection_pool._in_use_connections


async def test_checked_socket_is_task_local_and_returned_on_close(sentinel):
    public, topology, _ = sentinel
    client = topology.redis
    async with topology.lock:
        await topology.check()
        checked = await client.client_id()
        assert await asyncio.create_task(client.client_id()) != checked
        assert await public.client_id() != checked
        assert await client.eval("return redis.call('PING')", 0) == "PONG"
        assert await client.client_id() == checked
    assert not public.connection_pool._in_use_connections
    await client.aclose()
    assert await public.client_id() == checked


async def test_lost_write_response_does_not_replay_or_change_public_retries(sentinel, monkeypatch):
    public, topology, _ = sentinel
    public.set_retry(Retry(NoBackoff(), 3))
    key = "dsh_lost_reply_" + uuid4().hex
    client = topology.redis
    parse = client.parse_response

    async def lose_reply(conn, command, **options):
        result = await parse(conn, command, **options)
        if command == "EVAL":
            raise ConnectionError("Connection closed by server.")
        return result

    monkeypatch.setattr(client, "parse_response", lose_reply)
    try:
        async with topology.lock:
            await topology.check()
            with pytest.raises(ConnectionError):
                await client.eval("return redis.call('INCR',KEYS[1])", 1, key)
        assert await public.get(key) == b"1"
        assert await client.get(key) == "1"
        assert public.get_retry().get_retries() == 3
    finally:
        await public.delete(key)


async def test_cancelled_read_does_not_return_unread_reply_to_cache(sentinel):
    public, topology, _ = sentinel
    client = topology.redis
    key = "dsh_cancel_" + uuid4().hex
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.1), topology.lock:
            await topology.check()
            await client.blpop(key, timeout=1)
    assert not public.connection_pool._in_use_connections
    assert await public.ping()


async def test_public_pool_exhaustion_recovers_without_allocating_another_pool(sentinel):
    public, topology, _ = sentinel
    pool = public.connection_pool
    pool.max_connections = 1
    async with public.client() as held:
        with pytest.raises(ConnectionError, match="Too many connections"):
            await topology.activate()
        assert not topology.ready and await held.ping()
    await topology.activate()
    assert topology.ready and not pool._in_use_connections


async def test_server_closes_checked_out_connection_before_info(sentinel):
    public, topology, discover = sentinel
    async with topology.lock:
        previous = await topology.redis.client_id()
        assert await public.execute_command("CLIENT KILL", "ID", previous) == 1
        await topology.check()
        assert topology.ready and await topology.redis.client_id() != previous
    assert discover.await_count >= 3
    assert await public.ping()
