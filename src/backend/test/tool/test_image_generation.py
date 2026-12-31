"""Core image generation journeys; HTTP and storage stay local."""

import base64
import json
import threading
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from unittest.mock import Mock

import pytest
from PIL import Image

from bisheng_langchain.gpts.load_tools import load_tools
from bisheng_langchain.gpts.tools.image_generation.tool import MAX_INPUT_COUNT, ImageEditRejected, ImageGenerationError


@pytest.fixture
def upstream():
    image = BytesIO()
    Image.new("RGB", (2, 2), "blue").save(image, "PNG")
    state = {"calls": [], "status": 200, "body": {"data": [{"url": "https://images.example/one.png"}]}}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = self.rfile.read(int(self.headers["Content-Length"]))
            if self.headers.get_content_type() == "multipart/form-data":
                message = BytesParser(policy=policy.default).parsebytes(self.headers.as_bytes() + data)
                payload = [
                    (p.get_param("name", header="content-disposition"), p.get_filename(), p.get_payload(decode=True))
                    for p in message.iter_parts()
                ]
            else:
                payload = json.loads(data)
            state["calls"].append((self.path, self.headers.get("Authorization"), payload))
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            self.send_header("x-request-id", "req-local")
            self.end_headers()
            self.wfile.write(json.dumps(state["body"]).encode())

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    state.update(base=f"http://127.0.0.1:{server.server_port}/v1", png=image.getvalue())
    yield state
    server.shutdown()
    server.server_close()
    worker.join()


def tool(state, *, name="image_generation", **options):
    return load_tools({name: {"openai_api_key": "test-image-key", "openai_api_base": state["base"], **options}})[0]


@pytest.mark.parametrize("name", ["image_generation", "dalle_image_generator"])
async def test_generates_with_selected_model_and_legacy_alias(upstream, name):
    instance = tool(
        upstream, name=name, model="custom-image-model", openai_api_base=upstream["base"] + "/images/generations/"
    )
    assert instance.name == name
    assert "https://images.example/one.png" in await instance.ainvoke({"query": "a blue forest"})
    assert upstream["calls"] == [
        ("/v1/images/generations", "Bearer test-image-key", {"model": "custom-image-model", "prompt": "a blue forest"})
    ]
    assert instance.args_schema.model_json_schema()["properties"].keys() == {"query", "image_refs"}


def test_legacy_model_default_and_azure_rejection(upstream):
    tool(upstream, name="dalle_image_generator").invoke({"query": "forest"})
    assert upstream["calls"][0][2]["model"] == "dall-e-3"
    with pytest.raises(ImageGenerationError, match="Azure"):
        tool(upstream, azure_endpoint="https://old-azure.example", azure_deployment="old-deployment")
    assert len(upstream["calls"]) == 1


async def test_base64_and_multiple_images_use_injected_storage(upstream):
    encoded = base64.b64encode(upstream["png"]).decode()
    upstream["body"] = {"data": [{"b64_json": encoded}, {"url": "https://images.example/two.png"}]}
    upload = Mock(return_value="https://storage.example/generated.png")
    result = await tool(upstream, model="another-image-model", upload_image=upload).ainvoke({"query": "forest"})
    upload.assert_called_once_with(upstream["png"], "image/png")
    assert "https://storage.example/generated.png" in result and "https://images.example/two.png" in result
    assert encoded not in result


@pytest.mark.parametrize(
    "body", [{"data": []}, {"data": [{"b64_json": "invalid!"}]}, {"data": [{"url": "javascript:alert(1)"}]}]
)
def test_invalid_response_is_failure(upstream, body):
    upstream["body"] = body
    with pytest.raises(ImageGenerationError):
        tool(upstream).invoke({"query": "forest"})


def test_provider_and_storage_errors_hide_secrets(upstream):
    upstream["status"] = 401
    upstream["body"] = {"error": {"code": "invalid_api_key", "message": "echo test-image-key"}}
    with pytest.raises(ImageGenerationError) as failed:
        tool(upstream).invoke({"query": "forest"})
    assert "401" in str(failed.value) and "req-local" in str(failed.value)
    assert "test-image-key" not in str(failed.value)
    upstream["status"] = 200
    upstream["body"] = {"data": [{"b64_json": base64.b64encode(upstream["png"]).decode()}]}
    with pytest.raises(ImageGenerationError, match="storage") as failed:
        tool(upstream, upload_image=Mock(side_effect=RuntimeError("echo test-image-key"))).invoke({"query": "forest"})
    assert "test-image-key" not in str(failed.value)
    assert len(upstream["calls"]) == 2


