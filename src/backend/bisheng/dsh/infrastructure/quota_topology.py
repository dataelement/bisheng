"""Borrow a public Redis connection for one checked ledger operation."""

import asyncio
from contextlib import asynccontextmanager

from redis.asyncio import Redis
from redis.asyncio.sentinel import SentinelConnectionPool
from redis.exceptions import ConnectionError, RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError


def _text(value):
    """Keep the ledger's text protocol local, including nested Stream and Lua replies."""
    if isinstance(value, bytes):
        return value.decode()
    if isinstance(value, dict):
        return {_text(k): _text(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return type(value)(_text(item) for item in value)
    return value


class QuotaClient(Redis):
    """The manager owns the pool. Only the task checking the primary can use its lease."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Recovery batches HGET in a pipeline, which bypasses execute_command.
        self.set_response_callback("HGET", _text)
        self._lock = asyncio.Lock()
        self._owner = None
        self._leased = None

    @asynccontextmanager
    async def operation(self):
        async with self._lock:
            self._owner = asyncio.current_task()
            try:
                yield
            finally:
                self._owner = None
                if self._leased is not None:
                    conn, self._leased = self._leased, None
                    await self.connection_pool.release(conn)

    async def execute_command(self, *args, **options):
        # Redis.execute_command would apply the public pool's retry policy to writes.
        scoped = self._owner is asyncio.current_task()
        conn = self._leased if scoped else None
        try:
            async with asyncio.timeout(2):
                if conn is None:
                    conn = await self.connection_pool.get_connection()
                    if scoped:
                        self._leased = conn
                elif not conn.is_connected:
                    raise ConnectionError("Checked quota connection lost")
                await conn.send_command(*args, check_health=False)
                return _text(await self.parse_response(conn, args[0], **options))
        except TimeoutError as exc:
            if conn is not None:
                await conn.disconnect(nowait=True)
            raise RedisTimeoutError("Quota Redis operation timed out") from exc
        except (ConnectionError, RedisTimeoutError, asyncio.CancelledError):
            if conn is not None:
                await conn.disconnect(nowait=True)
            raise
        finally:
            if not scoped and conn is not None:
                await self.connection_pool.release(conn)

    async def discard_primary(self):
        if self._owner is asyncio.current_task() and self._leased is not None:
            conn, self._leased = self._leased, None
            try:
                await conn.disconnect(nowait=True)
            finally:
                await self.connection_pool.release(conn)


async def get_quota_redis() -> QuotaClient:
    from bisheng.core.cache.redis_manager import get_redis_client

    public = (await get_redis_client()).async_connection
    if not isinstance(public, Redis):
        raise ValueError("DSH quota supports standalone and Sentinel Redis")
    return QuotaClient(connection_pool=public.connection_pool)


class QuotaTopology:
    def __init__(self, redis: QuotaClient, *, shared: bool = False, automatic: bool = False):
        if not isinstance(redis, QuotaClient):
            raise ValueError("Quota requires single-attempt Redis commands")
        self.redis = redis
        self.shared = shared
        self.automatic = automatic
        self.run_id: str | None = None
        self.connection_id: int | None = None
        self.epoch: int | None = None
        self.ready = False

    @property
    def lock(self):
        return self.redis.operation()

    def close(self):
        self.ready = False

    async def approve(
        self, run_id: str, epoch: int, *, old_primary_isolated: bool, ledger_proven: bool, evicted_keys: int = 0
    ):
        self.close()
        if not old_primary_isolated or not ledger_proven or epoch < 1:
            raise RuntimeError("Recovery requires fencing and authoritative ledger proof")
        async with self.lock:
            info = await self.redis.info()
            if info.get("run_id") != run_id or info.get("role") != "master":
                raise RuntimeError("Unapproved primary")
            if not self.shared and (info.get("maxmemory_policy") != "noeviction" or info.get("aof_enabled") != 1):
                raise RuntimeError("Quota storage requires AOF and noeviction")
            if self.shared and int(info.get("evicted_keys", 0)) != evicted_keys:
                raise RuntimeError("Shared Redis eviction requires ledger recovery")
            self.evicted_keys = evicted_keys
            self.run_id, self.epoch = run_id, epoch
            self.connection_id = await self.redis.client_id()
            self.ready = True

    async def activate(self):
        async with self.lock:
            await self._refresh_primary()

    async def _refresh_primary(self):
        self.close()
        sentinel = isinstance(self.redis.connection_pool, SentinelConnectionPool)
        for attempt in range(2):
            try:
                info = await self.redis.info()
                if info.get("role") != "master":
                    raise ConnectionError("Quota storage requires a writable Redis primary")
            except (ConnectionError, RedisTimeoutError):
                # Only retry a read-only probe. A disconnected pool entry rediscovers the Sentinel master.
                await self.redis.discard_primary()
                if attempt or not sentinel:
                    raise
            else:
                self.run_id, self.epoch = info["run_id"], 1
                self.ready = True
                return

    async def check(self):
        if self.automatic:
            await self._refresh_primary()
            return
        if not self.ready:
            raise RuntimeError("Quota recovery gate is closed")
        try:
            connection_id = await self.redis.client_id()
            info = await self.redis.info()
            if (
                connection_id != self.connection_id
                or info.get("run_id") != self.run_id
                or info.get("role") != "master"
                or (
                    not self.shared
                    and (
                        info.get("aof_last_write_status") != "ok"
                        or info.get("aof_enabled") != 1
                        or info.get("maxmemory_policy") != "noeviction"
                    )
                )
                or (self.shared and int(info.get("evicted_keys", 0)) != self.evicted_keys)
            ):
                raise RuntimeError("Redis connection, primary, or durability state changed")
        except (RedisError, RuntimeError):
            self.close()
            raise
