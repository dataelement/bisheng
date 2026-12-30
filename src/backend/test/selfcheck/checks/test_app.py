"""APP domain checks (F001 T018, AC-31): pass, fail and disabled paths with every external service faked.

Checks import their dependencies when they run, so the tests patch attributes on the source modules.
"""

import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from bisheng.selfcheck.domain import registry
from bisheng.selfcheck.domain.checks.app import apps, common, graphs, runtime, tools
from test.selfcheck import CHECKLIST_DIR

CHECKS_JSON = CHECKLIST_DIR / "checks.json"
REGISTERED = {
    "APP-001", "APP-002", "APP-003", "APP-004", "APP-005", "APP-006", "APP-007", "APP-008", "APP-009",
    "APP-010", "APP-011", "APP-013", "APP-014", "APP-015", "APP-016", "APP-017", "APP-018", "APP-019",
    "APP-020", "APP-021", "APP-022", "APP-023", "APP-025", "APP-026", "APP-028", "APP-029", "APP-032",
    "APP-033", "APP-034",
}  # fmt: skip


class Ctx:
    def __init__(self, bot=SimpleNamespace(user_id=7, user_name="selfcheck_bot"), run_id=1):
        self.run_id, self.run_no, self.bot = run_id, "20261210000000ab01", bot
        self.prefix = f"selfcheck_{self.run_no}"
        self.cleanups = []

    def register_cleanup(self, kind, ref, fn):
        self.cleanups.append((kind, ref, fn))


@pytest.fixture(scope="module", autouse=True)
def unregister_sweeper():
    """Importing apps registers its sweeper globally; other test modules call Cleanup.sweep_stale() on fakes."""
    yield
    from bisheng.selfcheck.domain.services.cleanup import Cleanup

    Cleanup._sweepers.pop("app", None)


@pytest.fixture(autouse=True)
def clear_state():
    common._STATE.clear()
    yield
    common._STATE.clear()


async def run(check_id, ctx=None):
    return await registry.get_check(check_id).fn(ctx or Ctx())


def status(outcome):
    return "pass" if outcome is None else outcome.status


class FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def all(self):
        return self.rows

    def first(self):
        return self.rows[0] if self.rows else None


def fake_db(monkeypatch, *results):
    """Each session.exec call returns the next list of rows."""
    queue = list(results)

    class Session:
        async def exec(self, _stmt):
            return FakeResult(queue.pop(0))

    @asynccontextmanager
    async def session():
        yield Session()

    import bisheng.core.database as database

    monkeypatch.setattr(database, "get_async_db_session", session)


def fake_settings(monkeypatch, **attrs):
    import bisheng.common.services.config_service as config_service

    monkeypatch.setattr(config_service, "settings", SimpleNamespace(**attrs))


def fake_preset(monkeypatch, extras: dict):
    """tool_key → parsed extra; a missing key means the tool row does not exist."""

    async def preset(tool_key):
        if tool_key not in extras:
            return None, None, None
        return SimpleNamespace(tool_key=tool_key, id=1), SimpleNamespace(), extras[tool_key]

    monkeypatch.setattr(tools, "_preset_tool", preset)


# ---- registration ----------------------------------------------------------


def test_registration_matches_checklist():
    registry.load_all()
    items = {i["id"]: i for i in json.loads(CHECKS_JSON.read_text(encoding="utf-8"))["items"]}
    # Page checks (APP-035/036) live in bisheng/selfcheck/ui_checks and are tested in test_ui_round1.py.
    specs = {s.id: s for s in registry.all_checks() if s.id.startswith("APP-") and s.tier != "ui"}
    assert set(specs) == REGISTERED
    for check_id, spec in specs.items():
        item = items[check_id]
        assert (spec.tier, spec.level, spec.group, list(spec.needs)) == (
            item["tier"],
            item["level"],
            item["group"],
            item.get("needs") or [],
        ), check_id


# ---- tools -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_preset_tools_per_tenant(monkeypatch):
    monkeypatch.setattr(tools, "seed_json", lambda name: [{"name": "时间"}] if "type" in name else [{"tool_key": "t1"}])

    async def tenants():
        return [1, 2]

    monkeypatch.setattr(tools, "active_tenant_ids", tenants)
    fake_db(monkeypatch, [(1, "时间"), (2, "时间")], [(1, "t1")])
    outcome = await run("APP-002")
    assert outcome.status == "fail" and "租户「ID 2」" in outcome.reason and "t1" in outcome.reason
    assert "ID 1" not in outcome.reason


@pytest.mark.asyncio
async def test_preset_tools_complete(monkeypatch):
    monkeypatch.setattr(tools, "seed_json", lambda name: [{"name": "时间"}] if "type" in name else [{"tool_key": "t1"}])

    async def tenants():
        return [1]

    monkeypatch.setattr(tools, "active_tenant_ids", tenants)
    fake_db(monkeypatch, [(1, "时间")], [(1, "t1")])
    assert await run("APP-002") is None


