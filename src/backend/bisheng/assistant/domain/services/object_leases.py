"""Redis-backed read/producer leases shared by API and cleanup workers."""

import threading
import time
from contextlib import contextmanager
from hashlib import sha256
from uuid import uuid4


class ObjectLeases:
    def __init__(self, redis=None, *, clock=time.time, ttl=90, renew_interval=30):
        self._redis, self.clock = redis, clock
        self.ttl, self.renew_interval = ttl, renew_interval

    @property
    def redis(self):
        if self._redis is None:
            from bisheng.core.cache.redis_manager import get_redis_client_sync

            self._redis = get_redis_client_sync().connection
        return self._redis

    @staticmethod
    def key(value):
        return "assistant-io:{" + sha256(value.encode()).hexdigest() + "}"

    def _live(self, key):
        self.redis.zremrangebyscore(key, "-inf", self.clock())
        return bool(self.redis.zcard(key))

    def active(self, value):
        key = self.key(value)
        with self.redis.lock(key + ":guard", timeout=30, blocking_timeout=5):
            return self._live(key)

    @contextmanager
    def hold(self, value):
        key, member = self.key(value), uuid4().hex
        stopped, failed = threading.Event(), threading.Event()

        def renew():
            with self.redis.pipeline() as pipe:
                pipe.zadd(key, {member: self.clock() + self.ttl})
                pipe.expire(key, self.ttl * 2)
                pipe.execute()

        with self.redis.lock(key + ":guard", timeout=30, blocking_timeout=5):
            renew()

        def keep_alive():
            while not stopped.wait(self.renew_interval):
                try:
                    renew()
                except Exception:
                    failed.set()
                    return

        thread = threading.Thread(target=keep_alive, daemon=True, name="assistant-io-lease")
        thread.start()
        try:
            yield
            if failed.is_set():
                raise OSError("Assistant I/O lease was lost")
        finally:
            stopped.set()
            thread.join(timeout=1)
            # An unavailable Redis keeps the lease until expiry, never pretends
            # that a still-active reader has released protection.
            self.redis.zrem(key, member)

    def delete_if_idle(self, value, delete):
        key = self.key(value)
        with self.redis.lock(key + ":guard", timeout=30, blocking_timeout=5):
            if self._live(key):
                return False
            delete()
            return True
