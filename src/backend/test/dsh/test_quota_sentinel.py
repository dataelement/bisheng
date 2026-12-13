from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest
from redis.exceptions import ConnectionError

from bisheng.core.cache.redis_pool import create_async_pool
from bisheng.dsh.infrastructure.quota_topology import QuotaTopology, create_quota_redis


@pytest.mark.parametrize("tls", [False, True])
def test_common_and_quota_pools_share_config_not_connections(tls):
    config = {
        "sentinel_hosts": ["('localhost', 26379)", ("localhost", 26380)],
        "sentinel_master": "quota",
        "db": 3,
        "ssl": tls,
        "sentinel_password": "sentinel-test",
        "password": "data-test",
    }
    common = create_async_pool(config)
    quota = create_quota_redis(config)
    assert quota.single_connection_client
    assert common is not quota.connection_pool
    assert issubclass(quota.connection_pool.connection_class, common.connection_class)
    for pool in (common, quota.connection_pool):
        assert pool.service_name == "quota" and pool.is_master
        assert pool.connection_kwargs["db"] == 3
        assert pool.connection_kwargs["password"] == "data-test"
        assert pool.sentinel_manager.sentinel_kwargs["password"] == "sentinel-test"
    assert not common.connection_kwargs.get("decode_responses")
    assert quota.connection_pool.connection_kwargs["decode_responses"]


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