def _code_settings(monkeypatch, enabled=True):
    fake_settings(monkeypatch, get_workflow_conf=lambda: SimpleNamespace(code_node_enabled=enabled))


@pytest.mark.asyncio
async def test_code_executor(monkeypatch):
    import bisheng.tool.domain.services.sandbox_conf_service as sandbox
    import bisheng.workflow.nodes.code.code_parse as code_parse

    _code_settings(monkeypatch, enabled=False)
    assert status(await run("APP-003")) == "disabled"

    _code_settings(monkeypatch)
    monkeypatch.setattr(code_parse, "load_code_interpreter_extra", lambda: {"type": "local"})
    outcome = await run("APP-003")
    assert outcome.status == "fail" and outcome.failed_step == "执行器类型"

    monkeypatch.setattr(code_parse, "load_code_interpreter_extra", lambda: {"type": "container"})
    monkeypatch.setattr(sandbox.SandboxConfService, "get", staticmethod(lambda: {"endpoints": ["http://s"]}))

    async def test_bad(endpoints, token):
        return {"results": [{"url": "http://s", "status": "timeout"}]}

    monkeypatch.setattr(sandbox.SandboxConfService, "test", staticmethod(test_bad))
    assert (await run("APP-003")).failed_step == "执行器地址"

    async def test_ok(endpoints, token):
        return {"results": [{"url": "http://s", "status": "ok"}]}

    monkeypatch.setattr(sandbox.SandboxConfService, "test", staticmethod(test_ok))
    monkeypatch.setattr(
        code_parse, "make_code_parser", lambda code: SimpleNamespace(exec_method=lambda name: {"ok": 1})
    )
    assert await run("APP-003") is None


class FakeHttp:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.urls = response, error, []

    def __call__(self, **kwargs):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url):
        return await self.head(url)

    async def head(self, url):
        self.urls.append(url)
        if self.error:
            raise self.error
        return self.response


@pytest.mark.asyncio
async def test_onlyoffice(monkeypatch):
    import httpx

    def conf(url, secret):
        fake_settings(monkeypatch, get_from_db=lambda key: {"office_url": url, "office_jwt_secret": secret}[key])

    conf("", "")
    assert status(await run("APP-004")) == "disabled"
    conf("http://office", "")
    assert status(await run("APP-004")) == "fail"
    conf("http://office", "s")
    monkeypatch.setattr(tools.httpx, "AsyncClient", FakeHttp(response=SimpleNamespace(status_code=200, text="true")))
    assert await run("APP-004") is None
    monkeypatch.setattr(tools.httpx, "AsyncClient", FakeHttp(response=SimpleNamespace(status_code=502, text="")))
    assert status(await run("APP-004")) == "fail"
    monkeypatch.setattr(tools.httpx, "AsyncClient", FakeHttp(error=httpx.ConnectError("x")))
    assert status(await run("APP-004")) == "ops"


@pytest.mark.asyncio
async def test_web_search(monkeypatch):
    from bisheng.tool.domain.services.executor import ToolExecutor

    fake_preset(monkeypatch, {"web_search": {"type": "", "enabled": True}})
    assert status(await run("APP-005")) == "disabled"
    fake_preset(monkeypatch, {"web_search": {"type": "bing", "config": {"bing": {}}}})
    assert (await run("APP-005")).failed_step == "配置"
    fake_preset(monkeypatch, {"web_search": {"type": "bing", "config": {"bing": {"api_key": "k"}}}})
    monkeypatch.setattr(
        ToolExecutor, "_init_preset_tool", staticmethod(lambda *a, **k: SimpleNamespace(invoke=lambda q: "结果"))
    )
    assert await run("APP-005") is None


@pytest.mark.asyncio
async def test_web_fetch(monkeypatch):
    fake_preset(monkeypatch, {"web_fetch": {"type": "deepseek", "config": {"deepseek": {}}}})
    assert status(await run("APP-006")) == "disabled"
    fake_preset(monkeypatch, {"web_fetch": {"type": "other", "config": {"other": {"api_key": "k"}}}})
    assert status(await run("APP-006")) == "fail"
    fake_preset(monkeypatch, {"web_fetch": {"type": "deepseek", "config": {"deepseek": {"api_key": "k"}}}})
    assert await run("APP-006") is None


