"""Browser response and inline import limits through the real tenant HTTP routes."""

import json
from unittest.mock import AsyncMock

import pytest

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.finetune.api import finetune as api
from bisheng.finetune.domain.models.finetune import FinetuneDao, FinetuneStatus
from bisheng.finetune.schemas import INLINE_MANIFEST_MAX_BYTES
from test.finetune.test_dataset_admin_visibility import datasets as datasets
from test.finetune.test_dataset_menu_api import result
from test.finetune.test_dataset_menu_api import web as web
from test.finetune.test_finetune_menu_api import payload
from test.finetune.test_finetune_menu_api import tasks as tasks
from test.fixtures.tenant_filter import isolated_tenant_filter as isolated_tenant_filter


async def assert_public_job(tasks, body):
    assert "sft_endpoint" not in body and "rt_endpoint" not in body
    with tenant_execution_scope(60):
        stored = await FinetuneDao.find_job(body["id"])
    assert stored.sft_endpoint == "http://training-60.test"
    assert stored.rt_endpoint == "runtime"
    expected = stored.model_dump(exclude={"rt_endpoint", "sft_endpoint"})
    expected["contract_version"] = stored.extra_params.get("contract_version", 1)
    assert body == expected


async def test_ordinary_model_menu_user_receives_safe_jobs_through_every_task_response(tasks):
    assert not tasks.user.is_global_super and not tasks.tenant_admin
    created = result(await tasks.client.post("/api/v1/finetune/job", json=payload()))
    await assert_public_job(tasks, created)
    page = result(await tasks.client.get("/api/v1/finetune/job"))
    for job in page["data"]:
        await assert_public_job(tasks, job)
    detail = result(await tasks.client.get("/api/v1/finetune/job/info", params={"job_id": created["id"]}))
    await assert_public_job(tasks, detail["finetune"])
    cancelled = result(await tasks.client.post("/api/v1/finetune/job/cancel", params={"job_id": created["id"]}))
    await assert_public_job(tasks, cancelled)
    renamed = result(
        await tasks.client.patch("/api/v1/finetune/job/model", json={"id": created["id"], "model_name": "safe-renamed"})
    )
    await assert_public_job(tasks, renamed)
    with tenant_execution_scope(60):
        stored = await FinetuneDao.find_job(created["id"])
        stored.status = FinetuneStatus.SUCCESS.value
        await FinetuneDao.update_job(stored)
    published = result(await tasks.client.post("/api/v1/finetune/job/publish", params={"job_id": created["id"]}))
    await assert_public_job(tasks, published)
    unpublished = result(
        await tasks.client.post("/api/v1/finetune/job/publish/cancel", params={"job_id": created["id"]})
    )
    await assert_public_job(tasks, unpublished)


async def test_safe_task_response_keeps_v2_snapshots_and_administrator_service_addresses(tasks):
    with tenant_execution_scope(60):
        stored = await FinetuneDao.find_job("job-60")
        stored.extra_params = {"contract_version": 2, "learning_rate": 0.0001}
        stored.capability_snapshot = {"capability_id": "text-lora"}
        stored.dataset_report = {"samples": 3, "sha256": "dataset-hash"}
        stored.artifact_report = {"complete": True}
        stored.inference_validation = {"latest": {"completed": True, "answer": "response"}}
        stored.report = {"train_config": {"learning_rate": 0.0001}}
        await FinetuneDao.update_job(stored)
    detail = result(await tasks.client.get("/api/v1/finetune/job/info?job_id=job-60"))
    await assert_public_job(tasks, detail["finetune"])
    assert detail["finetune"]["contract_version"] == 2
    assert detail["config_snapshot"] == {"learning_rate": 0.0001}
    assert {"log", "train_log", "loss_data", "model_online", "report"} <= detail.keys()
    tasks.tenant_admin = True
    tasks.app.dependency_overrides[UserPayload.get_tenant_admin_user] = lambda: tasks.user
    services = result(await tasks.client.get("/api/v1/server/list_server"))
    own = next(row for row in services if row["id"] == 60)
    assert own["sft_endpoint"] == "http://training-60.test" and own["endpoint"] == "runtime"


def import_payload(manifest):
    return {
        "name": "inline data",
        "data_type": "text",
        "source": "sftp",
        "connection": {"endpoint": "sftp://source.test", "username": "reader", "password": "private-import-secret"},
        "manifest_text": manifest,
    }


def text_manifest(content):
    return json.dumps(
        [{"messages": [{"role": "user", "content": content}, {"role": "assistant", "content": "ok"}]}],
        ensure_ascii=False,
    )


def manifest_bytes(size):
    remaining = size - len(text_manifest("").encode("utf-8"))
    return text_manifest("中" * (remaining // 3) + "a" * (remaining % 3))


@pytest.mark.parametrize("route", ["dataset-catalog/import", "datasets/import"])
async def test_inline_manifest_utf8_byte_boundary_is_shared_by_both_import_routes(web, monkeypatch, route):
    imported = AsyncMock(return_value={"accepted": True})
    monkeypatch.setattr(api.DatasetService, "import_version", imported)
    allowed = manifest_bytes(INLINE_MANIFEST_MAX_BYTES)
    assert len(allowed.encode("utf-8")) == INLINE_MANIFEST_MAX_BYTES
    result(await web.client.post(f"/api/v1/finetune/{route}", json=import_payload(allowed)))
    imported.assert_awaited_once()
    imported.reset_mock()
    oversized = manifest_bytes(INLINE_MANIFEST_MAX_BYTES + 1)
    response = await web.client.post(f"/api/v1/finetune/{route}", json=import_payload(oversized))
    assert response.json()["status_code"] == 10129
    assert "20 MiB" in response.json()["status_message"]
    assert "private-import-secret" not in response.text
    imported.assert_not_awaited()


@pytest.mark.parametrize("content", ["\\" * (6 * 1024 * 1024), "\x7f" * (4 * 1024 * 1024)])
async def test_inline_manifest_json_escaping_does_not_reject_a_file_below_20_mib(web, monkeypatch, content):
    imported = AsyncMock(return_value={"accepted": True})
    monkeypatch.setattr(api.DatasetService, "import_version", imported)
    manifest = text_manifest(content)
    body = json.dumps(import_payload(manifest)).encode("utf-8")
    assert len(manifest.encode("utf-8")) < INLINE_MANIFEST_MAX_BYTES
    assert len(body) > 22 * 1024 * 1024
    result(
        await web.client.post(
            "/api/v1/finetune/dataset-catalog/import", content=body, headers={"Content-Type": "application/json"}
        )
    )
    assert imported.await_args.args[0].manifest_text == manifest


async def test_inline_import_transport_budget_still_rejects_oversized_bodies_without_secrets(web, monkeypatch):
    monkeypatch.setattr(api, "DATASET_IMPORT_MAX_BYTES", 256)
    imported = AsyncMock()
    monkeypatch.setattr(api.DatasetService, "import_version", imported)
    response = await web.client.post(
        "/api/v1/finetune/dataset-catalog/import", json=import_payload(text_manifest("a" * 500))
    )
    assert response.json()["status_code"] == 10129
    assert "transport size limit" in response.json()["status_message"]
    assert "private-import-secret" not in response.text
    imported.assert_not_awaited()
