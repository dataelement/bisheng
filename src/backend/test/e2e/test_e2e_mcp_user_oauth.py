"""F029 local ASGI scenario. Per-test isolated DB and issuer, no shared deployment."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest
from sqlmodel import select

from bisheng.chat_session.domain.chat import ChatSessionService
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.errcode.tool import McpOAuthError
from bisheng.tool.domain.models.gpts_tools import GptsTools, GptsToolsDao
from bisheng.tool.domain.services import mcp_pending
from bisheng.tool.domain.services.executor import ToolExecutor, telemetry_service
from bisheng.tool.domain.services.mcp_turn import interactive_turn
from test.e2e.helpers.api import assert_resp_200, assert_resp_error
from test.tool import test_image_generation, test_mcp_oauth

upstream = test_mcp_oauth.upstream
image_service = test_image_generation.upstream

BASE = "/api/v1/tool/mcp/pending"
CHAT = "e2e-f029-employee-chat"


@pytest.fixture
async def personal(upstream, monkeypatch):
    """Real service, executor, SQL transactions, OAuth callback, CAS and REST endpoints."""
    provider = upstream
    provider.scope = "read write"
    await provider.publish()
    provider.server = fakeredis.FakeServer()
    db = fakeredis.aioredis.FakeRedis(server=provider.server)
    monkeypatch.setattr(mcp_pending, "get_redis_client", AsyncMock(return_value=SimpleNamespace(async_connection=db)))
    monkeypatch.setattr(mcp_pending, "prepare_tool_billing", AsyncMock(return_value=None))
    monkeypatch.setattr(mcp_pending, "require_business_action", AsyncMock())
    monkeypatch.setattr(
        ChatSessionService, "get_subject_session", AsyncMock(return_value=SimpleNamespace(flow_id=CHAT, is_delete=0))
    )
    monkeypatch.setattr(ToolExecutor, "_ensure_use_permission_async", AsyncMock())
    monkeypatch.setattr(telemetry_service, "log_event", AsyncMock())

    def employee(uid):
        value = test_mcp_oauth.actor(uid)
        value.is_global_super = False
        value._runtime_credential_reference["expires_at"] = "2099-01-01T00:00:00"
        return value

    monkeypatch.setattr(
        mcp_pending, "resolve_web_runtime_identity", AsyncMock(side_effect=lambda ref: employee(ref["user_id"]))
    )
    group = await GptsToolsDao.aget_one_tool_type(provider.gid)
    async with provider.session() as session:
        tools = {t.name: t for t in (await session.exec(select(GptsTools).where(GptsTools.type == group.id))).all()}

    async def start(uid, action):
        provider.user = employee(uid)
        tool = ToolExecutor._init_by_tool_and_type(
            tools[action],
            group,
            app_id=CHAT,
            app_name="test",
            app_type=ApplicationTypeEnum.DAILY_CHAT,
            user_id=uid,
            require_personal_switch=False,
        )
        with interactive_turn(provider.user, CHAT):
            return await tool.ainvoke({"ticket": "A-102", "prompt": "use a different employee"})

    async def cards():
        response = await provider.client.get(BASE, params={"chat_id": CHAT})
        assert "status_message" in response.json() and "private-" not in response.text
        return assert_resp_200(response)

    provider.start = start
    provider.group = group
    provider.tools = tools
    provider.cards = cards
    provider.employee = employee
    try:
        yield provider
    finally:
        await db.aclose()


async def test_employee_continuation_identity_and_single_submission(personal):
    """AC-11/15/16/17/19/20/27/30. Each employee sees only their own result."""
    p = personal
    for uid in (2, 3):
        assert "Waiting" in await p.start(uid, "read")
        (initial,) = await p.cards()
        url = BASE + "/" + initial["id"]
        assert initial["status"] == "connect"
        auth = assert_resp_200(await p.client.post(url + "/authorize"))
        await p.finish(auth)
        assert (await p.cards())[0]["status"] == "connected"
        assert len(p.calls) == uid - 2
        p.user = p.employee(5)
        assert not await p.cards()
        body = {"confirm_write": False}
        assert_resp_error(await p.client.post(url + "/resume", json=body), McpOAuthError("stale").code)
        p.user = p.employee(uid)
        assert (await p.client.post(url + "/resume", json=body | {"arguments": {"ticket": "B-208"}})).status_code == 422
        response = assert_resp_200(await p.client.post(url + "/resume", json=body))
        assert response["result"] == f"ticket-{uid}"
        assert_resp_error(await p.client.post(url + "/resume", json=body), McpOAuthError("stale").code)
        assert (await p.cards())[0]["result"] == f"ticket-{uid}"
    assert p.calls == [(2, "read"), (3, "read")]
    assert "ticket-2" in await p.start(2, "read")
    await p.start(2, "write")
    card = (await p.cards())[-1]
    assert card["status"] == "confirm" and card["arguments"]["ticket"] == "A-102"
    url = BASE + "/" + card["id"]
    assert_resp_error(await p.client.post(url + "/resume", json={"confirm_write": False}), McpOAuthError("stale").code)
    assert (await p.cards())[-1]["status"] == "confirm"
    assert_resp_200(await p.client.post(url + "/resume", json={"confirm_write": True}))
    assert (await p.cards())[-1]["status"] == "completed"
    assert p.calls[-2:] == [(2, "read"), (2, "write")]


async def test_work_needs_authenticated_host_and_conversation(personal, monkeypatch):
    """AC-15/16/23: an ordinary Work call cannot pick an employee from arguments."""
    from bisheng.core.context.tenant import tenant_execution_scope
    from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService
    from bisheng.dsh.work_mcp import current_work_connection

    p = personal
    p.user = p.employee(2)
    async with p.session() as session:
        tools = {t.id: t for t in (await session.exec(select(GptsTools).where(GptsTools.type == p.gid))).all()}
    group = await GptsToolsDao.aget_one_tool_type(p.gid)

    async def executor(tool_id, *_):
        return ToolExecutor._init_by_tool_and_type(
            tools[tool_id],
            group,
            app_id="desktop-work",
            app_name="Desktop Work",
            app_type=ApplicationTypeEnum.DSH_DESKTOP,
            user_id=2,
            require_personal_switch=False,
        )

    access = AsyncMock(return_value=(tools, set(tools)))
    monkeypatch.setattr(WorkCapabilitiesService, "_tool_access", access)
    work = WorkCapabilitiesService(p.user, SimpleNamespace(audit=AsyncMock()))
    monkeypatch.setattr(work, "_executor", executor)
    with pytest.raises(McpOAuthError):
        await work.call_tool("read", {"session_id": "pretend"})
    chat = "a" * 32
    headers = {"X-Bisheng-Conversation-Id": chat, "X-Bisheng-Operation-Id": "b" * 32}
    bound = current_work_connection.set(SimpleNamespace(headers=headers))
    try:
        with tenant_execution_scope(1):
            assert "Waiting" in await work.call_tool("read", {"ticket": "A-102"})
            with pytest.raises(McpOAuthError):
                await work.call_tool("read", {"ticket": "B-208"})
        (card,) = assert_resp_200(await p.client.get(BASE, params={"chat_id": "work:" + chat}))
        assert not await p.cards()
        url = BASE + "/" + card["id"]
        await p.finish(assert_resp_200(await p.client.post(url + "/authorize")))
        access.return_value = ({}, set())
        assert_resp_error(
            await p.client.post(url + "/resume", json={"confirm_write": False}), McpOAuthError("stale").code
        )
        assert not p.calls
    finally:
        current_work_connection.reset(bound)


def _poster_step(engine, effects, service, get_client, monkeypatch):
    import base64
    from unittest.mock import Mock

    from bisheng.dsh.domain.services import tool_billing
    from bisheng.tool.domain.services import image_runtime
    from bisheng.workflow.nodes.tool import image_files
    from bisheng.workflow.nodes.tool.tool import ToolNode

    service["body"] = {"data": [{"b64_json": base64.b64encode(service["png"]).decode()}]}
    base = test_image_generation.tool(service, model="gpt-image-2.5-flare")
    child = GptsTools(id=90, type=91, name="image", tool_key=base.name, tenant_id=1, is_preset=1)
    storage = Mock(tmp_bucket="tmp")
    monkeypatch.setattr(image_runtime, "get_redis_client", get_client)
    monkeypatch.setattr(image_files, "get_minio_storage_sync", lambda: storage)
    monkeypatch.setattr(
        image_files, "signed_source", lambda name: image_runtime.ImageSource(name, lambda: service["png"])
    )
    monkeypatch.setattr(ToolExecutor, "_current_image_tool", AsyncMock(return_value=(base, None)))
    monkeypatch.setattr(tool_billing, "prepare_tool_billing", AsyncMock(return_value=object()))
    monkeypatch.setattr(tool_billing, "settle_tool_billing", AsyncMock())
    node = ToolNode.__new__(ToolNode)
    node.id, node.user_id, node.current_step, node.workflow_id = "generate", 2, 0, CHAT
    node._tool = ToolExecutor.init_by_tool_instance(
        base_tool=base, tool=child, app_id=CHAT, app_name="test", app_type=ApplicationTypeEnum.WORKFLOW, user_id=2
    )
    node.graph_state = engine.graph_state
    node.other_node_variable = {}
    node.graph_state.set_variable("input", "original", ["cup.png"])
    node.graph_state._file_outputs["input.original"] = (image_runtime.digest(["cup.png"]), None)
    node.node_params = {"query": "生成商品海报", "image_refs": ["input.original"], "result_images": ""}

    def generate(uid):
        effects.append("generate")
        return node._run(uid)

    engine.nodes_map["generate"]._run = generate
    return storage


async def test_workflow_restarted_worker_consumes_confirmed_request_once(personal, image_service, monkeypatch):
    """F028 AC-14/23 and F029 AC-17/18/30. Generate a poster, pause for a write, then rebuild the graph."""
    import asyncio
    from unittest.mock import Mock

    from bisheng.database.models.flow import FlowDao, FlowStatus
    from bisheng.dsh.domain.services import tool_billing
    from bisheng.tool.domain.services.mcp_turn import McpTurn, turn_scope
    from bisheng.user.application import runtime_identity
    from bisheng.worker.workflow import redis_callback, tasks
    from bisheng.workflow.common.workflow import WorkflowStatus
    from bisheng.workflow.graph import mcp_resume, workflow
    from bisheng.workflow.nodes.tool.image_files import result_files
    from test.workflow.test_mcp_resume import build

    p = personal
    p.user = p.employee(2)
    flow = SimpleNamespace(id=CHAT, user_id=10, update_time="frozen", status=FlowStatus.ONLINE.value)
    monkeypatch.setattr(mcp_pending, "prepare_tool_billing", AsyncMock(return_value=object()))
    monkeypatch.setattr(mcp_pending, "settle_tool_billing", AsyncMock())
    monkeypatch.setattr(FlowDao, "aget_flow_by_id", AsyncMock(return_value=flow))
    monkeypatch.setattr(FlowDao, "get_flow_by_id", Mock(return_value=flow))
    monkeypatch.setattr(telemetry_service, "log_event_sync", Mock())
    monkeypatch.setattr(runtime_identity, "resolve_web_runtime_identity", mcp_pending.resolve_web_runtime_identity)
    monkeypatch.setattr(tasks.workflow_stateful_worker, "find_task_node", AsyncMock(return_value="new-worker"))
    dispatch = Mock()
    monkeypatch.setattr(tasks.resume_mcp_workflow, "apply_async", dispatch)
    connection = fakeredis.FakeRedis(server=p.server)
    values = {}
    redis = SimpleNamespace(
        connection=connection,
        async_connection=fakeredis.aioredis.FakeRedis(server=p.server),
        aget=AsyncMock(side_effect=values.get),
        get=values.get,
        set=lambda k, v, **kw: values.update({k: v}),
    )
    monkeypatch.setattr(redis_callback, "get_redis_client_sync", lambda: redis)
    monkeypatch.setattr(
        redis_callback, "settings", SimpleNamespace(get_workflow_conf=lambda: SimpleNamespace(timeout=30))
    )

    async def get_client():
        return SimpleNamespace(async_connection=fakeredis.aioredis.FakeRedis(server=p.server))

    monkeypatch.setattr(mcp_pending, "get_redis_client", get_client)
    effects = []
    engine = build(effects, False)
    storage = _poster_step(engine, effects, image_service, get_client, monkeypatch)
    engine.workflow_name = "test"
    engine.workflow_data = {}
    engine.max_steps = 4
    tool = ToolExecutor._init_by_tool_and_type(
        p.tools["write"], p.group, app_id=CHAT, app_name="test", app_type=ApplicationTypeEnum.WORKFLOW, user_id=2
    )
    engine.nodes_map["wait1"]._run = lambda _: {"output": tool.invoke({"ticket": "A-102"})}
    turn = McpTurn(p.user._runtime_credential_reference, CHAT, "run", False, "workflow-run", worker_key="route-key")
    with turn_scope(turn):
        await asyncio.to_thread(engine._run, {"flag": True})
    assert engine.status == WorkflowStatus.INPUT.value, engine.reason
    cb = redis_callback.RedisCallback(turn.workflow, CHAT, CHAT, 2, tenant_id=1)
    w = SimpleNamespace(
        graph_engine=engine,
        mcp_turn=turn,
        mcp_version="frozen",
        current_time=1,
        workflow_id=CHAT,
        user_id=2,
        tenant_id=1,
        flow_user_id=10,
        timeout=30,
        status=lambda: engine.status,
        reason=lambda: engine.reason,
    )
    tasks._judge_workflow_status(cb, w)
    assert turn.workflow not in tasks._global_workflow
    (card,) = await p.cards()
    url = BASE + "/" + card["id"]
    await p.finish(assert_resp_200(await p.client.post(url + "/authorize")))
    confirm = assert_resp_200(await p.client.post(url + "/resume", json={"confirm_write": False}))
    assert confirm["status"] == "confirm"
    assert p.calls == [] and not dispatch.called
    response = assert_resp_200(await p.client.post(url + "/resume", json={"confirm_write": True}))
    assert response["status"] == "completed"
    assert p.calls == [(2, "write")]
    dispatch.assert_called_once()
    tasks.workflow_stateful_worker.find_task_node.assert_awaited_once_with("route-key")
    assert dispatch.call_args.kwargs["queue"] == "new-worker"
    unique, app, batch = dispatch.call_args.args[0]
    assert [unique, app] == [turn.workflow, CHAT] and len(batch) == 32
    fresh = SimpleNamespace(graph_engine=build(effects, False))
    monkeypatch.setattr(workflow, "Workflow", Mock(return_value=fresh))
    other = redis_callback.RedisCallback(unique, app, "", None, tenant_id=1)
    await asyncio.to_thread(mcp_resume.recover, other, batch)
    assert fresh.graph_engine.status == WorkflowStatus.SUCCESS.value
    assert fresh.graph_engine.graph_state.get_variable("wait1", "output") == "ticket-2"
    assert await asyncio.to_thread(mcp_resume.recover, other, batch) is None
    assert effects.count("generate") == effects.count("after") == 1
    assert p.calls == [(2, "write")]
    assert len(image_service["calls"]) == 1
    assert image_service["calls"][0][0] == "/v1/images/edits"
    assert image_service["calls"][0][2][-1][2] == image_service["png"]
    storage.put_object_tmp_sync.assert_called_once()
    tool_billing.prepare_tool_billing.assert_awaited_once()
    tool_billing.settle_tool_billing.assert_awaited_once()
    mcp_pending.settle_tool_billing.assert_awaited_once_with(
        mcp_pending.prepare_tool_billing.return_value, result="success"
    )
    (file,) = result_files(fresh.graph_engine.nodes_map["after"], "generate.result_images")
    assert storage.put_object_tmp_sync.call_args.args[0].endswith(file["name"])


@pytest.mark.parametrize("debug", [False, True])
async def test_removed_assistant_tool_cannot_be_authorized_from_old_card(personal, monkeypatch, debug):
    """AC-10/16. The user still has tool and assistant access, but the author removed the binding."""
    from bisheng.assistant.domain.services.assistant_boundary_service import AssistantBoundaryService
    from bisheng.database.models.assistant import AssistantLinkDao

    p = personal
    p.user = p.employee(2)
    tool = ToolExecutor._init_by_tool_and_type(
        p.tools["read"],
        p.group,
        app_id=CHAT,
        app_name="test",
        app_type=ApplicationTypeEnum.ASSISTANT,
        user_id=2,
        require_personal_switch=False,
    )
    links = [SimpleNamespace(tenant_id=1, tool_id=p.tools["read"].id)]
    monkeypatch.setattr(AssistantLinkDao, "get_assistant_link", AsyncMock(return_value=links))
    monkeypatch.setattr(AssistantBoundaryService, "authorize_chat_target", AsyncMock())
    with interactive_turn(p.user, CHAT, debug=debug):
        assert "Waiting" in await tool.ainvoke({"ticket": "A-102"})
    (card,) = await p.cards()
    links.clear()
    assert_resp_error(await p.client.post(BASE + "/" + card["id"] + "/authorize"), McpOAuthError("stale").code)
    assert not p.calls


@pytest.mark.parametrize("target", ["mcp_pending", "mcp_oauth"])
async def test_revoked_during_billing_preparation_does_not_submit_or_settle(personal, monkeypatch, target):
    p = personal
    await p.start(2, "write")
    (card,) = await p.cards()
    url = BASE + "/" + card["id"]
    await p.finish(assert_resp_200(await p.client.post(url + "/authorize")))
    assert_resp_200(await p.client.post(url + "/resume", json={"confirm_write": False}))

    async def suspend(**kwargs):
        monkeypatch.setattr(
            f"bisheng.tool.domain.services.{target}.require_business_action",
            AsyncMock(side_effect=McpOAuthError("denied")),
        )
        return object()

    monkeypatch.setattr(mcp_pending, "prepare_tool_billing", suspend)
    monkeypatch.setattr(mcp_pending, "settle_tool_billing", AsyncMock())
    result = assert_resp_200(await p.client.post(url + "/resume", json={"confirm_write": True}))
    assert result["status"] == "failed"
    assert not p.calls
    mcp_pending.settle_tool_billing.assert_not_awaited()
