from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest
from redis.exceptions import ConnectionError

from bisheng.dsh.infrastructure.quota_topology import QuotaTopology, create_quota_redis


@pytest.mark.parametrize("case", ["demoted", "disconnected", "stale", "unavailable", "healthy"])
async def test_quota_sentinel_recovery(dsh_redis_url, monkeypatch, case):
    url = urlsplit(dsh_redis_url)
    if url.scheme != "redis":
        pytest.skip("Sentinel test uses a plaintext isolated Redis")
    client = create_quota_redis(
        {
            "sentinel_hosts": [("localhost", 26379)],
            "sentinel_master": "quota",
            "username": url.username,
            "password": url.password,
            "db": int(url.path.strip("/") or 0),
        }
    )
    discover = AsyncMock(return_value=(url.hostname, url.port or 6379))
    monkeypatch.setattr(client.connection_pool.sentinel_manager, "discover_master", discover)
    topology = QuotaTopology(client, automatic=True)
    try:
        await topology.activate()
        previous = topology.connection_id
        if case == "disconnected":
            await client.connection.disconnect()
        elif case != "healthy":
            replica = {"role": "slave"}
            replies = [replica, replica if case == "stale" else await client.info()]
            monkeypatch.setattr(client, "info", AsyncMock(side_effect=replies))
            if case == "unavailable":
                discover.side_effect = ConnectionError("no primary")
        async with topology.lock:
            if case in {"stale", "unavailable"}:
                with pytest.raises(ConnectionError if case == "unavailable" else RuntimeError):
                    await topology.check()
                assert not topology.ready
            else:
                await topology.check()
                assert topology.ready
                assert (topology.connection_id == previous) == (case == "healthy")
        assert discover.await_count == (1 if case == "healthy" else 2)
    finally:
        await client.aclose(close_connection_pool=True)