@pytest.mark.asyncio
async def test_image_generation_config(monkeypatch):
    from bisheng.tool.domain.services.executor import ToolExecutor

    fake_preset(monkeypatch, {"image_generation": {}})
    monkeypatch.setattr(ToolExecutor, "parse_preset_tool_params", staticmethod(lambda t, tt: {}))
    assert status(await run("APP-007")) == "disabled"
    monkeypatch.setattr(ToolExecutor, "parse_preset_tool_params", staticmethod(lambda t, tt: {"openai_api_key": "k"}))
    assert (await run("APP-007")).failed_step == "配置"


@pytest.mark.asyncio
async def test_keyed_tools_never_send(monkeypatch):
    from bisheng.tool.domain.services.executor import ToolExecutor

    def no_call(*args, **kwargs):
        raise AssertionError("message tools must not be built or called")

    monkeypatch.setattr(ToolExecutor, "_init_preset_tool", staticmethod(no_call))
    fake_preset(monkeypatch, {"feishu_send_message": {"app_id": "a", "app_secret": "s"}})
    outcome = await run("APP-008")
    assert outcome.status == "pass" and "飞书消息" in outcome.reason.split("；")[0]
    fake_preset(monkeypatch, {"email_send_email": {"email_account": "a@b.c"}})
    outcome = await run("APP-008")
    assert outcome.status == "fail" and "SMTP 服务器" in outcome.reason


@pytest.mark.asyncio
async def test_tool_egress_targets(monkeypatch):
    import bisheng_langchain.utils.egress_policy as egress
    from bisheng.tool.domain.const import ToolPresetType

    api = SimpleNamespace(
        name="内部 API", tenant_id=1, is_preset=ToolPresetType.API.value, server_host="http://127.0.0.1"
    )
    mcp = SimpleNamespace(
        name="mcp", tenant_id=2, is_preset=ToolPresetType.MCP.value,
        openapi_schema=json.dumps({"mcpServers": {"a": {"url": "https://ok.example.com/sse"}}}),
    )  # fmt: skip

    def resolve(url):
        if "127.0.0.1" in url:
            raise egress.DestinationDenied()

    monkeypatch.setattr(egress, "resolve_destination", resolve)
    fake_db(monkeypatch, [api, mcp])
    outcome = await run("APP-011")
    assert outcome.status == "fail" and "内部 API" in outcome.reason and "ok.example.com" not in outcome.reason
    fake_db(monkeypatch, [mcp])
    assert await run("APP-011") is None


@pytest.mark.asyncio
async def test_outbound_internet(monkeypatch):
    import httpx

    monkeypatch.setattr(tools.httpx, "AsyncClient", FakeHttp(response=SimpleNamespace(status_code=200)))
    assert await run("APP-026") is None
    monkeypatch.setattr(tools.httpx, "AsyncClient", FakeHttp(error=httpx.ConnectTimeout("x")))
    assert status(await run("APP-026")) == "fail"


@pytest.mark.asyncio
async def test_mcp_servers(monkeypatch):
    fake_db(monkeypatch, [])
    assert status(await run("APP-028")) == "disabled"
    stdio = SimpleNamespace(
        id=1, name="本地 MCP", tenant_id=1, openapi_schema=json.dumps({"mcpServers": {"a": {"command": "x"}}})
    )
    fake_db(monkeypatch, [stdio])
    outcome = await run("APP-028")
    assert outcome.status == "fail" and "stdio" in outcome.reason


# ---- runtime -----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("check_id", ["APP-001", "APP-009", "APP-010", "APP-032", "APP-033", "APP-034"])
async def test_runtime_disabled(monkeypatch, check_id):
    fake_settings(monkeypatch, app_runtime=SimpleNamespace(enabled=False))
    assert status(await run(check_id)) == "disabled"


@pytest.mark.asyncio
async def test_runtime_status(monkeypatch):
    fake_settings(monkeypatch, app_runtime=SimpleNamespace(enabled=True))

    async def down():
        return {"backend_available": False}

    async def up():
        return {"backend_available": True}

    monkeypatch.setattr(runtime, "_manager_status", down)
    assert status(await run("APP-009")) == "fail"
    monkeypatch.setattr(runtime, "_manager_status", up)
    assert await run("APP-009") is None


@pytest.mark.asyncio
async def test_runtime_layer_without_nodes(monkeypatch):
    conf = SimpleNamespace(
        enabled=True, manager_hmac_secret="a", proxy_hmac_secret="b", obo_secret="same", runtime_control_secret="c",
        runtime_service_keys="k", runtime_node_max_age_seconds=60,
    )  # fmt: skip
    fake_settings(monkeypatch, app_runtime=conf, jwt_secret="same")

    async def up():
        return {"backend_available": True}

    monkeypatch.setattr(runtime, "_manager_status", up)
    fake_db(monkeypatch, [])
    outcome = await run("APP-001")
    assert outcome.status == "fail" and "jwt_secret" in outcome.reason and "运行节点" in outcome.reason


