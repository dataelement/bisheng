"""The three tools: what the model reads, and where they are mounted (T013)."""

import csv
import io
from types import SimpleNamespace

import pytest

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.data_source.domain.services.data_query_service import DataQueryService
from bisheng.data_source.domain.services.tools import DATA_SOURCE_TOOL_NAMES, build_data_source_tools
from bisheng.data_source.infrastructure.connectors import QueryResult
from bisheng.linsight.domain.services import agent_factory, tool_assembly
from bisheng.linsight.domain.services.binary_content_guard import CODE_INTERPRETER_TOOL
from test.data_source.test_query_service import fake, scope  # noqa: F401


def tools_of(fake, query_scope):  # noqa: F811
    tools = build_data_source_tools(query_scope, 3, DataQueryService(fake, fake))
    return {item.name: item for item in tools}


async def test_model_can_find_describe_and_query(fake):  # noqa: F811
    tools = tools_of(fake, scope())
    listed = await tools["list_data_tables"].ainvoke({})
    assert "orders" in listed and "MySQL" in listed
    assert "没有匹配的表" in await tools["list_data_tables"].ainvoke({"keyword": "nothing"})

    described = await tools["describe_data_table"].ainvoke({"table_names": ["ORDERS", "salary"]})
    assert "id | " in described and "cost" not in described and "salary：没有这张表" in described

    fake.run = lambda source, sql: QueryResult(["a", "b"], [("x,y", None), ('"', 2)], True)
    head, _, body = (await tools["query_data"].ainvoke({"sql": "select id from orders"})).partition("\n")
    assert "返回 2 行" in head and "不完整" in head
    assert list(csv.reader(io.StringIO(body))) == [["a", "b"], ["x,y", ""], ['"', "2"]]


async def test_model_learns_that_rows_are_limited(fake):  # noqa: F811
    describe = tools_of(fake, scope())["describe_data_table"]
    assert "部分数据" not in await describe.ainvoke({"table_names": ["orders"]})
    fake.rules[0].body = {
        **fake.rules[0].body,
        "all_rows": False,
        "conditions": [{"column": "id", "operator": "eq", "source": "fixed", "values": [1]}],
    }
    assert "部分数据" in await describe.ainvoke({"table_names": ["orders"]})


async def test_refusal_is_an_error_answer_not_an_exception(fake):  # noqa: F811
    tools = tools_of(fake, scope(user_id=99))
    message = await tools["query_data"].ainvoke(
        {"name": "query_data", "args": {"sql": "select id from orders"}, "id": "1", "type": "tool_call"}
    )
    assert message.status == "error" and message.content


async def test_queries_run_in_the_tenant_of_the_application(fake):  # noqa: F811
    seen = []
    original = fake.get_source

    async def spy(ident):
        seen.append(get_current_tenant_id())
        return await original(ident)

    fake.get_source = spy
    await tools_of(fake, scope())["list_data_tables"].ainvoke({})
    assert seen == [3]


# ------------------------------------------------------------------ mounting
def request(**extra):
    return tool_assembly.ToolAssemblyRequest(user_id=7, tenant_id=1, app_id="c1", **extra)


@pytest.mark.parametrize("app_type", [ApplicationTypeEnum.DAILY_CHAT, ApplicationTypeEnum.LINSIGHT])
async def test_workbench_mounts_tools_only_when_selected(app_type):
    assembly = await tool_assembly.assemble_tools(request(app_type=app_type))
    assert not DATA_SOURCE_TOOL_NAMES & {item.name for item in assembly.tools}
    assembly = await tool_assembly.assemble_tools(request(app_type=app_type, data_source_id="s1"))
    assert {item.name for item in assembly.tools} == DATA_SOURCE_TOOL_NAMES


async def test_open_api_run_gets_no_data_source():
    assembly = await tool_assembly.assemble_tools(request(data_source_id="s1", channel="open_api"))
    assert assembly.tools == []


# ------------------------------------------------------------------ prompts
def bound(*names):
    return [SimpleNamespace(name=name) for name in names]


def test_researcher_cannot_query():
    assert agent_factory._subagent_tools(bound(*DATA_SOURCE_TOOL_NAMES)) == []


def test_analyst_needs_no_executor_when_a_source_is_selected():
    spec = agent_factory._build_data_analyst_subagent(bound(*DATA_SOURCE_TOOL_NAMES, "web_search"))
    assert {item.name for item in spec["tools"]} == DATA_SOURCE_TOOL_NAMES
    assert "bisheng_code_interpreter" not in spec["system_prompt"] and "__" not in spec["system_prompt"]
    spec = agent_factory._build_data_analyst_subagent(bound(*DATA_SOURCE_TOOL_NAMES, CODE_INTERPRETER_TOOL))
    assert "bisheng_code_interpreter" in spec["system_prompt"]
    assert agent_factory._build_data_analyst_subagent(bound("web_search")) is None


def test_analyst_prompt_is_unchanged_without_a_source():
    spec = agent_factory._build_data_analyst_subagent(bound(CODE_INTERPRETER_TOOL))
    assert "SKILL.md" in spec["description"] and "query_data" not in spec["system_prompt"]


@pytest.mark.parametrize("unattended", [False, True])
def test_main_prompts_name_the_tools_only_when_bound(unattended):
    base = {"task", "read_file", "write_file", CODE_INTERPRETER_TOOL}

    def direct(names):
        return agent_factory._build_direct_system_prompt(names, unattended=unattended, has_data_analyst=True)

    def planned(selected):
        return agent_factory._build_linsight_system_prompt(
            False, has_code_interpreter=True, unattended=unattended, has_data_analyst=True, has_data_source=selected
        )

    for with_source, without in (
        (direct(base | DATA_SOURCE_TOOL_NAMES), direct(base)),
        (planned(True), planned(False)),
    ):
        assert all(name in with_source for name in DATA_SOURCE_TOOL_NAMES)
        assert "由你直接查询" in with_source and "NEED_CLARIFICATION" in with_source
        assert not any(name in without for name in DATA_SOURCE_TOOL_NAMES)
        assert "找不到连接方式时不要委派" in without


