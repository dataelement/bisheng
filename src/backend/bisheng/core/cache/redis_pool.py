import ast

import redis.asyncio
from redis.asyncio.sentinel import Sentinel as AsyncSentinel
from redis.asyncio.sentinel import SentinelConnectionPool


def sentinel_options(redis_url: dict):
    options = dict(redis_url)
    if options.pop("mode", "sentinel") != "sentinel":
        raise ValueError("Expected Sentinel Redis configuration")
    hosts = [ast.literal_eval(h) if isinstance(h, str) else h for h in options.pop("sentinel_hosts")]
    auth = {"password": options.pop("sentinel_password", None)}
    return hosts, auth, options.pop("sentinel_master"), options


def create_async_pool(redis_url: str | dict, **overrides) -> redis.asyncio.ConnectionPool:
    """Build an independent standalone or Sentinel primary pool without changing shared client settings."""
    if isinstance(redis_url, str):
        return redis.asyncio.ConnectionPool.from_url(redis_url, **overrides)
    hosts, auth, master, options = sentinel_options(redis_url)
    sentinel = AsyncSentinel(sentinels=hosts, sentinel_kwargs=auth)
    options.update(overrides, is_master=True)
    return SentinelConnectionPool(master, sentinel, **options)
