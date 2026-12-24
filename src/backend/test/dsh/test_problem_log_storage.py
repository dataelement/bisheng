"""Problem reports use the public storage upload path, including retries."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from minio.error import S3Error

from bisheng.core.storage.minio.minio_storage import MinioStorage
from bisheng.dsh.domain.services.problem_log import MinioProblemLogBucket, problem_object_name, save_problem_report


def _bucket(upload):
    storage = MinioStorage.__new__(MinioStorage)
    storage.tmp_bucket = "tmp"
    storage.minio_client = SimpleNamespace(put_object=upload)
    return MinioProblemLogBucket(storage)


async def test_reports_use_public_upload_and_retries_replace_the_payload():
    objects = {}

    async def put_object(*, bucket_name, object_name, data, content_type, length):
        payload = data.read()
        assert content_type == "application/json"
        assert length == len(payload)
        objects[bucket_name, object_name] = json.loads(payload)

    upload = AsyncMock(side_effect=put_object)
    bucket = _bucket(upload)
    report_id = "a" * 32
    for total in (1, 2):
        payload = {"tenantId": 3, "records": [{"message": "上传失败"}], "total": total}
        assert await save_problem_report(bucket, report_id, payload) == report_id
        assert objects["tmp", problem_object_name(report_id, 3)] == payload
    assert upload.await_count == 2


@pytest.mark.parametrize("code", ["AccessDenied", "InternalError", "NoSuchKey"])
async def test_upload_failures_propagate(code):
    upload = AsyncMock(side_effect=S3Error(None, code, "failure", "/", "req", "host"))
    with pytest.raises(S3Error) as error:
        await save_problem_report(_bucket(upload), "a" * 32, {"tenantId": 3})
    assert error.value.code == code