# ------------------------------------------------------------- applications
def subject(kind, ident=None):
    return SimpleNamespace(subject_type=kind, subject_id=ident, compatibility_user_id=1)


@pytest.mark.parametrize(
    "asker, expected",
    [(subject("user", 7), ("user", 7)), (subject("service_account", 5), ("service_account", None)),
     (subject("public_v3"), ("guest", None))],
)  # fmt: skip
def test_assistant_never_uses_the_compatibility_user(monkeypatch, asker, expected):
    from bisheng.api.services.assistant_agent import AssistantAgent
    from bisheng.data_source.domain.services import tools as module

    built = []
    monkeypatch.setattr(
        module, "build_data_source_tools", lambda query_scope, tenant, **_: built.append((query_scope, tenant))
    )
    agent = object.__new__(AssistantAgent)
    agent.assistant = SimpleNamespace(
        id="a1",
        name="A",
        user_id=1,
        data_source_config={"data_source_id": "s1", "identity": "creator", "table_ids": ["t"]},
    )
    agent.runtime_context = SimpleNamespace(subject=asker, source_tenant_id=3)
    agent._data_source_tools()
    ((query_scope, tenant),) = built
    assert tenant == 3 and query_scope.creator_id == 1 and query_scope.table_ids == ("t",)
    assert (query_scope.caller.asker_type, query_scope.caller.user_id) == expected

    agent.assistant.data_source_config = None
    assert agent._data_source_tools() == []


async def test_workflow_node_adds_the_tools_and_opens_no_connection_of_its_own(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import AsyncMock

    from bisheng.assistant.domain.services.runtime_service import AssistantRuntimeService
    from bisheng.chat_session.application import assistant_runtime
    from bisheng.core import database
    from bisheng.data_source.domain.services.app_binding import node_binding
    from bisheng.dsh.domain.services import vision
    from bisheng.workflow.application.assistant_skills import WorkflowAssistantSkills
    from bisheng.workflow.nodes.agent import agent as module

    built = []
    monkeypatch.setattr(module, "build_data_source_tools", lambda *args: built.append(args) or ["query"])
    monkeypatch.setattr(assistant_runtime, "workflow_runtime_subject", AsyncMock(return_value=subject("public_v3")))
    monkeypatch.setattr(
        "bisheng.assistant.domain.schemas.runtime.RunContext", lambda **values: SimpleNamespace(**values)
    )
    monkeypatch.setattr("bisheng.core.context.tenant.tenant_execution_scope", lambda _: nullcontext())
    monkeypatch.setattr(database, "get_async_db_session", lambda: nullcontext())
    monkeypatch.setattr(WorkflowAssistantSkills, "resolve", AsyncMock(return_value=[]))
    monkeypatch.setattr(vision, "read_vision", AsyncMock(return_value=SimpleNamespace(vision=False)))
    execute = AsyncMock()
    monkeypatch.setattr(AssistantRuntimeService, "execute", execute)

    node = object.__new__(module.AgentNode)
    node.id, node.workflow_id, node.workflow_name, node.tenant_id = "n1", "w1", "W", 3
    node.user_id, node.flow_user_id = 9, 1
    node.node_params, node._llm, node._runtime_system_prompt = {"model_id": "1"}, None, ""
    node.graph_state = SimpleNamespace(
        chat_id="", assistant_source_channel="", assistant_allow_public=True, assistant_context_id="",
        assistant_context_required=False, assistant_context_ids={},
    )  # fmt: skip
    node._runtime_tools = ["own"]
    node._data_source = node_binding({"open": True, "mode": "data_source", "data_source_id": "s1"})
    await node._invoke_runtime([], "output", [])
    assert execute.await_args.kwargs["tools"] == ["own", "query"]
    ((query_scope, tenant),) = built
    assert (tenant, query_scope.creator_id, query_scope.caller.asker_type) == (3, 1, "guest")
    assert query_scope.caller.user_id is None

    node._data_source = None
    await node._invoke_runtime([], "output", [])
    assert execute.await_args.kwargs["tools"] == ["own"]


# ------------------------------------------------------------------ what the chat page reads
async def test_display_hints_never_cost_the_query(fake):  # noqa: F811
    """AC-81: hints are for the page. A malformed one is dropped, and none reaches the database."""
    query = {
        item.name: item
        for item in build_data_source_tools(scope(), 3, DataQueryService(fake, fake), page_shows_result=True)
    }["query_data"]
    text = await query.ainvoke({"sql": "select id from orders", "display": ["pie"], "x_column": None})
    assert text.startswith("返回 ") and "来自数据源「" in text.partition("\n")[0]
    assert "display" in query.args


async def test_workflow_model_is_not_told_that_the_page_draws(fake):  # noqa: F811
    query = tools_of(fake, scope())["query_data"]
    assert set(query.args) == {"sql"} and "页面" not in query.description


@pytest.mark.parametrize("db_type", ["mysql", "postgresql", "oracle", "dm"])
async def test_unquoted_chinese_alias_passes_the_guard(fake, db_type):  # noqa: F811
    fake.source.db_type = db_type
    sql = "select id as 订单编号, count(*) as 订单数 from orders group by id order by 订单数 desc"
    assert "返回" in await tools_of(fake, scope())["query_data"].ainvoke({"sql": sql})
