"""Independent nodes cannot delete bytes while another reader holds a lease."""

from threading import Lock
from unittest.mock import Mock

from bisheng.assistant.domain.services.object_leases import ObjectLeases


class LeaseRedis:
    """Only the external Redis I/O; two owners share commands and mutexes."""

    def __init__(self):
        self.values, self.locks = {}, {}

    def lock(self, key, **kwargs):
        return self.locks.setdefault(key, Lock())

    def pipeline(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def zadd(self, key, values):
        self.values.setdefault(key, {}).update(values)

    def expire(self, key, ttl):
        pass

    def execute(self):
        pass

    def zrem(self, key, member):
        self.values.get(key, {}).pop(member, None)

    def zremrangebyscore(self, key, lower, upper):
        self.values[key] = {member: score for member, score in self.values.get(key, {}).items() if score > upper}

    def zcard(self, key):
        return len(self.values.get(key, {}))


def test_shared_reader_blocks_cleanup_until_release():
    redis = LeaseRedis()
    reader, cleaner = ObjectLeases(redis), ObjectLeases(redis)
    delete = Mock()
    with reader.hold("private/object"):
        assert cleaner.active("private/object")
        assert cleaner.delete_if_idle("private/object", delete) is False
        delete.assert_not_called()
    assert cleaner.delete_if_idle("private/object", delete) is True
    delete.assert_called_once()


def test_abandoned_lease_expires_without_process_local_ownership():
    redis = LeaseRedis()
    cleaner = ObjectLeases(redis, clock=lambda: 100)
    redis.zadd(cleaner.key("object"), {"dead-process": 99})
    assert not cleaner.active("object")
