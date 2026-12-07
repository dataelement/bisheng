"""Least-privilege Redis Streams client. No group creation, trimming or deletes."""

import os
from uuid import uuid4

from redis.asyncio import Redis

from bisheng.core.config.kunlian_redis import KunlianRedisConf

_BOOT_ID = str(uuid4())


def environment_secret(reference: str) -> str:
    if not reference.startswith("env:") or not reference[4:] or reference[4:] not in os.environ:
        raise ValueError("Integration secret reference unavailable")
    value = os.environ[reference[4:]]
    if not value:
        raise ValueError("Integration secret reference empty")
    return value


class IntegrationRedis:
    group = "partner-v1"

    def __init__(self, config: KunlianRedisConf, *, client=None):
        self.config = config
        # One name per process boot, not per 5-second tick. Group ACL does not
        # permit XGROUP DELCONSUMER, so per-tick names would accumulate forever.
        self.consumer = f"bisheng-workflow-{os.getpid()}-{_BOOT_ID}"
        self.client = client or Redis(
            host=config.host,
            port=config.port,
            db=0,
            username=config.username,
            password=environment_secret(config.password_reference),
            ssl=True,
            ssl_ca_certs=config.ca_file,
            ssl_certfile=config.cert_file,
            ssl_keyfile=config.key_file,
            ssl_cert_reqs="required",
            ssl_check_hostname=True,
            socket_connect_timeout=5,
            socket_timeout=5,
            retry_on_timeout=False,
            decode_responses=False,
        )

    async def read(self):
        streams = await self.client.xreadgroup(
            self.group, self.consumer, {self.config.inbound_stream: ">"}, count=50, block=2000
        )
        return [entry for _, entries in streams for entry in entries]

    async def recover(self, cursor):
        result = await self.client.xautoclaim(
            self.config.inbound_stream, self.group, self.consumer, min_idle_time=60000, start_id=cursor, count=50
        )
        next_cursor, entries = result[:2]
        deleted = result[2] if len(result) == 3 else []
        return next_cursor.decode() if isinstance(next_cursor, bytes) else next_cursor, entries, deleted

    async def ack(self, stream_id):
        return await self.client.xack(self.config.inbound_stream, self.group, stream_id)

    async def publish(self, raw: str):
        result = await self.client.xadd(self.config.outbound_stream, {"event": raw.encode("utf-8")})
        return result.decode() if isinstance(result, bytes) else result

    async def close(self):
        await self.client.aclose()
