"""F006 T307: daily mode wiring of the run plan and on-demand tools (decisions 17, 20).

AC-34 (pinned), AC-36 (search_tools in a real direct run), AC-42 (a new send
clears; a relay and a resume keep the first run's plan), AC-47 (Open API).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.linsight.domain.services import tool_assembly
from bisheng.linsight.domain.services.deferred_tools_middleware import (
    LOADED_KEY,
    PLAN_KEY,
    SEARCH_TOOLS_NAME,
    DeferredToolPool,
)
from bisheng.linsight.domain.services.tool_assembly import PinnedTool, RunToolPlan, ToolAssembly
from bisheng.linsight.domain.services.tool_search_index import PoolEntry
from bisheng.workstation.domain.services.direct_run import DirectRunContext, DirectRunner
from test.workstation.test_direct_run import CID, TENANT, USER, _call, make_env  # noqa: F401

WEATHER = PoolEntry(tool_id=31, tool_key="weather", name="天气查询", desc="查询天气", is_preset=1)


async def _init(entry):
    return StructuredTool.from_function(func=lambda x="": f"{entry.tool_key}:{x}", name=entry.tool_key, description="t")


def _pool():
    return DeferredToolPool(searchable=[WEATHER], snapshot={"pinned": [], "searchable": [31]}, init_tool=_init)


async def _state(env):
    saved = await env.checkpointer.aget_tuple({"configurable": {"thread_id": CID}})
    return saved.checkpoint["channel_values"]


async def test_a_direct_run_finds_and_calls_a_tool_and_the_next_send_clears_it(make_env):  # noqa: F811 (pytest fixture)
    env = make_env(
        [
            _call(SEARCH_TOOLS_NAME, {"query": "天气"}, "s1"),
            _call("weather", {"x": "杭州"}, "w1"),
            AIMessage(content="杭州晴"),
            AIMessage(content="第二次"),
        ]
    )

    async def assemble(ctx, file_dir):
        return ToolAssembly(tools=[], deferred=_pool())

    runner = env.make_runner(assemble=assemble)
    ctx = await env.submit("杭州天气")
    assert (await env.run(ctx, runner)).status == "finished"
    tool_results = [m for m in env.model.inputs[-1] if isinstance(m, ToolMessage)]
    assert any(m.content == "weather:杭州" for m in tool_results)
    state = await _state(env)
    assert state[LOADED_KEY] == [31]
    assert state[PLAN_KEY] == {"pinned": [], "searchable": [31]}

    ctx = await env.submit("再问一次")
    assert (await env.run(ctx, runner)).status == "finished"
    assert (await _state(env))[LOADED_KEY] == []


@pytest.fixture
def planning(monkeypatch):
    seen: dict = {}

    async def plan(login_user, **kwargs):
        seen.update(kwargs)
        return RunToolPlan(
            pinned=[PinnedTool(9, True, tool_assembly.CODE_INTERPRETER_TOOL_KEY)] if seen.get("code") else [],
            searchable=[WEATHER],
        )

    async def assemble(request):
        seen["request"] = request
        return ToolAssembly(deferred="pool" if request.channel == "workbench" else None)

    monkeypatch.setattr(tool_assembly, "plan_run_tools", plan)
    monkeypatch.setattr(tool_assembly, "assemble_tools", assemble)
    monkeypatch.setattr(UserPayload, "init_login_user", AsyncMock(return_value=SimpleNamespace(user_id=USER)))
    return seen


def _ctx(**kwargs):
    return DirectRunContext(conversation_id=CID, run_id="r", tenant_id=TENANT, user_id=USER, **kwargs)


async def test_a_new_send_plans_without_a_snapshot(planning):
    runner = DirectRunner(checkpointer=AsyncMock())
    await runner._default_assemble(_ctx(tools=[{"id": 31}]), "/fd")
    assert planning["channel"] == "workbench" and planning["prior_plan"] is None
    assert planning["tool_payloads"] == [{"id": 31}] and planning["skill_root"] == "/fd"
    runner._checkpointer.aget_tuple.assert_not_awaited()


@pytest.mark.parametrize("kind", [{"relay": True}, {"is_resume": True}])
async def test_a_relay_or_resume_reads_the_first_runs_snapshot(planning, kind):
    snapshot = {"pinned": [9], "searchable": [31], "dependency": []}
    saver = SimpleNamespace(
        aget_tuple=AsyncMock(return_value=SimpleNamespace(checkpoint={"channel_values": {PLAN_KEY: snapshot}}))
    )
    runner = DirectRunner(checkpointer=saver)
    await runner._default_assemble(_ctx(**kind), "/fd")
    assert planning["prior_plan"] == snapshot


async def test_open_api_has_no_pools_and_no_snapshot_read(planning):
    runner = DirectRunner(checkpointer=AsyncMock())
    assembly = await runner._default_assemble(_ctx(unattended=True, relay=True), "/fd")
    assert planning["channel"] == "open_api" and planning["prior_plan"] is None
    assert planning["request"].channel == "open_api"
    assert assembly.deferred is None


async def test_the_workspace_follows_a_pinned_code_interpreter(planning):
    runner = DirectRunner(checkpointer=AsyncMock())
    await runner._default_assemble(_ctx(), "/fd")
    assert planning["request"].file_dir is None
    planning["code"] = True
    await runner._default_assemble(_ctx(), "/fd")
    assert planning["request"].file_dir == "/fd"


async def test_prepare_hands_the_pool_and_keep_loaded_to_the_agent(make_env):  # noqa: F811 (pytest fixture)
    env = make_env([AIMessage(content="ok")])
    captured: dict = {}

    async def assemble(ctx, file_dir):
        return ToolAssembly(tools=[], deferred="pool")

    async def build_agent(ctx, tools, checkpointer, file_dir, deferred=None, keep_loaded=None):
        captured.update(deferred=deferred, keep_loaded=keep_loaded)
        return "agent"

    runner = env.make_runner(assemble=assemble, build_agent=build_agent)

    async def sink(event):
        return None

    for relay in (False, True):
        await runner._prepare(_ctx(relay=relay), sink)
        assert captured == {"deferred": "pool", "keep_loaded": relay}


async def test_open_api_mounts_no_skill(make_env):  # noqa: F811 (pytest fixture)
    env = make_env([AIMessage(content="ok")])
    provision = AsyncMock()
    runner = env.make_runner(provision_skills=provision)
    assert await runner._mount_skills(_ctx(unattended=True, skills=["docx"]), SimpleNamespace(), AsyncMock()) is False
    provision.assert_not_awaited()