async def test_settings_api_persists_configuration_and_rejects_invalid_changes(upstream, monkeypatch):
    from contextlib import asynccontextmanager

    import httpx
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.errcode import BaseErrorCode
    from bisheng.tool.api.tool import router
    from bisheng.tool.domain.models import gpts_tools
    from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao, GptsToolsType

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        for model in (GptsToolsType, GptsTools):
            await connection.run_sync(model.__table__.create)

    @asynccontextmanager
    async def session():
        async with AsyncSession(engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(gpts_tools, "get_async_db_session", session)
    # Configuration validation is isolated from the separately tested permission runtime.
    from bisheng.common.errcode.http_error import UnAuthorizedError

    edit_allowed = [True]

    async def authorize_edit(login_user, *, resource_type, resource_id, action):
        assert (resource_type, resource_id, action) == ("tool", 4, "edit")
        if not edit_allowed[0]:
            raise UnAuthorizedError()

    monkeypatch.setattr("bisheng.tool.domain.services.tool.require_business_action", authorize_edit)
    tenant = [1]
    monkeypatch.setattr("bisheng.tool.domain.services.tool.get_current_tenant_id", lambda: tenant[0])
    async with session() as db:
        db.add(
            GptsToolsType(
                id=4,
                name="legacy images",
                tenant_id=1,
                is_preset=1,
                extra=json.dumps({"openai_api_key": "test-image-key", "openai_api_base": upstream["base"]}),
            )
        )
        db.add(
            GptsTools(
                id=4,
                type=4,
                name="old",
                tool_key="dalle_image_generator",
                tenant_id=1,
                is_preset=1,
                extra=json.dumps({"model": "obsolete-child-model"}),
            )
        )
        await db.commit()

    user = UserPayload(user_id=42, user_role=[], is_global_super=False)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user

    @app.exception_handler(BaseErrorCode)
    async def handle_error(request, exc):
        return JSONResponse(status_code=200, content=exc.to_dict())

    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:

            async def save(extra):
                response = await client.post("/api/v1/tool/config", json={"tool_id": 4, "extra": extra})
                assert response.status_code == 200
                return response.json()["status_code"]

            settings = {
                "openai_api_key": "********",
                "openai_api_base": upstream["base"] + "/images/generations",
                "model": "selected-model",
            }
            assert await save(settings) == 200
            saved = json.loads((await GptsToolsDao.aget_one_tool_type(4)).extra)
            assert saved["openai_api_key"] == "test-image-key" and saved["model"] == "selected-model"
            assert saved["openai_api_base"] == upstream["base"]
            assert (await GptsToolsDao.aget_one_tool(4)).extra is None
            assert not upstream["calls"]  # Saving settings must not generate a billable image.
            for change in (
                {"model": ""},
                {"openai_api_base": "https://other.example/v1"},
                {"openai_api_base": upstream["base"].replace("http://", "https://")},
                {"openai_api_base": "http://127.0.0.1:8080/v1"},
                {"azure_endpoint": "https://old-azure.example"},
            ):
                assert await save({**settings, **change}) == 15033
                assert json.loads((await GptsToolsDao.aget_one_tool_type(4)).extra) == saved
            edit_allowed[0] = False
            assert await save(settings) != 200
            edit_allowed[0] = True
            tenant[0] = 2
            assert await save(settings) != 200
            tenant[0] = 1
            assert json.loads((await GptsToolsDao.aget_one_tool_type(4)).extra) == saved
            assert (
                await save(
                    {**settings, "openai_api_base": "https://other.example/v1", "openai_api_key": "replacement-key"}
                )
                == 200
            )
            assert json.loads((await GptsToolsDao.aget_one_tool_type(4)).extra)["openai_api_key"] == "replacement-key"
            assert await save({**settings, "openai_api_base": "https://other.example:443/v1"}) == 200
            assert await save({**settings, "openai_api_base": "http://other.example/v1"}) == 15033
    finally:
        await engine.dispose()


def test_legacy_child_config_is_masked():
    from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsTypeRead

    view = GptsToolsTypeRead(id=4, name="images", is_preset=1)
    view.children = [
        GptsTools(
            id=4,
            type=4,
            name="old",
            tool_key="dalle_image_generator",
            extra=json.dumps({"openai_api_key": "private-child-key"}),
        )
    ]
    view.mask_sensitive_data()
    assert "private-child-key" not in view.children[0].extra


@pytest.mark.parametrize("public_base_url", ["https://portal.example/bisheng", ""])
async def test_executor_uses_latest_config_and_authorized_tenant_storage(upstream, monkeypatch, public_base_url):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
    from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao, GptsToolsType
    from bisheng.tool.domain.services import executor
    from bisheng.tool.domain.services.executor import ToolExecutor

    category = GptsToolsType(
        id=4,
        name="images",
        tenant_id=1,
        is_preset=1,
        extra=json.dumps(
            {"openai_api_key": "test-image-key", "openai_api_base": upstream["base"], "model": "model-before"}
        ),
    )
    child = GptsTools(id=4, type=4, name="old images", tool_key="dalle_image_generator", tenant_id=1, is_preset=1)
    monkeypatch.setattr(GptsToolsDao, "aget_one_tool", AsyncMock(return_value=child))
    monkeypatch.setattr(GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=category))
    permission = AsyncMock()
    monkeypatch.setattr(ToolExecutor, "_ensure_use_permission_async", permission)
    monkeypatch.setattr(executor, "get_current_tenant_id", lambda: 2)
    monkeypatch.setattr(executor, "uses_account_availability", lambda app_type: False)
    monkeypatch.setattr(executor.telemetry_service, "log_event", AsyncMock())
    monkeypatch.setattr(
        "bisheng.database.models.tenant.TenantDao.get_by_id",
        lambda tenant_id: SimpleNamespace(tenant_code="acme") if tenant_id == 2 else None,
    )
    storage = Mock()
    signed_path = "/bisheng/tenant_acme/chat/42/generated.png?X-Amz-Signature=test-signature"
    storage.get_share_link_sync.return_value = (
        signed_path if public_base_url else "https://storage.example" + signed_path
    )
    monkeypatch.setattr(executor.settings.open_api, "public_base_url", public_base_url)
    monkeypatch.setattr("bisheng.core.storage.minio.minio_manager.get_minio_storage_sync", lambda: storage)
    instance = ToolExecutor.init_by_tool_instance(
        base_tool=tool(upstream, name="dalle_image_generator", model="initial-model"),
        tool=child,
        app_id="app",
        app_name="app",
        app_type=ApplicationTypeEnum.ASSISTANT,
        user_id=42,
    )
    await instance._arun(query="forest", config={})
    category.extra = json.dumps(
        {"openai_api_key": "test-image-key", "openai_api_base": upstream["base"], "model": "model-after"}
    )
    upstream["body"] = {"data": [{"b64_json": base64.b64encode(upstream["png"]).decode()}]}
    expected_url = (public_base_url or "https://storage.example") + signed_path
    assert expected_url in await instance._arun(query="forest", config={})
    assert [call[2]["model"] for call in upstream["calls"]] == ["model-before", "model-after"]
    assert instance.tool_instance.image_config["model"] == "initial-model"
    uploaded = storage.put_object_sync.call_args.kwargs
    assert uploaded["object_name"].startswith("tenant_acme/chat/42/")
    assert uploaded["file"] == upstream["png"]
    if public_base_url:
        storage.get_share_link_sync.assert_called_once_with(uploaded["object_name"])
    else:
        storage.get_share_link_sync.assert_called_once_with(uploaded["object_name"], clear_host=False)
    permission.side_effect = PermissionError("denied")
    with pytest.raises(PermissionError):
        await instance._arun(query="forest", config={})
    assert len(upstream["calls"]) == 2