@pytest.mark.asyncio
@pytest.mark.parametrize("capabilities", [None, {}, {"execution_trust_model": "trusted-code"}])
async def test_runtime_layer_uses_execution_capability_without_host_proofs(monkeypatch, capabilities):
    from datetime import datetime

    conf = SimpleNamespace(
        enabled=True, manager_hmac_secret="a", proxy_hmac_secret="b", obo_secret="obo", runtime_control_secret="c",
        runtime_service_keys="k", runtime_node_max_age_seconds=60,
    )  # fmt: skip
    fake_settings(monkeypatch, app_runtime=conf, jwt_secret="jwt")

    async def up():
        return {"backend_available": True}

    monkeypatch.setattr(runtime, "_manager_status", up)
    fake_db(
        monkeypatch,
        [
            SimpleNamespace(
                id="node",
                status="ready",
                heartbeat_at=datetime.utcnow(),
                executor_kind="docker",
                capabilities=capabilities,
            )
        ],
    )
    result = await run("APP-001")
    if capabilities and capabilities.get("execution_trust_model") == "trusted-code":
        assert result is None
    else:
        assert result.status == "fail" and "配套" in result.reason


@pytest.mark.asyncio
async def test_publish_approval_scenario(monkeypatch):
    from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository as Repo

    fake_settings(monkeypatch, app_runtime=SimpleNamespace(enabled=True))

    async def tenants():
        return [1]

    monkeypatch.setattr(runtime, "active_tenant_ids", tenants)

    async def no_scenario(tenant_id, code):
        return None

    monkeypatch.setattr(Repo, "get_scenario_by_code", staticmethod(no_scenario))
    assert status(await run("APP-010")) == "fail"

    async def scenario(tenant_id, code):
        return SimpleNamespace(id=3, enabled=True)

    async def has(repo, tenant_id, scenario_id):
        return True

    monkeypatch.setattr(Repo, "get_scenario_by_code", staticmethod(scenario))
    monkeypatch.setattr(runtime, "_has_approver", has)
    assert await run("APP-010") is None


@pytest.mark.asyncio
async def test_hosted_apps_none_online(monkeypatch):
    fake_settings(monkeypatch, app_runtime=SimpleNamespace(enabled=True))
    fake_db(monkeypatch, [])
    assert status(await run("APP-032")) == "pass"


# ---- assistant / workflow ------------------------------------------------------


@pytest.mark.asyncio
async def test_smokes_need_the_bot():
    assert status(await run("APP-013", Ctx(bot=None))) == "fail"
    assert status(await run("APP-015", Ctx(bot=None))) == "fail"


def _patch_assistant(monkeypatch, model_name="m1", status_value=2, answer="现在是 10 点"):
    from bisheng.api.services.assistant import AssistantService
    from bisheng.database.models.assistant import AssistantDao

    calls = []

    async def create(request, user, assistant):
        calls.append(("create", assistant.name))
        return SimpleNamespace(id="a1", model_name=model_name)

    async def record(*args, **kwargs):
        calls.append(("call", args[-1] if args else None))
        return True

    async def get_one(assistant_id):
        return SimpleNamespace(status=status_value)

    async def time_tool():
        return SimpleNamespace(id=5)

    async def ask(*args):
        return answer

    monkeypatch.setattr(AssistantService, "create_assistant", create)
    monkeypatch.setattr(AssistantService, "update_tool_list", record)
    monkeypatch.setattr(AssistantService, "update_status", record)
    monkeypatch.setattr(AssistantDao, "aget_one_assistant", get_one)
    monkeypatch.setattr(apps, "_time_tool", time_tool)
    monkeypatch.setattr(apps, "_ask_assistant", ask)
    return calls


@pytest.mark.asyncio
async def test_assistant_chat(monkeypatch):
    _patch_assistant(monkeypatch)
    ctx = Ctx()
    assert await run("APP-013", ctx) is None
    assert [c[:2] for c in ctx.cleanups] == [("assistant", "a1")]
    assert common._STATE[1]["assistant_id"] == "a1"

    _patch_assistant(monkeypatch, model_name="")
    outcome = await run("APP-013", Ctx())
    assert outcome.status == "fail" and outcome.failed_step == "创建助手"

    _patch_assistant(monkeypatch, answer="")
    assert (await run("APP-013", Ctx())).failed_step == "对话"


@pytest.mark.asyncio
async def test_assistant_knowledge_without_kb(monkeypatch):
    from bisheng.llm.domain.services import LLMService

    monkeypatch.setattr(LLMService, "get_knowledge_default_embedding", staticmethod(lambda uid: None))
    assert (await run("APP-014")).failed_step == "embedding 模型"

    embedding = SimpleNamespace(embed_query=lambda text: [0.1])
    monkeypatch.setattr(LLMService, "get_knowledge_default_embedding", staticmethod(lambda uid: embedding))

    async def no_kb(ctx):
        return None

    monkeypatch.setattr(apps, "_selfcheck_knowledge", no_kb)
    outcome = await run("APP-014")
    assert outcome.status == "pass" and "没有验证" in outcome.reason


