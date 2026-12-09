"""Conditional storage writes must never degrade to an unconditional overwrite."""

import asyncio
import threading
from unittest.mock import MagicMock

import pytest
from minio.error import S3Error

from bisheng.core.storage.minio.minio_storage import MinioStorage
from bisheng.dsh.domain.services.problem_log import MinioProblemLogBucket, save_problem_report


def _storage(client):
    storage = MinioStorage.__new__(MinioStorage)
    storage.tmp_bucket = "tmp"
    storage.minio_client_sync = client
    return storage


async def test_independent_adapters_only_create_the_object_once():
    lock = threading.Lock()
    attempts = threading.Barrier(2)
    objects = {}
    writes = []

    def put(bucket, name, payload, *, headers):
        assert headers == {"Content-Type": "application/json", "If-None-Match": "*"}
        attempts.wait(timeout=5)
        with lock:
            key = (bucket, name)
            if key in objects:
                raise S3Error(None, "PreconditionFailed", "already exists", "/", "req", "host")
            objects[key] = payload
            writes.append(payload)

    client = MagicMock()
    client._put_object.side_effect = put
    report_id = "a" * 32
    results = await asyncio.gather(
        save_problem_report(MinioProblemLogBucket(_storage(client)), report_id, {"tenantId": 3, "total": 1}),
        save_problem_report(MinioProblemLogBucket(_storage(client)), report_id, {"tenantId": 3, "total": 2}),
    )
    assert results == [report_id, report_id]
    assert client._put_object.call_count == 2
    assert len(writes) == 1
    assert list(objects.values()) == writes


@pytest.mark.parametrize("code", ["AccessDenied", "InternalError", "ConditionalRequestConflict"])
async def test_storage_errors_are_not_reported_as_a_successful_duplicate(code):
    client = MagicMock()
    client._put_object.side_effect = S3Error(None, code, "failure", "/", "req", "host")
    with pytest.raises(S3Error) as error:
        await MinioProblemLogBucket(_storage(client)).put_if_absent("report.json", b"{}")
    assert error.value.code == code
