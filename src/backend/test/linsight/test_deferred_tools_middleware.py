"""F006 T305: DeferredToolsMiddleware (design decisions 18-20, 23; AC-36-39, 42, 43, 45, 50).

The first three tests pin the framework behaviour the middleware relies on
(design §8.3 probes): a tool added to ``request.tools`` at call time can be run
through ``awrap_tool_call``; ``awrap_tool_call`` can return ``Command(update=...)``;
the reducer of the private state key merges parallel writes.
"""

import os

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool, tool
from langgraph.checkpoint.memory import InMemorySaver

from bisheng.linsight.domain.services.deferred_tools_middleware import (
    LOAD_LIMIT,
    LOADED_KEY,
    PLAN_KEY,
    SEARCH_TOOLS_NAME,
    DeferredToolPool,
    DeferredToolsMiddleware,
    read_prior_plan,
)
from bisheng.linsight.domain.services.tool_search_index import PoolEntry


class _Fake(GenericFakeChatModel):
    """Records the tool names bound on every model call."""

    seen: list = []

    def bind_tools(self, tools, **kwargs):
        _Fake.seen.append(sorted(getattr(t, "name", None) or t.get("name") for t in tools))
        return self


@pytest.fixture(autouse=True)
def _reset_seen():
    _Fake.seen = []
    yield


def _call(name, call_id, **args):
    return {"name": name, "args": args, "id": call_id}


def _entry(tool_id, key, name=None, desc=""):
    return PoolEntry(tool_id=tool_id, tool_key=key, name=name or key, desc=desc, is_preset=1)


def _make_tool(key):
    return StructuredTool.from_function(func=lambda x="": f"{key}:{x}", name=key, description=f"tool {key}")


class _Init:
    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    async def __call__(self, entry):
        self.calls.append(entry.tool_id)
        if entry.tool_id in self.fail:
            raise RuntimeError("upstream credentials missing")
        return _make_tool(entry.tool_key)


@tool
def read_file(file_path: str) -> str:
    """Reads a file."""
    return f"content of {file_path}"


def _pool(searchable=(), dependency=(), skill_deps=None, aliases=None, init=None, snapshot=None):
    return DeferredToolPool(
        searchable=list(searchable),
        dependency=list(dependency),
        skill_dependencies=skill_deps or {},
        tool_aliases=aliases or {},
        snapshot=snapshot or {"pinned": [1], "searchable": [e.tool_id for e in searchable]},
        init_tool=init or _Init(),
    )


def _agent(messages, middleware, checkpointer=None, tools=(read_file,)):
    return create_agent(
        _Fake(messages=iter(messages)), tools=list(tools), middleware=middleware, checkpointer=checkpointer
    )


async def _run(agent, thread="t"):
    return await agent.ainvoke({"messages": [("user", "hi")]}, config={"configurable": {"thread_id": thread}})


def _tool_messages(out):
    return [m for m in out["messages"] if isinstance(m, ToolMessage)]


WEATHER = _entry(31, "weather", "天气查询", "查询城市天气")
RATE = _entry(32, "exchange_rate", "汇率换算", "货币汇率")
CRM = _entry(41, "crm_lookup_ab12cd34", "crm_lookup", "客户查询")


@pytest.mark.asyncio
async def test_search_loads_a_tool_that_the_next_model_call_binds_and_runs():
    init = _Init()
    mw = DeferredToolsMiddleware(_pool([WEATHER, RATE], init=init))
    agent = _agent(
        [
            AIMessage(content="", tool_calls=[_call(SEARCH_TOOLS_NAME, "a", query="天气")]),
            AIMessage(content="", tool_calls=[_call("weather", "b", x="杭州")]),
            AIMessage(content="done"),
        ],
        [mw],
        InMemorySaver(),
    )
    out = await _run(agent)
    results = _tool_messages(out)
    assert "weather" in results[0].content and "已加载" in results[0].content
    assert results[1].content == "weather:杭州"
    assert "weather" not in _Fake.seen[0] and "weather" in _Fake.seen[1]
    assert "exchange_rate" not in _Fake.seen[1]
    assert init.calls == [31]
    state = await agent.aget_state({"configurable": {"thread_id": "t"}})
    assert state.values[LOADED_KEY] == [31]
    assert LOADED_KEY not in out  # private: never part of the output


@pytest.mark.asyncio
async def test_two_parallel_searches_in_one_step_merge():
    mw = DeferredToolsMiddleware(_pool([WEATHER, RATE]))
    agent = _agent(
        [
            AIMessage(
                content="",
                tool_calls=[_call(SEARCH_TOOLS_NAME, "a", query="天气"), _call(SEARCH_TOOLS_NAME, "b", query="汇率")],
            ),
            AIMessage(content="done"),
        ],
        [mw],
        InMemorySaver(),
    )
    await _run(agent)
    state = await agent.aget_state({"configurable": {"thread_id": "t"}})
    assert sorted(state.values[LOADED_KEY]) == [31, 32]
    assert {"weather", "exchange_rate"} <= set(_Fake.seen[-1])