@pytest.mark.asyncio
async def test_assistant_knowledge_edits_offline(monkeypatch):
    """The product raises AssistantNotEditError for an online assistant; the check must take it offline first."""
    from bisheng.api.services.assistant import AssistantService
    from bisheng.common.errcode.assistant import AssistantNotEditError
    from bisheng.llm.domain.services import LLMService

    embedding = SimpleNamespace(embed_query=lambda text: [0.1])
    monkeypatch.setattr(LLMService, "get_knowledge_default_embedding", staticmethod(lambda uid: embedding))

    async def kb(ctx):
        return SimpleNamespace(id=3)

    live = {"status": 2}
    calls = []

    async def update_status(request, user, assistant_id, value):
        live["status"] = value
        calls.append(("status", value))

    async def update(request, user, req):
        if live["status"] == 2:
            raise AssistantNotEditError()
        calls.append(("update", req.knowledge_list))

    async def ask(*args):
        assert live["status"] == 2
        return "文档讲了系统自检"

    monkeypatch.setattr(apps, "_selfcheck_knowledge", kb)
    monkeypatch.setattr(AssistantService, "update_status", update_status)
    monkeypatch.setattr(AssistantService, "update_assistant", update)
    monkeypatch.setattr(apps, "_ask_assistant", ask)
    common._STATE[1] = {"assistant_id": "a1", "assistant_model": "m1"}
    assert await run("APP-014") is None
    assert calls == [("status", 1), ("update", [3]), ("status", 2)]


def _patch_workflow_create(monkeypatch, model_id=11, online=2):
    from bisheng.api.services.flow import FlowService
    from bisheng.api.services.workflow import WorkFlowService
    from bisheng.database.models.flow import FlowDao
    from bisheng.llm.domain.services import LLMService

    async def llm():
        return SimpleNamespace(model_id=model_id)

    async def create(request, user, flow):
        assert flow.name.startswith("selfcheck_") and flow.data["nodes"]
        return SimpleNamespace(data=SimpleNamespace(id="w1", version_id=9))

    async def set_status(*args):
        return None

    async def get_flow(flow_id):
        return SimpleNamespace(status=online)

    monkeypatch.setattr(LLMService, "get_workflow_llm", staticmethod(llm))
    monkeypatch.setattr(FlowService, "create_workflow", create)
    monkeypatch.setattr(WorkFlowService, "update_flow_status", set_status)
    monkeypatch.setattr(FlowDao, "aget_flow_by_id", get_flow)


@pytest.mark.asyncio
async def test_workflow_publish(monkeypatch):
    _patch_workflow_create(monkeypatch, model_id=None)
    assert (await run("APP-015")).failed_step == "创建工作流"

    _patch_workflow_create(monkeypatch, online=1)
    assert (await run("APP-015")).failed_step == "上线"

    _patch_workflow_create(monkeypatch)
    ctx = Ctx()
    assert await run("APP-015", ctx) is None
    assert ctx.cleanups[0][:2] == ("workflow", "w1")
    assert common._STATE[1] == {"workflow_id": "w1", "workflow_model": 11}


def _state(**extra):
    common._STATE[1] = {"workflow_id": "w1", "workflow_model": 11, "assistant_id": "a1", "assistant_model": "m1"}
    common._STATE[1].update(extra)


def _patch_run(monkeypatch, answer):
    import bisheng.workflow.application.execution_admission as admission

    seen = {}

    async def prepare(identity, workflow_id, *args):
        return SimpleNamespace(graph={"nodes": []})

    async def run_wf(graph, workflow_id, user_id, user_input):
        if isinstance(user_input, dict):
            seen.update(user_input)
        return answer(user_input) if callable(answer) else answer

    monkeypatch.setattr(admission, "prepare_saved", prepare)
    monkeypatch.setattr(admission, "prepare_preview", prepare)
    monkeypatch.setattr(apps, "run_workflow", run_wf)
    return seen


@pytest.mark.asyncio
async def test_workflow_run(monkeypatch):
    _state()
    _patch_run(monkeypatch, "")
    assert (await run("APP-016")).failed_step == "运行工作流"
    _patch_run(monkeypatch, "自检通过")
    assert await run("APP-016") is None


