"""F029 AC-18/29. A new graph and a new worker must never replay prior effects."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from bisheng.tool.domain.services.mcp_turn import McpPause, McpTurn, turn_scope
from bisheng.workflow.common.workflow import WorkflowStatus
from bisheng.workflow.graph import mcp_resume
from bisheng.workflow.graph.graph_engine import GraphEngine, TempState
from bisheng.workflow.graph.graph_state import GraphState
from bisheng.workflow.nodes.base import BaseNode


class WaitingNode(BaseNode):
    def __init__(self, name, state, effects):
        self.id = self.name = name
        self.effects = effects
        self.graph_state = state
        self.type = "tool"
        self.stop_flag = False
        self.current_step = 0
        self.max_steps = 4
        self.callback_manager = Mock()
        self.other_node_variable = {}

    def _run(self, uid):
        self.effects.append(self.id)
        if self.id.startswith("wait"):
            raise McpPause(self.id)
        return {"output": self.id + "-result"}

    def parse_log(self, *args):
        return []


def build(effects, parallel):
    engine = GraphEngine.__new__(GraphEngine)
    engine.graph_state = GraphState()
    engine.reason = ""
    engine.graph_config = {"configurable": {"thread_id": "1"}}
    graph = StateGraph(TempState)
    middle = ["wait1", "sibling"] + (["wait2"] if parallel else [])
    engine.nodes_map = {}
    for name in ["generate", "after", *middle]:
        node = WaitingNode(name, engine.graph_state, effects)
        engine.nodes_map[name] = node
        graph.add_node(name, node.run)
    graph.add_edge(START, "generate")
    for name in middle:
        graph.add_edge("generate", name)
    graph.add_edge(middle, "after")
    graph.add_edge("after", END)
    engine.graph = graph.compile(checkpointer=MemorySaver())
    return engine


@pytest.mark.parametrize("parallel", [False, True])
def test_resume_restores_parallel_writes_and_completed_nodes(parallel):
    effects = []
    first = build(effects, parallel)
    with turn_scope(McpTurn({}, "chat", "turn", False, "run")):
        first._run({"flag": True})
    assert first.status == WorkflowStatus.INPUT.value
    assert "after" not in effects
    payload = json.loads(json.dumps(mcp_resume.dump_graph(first)))
    assert "generate-result" in json.dumps(payload)
    second = build(effects, parallel)
    answers = {"wait1": "A-102"}
    if parallel:
        answers["wait2"] = "B-208"
    mcp_resume.restore_graph(second, payload, answers)
    assert second.status == WorkflowStatus.SUCCESS.value
    assert second.graph_state.get_variable("generate", "output") == "generate-result"
    assert second.graph_state.get_variable("wait1", "output") == "A-102"
    if parallel:
        assert second.graph_state.get_variable("wait2", "output") == "B-208"
    assert effects[-1] == "after"
    assert all(effects.count(name) == 1 for name in second.nodes_map)
    assert all(node.current_step == 1 for node in second.nodes_map.values())


def test_stale_graph_or_missing_result_cannot_resume():
    effects = []
    e = build(effects, False)
    with turn_scope(McpTurn({}, "chat", "turn", False, "run")):
        e._run({"flag": True})
    payload = mcp_resume.dump_graph(e)
    for other, values in [(False, {}), (True, {"wait1": "A-102"})]:
        with pytest.raises(ValueError):
            mcp_resume.restore_graph(build(effects, other), payload, values)
    assert "after" not in effects


def test_real_nested_agent_tool_interrupt_propagates():
    """AC-18: personal tools pause a nested LangGraph assistant without tool-error fallback."""
    from langchain.agents import create_agent
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from langchain_core.tools import tool

    from bisheng.linsight.domain.services.assistant_tool_calls import AssistantToolCallMiddleware
    from bisheng.utils.async_utils import run_async_safe

    @tool
    async def ticket():
        """Read a ticket."""
        raise McpPause("request")

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, *args, **kwargs):
            return self

    model = Model(responses=[AIMessage(content="", tool_calls=[{"name": "ticket", "id": "one", "args": {}}])])
    graph = create_agent(model, tools=[ticket], middleware=[AssistantToolCallMiddleware()])
    with pytest.raises(McpPause):
        run_async_safe(graph.ainvoke({"messages": [("user", "find my ticket")]}))


def test_batch_agent_restores_previous_outputs_without_replay():
    """AC-18: preserve previous batch files, then execute only remaining batch entries."""
    from bisheng.workflow.nodes.agent.agent import AgentNode

    node = AgentNode.__new__(AgentNode)
    node._tab = "batch"
    node._system_variables = []
    node._system_prompt = Mock()
    node._init_agent = Mock()
    node._output_user = False
    node.id = "assistant"
    node.node_params = {
        "batch_variable": ["a", "b", "c"],
        "output": [{"key": name} for name in ("one", "two", "three")],
    }
    node.get_other_node_variable = lambda name: name
    node._run_once = Mock(side_effect=[("before", "", []), McpPause("call"), ("after", "", [])])
    with pytest.raises(McpPause) as err:
        node._run("exec")
    resumed = node.resume_mcp_result("A-102", {"execution": "exec", "partial": err.value.partial})
    assert [resumed[key] for key in ("one", "two", "three")] == ["before", "A-102", "after"]
    assert node._run_once.call_count == 3


def test_encrypted_checkpoint_restart_and_stale_guard(monkeypatch):
    """AC-18/29/30: no live object, no plaintext, second worker only claims once."""
    import fakeredis

    from bisheng.core.context.tenant import tenant_execution_scope
    from bisheng.database.models.flow import FlowDao
    from bisheng.worker import _asyncio_utils
    from bisheng.worker.workflow.redis_callback import RedisCallback
    from bisheng.workflow.graph import workflow

    effects = []
    first = build(effects, False)
    turn = McpTurn({"session_id": "session-reference"}, "chat", "turn", False, "run")
    with turn_scope(turn):
        first._run({"flag": True})
    first.workflow_data = {}
    first.max_steps = 4
    first.workflow_name = "flow"
    first.graph_state._file_outputs = {"generate.result_images": ("digest", "prefix")}
    db = fakeredis.FakeRedis()
    cb = RedisCallback.__new__(RedisCallback)
    cb.unique_id = "run"
    cb.workflow_id = "flow"
    cb.redis_client = SimpleNamespace(connection=db)
    cb.set_workflow_status = Mock()
    cb.get_workflow_stop = Mock(return_value=False)
    cb.get_workflow_status = Mock()
    w = SimpleNamespace(
        graph_engine=first,
        mcp_turn=turn,
        mcp_version="v",
        current_time=1,
        workflow_id="flow",
        user_id=7,
        tenant_id=1,
        flow_user_id=10,
        timeout=30,
    )
    monkeypatch.setattr(FlowDao, "get_flow_by_id", Mock(return_value=SimpleNamespace(update_time="v")))
    monkeypatch.setattr(_asyncio_utils, "run_async_task", lambda _: {"wait1": "employee result"})
    restored = SimpleNamespace(graph_engine=build(effects, False))
    monkeypatch.setattr(workflow, "Workflow", Mock(return_value=restored))
    with tenant_execution_scope(1):
        mcp_resume.save_checkpoint(cb, w)
        status, reason = cb.set_workflow_status.call_args.args
        cb.get_workflow_status.return_value = {"status": status, "reason": reason}
        batch = reason.removeprefix("mcp:")
        raw = db.get(mcp_resume._key(batch))
        assert raw and b"session-reference" not in raw and b"generate-result" not in raw
        with pytest.raises(mcp_resume.McpOAuthError):
            mcp_resume._unpack(raw, batch, "other", "run")
        assert mcp_resume.recover(cb, batch) is restored
        assert mcp_resume.recover(cb, batch) is None
    state = restored.graph_engine.graph_state
    assert state.get_variable("wait1", "output") == "employee result"
    assert state._file_outputs == first.graph_state._file_outputs
    assert effects.count("generate") == effects.count("after") == 1