@pytest.fixture
async def image_executor(upstream, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    import fakeredis.aioredis

    from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
    from bisheng.core.context.tenant import current_tenant_id
    from bisheng.dsh.domain.services import tool_billing
    from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao, GptsToolsType
    from bisheng.tool.domain.services import executor, image_runtime
    from bisheng.tool.domain.services.executor import ToolExecutor

    category = GptsToolsType(
        id=4,
        name="images",
        tenant_id=1,
        is_preset=1,
        extra=json.dumps(
            {
                "openai_api_key": "test-image-key",
                "openai_api_base": upstream["base"] + "/images/edits",
                "model": "gpt-image-2.5-flare",
            }
        ),
    )
    child = GptsTools(id=4, type=4, name="images", tool_key="dalle_image_generator", tenant_id=1, is_preset=1)
    monkeypatch.setattr(GptsToolsDao, "aget_one_tool", AsyncMock(return_value=child))
    monkeypatch.setattr(GptsToolsDao, "aget_one_tool_type", AsyncMock(return_value=category))
    monkeypatch.setattr(ToolExecutor, "_ensure_use_permission_async", AsyncMock())
    monkeypatch.setattr(executor, "uses_account_availability", lambda _: False)
    monkeypatch.setattr(executor.telemetry_service, "log_event", AsyncMock())
    prepare = AsyncMock(side_effect=lambda **kw: SimpleNamespace(request_id=kw["request_id"]))
    settle = AsyncMock()
    monkeypatch.setattr(tool_billing, "prepare_tool_billing", prepare)
    monkeypatch.setattr(tool_billing, "settle_tool_billing", settle)
    redis = fakeredis.aioredis.FakeRedis()
    monkeypatch.setattr(
        image_runtime, "get_redis_client", AsyncMock(return_value=SimpleNamespace(async_connection=redis))
    )
    original = BytesIO()
    Image.new("RGB", (2, 2), "red").save(original, "JPEG")
    sources = [upstream["png"], original.getvalue()]
    publish = Mock(return_value=[{"file_name": "one.png"}, {"file_name": "two.png"}])
    upstream["body"] = {"data": [{"b64_json": base64.b64encode(pic).decode()} for pic in sources]}
    instance = ToolExecutor.init_by_tool_instance(
        base_tool=tool(upstream, name=child.tool_key),
        tool=child,
        app_id="app",
        app_name="app",
        app_type=ApplicationTypeEnum.ASSISTANT,
        user_id=42,
    )
    session = image_runtime.ImageSession(
        user_id=42,
        scope="run-1",
        tenant_id=1,
        publish=publish,
        inputs=[image_runtime.ImageSource(str(i), lambda n=i: sources[n]) for i in range(2)],
    )
    token = current_tenant_id.set(1)
    try:
        yield SimpleNamespace(
            instance=session.bind(instance),
            session=session,
            sources=sources,
            publish=publish,
            prepare=prepare,
            settle=settle,
            group=category,
            redis=redis,
        )
    finally:
        current_tenant_id.reset(token)
        await redis.aclose()


@pytest.mark.parametrize("model", ["gpt-image-2.5-flare", "gateway/brand-poster-v2"])
async def test_edit_uses_original_bytes_in_order_and_recovers_without_resubmission(upstream, image_executor, model):
    import asyncio

    ctx = image_executor
    ctx.group.extra = json.dumps({**json.loads(ctx.group.extra), "model": model})
    args = {"query": "海报", "image_refs": ctx.session.refs}
    first, duplicate = await asyncio.gather(
        ctx.instance.ainvoke(args), ctx.instance.ainvoke(args), return_exceptions=True
    )
    result = duplicate if isinstance(first, Exception) else first
    assert not isinstance(result, Exception), (first, duplicate)
    assert await ctx.instance.ainvoke(args) == result
    assert upstream["calls"] == [
        (
            "/v1/images/edits",
            "Bearer test-image-key",
            [
                ("model", None, model.encode()),
                ("prompt", None, "海报".encode()),
                ("image[]", "image-1.png", ctx.sources[0]),
                ("image[]", "image-2.jpg", ctx.sources[1]),
            ],
        )
    ]
    ctx.publish.assert_called_once()
    assert ctx.publish.call_args.args[1] == [(ctx.sources[0], "image/png"), (ctx.sources[1], "image/jpeg")]
    with pytest.raises(ImageGenerationError):
        await ctx.instance.ainvoke({**args, "query": "change"})
    ctx.prepare.assert_awaited_once()
    ctx.settle.assert_awaited_once_with(ctx.prepare.side_effect(**ctx.prepare.call_args.kwargs), result="success")
    assert len(upstream["calls"]) == 1


async def test_image_precheck_stops_before_submission_or_charge(upstream, image_executor):
    ctx = image_executor
    refs = ctx.session.refs
    for invalid in ([], None, refs[:1], refs[::-1], ["https://example.org/a", refs[1]]):
        with pytest.raises(ValueError):
            await ctx.instance.ainvoke({"query": "poster", "image_refs": invalid})
    for query in ("合并图 1 和图 3", "原图 data:image/jpeg;base64,YQ==", "编辑 /img?X-Amz-Signature=abc"):
        with pytest.raises(ImageGenerationError):
            await ctx.instance.ainvoke({"query": query, "image_refs": refs})
    ctx.sources[1] = b"broken"
    with pytest.raises(ImageGenerationError):
        await ctx.instance.ainvoke({"query": "poster", "image_refs": refs})
    ctx.session.user_id = 23
    with pytest.raises(PermissionError):
        await ctx.instance.ainvoke({"query": "poster", "image_refs": refs})
    assert not upstream["calls"]
    ctx.prepare.assert_not_awaited()
    ctx.settle.assert_not_awaited()


async def test_sync_workflow_executes_bound_tool_and_returns_ordered_files(upstream, image_executor, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from bisheng.tool.domain.services import executor, image_runtime
    from bisheng.workflow.graph.graph_state import GraphState
    from bisheng.workflow.nodes.tool import image_files
    from bisheng.workflow.nodes.tool.tool import ToolNode

    node = ToolNode.__new__(ToolNode)
    node.id, node.user_id, node.current_step, node.workflow_id = "tool_1", 42, 0, "wf"
    node._tool = image_executor.instance
    node.callback_manager = SimpleNamespace(unique_id="exec")
    node.graph_state = GraphState()
    node.other_node_variable = {}
    names = ["a.png", "b.jpg"]
    variable = "input.originals"
    node.graph_state.set_variable("input", "originals", names)
    node.graph_state._file_outputs[variable] = (image_runtime.digest(names), None)
    node.node_params = {"query": "给图片上色", "image_refs": [], "result_images": ""}
    storage = Mock(tmp_bucket="tmp")
    monkeypatch.setattr(image_files, "get_minio_storage_sync", lambda: storage)
    monkeypatch.setattr(executor.telemetry_service, "log_event_sync", Mock())
    monkeypatch.setattr(
        image_files,
        "signed_source",
        lambda name: image_runtime.ImageSource(name, lambda: image_executor.sources[names.index(name)]),
    )
    with pytest.raises(ImageGenerationError):
        await asyncio.to_thread(node._run, "run")
    assert not upstream["calls"]
    node.node_params["image_refs"] = [variable]
    result = await asyncio.to_thread(node._run, "run")
    assert [f["file_name"][-7:] for f in result["result_images"]] == ["001.png", "002.jpg"]
    assert [c.args[1] for c in storage.put_object_tmp_sync.call_args_list] == image_executor.sources
    assert [part[2] for part in upstream["calls"][0][2] if part[0] == "image[]"] == image_executor.sources
    assert node.parse_log("run", result)[0][0]["value"] == 2
    # A redelivered tool step can have a new graph registry with the same run id.
    node.graph_state._file_outputs.pop("tool_1.result_images")
    replay = await asyncio.to_thread(node._run, "run")
    assert replay == result
    node.graph_state.set_variable("tool_1", "result_images", replay["result_images"])
    restored = image_files.result_files(node, "tool_1.result_images")
    assert [item["name"] for item in restored] == [item["file_name"] for item in result["result_images"]]
    assert len(upstream["calls"]) == 1 and storage.put_object_tmp_sync.call_count == 2
    image_executor.prepare.assert_awaited_once()
    image_executor.settle.assert_awaited_once()


@pytest.mark.parametrize("count", [1, MAX_INPUT_COUNT])
def test_custom_model_accepts_single_image_and_platform_limit(upstream, count):
    upstream["body"] = {"data": [{"b64_json": base64.b64encode(upstream["png"]).decode()}]}
    instance = tool(
        upstream,
        model="custom-alias",
        resolve_images=lambda refs: [upstream["png"]] * len(refs),
        save_images=lambda images: "saved",
    )
    assert instance.invoke({"query": "poster", "image_refs": [str(i) for i in range(count)]}) == "saved"
    (request,) = upstream["calls"]
    assert request[0] == "/v1/images/edits"
    assert [part[2] for part in request[2] if part[0] == "image[]"] == [upstream["png"]] * count


@pytest.mark.parametrize(("status", "count"), [(400, 2), (404, 1), (405, 1), (200, 2)])
async def test_edit_rejection_is_explicit_and_never_falls_back(upstream, image_executor, status, count):
    ctx = image_executor
    ctx.group.extra = json.dumps({**json.loads(ctx.group.extra), "model": "custom-alias"})
    ctx.session.inputs = ctx.session.inputs[:count]
    upstream["status"] = status
    upstream["body"] = {"error": {"code": "unsupported_model", "message": "private test-image-key"}}
    if status == 404:
        upstream["body"] = {"detail": "private route not found"}
    args = {"query": "poster", "image_refs": ctx.session.refs}
    with pytest.raises(ImageEditRejected) as error:
        await ctx.instance.ainvoke(args)
    message = str(error.value)
    assert "参考图" in message and "/images/edits" in message
    assert f"HTTP {status}" in message and "req-local" in message
    if status != 404:
        assert "unsupported_model" in message
    assert "test-image-key" not in message and "private" not in message
    with pytest.raises(ImageGenerationError):
        await ctx.instance.ainvoke(args)
    with pytest.raises(ImageGenerationError):
        await ctx.instance.ainvoke({"query": args["query"]})
    assert [call[0] for call in upstream["calls"]] == ["/v1/images/edits"]
    assert [part[2] for part in upstream["calls"][0][2] if part[0] == "image[]"] == ctx.sources[:count]
    ctx.publish.assert_not_called()
    ctx.prepare.assert_awaited_once()
    ctx.settle.assert_awaited_once_with(ctx.prepare.side_effect(**ctx.prepare.call_args.kwargs), result="failed")


@pytest.mark.parametrize("failure", ["timeout", "partial", "storage"])
async def test_image_incomplete_never_retries_or_delivers_partial_batch(upstream, image_executor, failure, monkeypatch):
    import httpx

    ctx = image_executor
    if failure == "partial":
        upstream["body"]["data"][1]["b64_json"] = "not an image"
    if failure == "storage":
        ctx.publish.side_effect = OSError("private/path")
    if failure == "timeout":
        stream = Mock(side_effect=httpx.ReadTimeout("denied"))
        monkeypatch.setattr(httpx.Client, "stream", stream)
    for _ in range(2):
        with pytest.raises(ImageGenerationError) as error:
            await ctx.instance.ainvoke({"query": "poster", "image_refs": ctx.session.refs})
        assert "private/path" not in str(error.value)
    if failure == "timeout":
        stream.assert_called_once()
    else:
        assert len(upstream["calls"]) == 1
    if failure != "storage":
        ctx.publish.assert_not_called()
    ctx.prepare.assert_awaited_once()
    ctx.settle.assert_awaited_once()


async def test_connection_failure_is_not_submitted_or_charged(image_executor, upstream, monkeypatch):
    import httpx

    ctx = image_executor
    args = {"query": "forest", "image_refs": ctx.session.refs}
    with monkeypatch.context() as patch:
        patch.setattr(httpx.Client, "stream", Mock(side_effect=httpx.ConnectError("unreachable")))
        with pytest.raises(ImageGenerationError, match="未提交"):
            await ctx.instance.ainvoke(args)
    ctx.settle.assert_not_awaited()
    await ctx.instance.ainvoke(args)
    ctx.settle.assert_awaited_once()
    assert len(upstream["calls"]) == 1


async def test_permission_rechecked_after_waiting_and_before_preparing(image_executor, upstream, monkeypatch):
    from unittest.mock import AsyncMock

    from bisheng.tool.domain.services.executor import ToolExecutor

    ctx = image_executor

    async def revoke():
        monkeypatch.setattr(ToolExecutor, "_ensure_use_permission_async", AsyncMock(side_effect=PermissionError()))

    ctx.session.before_read = revoke
    with pytest.raises(PermissionError):
        await ctx.instance.ainvoke({"query": "poster", "image_refs": ctx.session.refs})
    ctx.prepare.assert_not_awaited()
    assert not upstream["calls"]


async def test_edit_preflight_and_deferred_binding(image_executor, upstream):
    from dataclasses import replace
    from unittest.mock import AsyncMock

    from bisheng.linsight.domain.services.deferred_tools_middleware import DeferredToolPool

    ctx = image_executor
    entry = type("Entry", (), {"tool_key": "dalle_image_generator"})()
    pool = DeferredToolPool(searchable=[entry], init_tool=AsyncMock(return_value=ctx.instance))
    session = replace(ctx.session, scope="other-run")
    tool = await session.bind_pool(pool).init_tool(entry)
    assert session.refs != ctx.session.refs
    assert session.refs[0] in tool.description and session.refs[0] not in ctx.instance.description
    with pytest.raises(ImageGenerationError):
        await tool.ainvoke({"query": "poster", "image_refs": ctx.session.refs})
    with pytest.raises(ImageGenerationError, match=f"{MAX_INPUT_COUNT} 张"):
        await tool.ainvoke({"query": "poster", "image_refs": session.refs[:1] * (MAX_INPUT_COUNT + 1)})
    ctx.prepare.assert_not_awaited()
    assert not upstream["calls"]


async def test_caller_cancelled_after_submission_can_recover(image_executor, upstream, monkeypatch):
    import asyncio

    from bisheng_langchain.gpts.tools.image_generation.tool import ImageGenerationTool

    ctx = image_executor
    args = {"query": "poster", "image_refs": ctx.session.refs}
    original = ImageGenerationTool.generate
    submitted, release = threading.Event(), threading.Event()

    def pause(*args, **kwargs):
        submitted.set()
        assert release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(ImageGenerationTool, "generate", pause)
    task = asyncio.create_task(ctx.instance.ainvoke(args))
    assert await asyncio.to_thread(submitted.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    with pytest.raises(ImageGenerationError):
        await ctx.instance.ainvoke(args)
    release.set()
    async with asyncio.timeout(5):
        while not ctx.settle.await_count:
            await asyncio.sleep(0.01)
    assert "已生成" in await ctx.instance.ainvoke(args)
    ctx.settle.assert_awaited_once()
    assert len(upstream["calls"]) == 1


def test_runtime_download_is_pinned_credential_free_and_refuses_redirects(monkeypatch):
    from contextlib import contextmanager

    from bisheng.tool.domain.services import image_runtime

    @contextmanager
    def stream(url, **kwargs):
        assert kwargs == {"allow_intranet": False, "max_redirects": 0}
        assert url == "https://images.example/result.png"
        yield Mock(is_success=False)

    monkeypatch.setattr(image_runtime, "public_stream", stream)
    with pytest.raises(ValueError):
        image_runtime.fetch_result_image("https://images.example/result.png")


def test_read_projection_keeps_preset_ids_and_upgrades_only_matching_children():
    from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsTypeRead
    from bisheng.tool.domain.services.read_projection import tool_read_view

    group = GptsToolsTypeRead(id=4, name="legacy", is_preset=1)
    child = GptsTools(
        id=7, type=4, name="legacy", tool_key="dalle_image_generator", is_preset=1, api_params=[{"name": "query"}]
    )
    group.children = [child]
    projected = tool_read_view(group, include_configuration=False)
    assert projected.children[0].id == 7
    assert [p["name"] for p in projected.children[0].api_params] == ["query", "image_refs"]
    assert child.api_params == [{"name": "query"}]
    group.is_preset = 2
    assert tool_read_view(group, include_configuration=False).children[0].api_params == child.api_params


async def test_image_permission_revoked_during_billing_preparation_stops_before_submission(
    image_executor, upstream, monkeypatch
):
    from unittest.mock import AsyncMock

    from bisheng.tool.domain.services.executor import ToolExecutor

    ctx = image_executor

    async def suspend(**kwargs):
        monkeypatch.setattr(ToolExecutor, "_ensure_use_permission_async", AsyncMock(side_effect=PermissionError()))
        return object()

    ctx.prepare.side_effect = suspend
    with pytest.raises(PermissionError):
        await ctx.instance.ainvoke({"query": "poster", "image_refs": ctx.session.refs})
    ctx.settle.assert_not_awaited()
    assert not upstream["calls"]