@pytest.mark.asyncio
async def test_input_file_extract(monkeypatch):
    _state()

    async def upload(ctx, text):
        return "http://minio/" + text.split()[-1].rstrip("。")

    monkeypatch.setattr(apps, "_upload_txt", upload)
    seen = _patch_run(monkeypatch, lambda user_input: user_input["dialog_files_content"][0].rsplit("/", 1)[-1])
    assert await run("APP-018") is None
    assert seen["dialog_files_content"][0].startswith("http://minio/SC")
    _patch_run(monkeypatch, "不知道")
    assert (await run("APP-018")).failed_step == "读取文件"


@pytest.mark.asyncio
async def test_input_file_temp_knowledge(monkeypatch):
    from bisheng.llm.domain.services import LLMService

    _state()
    monkeypatch.setattr(LLMService, "get_knowledge_default_embedding", staticmethod(lambda uid: object()))

    async def upload(ctx, text):
        return "http://minio/" + text.split()[-1].rstrip("。")

    monkeypatch.setattr(apps, "_upload_txt", upload)
    # The form schema the input node sends: its file field renamed to file_<random>.
    schema = {"value": [{"key": "question", "type": "text"}, {"key": "file_1a2b3c4d", "type": "file"}]}

    def answer(fill_form):
        user_input = fill_form(schema)
        assert user_input["question"]
        return user_input["file_1a2b3c4d"][0].rsplit("/", 1)[-1]

    _patch_run(monkeypatch, answer)
    ctx = Ctx()
    assert await run("APP-019", ctx) is None
    kind, _, retained = ctx.cleanups[0]
    assert kind == "temp_vectors" and await retained() == apps.TEMP_VECTORS_RETAINED


def test_temp_kb_graph_exposes_the_ingested_file_to_the_rag_node(monkeypatch):
    """Run the real input node of the APP-019 graph: the variable the rag node reads must hold the file metadata.

    The dialog input never exposes dialog_files, so a dialog graph left the rag node with no file to search.
    """
    from unittest.mock import MagicMock

    from bisheng.workflow.callback.base_callback import BaseCallback
    from bisheng.workflow.common.node import BaseNodeData
    from bisheng.workflow.graph.graph_state import GraphState
    from bisheng.workflow.nodes.input.input import InputNode

    graph = graphs.temp_kb_graph(1)
    data = next(n["data"] for n in graph["nodes"] if n["data"]["type"] == "input")
    rag = next(n["data"] for n in graph["nodes"] if n["data"]["type"] == "rag")
    params = {p["key"]: p.get("value") for group in rag["group_params"] for p in group["params"]}
    node = InputNode(
        node_data=BaseNodeData(**data),
        workflow_id="wf",
        user_id=1,
        graph_state=GraphState(),
        target_edges=[],
        max_steps=10,
        callback=BaseCallback(),
    )
    node.graph_state = MagicMock()
    meta = [{"document_id": "d1"}]
    monkeypatch.setattr(
        node, "parse_upload_file", lambda key, info, value: {info["key"]: meta, info["file_path"]: value}
    )
    file_key = next(k for k in node.node_params if k.startswith("file_"))
    node.handle_input({graphs.FORM_QUESTION: "口令?", file_key: ["http://minio/x.txt"]})
    result = node._run("run-1")
    [kb] = params["knowledge"]["value"]
    assert result[kb["key"].split(".", 1)[1]] == meta
    assert result[params["user_question"][0].split(".", 1)[1]] == "口令?"


def _patch_run_once(monkeypatch, result):
    from bisheng.api.services.workflow import WorkFlowService

    seen = []

    async def run_once(user, node_input, node_data, workflow_id):
        seen.append(node_data)
        return result

    monkeypatch.setattr(WorkFlowService, "run_once", run_once)
    return seen


@pytest.mark.asyncio
async def test_llm_node_debug(monkeypatch):
    _state()
    _patch_run_once(monkeypatch, [[{"key": "output", "value": "", "type": "variable"}]])
    assert status(await run("APP-017")) == "fail"
    seen = _patch_run_once(monkeypatch, [[{"key": "output", "value": "自检通过", "type": "variable"}]])
    assert await run("APP-017") is None
    assert seen[0]["data"]["type"] == "llm"


@pytest.mark.asyncio
async def test_knowledge_retrieval_node(monkeypatch):
    _state()

    async def no_kb(ctx):
        return None

    monkeypatch.setattr(apps, "_selfcheck_knowledge", no_kb)
    assert (await run("APP-020")).failed_step == "准备知识库"

    async def kb(ctx):
        return SimpleNamespace(id=3, name="selfcheck_kb", type=3)

    monkeypatch.setattr(apps, "_selfcheck_knowledge", kb)
    _patch_run_once(monkeypatch, [[{"key": "rag_1.retrieved_result", "value": "", "type": "variable"}]])
    assert (await run("APP-020")).failed_step == "检索"
    seen = _patch_run_once(monkeypatch, [[{"key": "rag_1.retrieved_result", "value": "片段", "type": "variable"}]])
    assert await run("APP-020") is None
    knowledge = next(p for g in seen[0]["data"]["group_params"] for p in g["params"] if p["key"] == "knowledge")
    assert knowledge["value"]["type"] == "space"