@pytest.mark.asyncio
async def test_a_pool_tool_called_by_name_is_loaded_implicitly():
    mw = DeferredToolsMiddleware(_pool([WEATHER]))
    agent = _agent(
        [
            AIMessage(content="", tool_calls=[_call("weather", "a", x="1")]),
            AIMessage(content="done"),
        ],
        [mw],
        InMemorySaver(),
    )
    out = await _run(agent)
    assert _tool_messages(out)[0].content == "weather:1"
    assert "weather" in _Fake.seen[1]


@pytest.mark.asyncio
async def test_no_match_and_no_search_tools_without_a_searchable_pool():
    mw = DeferredToolsMiddleware(_pool([WEATHER]))
    agent = _agent(
        [AIMessage(content="", tool_calls=[_call(SEARCH_TOOLS_NAME, "a", query="完全无关的东西xyz")]), AIMessage("ok")],
        [mw],
    )
    out = await _run(agent)
    assert "没有找到匹配的工具" in _tool_messages(out)[0].content
    # Only a dependency pool: no search_tools is offered (AC-38).
    assert DeferredToolsMiddleware(_pool(dependency=[CRM])).tools == []


@pytest.mark.asyncio
async def test_keep_loaded_decides_whether_a_later_run_still_has_the_tools():
    saver = InMemorySaver()
    first = DeferredToolsMiddleware(_pool([WEATHER]))
    await _run(
        _agent(
            [AIMessage(content="", tool_calls=[_call(SEARCH_TOOLS_NAME, "a", query="天气")]), AIMessage("ok")],
            [first],
            saver,
        )
    )
    # A relay on the same thread keeps them; it is a new middleware instance, as on another worker.
    _Fake.seen = []
    relay_init = _Init()
    await _run(
        _agent(
            [AIMessage("relay")], [DeferredToolsMiddleware(_pool([WEATHER], init=relay_init), keep_loaded=True)], saver
        )
    )
    assert "weather" in _Fake.seen[0]
    assert relay_init.calls == [31]  # rebuilt from the id in the state
    # The next send clears them (AC-42).
    _Fake.seen = []
    await _run(_agent([AIMessage("next")], [DeferredToolsMiddleware(_pool([WEATHER]))], saver))
    assert "weather" not in _Fake.seen[0]


@pytest.mark.asyncio
async def test_the_plan_snapshot_is_written_and_read_back():
    saver = InMemorySaver()
    snapshot = {"pinned": [1, 2], "searchable": [31], "dependency": []}
    await _run(_agent([AIMessage("ok")], [DeferredToolsMiddleware(_pool([WEATHER], snapshot=snapshot))], saver), "conv")
    assert await read_prior_plan(saver, "conv") == snapshot
    assert await read_prior_plan(saver, "other") is None
    # A relay (keep_loaded) leaves the first run's snapshot in place.
    await _run(
        _agent(
            [AIMessage("relay")],
            [DeferredToolsMiddleware(_pool([WEATHER], snapshot={"pinned": [9]}), keep_loaded=True)],
            saver,
        ),
        "conv",
    )
    assert await read_prior_plan(saver, "conv") == snapshot
    tup = await saver.aget_tuple({"configurable": {"thread_id": "conv"}})
    assert PLAN_KEY in tup.checkpoint["channel_values"]


@pytest.mark.asyncio
async def test_a_failed_tool_is_reported_and_not_retried():
    init = _Init(fail={31})
    mw = DeferredToolsMiddleware(_pool([WEATHER], init=init))
    agent = _agent(
        [
            AIMessage(content="", tool_calls=[_call(SEARCH_TOOLS_NAME, "a", query="天气")]),
            AIMessage(content="", tool_calls=[_call("weather", "b", x="1")]),
            AIMessage("ok"),
        ],
        [mw],
    )
    out = await _run(agent)
    results = _tool_messages(out)
    assert "未能加载" in results[0].content and "upstream credentials missing" in results[0].content
    assert results[1].status == "error"
    assert init.calls == [31]


@pytest.mark.asyncio
async def test_reading_a_skill_md_loads_its_dependencies():
    mw = DeferredToolsMiddleware(
        _pool(dependency=[CRM], skill_deps={"crm-report": [41]}, aliases={"crm_lookup": CRM.tool_key})
    )
    agent = _agent(
        [
            AIMessage(content="", tool_calls=[_call("read_file", "a", file_path="/skills/crm-report/SKILL.md")]),
            # The alias the SKILL.md wrote is callable too.
            AIMessage(content="", tool_calls=[_call("crm_lookup", "b", x="acme")]),
            AIMessage("ok"),
        ],
        [mw],
        InMemorySaver(),
    )
    out = await _run(agent)
    assert CRM.tool_key in _Fake.seen[1]
    assert _tool_messages(out)[1].content == f"{CRM.tool_key}:acme"


