"""Mobile problem reports stay in the temp bucket and are downloaded by id."""

import asyncio
import json
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from minio.error import S3Error

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.dsh.api.endpoints.admin import router as admin_router
from bisheng.dsh.api.endpoints.mobile import router as mobile_router
from bisheng.dsh.domain.services.problem_log import MinioProblemLogBucket, problem_object_name


class MemoryBucket:
    def __init__(self):
        self.objects = {}

    async def exists(self, name):
        return name in self.objects

    async def put(self, name, payload):
        self.objects[name] = payload

    async def get(self, name):
        return self.objects.get(name)


def _app(bucket):
    app = FastAPI()
    app.include_router(mobile_router, prefix="/api/v1")
    app.include_router(admin_router, prefix="/api/v1")
    app.state.problem_log_bucket = bucket

    async def user():
        return SimpleNamespace(user_id=7, tenant_id=3)

    async def admin():
        return SimpleNamespace(user_id=1, tenant_id=3)

    app.dependency_overrides[UserPayload.get_login_user] = user
    app.dependency_overrides[UserPayload.get_tenant_admin_user] = admin
    return app


def test_a_signed_in_user_can_submit_and_receive_the_report_id():
    bucket = MemoryBucket()
    client = TestClient(_app(bucket))
    created = client.post(
        "/api/v1/dsh/mobile/problem-logs",
        json={
            "reportId": "a" * 32,
            "appVersion": "1.0.0",
            "total": 1,
            "counts": {"http": 1, "ignored": 4},
            "records": [
                {
                    "kind": "document",
                    "path": "https://one.example/workspace/c/new?ticket=abc",
                    "message": "失败 ticket=abc user@example.com 13800138000 https://one.example/a",
                    "phase": "consuming",
                },
                {"kind": "success", "message": "opened"},
                "skip",
            ],
        },
    )
    assert created.status_code == 200
    assert created.json()["data"]["reportId"] == "a" * 32
    stored = bucket.objects[problem_object_name("a" * 32)].decode()
    assert "ticket" not in stored
    assert "user@example.com" not in stored
    assert "13800138000" not in stored
    assert "https://" not in stored
    assert "/workspace/c/new" in stored
    assert "opened" not in stored
    assert '"userId": 7' in stored

    again = client.post(
        "/api/v1/dsh/mobile/problem-logs",
        json={"reportId": "a" * 32, "records": [{"kind": "http", "path": "/other"}]},
    )
    assert again.json()["data"]["reportId"] == "a" * 32
    assert "/other" not in bucket.objects[problem_object_name("a" * 32)].decode()


def test_a_missing_report_id_is_generated_and_a_bad_id_is_replaced():
    bucket = MemoryBucket()
    client = TestClient(_app(bucket))
    created = client.post("/api/v1/dsh/mobile/problem-logs", json={"records": []})
    report_id = created.json()["data"]["reportId"]
    assert len(report_id) == 32
    assert problem_object_name(report_id) in bucket.objects
    replaced = client.post("/api/v1/dsh/mobile/problem-logs", json={"reportId": "nope"})
    assert replaced.json()["data"]["reportId"] != "nope"


def test_a_non_object_body_is_rejected_and_a_logged_out_user_cannot_submit():
    bucket = MemoryBucket()
    client = TestClient(_app(bucket))
    rejected = client.post("/api/v1/dsh/mobile/problem-logs", json=["nope"])
    assert rejected.status_code >= 400
    logged_out = FastAPI()
    logged_out.include_router(mobile_router, prefix="/api/v1")
    logged_out.state.problem_log_bucket = bucket

    async def reject_login():
        raise HTTPException(status_code=401, detail="unauthorized")

    logged_out.dependency_overrides[UserPayload.get_login_user] = reject_login
    anonymous = TestClient(logged_out)
    denied = anonymous.post("/api/v1/dsh/mobile/problem-logs", json={})
    assert denied.status_code == 401
    assert bucket.objects == {}


def test_an_admin_can_download_a_report_and_a_missing_one_is_expired():
    bucket = MemoryBucket()
    client = TestClient(_app(bucket))
    created = client.post(
        "/api/v1/dsh/mobile/problem-logs",
        json={"reportId": "b" * 32, "records": [{"kind": "http", "path": "/workspace"}]},
    )
    report_id = created.json()["data"]["reportId"]
    downloaded = client.get(f"/api/v1/dsh/admin/problem-logs/{report_id}")
    assert downloaded.status_code == 200
    assert downloaded.headers["content-disposition"] == f'attachment; filename="problem-log-{report_id}.json"'
    assert downloaded.json()["data"]["reportId"] == report_id
    missing = client.get(f"/api/v1/dsh/admin/problem-logs/{'c' * 32}")
    assert missing.status_code == 404
    assert missing.json()["status_message"] == "报告已过期或不存在"
    phone = client.get(f"/api/v1/dsh/mobile/problem-logs/{report_id}")
    assert phone.status_code == 404


def test_free_text_fields_drop_secrets_and_unknown_labels():
    bucket = MemoryBucket()
    client = TestClient(_app(bucket))
    created = client.post(
        "/api/v1/dsh/mobile/problem-logs",
        json={
            "reportId": "d" * 32,
            "appVersion": "1.0.0 token=abc",
            "records": [
                {
                    "kind": "http",
                    "path": "/workspace",
                    "phase": "ticket=abc",
                    "event": "sessionId=abc",
                    "at": "user@example.com",
                }
            ],
        },
    )
    assert created.status_code == 200
    stored = json.loads(bucket.objects[problem_object_name("d" * 32)].decode())
    assert stored["appVersion"] == "1.0.0"
    record = stored["records"][0]
    assert record["phase"] is None
    assert record["event"] is None
    assert record["at"] is None
    assert "token" not in json.dumps(stored)
    assert "ticket" not in json.dumps(stored)


def test_a_missing_tmp_object_reads_as_absent():
    class Storage:
        tmp_bucket = "tmp"

        def __init__(self, code):
            self.code = code

        async def get_object(self, **kwargs):
            raise S3Error(None, self.code, "missing", "/", "req", "host")

    missing = MinioProblemLogBucket(Storage("NoSuchKey"))
    assert asyncio.run(missing.get("dsh/mobile/problem-logs/x.json")) is None
    denied = MinioProblemLogBucket(Storage("AccessDenied"))
    try:
        asyncio.run(denied.get("dsh/mobile/problem-logs/x.json"))
    except S3Error as error:
        assert error.code == "AccessDenied"
    else:
        raise AssertionError("expected the storage error to propagate")