@pytest.mark.asyncio
async def test_agent_tool_call(monkeypatch):
    _state()

    async def time_tool():
        return SimpleNamespace(id=5)

    monkeypatch.setattr(apps, "_time_tool", time_tool)
    _patch_run_once(monkeypatch, [[{"key": "output", "value": "10 点", "type": "variable"}]])
    outcome = await run("APP-021")
    assert outcome.status == "fail" and "工具" in outcome.reason
    _patch_run_once(monkeypatch, [[{"key": "get_current_time", "value": "10:00", "type": "tool"}]])
    assert await run("APP-021") is None


@pytest.mark.asyncio
async def test_templates_seeded(monkeypatch):
    from bisheng.app_template.domain.services.template_service import TemplateService

    monkeypatch.setattr(apps, "seed_json", lambda name: [{"flow_type": 10}, {"flow_type": 10}, {"flow_type": 1}])

    async def two(**kwargs):
        return [1, 2]

    async def one(**kwargs):
        return [1]

    monkeypatch.setattr(TemplateService, "read", staticmethod(one))
    assert status(await run("APP-022")) == "fail"
    monkeypatch.setattr(TemplateService, "read", staticmethod(two))
    assert await run("APP-022") is None


@pytest.mark.asyncio
async def test_online_apps_listed(monkeypatch):
    from bisheng.api.services.workflow import WorkFlowService

    _state()

    def listing(ids):
        async def cursor(*args, **kwargs):
            return SimpleNamespace(data=[{"id": i} for i in ids])

        return cursor

    monkeypatch.setattr(WorkFlowService, "get_online_flows_cursor", listing(["w1"]))
    outcome = await run("APP-023")
    assert outcome.status == "fail" and "助手" in outcome.reason
    monkeypatch.setattr(WorkFlowService, "get_online_flows_cursor", listing(["w1", "a1"]))
    assert await run("APP-023") is None


@pytest.mark.asyncio
async def test_share_link(monkeypatch):
    from bisheng.share_link.domain.services import share_link_service

    _state()
    fake_db(monkeypatch)

    class Service:
        def __init__(self, share_link_repository):
            pass

        async def generate_share_link(self, req, user):
            assert req.resource_id == "w1"
            return SimpleNamespace(id="l1", share_token="tok")

        async def get_share_link_by_token(self, token):
            return SimpleNamespace(resource_id="w1")

    monkeypatch.setattr(share_link_service, "ShareLinkService", Service)
    ctx = Ctx()
    assert await run("APP-025", ctx) is None
    assert ctx.cleanups[0][:2] == ("share_link", "tok")


@pytest.mark.asyncio
async def test_guest_link_disabled(monkeypatch):
    async def guest_off(key):
        return {"enable_guest_access": False}

    fake_settings(monkeypatch, aget_from_db=guest_off)
    assert status(await run("APP-029")) == "disabled"


@pytest.mark.asyncio
async def test_guest_link_chat(monkeypatch):
    import bisheng.public_endpoints.domain.services.guest_link as guest_link
    import bisheng.public_endpoints.domain.services.guest_policy as guest_policy

    _state()

    async def guest_on(key):
        return {"enable_guest_access": True}

    async def patch(*args):
        return {}

    @asynccontextmanager
    async def public(kind, resource_id):
        yield SimpleNamespace(operator="guest")

    async def ask(assistant_id, model, question, operator):
        assert operator == "guest"
        return "你好"

    fake_settings(monkeypatch, aget_from_db=guest_on)
    monkeypatch.setattr(guest_link, "patch_guest_link_settings", patch)
    monkeypatch.setattr(guest_policy, "public_execution", public)
    monkeypatch.setattr(apps, "_ask_assistant", ask)
    ctx = Ctx()
    assert await run("APP-029", ctx) is None
    assert ctx.cleanups[0][:2] == ("guest_link", "a1")


# ---- workflow runner and sweeper ------------------------------------------------


