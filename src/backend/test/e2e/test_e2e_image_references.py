"""F028. Work REST + Streamable HTTP MCP + the local multipart image provider.

Each case owns its synthetic user, images, Redis and object store. No live deployment credentials.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
from fastapi import FastAPI
from mcp.server.transport_security import TransportSecuritySettings

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.dsh.api.endpoints.work import router
from bisheng.dsh.domain.repositories.work_publication import WorkPublicationRepository
from bisheng.dsh.domain.services import work_images
from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService
from bisheng.dsh.work_mcp import create_work_mcp_runtime
from test.e2e.helpers.api import assert_resp_200
from test.tool import test_image_generation

image_executor = test_image_generation.image_executor
upstream = test_image_generation.upstream

BASE = "/api/v1/dsh/work"
OPERATION = "f028" * 8


async def test_work_reference_roundtrip_and_revocation(image_executor, upstream, monkeypatch):
    """AC-03/08/16/19/21/23/24. Preserve original bytes, recover once and isolate result downloads."""
    actor = SimpleNamespace(user_id=42, tenant_id=1)
    access = {4: SimpleNamespace(id=4, tool_key="dalle_image_generator", is_preset=1, desc="e2e-f028-images")}
    monkeypatch.setattr(WorkCapabilitiesService, "_tool_access", AsyncMock(return_value=(access, set())))
    monkeypatch.setattr(WorkPublicationRepository, "audit", AsyncMock())
    monkeypatch.setattr("bisheng.dsh.work_mcp.record_authenticated_activity", AsyncMock())
    monkeypatch.setattr(
        work_images, "get_redis_client", AsyncMock(return_value=SimpleNamespace(async_connection=image_executor.redis))
    )
    objects = {}
    storage = Mock(tmp_bucket="e2e-f028-bucket")
    storage.put_object_tmp_sync.side_effect = lambda key, data, **kwargs: objects.update({key: data})
    storage.get_object_sync.side_effect = lambda *, bucket_name, object_name: objects[object_name]
    monkeypatch.setattr(work_images, "get_minio_storage_sync", lambda: storage)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: actor
    app.state.work_mcp_runtime = create_work_mcp_runtime(
        TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=["localhost"])
    )
    status_path = f"{BASE}/image-results/{OPERATION}"
    async with (
        app.state.work_mcp_runtime.run(),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://localhost") as client,
    ):

        async def rpc(method, params, **headers):
            response = await client.post(
                f"{BASE}/mcp",
                headers={
                    "accept": "application/json, text/event-stream",
                    "mcp-protocol-version": "2025-11-25",
                    **headers,
                },
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            )
            assert response.status_code == 200
            return response.json()["result"]

        (listed,) = (await rpc("tools/list", {}))["tools"]
        assert listed["name"] == "image_generation"
        assert listed["inputSchema"]["required"] == ["query"]
        assert set(listed["inputSchema"]["properties"]) == {"query", "image_refs"}
        assert listed["_meta"]["bisheng.tool_id"] == 4
        png, jpeg = image_executor.sources
        upload = await client.post(
            f"{BASE}/image-inputs",
            data={"operation_id": OPERATION, "tool_id": listed["_meta"]["bisheng.tool_id"]},
            files=[("files", ("e2e-f028-1.png", png, "image/png")), ("files", ("e2e-f028-2.jpg", jpeg, "image/jpeg"))],
        )
        ticket = assert_resp_200(upload)
        assert "status_message" in upload.json()
        assert len(ticket["image_refs"]) == 2 and ticket["operation_id"] == OPERATION
        assert assert_resp_200(await client.get(status_path))["status"] == "not_submitted"
        edit_without_image = await rpc(
            "tools/call",
            {"name": "image_generation", "arguments": {"query": "给这张照片上色"}},
            **{"X-Bisheng-Operation-Id": "2" * 32},
        )
        assert edit_without_image["isError"] and not upstream["calls"]
        assert "原图" in edit_without_image["content"][0]["text"]
        legacy = await rpc("tools/call", {"name": "image_generation", "arguments": {"query": "给这张照片上色"}})
        assert legacy["isError"] and "原图" in legacy["content"][0]["text"] and not upstream["calls"]
        arguments = {"query": "将图 1 的杯子放到图 2 的背景", "image_refs": ticket["image_refs"]}
        invalid = {**arguments, "image_refs": ticket["image_refs"][::-1]}
        rejected = await rpc("tools/call", {"name": "image_generation", "arguments": invalid})
        assert rejected["isError"] and "重新选择" in rejected["content"][0]["text"]
        assert not upstream["calls"]
        for name in ("mcp__bisheng__dalle_image_generator", "image_generation"):
            result = await rpc("tools/call", {"name": name, "arguments": arguments})
            assert not result["isError"], result
            assert result["structuredContent"]["result"]["status"] == "saved"
        assert len(upstream["calls"]) == 1
        assert [part[2] for part in upstream["calls"][0][2] if part[0] == "image[]"] == [png, jpeg]
        image_executor.settle.assert_awaited_once()
        status = await client.get(status_path)
        assert "status_message" in status.json() and "X-Amz-" not in status.text
        data = assert_resp_200(status)
        assert data["status"] == "saved"
        for file, original in zip(data["files"], [png, jpeg], strict=True):
            path = f"{status_path}/{file['file_id']}"
            download = await client.get(path)
            assert download.status_code == 200 and download.content == original
            actor.user_id = 43
            assert (await client.get(status_path)).status_code == 404
            assert (await client.get(path)).status_code == 404
            actor.user_id = 42
        text_operation = "8" * 32
        for _ in range(2):
            text = await rpc(
                "tools/call",
                {"name": "mcp__bisheng__image_generation", "arguments": {"query": "雪山日出"}},
                **{"X-Bisheng-Operation-Id": text_operation},
            )
            assert not text["isError"] and text["structuredContent"]["result"]["operation_id"] == text_operation
        assert len(upstream["calls"]) == 2
        assert upstream["calls"][1][0] == "/v1/images/generations"
        assert upstream["calls"][1][2] == {"prompt": "雪山日出", "model": "gpt-image-2.5-flare"}
        assert image_executor.settle.await_count == 2
        access.clear()
        assert (await client.get(status_path)).status_code == 403
        assert (await client.get(path)).status_code == 403