def _many(count, start=100):
    """Five tools per batch; the query ``batch<k>`` finds exactly batch k."""
    return [_entry(start + i, f"report_{i}", f"batch{i // 5} report {i}") for i in range(count)]


async def _search_n_times(mw, times, saver, thread):
    messages = [
        AIMessage(content="", tool_calls=[_call(SEARCH_TOOLS_NAME, f"s{i}", query=f"batch{i}")]) for i in range(times)
    ]
    out = await _run(_agent([*messages, AIMessage("ok")], [mw], saver), thread)
    return _tool_messages(out), await saver.aget_tuple({"configurable": {"thread_id": thread}})


@pytest.mark.asyncio
async def test_twenty_loads_is_the_limit_and_skill_dependencies_do_not_count(tmp_path):
    entries = _many(30)
    dep = _entry(500, "crm_dep", "客户依赖")
    mw = DeferredToolsMiddleware(_pool(entries, dependency=[dep], skill_deps={"s": [500]}))
    saver = InMemorySaver()
    reads = [AIMessage(content="", tool_calls=[_call("read_file", "r", file_path="skills/s/SKILL.md")])]
    searches = [
        AIMessage(content="", tool_calls=[_call(SEARCH_TOOLS_NAME, f"s{i}", query=f"batch{i}")]) for i in range(5)
    ]
    out = await _run(_agent([*reads, *searches, AIMessage("ok")], [mw], saver), "t")
    results = _tool_messages(out)
    state = (await saver.aget_tuple({"configurable": {"thread_id": "t"}})).checkpoint["channel_values"]
    loaded = state[LOADED_KEY]
    assert 500 in loaded
    assert len([i for i in loaded if i != 500]) == LOAD_LIMIT
    assert "已达上限" in results[-1].content
    # An implicit load past the limit is refused too.
    mw2 = DeferredToolsMiddleware(_pool(entries))
    out = await _run(
        _agent(
            [
                *[
                    AIMessage(content="", tool_calls=[_call(SEARCH_TOOLS_NAME, f"s{i}", query=f"batch{i}")])
                    for i in range(4)
                ],
                AIMessage(content="", tool_calls=[_call(entries[-1].tool_key, "x")]),
                AIMessage("ok"),
            ],
            [mw2],
            InMemorySaver(),
        )
    )
    assert _tool_messages(out)[-1].status == "error"
    assert "已达上限" in _tool_messages(out)[-1].content


@pytest.mark.asyncio
async def test_parallel_calls_in_one_step_do_not_pass_the_limit():
    """AC-50: parallel calls of one step see the same state, so they share one count."""
    entries = _many(40)
    searches = [_call(SEARCH_TOOLS_NAME, f"s{i}", query=f"batch{i}") for i in range(6)]
    saver = InMemorySaver()
    out = await _run(
        _agent(
            [AIMessage(content="", tool_calls=searches), AIMessage("ok")],
            [DeferredToolsMiddleware(_pool(entries))],
            saver,
        )
    )
    state = (await saver.aget_tuple({"configurable": {"thread_id": "t"}})).checkpoint["channel_values"]
    assert len(state[LOADED_KEY]) == LOAD_LIMIT
    assert sum("已达上限" in m.content for m in _tool_messages(out)) == 2

    # Implicit loads by name: 15 loaded, then 8 tools called in one step.
    saver = InMemorySaver()
    first = [AIMessage(content="", tool_calls=[_call(SEARCH_TOOLS_NAME, f"s{i}", query=f"batch{i}")]) for i in range(3)]
    by_name = [_call(entries[i].tool_key, f"n{i}") for i in range(15, 23)]
    out = await _run(
        _agent(
            [*first, AIMessage(content="", tool_calls=by_name), AIMessage("ok")],
            [DeferredToolsMiddleware(_pool(entries))],
            saver,
        )
    )
    state = (await saver.aget_tuple({"configurable": {"thread_id": "t"}})).checkpoint["channel_values"]
    assert len(state[LOADED_KEY]) == LOAD_LIMIT
    assert sum(m.status == "error" for m in _tool_messages(out)) == 3


@pytest.mark.asyncio
async def test_main_and_subagent_instances_count_separately():
    entries = _many(25)
    saver = InMemorySaver()
    main, sub = DeferredToolsMiddleware(_pool(entries)), DeferredToolsMiddleware(_pool(entries), write_plan=False)
    await _search_n_times(main, 4, saver, "main")
    _, tup = await _search_n_times(sub, 4, saver, "sub")
    assert len(tup.checkpoint["channel_values"][LOADED_KEY]) == LOAD_LIMIT
    assert PLAN_KEY not in tup.checkpoint["channel_values"]


def test_pool_names_and_subagent_filter():
    pool = _pool([WEATHER], dependency=[CRM], aliases={"crm_lookup": CRM.tool_key})
    assert pool.names == {"weather", CRM.tool_key, "crm_lookup"}
    assert pool.without({"weather"}).searchable == []
    assert os.path.basename("skills/x/SKILL.md") == "SKILL.md"