@pytest.mark.asyncio
async def test_run_workflow_answers_input_then_collects_output(monkeypatch):
    import bisheng.worker.workflow.redis_callback as redis_callback
    import bisheng.worker.workflow.tasks as tasks

    rounds = [
        ([SimpleNamespace(category="input", type="", message={"node_id": "input_1"})], "INPUT"),
        ([SimpleNamespace(category="output_msg", type="", message={"msg": "自检通过"})], "SUCCESS"),
    ]
    log = []

    class Callback:
        def __init__(self, *args):
            pass

        async def async_set_workflow_data(self, graph):
            log.append("data")

        async def async_set_workflow_status(self, value):
            log.append(("status", value))

        async def get_response_until_break(self):
            for event in rounds[0][0]:
                yield event

        async def async_get_workflow_status(self):
            return {"status": rounds.pop(0)[1]}

        async def async_set_user_input(self, data):
            log.append(("input", data))

        async def async_set_workflow_stop(self):
            log.append("stop")

    async def node(hash_key):
        return "q"

    task = SimpleNamespace(apply_async=lambda args, queue: log.append("task"))
    monkeypatch.setattr(redis_callback, "RedisCallback", Callback)
    monkeypatch.setattr(tasks, "execute_workflow", task)
    monkeypatch.setattr(tasks, "continue_workflow", task)
    monkeypatch.setattr(tasks.workflow_stateful_worker, "find_task_node", node)
    answer = await apps.run_workflow({}, "w1", 7, {"user_input": "hi"})
    assert answer == "自检通过"
    assert ("input", {"input_1": {"user_input": "hi"}}) in log and log[-1] == "stop"


@pytest.mark.asyncio
async def test_sweeper_without_bot(monkeypatch):
    async def none():
        return None

    monkeypatch.setattr(apps, "bot_payload", none)
    assert await apps._sweep_apps() == []


def test_sweeper_registered():
    from bisheng.selfcheck.domain.services.cleanup import Cleanup

    assert Cleanup._sweepers["app"] is apps._sweep_apps


def test_outcome_text_avoids_internal_terms():
    source = "".join(Path(m.__file__).read_text(encoding="utf-8") for m in (apps, tools, runtime, common))
    for word in ("探针", "冒烟"):
        assert word not in source


@pytest.mark.asyncio
async def test_mcp_user_mode_only_probes_public_metadata(monkeypatch):
    """F029 AC-02/23/30: self-check has no authority to borrow personal credentials."""
    from unittest.mock import AsyncMock, Mock

    from bisheng.common.errcode.tool import McpOAuthError
    from bisheng.mcp_manage import oauth
    from bisheng.mcp_manage.manager import ClientManager
    from bisheng.tool.domain.const import ToolPresetType

    url = "https://tickets.example/mcp"
    profile = SimpleNamespace(
        issuer="https://auth.example",
        authorization_endpoint="https://auth.example/authorize",
        token_endpoint="https://auth.example/token",
        identity_endpoint="https://tickets.example/me",
        revocation_endpoint=None,
    )
    trusted = Mock(return_value=profile)
    discover = AsyncMock()
    static = AsyncMock()
    monkeypatch.setattr(oauth, "trusted_profile", trusted)
    monkeypatch.setattr(oauth, "discover", discover)
    monkeypatch.setattr(ClientManager, "connect_mcp_from_json", static)
    row = SimpleNamespace(
        id=2,
        name="Tickets",
        tenant_id=2,
        is_preset=ToolPresetType.MCP.value,
        openapi_schema=json.dumps(
            {
                "auth_mode": "user_oauth",
                "version_id": "abc",
                "mcpServers": {"a": {"url": url, "type": "streamable_user_oauth"}},
            }
        ),
    )
    fake_db(monkeypatch, [row])
    result = await run("APP-028")
    assert result.status == "pass" and "元数据" in result.reason
    discover.assert_awaited_once_with(profile)
    trusted.assert_called_once_with(2, url)
    trusted.side_effect = McpOAuthError("unavailable")
    fake_db(monkeypatch, [row])
    assert (await run("APP-028")).status == "fail"
    static.assert_not_awaited()


@pytest.mark.parametrize("name", ["image_generation", "dalle_image_generator"])
@pytest.mark.asyncio
async def test_image_smoke_is_text_only(monkeypatch, name):
    """F028 AC-01/03/05: both presets use a synthetic prompt, never a user's attachment."""
    from importlib import import_module
    from unittest.mock import Mock

    from bisheng.tool.domain.services.executor import ToolExecutor

    fake_preset(monkeypatch, {name: {}})
    config = {"openai_api_base": "https://image.example", "openai_api_key": "unused", "model": "test"}
    monkeypatch.setattr(ToolExecutor, "parse_preset_tool_params", staticmethod(lambda *_: config))
    monkeypatch.setattr("bisheng.core.storage.minio.minio_manager.get_minio_storage_sync", Mock())
    invoke = Mock(return_value="image")
    monkeypatch.setattr(
        import_module("bisheng_langchain.gpts.load_tools"), "load_tools", lambda _: [SimpleNamespace(invoke=invoke)]
    )
    result = await run("APP-007")
    assert result.status == "pass" and "E2E-071" in result.reason
    invoke.assert_called_once_with({"query": "一个红色的圆形，白色背景"})
