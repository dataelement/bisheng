from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService


async def test_only_one_preset_work_name_and_no_custom_shadowing():
    service = WorkCapabilitiesService(SimpleNamespace(tenant_id=1, user_id=42), AsyncMock())
    row = SimpleNamespace(id=4, tool_key="dalle_image_generator", is_preset=1, desc="legacy")
    access = {4: row}
    service._tool_access = AsyncMock(return_value=(access, set()))
    executor = SimpleNamespace(args_schema={"type": "object"}, ainvoke=AsyncMock(return_value="ok"))
    service._executor = AsyncMock(return_value=executor)
    assert [t["name"] for t in await service.list_tools()] == ["image_generation"]
    assert await service.call_tool("mcp__bisheng__dalle_image_generator", {"query": "forest"}) == "ok"
    access[5] = SimpleNamespace(id=5, is_preset=2, extra={"name": "dalle_image_generator"})
    assert not await service.list_tools()
    with pytest.raises(HTTPException) as ambiguous:
        await service.call_tool("image_generation", {"query": "forest"})
    assert ambiguous.value.status_code == 409
    access.clear()
    with pytest.raises(HTTPException) as revoked:
        await service.call_tool("image_generation", {"query": "forest"})
    assert revoked.value.status_code == 403
    executor.ainvoke.assert_awaited_once()


async def test_work_tickets_pin_files_and_repeat_permission_check(monkeypatch):
    from io import BytesIO
    from unittest.mock import Mock

    import fakeredis.aioredis
    from fastapi import UploadFile
    from PIL import Image

    from bisheng.core.context.tenant import current_tenant_id
    from bisheng.dsh.domain.services import work_images

    service = WorkCapabilitiesService(SimpleNamespace(tenant_id=2, user_id=42), AsyncMock())
    access = {4: SimpleNamespace(id=4, tool_key="dalle_image_generator", is_preset=1)}
    service._tool_access = AsyncMock(return_value=(access, set()))
    redis = fakeredis.aioredis.FakeRedis()
    monkeypatch.setattr(
        work_images, "get_redis_client", AsyncMock(return_value=SimpleNamespace(async_connection=redis))
    )
    storage = Mock(tmp_bucket="tmp")
    objects = {}
    storage.put_object_tmp_sync.side_effect = lambda key, data, **kwargs: objects.update({key: data})
    storage.get_object_sync.side_effect = lambda *, object_name, bucket_name: objects[object_name]
    monkeypatch.setattr(work_images, "get_minio_storage_sync", lambda: storage)
    png = BytesIO()
    Image.new("RGB", (2, 2), "red").save(png, "PNG")
    op = "a" * 32
    token = current_tenant_id.set(2)
    try:
        work = work_images.WorkImages(service)
        ticket = await work.upload(op, 4, [UploadFile(BytesIO(png.getvalue()), filename="a.png")])
        assert ticket["operation_id"] == op
        assert (await work.status(op))["status"] == "not_submitted"
        session, _ = await work.bind(4, ticket["image_refs"])
        assert list(session._read(ticket["image_refs"])) == [png.getvalue()]
        files = session.publish(session.operation_id(4), [(png.getvalue(), "image/png")])
        import json

        await redis.set("image:operation:" + session.operation_id(4), json.dumps({"status": "saved", "files": files}))
        assert await work.download(op, files[0]["file_id"]) == (png.getvalue(), "image/png")
        with pytest.raises(HTTPException):
            await work.bind(4, ["img_" + "1" * 24])
        service.user.user_id = 43
        with pytest.raises(HTTPException):
            await work.status(op)
        service.user.user_id = 42
        access.clear()
        with pytest.raises(HTTPException):
            await work.download(op, files[0]["file_id"])
    finally:
        current_tenant_id.reset(token)
        await redis.aclose()


@pytest.mark.parametrize("name", ["image_generation", "dalle_image_generator"])
async def test_custom_only_image_alias_cannot_be_discovered(name):
    service = WorkCapabilitiesService(SimpleNamespace(tenant_id=1, user_id=42), AsyncMock())
    row = SimpleNamespace(id=5, is_preset=2, extra={"name": name}, name=name, desc="custom")
    service._tool_access = AsyncMock(return_value=({5: row}, set()))
    service._executor = AsyncMock(return_value=SimpleNamespace(args_schema={"type": "object"}))
    assert not await service.list_tools()
    service._executor.assert_not_awaited()
