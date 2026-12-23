"""F006 T308: deep-research wiring of the run plan (decisions 20, 22; AC-35, AC-40, AC-42, AC-43).

- a tool that fails to initialise becomes a failed step and the task goes on;
- ``keep_loaded`` follows ``_UnifiedRun.relay``; a resume and a relay read the
  first run's plan snapshot;
- a checkpoint parked on ask_user by a graph WITHOUT the new middleware resumes
  on a graph WITH it (pitfall 37: ``before_agent`` adds a node).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command, interrupt

from bisheng.linsight.domain import task_exec as task_exec_mod
from bisheng.linsight.domain.services import tool_assembly
from bisheng.linsight.domain.services.deferred_tools_middleware import (
    LOADED_KEY,
    DeferredToolPool,
    DeferredToolsMiddleware,
)
from bisheng.linsight.domain.services.tool_assembly import RunToolPlan, ToolAssembly
from bisheng.linsight.domain.services.tool_error_middleware import ToolErrorToMessageMiddleware
from bisheng.linsight.domain.task_exec import LinsightWorkflowTask


def _task(**attrs):
    task = LinsightWorkflowTask.__new__(LinsightWorkflowTask)
    task.file_dir = "/fd"
    task._state_manager = SimpleNamespace(add_execution_task_step=AsyncMock(), push_message=AsyncMock())
    task._emit_unified_steps = AsyncMock()
    for name, value in attrs.items():
        setattr(task, name, value)
    return task


def _session(**extra):
    return SimpleNamespace(
        **{"id": "SV-1", "session_id": "chat-1", "user_id": 7, "tenant_id": 1, "tools": [], "api_meta": None, "data_source_id": None, **extra}
    )


async def test_a_tool_that_fails_to_initialise_becomes_a_step_and_the_rest_binds(monkeypatch):
    bound = SimpleNamespace(name="weather")
    assembly = ToolAssembly(
        tools=[bound],
        failures=[{"tool_key": "crm", "error": "Tool initialization failed."}],
        deferred="pool",
    )
    task = _task(
        _sync_workspace_originals=AsyncMock(),
        _assemble_run_tools=AsyncMock(return_value=assembly),
        _retarget_code_interpreter=lambda tools, session: None,
        _attach_file_events=lambda tools, session: None,
        _memory_round=lambda: SimpleNamespace(tools=lambda: []),
    )
    tools = await task._generate_tools(_session())
    assert tools == [bound]
    assert task._deferred_pool == "pool"
    step = task._state_manager.add_execution_task_step.await_args.kwargs["step"]
    assert step.name == "crm" and step.status == "end" and step.step_type == "tool"
    assert step.extra_info == {"tool_init_failed": {"tool_key": "crm", "error": "Tool initialization failed."}}
    task._emit_unified_steps.assert_awaited_once()


@pytest.fixture
def planning(monkeypatch):
    seen: dict = {}

    async def plan(login_user, **kwargs):
        seen.update(kwargs)
        return RunToolPlan()

    async def assemble(request):
        seen["request"] = request
        return ToolAssembly()

    async def prior(checkpointer, thread_id):
        seen["thread"] = thread_id
        return {"pinned": [9]}

    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.linsight.domain.services import checkpointer, deferred_tools_middleware

    monkeypatch.setattr(tool_assembly, "plan_run_tools", plan)
    monkeypatch.setattr(tool_assembly, "assemble_tools", assemble)
    monkeypatch.setattr(deferred_tools_middleware, "read_prior_plan", prior)
    monkeypatch.setattr(checkpointer, "make_checkpointer", lambda: object())
    monkeypatch.setattr(UserPayload, "init_login_user", AsyncMock(return_value=SimpleNamespace(user_id=7)))
    monkeypatch.setattr(LinsightWorkflowTask, "_thread_id", staticmethod(lambda session: "chat-1"))
    return seen


@pytest.mark.parametrize(
    "unified,keep_plan,expect_prior",
    [
        (None, False, None),  # a new task
        (SimpleNamespace(relay=False), False, None),  # continue: another send
        (SimpleNamespace(relay=True), False, {"pinned": [9]}),  # relay
        (SimpleNamespace(relay=False), True, {"pinned": [9]}),  # ask_user resume
    ],
)
async def test_the_three_entries_plan_with_or_without_the_first_snapshot(planning, unified, keep_plan, expect_prior):
    task = _task(_unified=unified)
    await task._assemble_run_tools(_session(data_source_id="s1"), keep_plan=keep_plan)
    assert planning["prior_plan"] == expect_prior
    assert planning["channel"] == "workbench"
    request = planning["request"]
    assert request.file_dir == "/fd" and request.session_version_id == "SV-1"
    assert request.app_type.value == "linsight"
    assert (request.data_source_id, request.tenant_id, request.app_id) == ("s1", 1, "chat-1")


async def test_an_open_api_task_has_no_pools_and_reads_no_snapshot(planning):
    task = _task(_unified=SimpleNamespace(relay=True))
    await task._assemble_run_tools(_session(api_meta={"channel": "open_api_v2"}), keep_plan=True)
    assert planning["channel"] == "open_api" and planning["prior_plan"] is None


@pytest.mark.parametrize("relay", [False, True])
async def test_keep_loaded_follows_the_relay_flag(monkeypatch, relay):
    captured: dict = {}

    async def factory(**kwargs):
        captured.update(kwargs)
        return "agent"

    monkeypatch.setattr(task_exec_mod, "create_linsight_agent", factory)
    monkeypatch.setattr(task_exec_mod, "get_minio_storage", AsyncMock())
    from bisheng.workstation.domain.services import custom_system_prompt

    monkeypatch.setattr(custom_system_prompt, "custom_system_prompt", AsyncMock(return_value=None))
    task = _task(
        _unified=SimpleNamespace(relay=relay, bind_citation_scope=lambda scope: None),
        _deferred_pool="pool",
        _run_citation_scope=AsyncMock(),
        _workspace_backend=lambda *a, **k: SimpleNamespace(),
        _provision_session_skills=AsyncMock(return_value=SimpleNamespace(failed=[], copied=[])),
        _turn_budget={},
        _context_window={},
        _model_facts={},
        _memory_round=lambda: SimpleNamespace(prompt=lambda: None),
        _inbox_middleware=lambda: None,
    )
    assert await task._create_agent(_session(), []) == "agent"
    assert captured["deferred"] == "pool" and captured["keep_loaded"] is relay


async def test_a_failed_knowledge_tool_is_a_step_not_a_failed_task(monkeypatch):
    task = _task(_resolve_user_knowledge_bases=AsyncMock(side_effect=RuntimeError("es down")))
    assert await task._build_task_knowledge_tool(_session()) == []
    step = task._state_manager.add_execution_task_step.await_args.kwargs["step"]
    assert step.extra_info["tool_init_failed"]["tool_key"] == "search_knowledge_bases"


class _Fake(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@tool
def ask_user(question: str) -> str:
    """Asks the user."""
    return "answer=" + str(interrupt(question))


async def test_a_task_parked_by_the_old_graph_resumes_on_the_new_graph():
    saver = InMemorySaver()
    config = {"configurable": {"thread_id": "t"}}
    old = create_agent(
        _Fake(
            messages=iter(
                [AIMessage(content="", tool_calls=[{"name": "ask_user", "args": {"question": "?"}, "id": "a"}])]
            )
        ),
        tools=[ask_user],
        checkpointer=saver,
    )
    parked = await old.ainvoke({"messages": [("user", "hi")]}, config=config)
    assert "__interrupt__" in parked

    pool = DeferredToolPool(snapshot={"pinned": []}, init_tool=AsyncMock())
    new = create_agent(
        _Fake(messages=iter([AIMessage(content="final")])),
        tools=[ask_user],
        middleware=[DeferredToolsMiddleware(pool), ToolErrorToMessageMiddleware()],
        checkpointer=saver,
    )
    out = await new.ainvoke(Command(resume="yes"), config=config)
    assert [m.content for m in out["messages"] if isinstance(m, ToolMessage)] == ["answer=yes"]
    assert out["messages"][-1].content == "final"
    state = await new.aget_state(config)
    assert state.values.get(LOADED_KEY) in (None, [])
