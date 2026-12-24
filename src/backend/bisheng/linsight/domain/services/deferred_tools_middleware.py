"""Load tools on demand during a run (F006 decisions 18-20, 23).

A run gets two pools from ``plan_run_tools``:

- the searchable pool: opened tools that are not mounted directly. The agent
  finds them with ``search_tools``; a hit is initialised at once (decision 19).
- the skill-dependency pool: tools a copied skill declares that the user may
  use but has not opened. They are loaded when the agent reads that skill's
  ``SKILL.md`` (AC-45) and are not searchable (AC-37).

Loaded tool ids live in the graph state key ``deferred_tools_loaded``, so a
relay or a HITL resume on another worker sees them (decision 20). A new send
clears the key in ``before_agent``; a relay keeps it (``keep_loaded``); a HITL
resume does not run ``before_agent`` at all. ``deferred_tools_plan`` holds the
ids of the first run's three lists; a relay intersects the new plan with it.

Framework behaviour this relies on (langchain 1.5.0 / langgraph 1.2.22, checked
by ``test_deferred_tools_middleware.py``):

- with a ``wrap_tool_call`` middleware, ``create_agent`` does not reject an
  unknown tool name, and ToolNode hands the call over with ``tool=None``;
- ``awrap_tool_call`` may return ``Command(update=...)``;
- the reducer must be the LAST item of ``Annotated`` (pitfall 26).

Each agent (main agent, each researcher subagent) has its own instance and its
own state, so each loads on its own and has its own limit of 20 (AC-43, AC-50).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langgraph.types import Command
from loguru import logger

from bisheng.linsight.domain.services.tool_search_index import MAX_RESULTS, PoolEntry, ToolSearchIndex

SEARCH_TOOLS_NAME = "search_tools"
LOADED_KEY = "deferred_tools_loaded"
PLAN_KEY = "deferred_tools_plan"
# AC-50: per agent and run, through search_tools and implicit loads. Skill dependencies do not count.
LOAD_LIMIT = 20
# Steps whose in-flight loads are remembered; older steps are already merged into the state.
_RESERVED_STEPS = 64

SEARCH_TOOLS_PROMPT_LINE_ZH = (
    "- search_tools(query, top_k)：按用途查找本次还没加载的其它可用工具，"
    "命中的工具加载后即可直接调用；现有工具不够用时再调用，用一句话描述需要做的事作为 query。\n"
)

_SKILL_MD = re.compile(r"(?:^|/)skills/([^/]+)/SKILL\.md$")


def _merge_loaded(current: list[int] | None, update: list[int] | None) -> list[int]:
    """``None`` clears (a new send); otherwise keep order and add new ids."""
    if update is None:
        return []
    return list(dict.fromkeys([*(current or []), *update]))


class DeferredToolsState(AgentState):
    # The reducer must stay last in Annotated, or it is ignored (pitfall 26).
    deferred_tools_loaded: NotRequired[Annotated[list[int], PrivateStateAttr, _merge_loaded]]
    deferred_tools_plan: NotRequired[Annotated[dict, PrivateStateAttr]]


@dataclass
class DeferredToolPool:
    """What one run may load. ``init_tool`` builds a tool and raises with a readable reason."""

    searchable: list[PoolEntry] = field(default_factory=list)
    dependency: list[PoolEntry] = field(default_factory=list)
    skill_dependencies: dict[str, list[int]] = field(default_factory=dict)
    tool_aliases: dict[str, str] = field(default_factory=dict)
    snapshot: dict = field(default_factory=dict)
    init_tool: Callable[[PoolEntry], Awaitable[Any]] | None = None

    def without(self, names: set[str] | frozenset[str]) -> DeferredToolPool:
        """The same pool minus tools named in ``names`` (the subagent deny list)."""
        return DeferredToolPool(
            searchable=[e for e in self.searchable if e.tool_key not in names],
            dependency=[e for e in self.dependency if e.tool_key not in names],
            skill_dependencies=self.skill_dependencies,
            tool_aliases=self.tool_aliases,
            snapshot=self.snapshot,
            init_tool=self.init_tool,
        )

    @property
    def names(self) -> set[str]:
        """Tool names the agent can reach through this pool, aliases included."""
        names = {e.tool_key for e in (*self.searchable, *self.dependency)}
        return names | {alias for alias, key in self.tool_aliases.items() if key in names}

    def is_empty(self) -> bool:
        return not self.searchable and not self.dependency


@tool(SEARCH_TOOLS_NAME)
def _search_tools_schema(query: str, top_k: int = MAX_RESULTS) -> str:
    """按用途查找并加载本次可用、但还没有加载的工具。

    query: 用一句话描述要做的事或要找的工具（如「查询报销单状态」）。
    top_k: 最多加载几个工具，1 到 5，默认 5。
    返回加载结果；加载成功的工具从下一步起可以直接调用。
    """
    # Never runs: DeferredToolsMiddleware answers this call in awrap_tool_call.
    return ""


class DeferredToolsMiddleware(AgentMiddleware):
    """Adds the loaded tools to every model call and runs their calls (decision 18).

    ``keep_loaded`` True (a relay) keeps the ids loaded so far; False (a new
    send) clears them. ``write_plan`` stores the plan snapshot; only the main
    agent does that.
    """

    state_schema = DeferredToolsState

    def __init__(self, pool: DeferredToolPool, *, keep_loaded: bool = False, write_plan: bool = True) -> None:
        super().__init__()
        self._pool = pool
        self._keep_loaded = keep_loaded
        self._write_plan = write_plan
        self._entries: dict[int, PoolEntry] = {e.tool_id: e for e in (*pool.searchable, *pool.dependency)}
        self._by_name: dict[str, PoolEntry] = {e.tool_key: e for e in self._entries.values()}
        for alias, key in pool.tool_aliases.items():
            if key in self._by_name and alias not in self._by_name:
                self._by_name[alias] = self._by_name[key]
        self._searchable_ids = {e.tool_id for e in pool.searchable}
        self._skill_dep_ids = {i for ids in pool.skill_dependencies.values() for i in ids}
        self._index: ToolSearchIndex | None = None
        self._tools: dict[int, Any] = {}
        self._failed: dict[int, str] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        # AC-50: ids that parallel calls of one model step are loading. ToolNode
        # gives each call the state from before the step, so a call cannot see
        # what its siblings load. Keyed by the step's tool-call ids, because one
        # subagent instance serves several researcher runs at once.
        self._reserved: dict[tuple[str, ...], set[int]] = {}
        self.tools = [_search_tools_schema] if pool.searchable else []

    @property
    def name(self) -> str:
        return "DeferredTools"

    # ----------------------------------------------------------------- state
    def before_agent(self, state, runtime):
        if self._keep_loaded:
            return None
        update: dict = {LOADED_KEY: None}
        if self._write_plan:
            update[PLAN_KEY] = dict(self._pool.snapshot)
        return update

    @staticmethod
    def _loaded(state) -> list[int]:
        values = state if isinstance(state, dict) else {}
        return [int(i) for i in (values.get(LOADED_KEY) or [])]

    def _counted(self, ids) -> int:
        """Loads that count toward the limit: searchable tools that no skill depends on."""
        return sum(1 for i in ids if i in self._searchable_ids and i not in self._skill_dep_ids)

    def _step_reserved(self, request) -> set[int]:
        """The ids this call's model step is loading, shared by its parallel calls.

        The code between two awaits runs without interruption, so reading and
        updating this set needs no lock.
        """
        call_id = (request.tool_call or {}).get("id") or ""
        messages = request.state.get("messages", []) if isinstance(request.state, dict) else []
        key: tuple[str, ...] = (call_id,)
        for message in reversed(messages):
            ids = tuple(c.get("id") or "" for c in (getattr(message, "tool_calls", None) or []))
            if call_id in ids:
                key = ids
                break
        if key not in self._reserved:
            while len(self._reserved) >= _RESERVED_STEPS:
                self._reserved.pop(next(iter(self._reserved)))
            self._reserved[key] = set()
        return self._reserved[key]

    # ---------------------------------------------------------- initialising
    async def _init(self, entry: PoolEntry) -> tuple[Any | None, str | None]:
        """The tool for ``entry``; a failure is remembered and never retried (decision 20).

        One lock per tool: parallel calls in one step build it once.
        """
        async with self._locks.setdefault(entry.tool_id, asyncio.Lock()):
            if entry.tool_id in self._tools:
                return self._tools[entry.tool_id], None
            if entry.tool_id in self._failed:
                return None, self._failed[entry.tool_id]
            try:
                built = await self._pool.init_tool(entry)
            except Exception as exc:
                reason = str(exc) or type(exc).__name__
                logger.warning(
                    "deferred tool id={} key={} could not be initialised: {}", entry.tool_id, entry.tool_key, reason
                )
                self._failed[entry.tool_id] = reason
                return None, reason
            self._tools[entry.tool_id] = built
            return built, None

    async def _ensure(self, ids: list[int]) -> list[Any]:
        """Tools for ``ids`` in order; after a rebuild on another worker they are initialised again."""
        entries = [self._entries[i] for i in ids if i in self._entries]
        await asyncio.gather(*(self._init(e) for e in entries if e.tool_id not in self._tools))
        return [self._tools[e.tool_id] for e in entries if e.tool_id in self._tools]

    # ------------------------------------------------------------ model call
    async def awrap_model_call(self, request, handler):
        loaded = await self._ensure(self._loaded(request.state))
        if loaded:
            bound = {getattr(t, "name", None) for t in request.tools}
            extra = [t for t in loaded if t.name not in bound]
            if extra:
                # Appended at the end in load order, so the cached prefix stays stable (pitfall 32).
                request = request.override(tools=[*request.tools, *extra])
        return await handler(request)

    # ------------------------------------------------------------- tool call
    async def awrap_tool_call(self, request, handler):
        call = request.tool_call or {}
        name = call.get("name")
        if name == SEARCH_TOOLS_NAME and self._pool.searchable:
            return await self._search(request)
        if request.tool is None and name in self._by_name:
            return await self._implicit(request, self._by_name[name], handler)
        if name == "read_file":
            return await self._after_skill_read(request, handler)
        return await handler(request)

    async def _search(self, request) -> Command:
        call = request.tool_call
        args = call.get("args") or {}
        query = str(args.get("query") or "")
        loaded = self._loaded(request.state)
        if self._index is None:
            self._index = ToolSearchIndex(self._pool.searchable)
        hits = self._index.search(query, args.get("top_k", MAX_RESULTS))
        already = [e for e in hits if e.tool_id in loaded]
        reserved = self._step_reserved(request)
        # A tool a parallel call of this step already loads takes no new room.
        sibling = [e for e in hits if e.tool_id not in loaded and e.tool_id in reserved]
        fresh = [e for e in hits if e.tool_id not in loaded and e.tool_id not in reserved]
        room = LOAD_LIMIT - self._counted(set(loaded) | reserved)
        lines: list[str] = []
        if fresh and room <= 0:
            lines.append(
                f"本次运行已按需加载 {LOAD_LIMIT} 个工具，已达上限，不能再加载新工具。请用已加载的工具完成任务。"
            )
            fresh = []
        elif len(fresh) > room:
            fresh = fresh[:room]
            lines.append(f"本次运行最多按需加载 {LOAD_LIMIT} 个工具，这次只加载了其中 {room} 个。")
        reserved.update(e.tool_id for e in fresh)
        fresh = [*sibling, *fresh]
        results = await asyncio.gather(*(self._init(e) for e in fresh))
        ok = [e for e, (built, _) in zip(fresh, results, strict=True) if built is not None]
        failed = [(e, err) for e, (built, err) in zip(fresh, results, strict=True) if built is None]
        reserved.difference_update(e.tool_id for e, _ in failed)
        new_ids = [e.tool_id for e in ok]
        if ok or already:
            lines.insert(0, "已加载以下工具，可以直接调用：")
            lines[1:1] = [f"- {e.tool_key}：{e.name}" + (f"（{e.desc}）" if e.desc else "") for e in [*already, *ok]]
        if failed:
            lines.append("未能加载：" + "；".join(f"{e.tool_key}（{err}）" for e, err in failed))
        if not hits:
            lines.append("没有找到匹配的工具。换一种描述再试，或用已有工具完成任务。")
        message = ToolMessage(content="\n".join(lines), tool_call_id=call.get("id") or "", name=SEARCH_TOOLS_NAME)
        return Command(update={LOADED_KEY: new_ids, "messages": [message]})

    async def _implicit(self, request, entry: PoolEntry, handler):
        """A pool tool called by name: load it (decision 23) and run it."""
        call = request.tool_call
        loaded = self._loaded(request.state)
        is_new = entry.tool_id not in loaded
        reserved = self._step_reserved(request)
        reserving = False
        if is_new and entry.tool_id not in reserved and self._counted([entry.tool_id]):
            if self._counted(set(loaded) | reserved) >= LOAD_LIMIT:
                return ToolMessage(
                    content=f"本次运行已按需加载 {LOAD_LIMIT} 个工具，已达上限，不能再加载 {entry.tool_key}。",
                    tool_call_id=call.get("id") or "",
                    name=call.get("name") or "",
                    status="error",
                )
            reserved.add(entry.tool_id)
            reserving = True
        built, err = await self._init(entry)
        if built is None:
            if reserving:
                reserved.discard(entry.tool_id)
            return ToolMessage(
                content=f"工具 {entry.tool_key} 加载失败：{err}",
                tool_call_id=call.get("id") or "",
                name=call.get("name") or "",
                status="error",
            )
        result = await handler(request.override(tool=built))
        if is_new and isinstance(result, ToolMessage):
            return Command(update={LOADED_KEY: [entry.tool_id], "messages": [result]})
        return result

    async def _after_skill_read(self, request, handler):
        """Reading ``skills/<name>/SKILL.md`` loads that skill's dependencies (AC-45)."""
        result = await handler(request)
        path = str((request.tool_call.get("args") or {}).get("file_path") or "")
        match = _SKILL_MD.search(path)
        if not match or not isinstance(result, ToolMessage) or result.status == "error":
            return result
        loaded = set(self._loaded(request.state))
        ids = [
            i for i in self._pool.skill_dependencies.get(match.group(1), []) if i in self._entries and i not in loaded
        ]
        if not ids:
            return result
        return Command(update={LOADED_KEY: ids, "messages": [result]})


async def read_prior_plan(checkpointer: Any, thread_id: str) -> dict | None:
    """``deferred_tools_plan`` of the thread's latest checkpoint, for a relay (decision 17)."""
    if checkpointer is None or not thread_id:
        return None
    try:
        saved = await checkpointer.aget_tuple({"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}})
    except Exception:
        logger.opt(exception=True).warning("thread={} plan snapshot could not be read", thread_id)
        return None
    values = (getattr(saved, "checkpoint", None) or {}).get("channel_values") or {}
    plan = values.get(PLAN_KEY)
    return plan if isinstance(plan, dict) else None
