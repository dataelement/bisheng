"""One place that turns a request's tool selection into LangChain tools (F004 T022).

Entry points:

- ``assemble_daily_tools`` is the body of ``chat_service._prepare_tools``.
- ``plan_run_tools`` (F006 decision 17) computes the three lists of a run:
  tools mounted directly (``pinned``), the searchable pool and the
  skill-dependency pool.
- ``assemble_tools`` is the unified function both runtime profiles (``direct``,
  ``planned``) call. It binds the pinned tools of a plan.
- ``build_deferred_pool`` turns the two pools into the ``DeferredToolPool`` that
  ``DeferredToolsMiddleware`` loads from.

The builders that live in ``chat_service`` and ``workbench_impl`` are resolved
through those modules at call time. Both modules are imported lazily: they are
large, and ``chat_service`` imports this package.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import uuid4

from langchain_core.tools import BaseTool
from loguru import logger

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.image_view.loop import IMAGE_VIEW_TOOL_KEY
from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.linsight.domain.services.tool_search_index import PoolEntry
from bisheng.tool.domain.models.gpts_tools import GptsToolsDao
from bisheng.tool.domain.services.executor import ToolExecutor

CODE_INTERPRETER_TOOL_KEY = "bisheng_code_interpreter"
WEB_SEARCH_TOOL_KEY = "web_search"
KNOWLEDGE_SEARCH_TOOL_NAME = "search_knowledge_bases"
# F021: bound next to the search tool in every workbench run, never for an Open API run.
KNOWLEDGE_LIST_TOOL_NAME = "list_knowledge_bases"
# Dedicated entry (knowledge retrieval): picked by knowledge space, never mounted as a tool row.
KNOWLEDGE_SEARCH_TOOL_KEY = "bisheng_knowledge_search"
# Fixed-wired tools: they have their own wiring (citations, workspace), so they
# are only ever mounted directly and never enter ``search_tools`` (spec §0).
FIXED_WIRED_TOOL_KEYS = frozenset({WEB_SEARCH_TOOL_KEY, CODE_INTERPRETER_TOOL_KEY})

Channel = Literal["workbench", "open_api"]

__all__ = ["PoolEntry"]


def _chat_service():
    from bisheng.workstation.domain.services import chat_service

    return chat_service


def _workbench():
    from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl

    return LinsightWorkbenchImpl


@dataclass
class ToolAssemblyRequest:
    """What one run asks for. The same request serves both profiles.

    ``tool_payloads`` is the daily selection shape (``{id, tool_key, type}``);
    ``tool_tree`` is the deep-research shape (``{children: [{id}]}``). Either or
    both may be given; a tool id selected twice is bound once.

    ``file_dir`` set means the run has a workspace: the code interpreter is then
    bound to it (the deep-research behaviour) whether or not the user selected it.

    ``citation_collector`` set means selected web tools get the daily citation
    wrapper. A caller whose agent factory wraps web tools itself leaves it None.

    ``plan`` set (F006) replaces both selection shapes: the plan's ``pinned``
    tools are bound, each with its own ``require_personal_switch``. ``channel``
    ``open_api`` binds every tool without the personal switch (AC-46).

    ``knowledge_discovery`` (F021) binds both knowledge tools with the same text
    whatever the user picked; ``knowledge_bases_info`` is then not read. Deep
    research leaves both unset: ``task_exec`` builds its knowledge tools itself.
    """

    user_id: int
    login_user: Any = None
    tool_payloads: list = field(default_factory=list)
    tool_tree: list = field(default_factory=list)
    knowledge_bases_info: list[dict] | None = None
    knowledge_discovery: bool = False
    citation_collector: Any = None
    image_registry: Any = None
    citation_scope: Any = None
    kb_image_stage: Any = None
    file_dir: str | None = None
    session_version_id: str | None = None
    app_type: ApplicationTypeEnum = ApplicationTypeEnum.DAILY_CHAT
    channel: Channel = "workbench"
    plan: RunToolPlan | None = None
    # F017: selected data source, with the tenant and conversation the query runs for.
    data_source_id: str | None = None
    tenant_id: int | None = None
    app_id: str = ""


@dataclass
class ToolAssembly:
    """Bound tools plus the tools that could not be initialised.

    ``deferred`` (F006): the ``DeferredToolPool`` of a workbench run assembled
    from a plan; None for the Open API and for a request without a plan.
    """

    tools: list[BaseTool] = field(default_factory=list)
    failures: list[dict] = field(default_factory=list)
    deferred: Any = None

    def failure_events(self) -> list[dict]:
        """One finished ``tool_call`` event per failure, so the user sees it (design §4.3)."""
        events = []
        for failure in self.failures:
            now_ms = int(time.time() * 1000)
            events.append(
                {
                    "type": "tool_call",
                    "data": {
                        "tool_call_id": f"init_fail_{uuid4().hex[:10]}",
                        "tool_name": failure["tool_key"],
                        "display_name": failure["display_name"],
                        "tool_type": failure["tool_type"],
                        "args": {},
                        "results": [],
                        "error": failure["error"],
                        **({"failure_info": failure["failure_info"]} if failure.get("failure_info") else {}),
                        "started_at": now_ms,
                        "ended_at": now_ms,
                        "duration_ms": 0,
                    },
                }
            )
        return events


@dataclass
class _Selected:
    tool_id: Any
    tool_key: str | None
    require_personal_switch: bool = True


def _payload_field(payload: Any, name: str) -> Any:
    return payload.get(name) if isinstance(payload, dict) else getattr(payload, name, None)


def _selected_from_payloads(tool_payloads: list | None) -> list[_Selected]:
    """Flat daily payloads -> selections. Knowledge rows and the retired image_view row are dropped."""
    selected = []
    for payload in tool_payloads or []:
        if (_payload_field(payload, "type") or "tool") != "tool":
            continue
        tool_key = _payload_field(payload, "tool_key")
        # Retired builtin row. Saved selections may still name it; loading it
        # as a LangChain tool fails.
        if tool_key == IMAGE_VIEW_TOOL_KEY:
            continue
        selected.append(_Selected(tool_id=_payload_field(payload, "id"), tool_key=tool_key))
    return selected


def _failure_entry(tool_key: str | None, tool_id: Any, err: str, tool_type: str | None = None) -> dict:
    """The failure shape the daily SSE loop already renders as a failed tool call."""
    cs = _chat_service()
    info = FailureContextAdapter.from_payload(err)
    return {
        "tool_key": tool_key or str(tool_id or ""),
        "tool_type": tool_type or ("web" if tool_key in cs._WEB_SEARCH_TOOL_NAMES else "tool"),
        # display_name is resolved on the frontend via i18n — just
        # advertise the raw tool_key so the client can map it.
        "display_name": tool_key or "",
        "error": "Tool initialization failed." if info else err,
        **({"failure_info": info} if info else {}),
    }


async def _init_selected(
    selected: _Selected, user_id: int, app_type: ApplicationTypeEnum
) -> tuple[BaseTool | None, str | None]:
    """Initialise one selected tool. Returns (tool, error); never raises."""
    cs = _chat_service()
    tool_id, tool_key = selected.tool_id, selected.tool_key
    # The daily web-search builder reports usage as daily chat and resolves the
    # tool row when the payload carries no id. It always checks the personal
    # switch, so an exempted web search (skill dependency, Open API) takes the
    # general path below.
    if (
        tool_key == WEB_SEARCH_TOOL_KEY
        and selected.require_personal_switch
        and (app_type == ApplicationTypeEnum.DAILY_CHAT or not tool_id)
    ):
        return await cs._build_web_search_tool(user_id, int(tool_id) if tool_id else None)
    if not tool_id:
        return None, None
    try:
        tool = await ToolExecutor.init_by_tool_id(
            tool_id=int(tool_id),
            app_id=app_type.value,
            app_name=app_type.value,
            app_type=app_type,
            user_id=user_id,
            require_personal_switch=selected.require_personal_switch,
        )
    except Exception as exc:
        err = cs._handle_agent_tool_error(exc)
        logger.warning("Failed to initialise tool id={} key={}: {}", tool_id, tool_key, err)
        return None, err
    return tool, None


def _finish_selected(
    tool: BaseTool,
    tool_key: str | None,
    *,
    citation_collector: Any,
    image_registry: Any,
    citation_scope: Any,
    kb_image_stage: Any,
    collect_deliverables: bool = True,
) -> BaseTool:
    """Attach the request-scoped pieces: knowledge-image stage, deliverables, citation and image wrapper."""
    cs = _chat_service()
    if kb_image_stage is not None:
        cs._attach_kb_image_stage(tool, kb_image_stage)
    if collect_deliverables and tool_key == CODE_INTERPRETER_TOOL_KEY:
        cs._enable_deliverable_collection(tool)
    if citation_collector is None:
        return tool
    return cs._wrap_daily_chat_citation_tool(
        tool,
        citation_collector,
        image_registry=image_registry,
        citation_scope=citation_scope,
        kb_image_stage=kb_image_stage,
    )


async def assemble_daily_tools(
    tool_payloads: list | None,
    login_user: Any,
    citation_collector: Any,
    knowledge_bases_info: list[dict] | None = None,
    image_registry: Any = None,
    citation_scope: Any = None,
    kb_image_stage: Any = None,
) -> tuple[list[BaseTool], list[dict]]:
    """Daily chat: selected tools in the order selected, then the knowledge tool.

    The selected tools and the knowledge tool do not depend on each other, so
    they initialise concurrently. A selected tool that fails becomes a failure
    entry. A knowledge tool that fails to build raises, as it always has.
    """
    cs = _chat_service()
    selected = _selected_from_payloads(tool_payloads)

    async def _knowledge_tool():
        if not knowledge_bases_info:
            return None
        return await cs._build_knowledge_search_tool(
            knowledge_bases_info=knowledge_bases_info,
            login_user=login_user,
            citation_collector=citation_collector,
            image_registry=image_registry,
            citation_scope=citation_scope,
            kb_image_stage=kb_image_stage,
        )

    # No return_exceptions: _init_selected reports its own errors, and a
    # knowledge-tool error is meant to reach the caller.
    *initialised, kb_tool = await asyncio.gather(
        *(_init_selected(s, login_user.user_id, ApplicationTypeEnum.DAILY_CHAT) for s in selected),
        _knowledge_tool(),
    )

    tools: list[BaseTool] = []
    # Failures surfaced to caller so the agent can emit synthetic tool_call
    # events and let the user see why a tool they selected didn't run.
    failures: list[dict] = []
    for item, (tool, err) in zip(selected, initialised, strict=True):
        if tool is not None:
            tools.append(
                _finish_selected(
                    tool,
                    item.tool_key,
                    citation_collector=citation_collector,
                    image_registry=image_registry,
                    citation_scope=citation_scope,
                    kb_image_stage=kb_image_stage,
                )
            )
        elif err:
            failures.append(_failure_entry(item.tool_key, item.tool_id, err))
    if kb_tool is not None:
        tools.append(kb_tool)
    return tools, failures


async def _row_id_by_key(tool_key: str) -> int | None:
    row = await GptsToolsDao.aget_tool_by_tool_key(tool_key=tool_key)
    return row.id if row else None


async def _unified_selection(request: ToolAssemblyRequest) -> tuple[list[_Selected], list[int], bool]:
    """Merge both selection shapes.

    Returns (tools to initialise one by one, interpreter ids selected, whether a
    selected interpreter checks the personal switch).

    With a workspace the code interpreter is taken out of the list: it is bound
    to the workspace separately, so it is never built twice.
    """
    if request.plan is not None:
        selected = [
            _Selected(
                tool_id=item.tool_id, tool_key=item.tool_key, require_personal_switch=item.require_personal_switch
            )
            for item in request.plan.pinned
        ]
        tree_ids = [item.tool_id for item in request.plan.pinned if not item.tool_key]
    else:
        selected = _selected_from_payloads(request.tool_payloads)
        tree_ids = _workbench()._extract_tool_ids(request.tool_tree or [])
        selected.extend(_Selected(tool_id=tool_id, tool_key=None) for tool_id in tree_ids)
    if request.channel == "open_api":
        for item in selected:
            item.require_personal_switch = False

    has_workspace = bool(request.file_dir)
    code_id = image_view_id = None
    # Tree ids carry no tool_key, so the two special rows are found by id. A
    # request made of flat payloads skips both lookups.
    if tree_ids:
        image_view_id, code_id = await asyncio.gather(
            _row_id_by_key(IMAGE_VIEW_TOOL_KEY),
            _row_id_by_key(CODE_INTERPRETER_TOOL_KEY) if has_workspace else asyncio.sleep(0),
        )

    kept: list[_Selected] = []
    code_ids: list[int] = []
    code_requires_switch = False
    seen: set[int] = set()
    for item in selected:
        tool_id = int(item.tool_id) if item.tool_id else None
        if tool_id is not None:
            if tool_id in seen:
                continue
            seen.add(tool_id)
            if tool_id == image_view_id:
                logger.info("skip image_view tool id={}: config row is not a callable tool", tool_id)
                continue
        is_code = item.tool_key == CODE_INTERPRETER_TOOL_KEY or (tool_id is not None and tool_id == code_id)
        if has_workspace and is_code:
            if tool_id is not None:
                code_ids.append(tool_id)
            code_requires_switch = code_requires_switch or item.require_personal_switch
            continue
        kept.append(item)
    return kept, code_ids, code_requires_switch


def _data_source_tools(request: ToolAssemblyRequest) -> list[BaseTool]:
    """F017. Mounted directly, never searched for. ``user_id`` of an Open API run can be a resource owner."""
    if not request.data_source_id or request.channel != "workbench":
        return []
    from bisheng.data_source.domain.services.data_query_service import QueryScope
    from bisheng.data_source.domain.services.identity import QueryCaller
    from bisheng.data_source.domain.services.tools import build_data_source_tools

    caller = QueryCaller(
        "user", user_id=request.user_id, app_type=request.app_type.value, app_id=str(request.app_id or "")
    )
    return build_data_source_tools(
        QueryScope(request.data_source_id, caller), request.tenant_id, page_shows_result=True
    )


async def assemble_tools(request: ToolAssemblyRequest) -> ToolAssembly:
    """Unified assembly for the ``direct`` and the ``planned`` profile.

    Binds the pinned tools of ``request.plan`` (or, without a plan, the selected
    tools), web search, the knowledge tool for the selected
    bases, and, when the run has a workspace, the workspace-bound code
    interpreter. Every initialisation runs concurrently and on its own: a tool
    that fails is left out and reported in ``failures``; the others still bind.

    Tool order: workspace code interpreter, selected tools in the order
    selected, knowledge tool.
    """
    cs = _chat_service()
    selected, code_ids, code_requires_switch = await _unified_selection(request)
    # AC-35 exempts only the deep-research workspace interpreter from the
    # personal switch. A daily run that pins it keeps the pin's check (AC-41).
    code_requires_switch = code_requires_switch and request.app_type != ApplicationTypeEnum.LINSIGHT
    wrap = {
        "citation_collector": request.citation_collector,
        "image_registry": request.image_registry,
        "citation_scope": request.citation_scope,
        "kb_image_stage": request.kb_image_stage,
    }

    async def _one(item: _Selected) -> tuple[list[BaseTool], list[dict]]:
        try:
            tool, err = await _init_selected(item, request.user_id, request.app_type)
            if tool is not None:
                return [_finish_selected(tool, item.tool_key, **wrap)], []
        except Exception as exc:
            logger.opt(exception=True).warning("Failed to assemble tool id={} key={}", item.tool_id, item.tool_key)
            err = cs._handle_agent_tool_error(exc)
        return [], [_failure_entry(item.tool_key, item.tool_id, err)] if err else []

    async def _workspace_code_tool() -> tuple[list[BaseTool], list[dict]]:
        if not request.file_dir:
            return [], []
        try:
            # code_ids non-empty means the user selected the interpreter: a
            # permission denial is then an error instead of a silent skip.
            tools = await _workbench()._init_bisheng_code_tool(
                list(code_ids),
                request.file_dir,
                user_id=request.user_id,
                session_version_id=request.session_version_id,
                require_personal_switch=code_requires_switch,
            )
            # The workspace is where this interpreter's files go; the per-turn
            # deliverable collection of daily chat does not apply.
            return [
                _finish_selected(t, CODE_INTERPRETER_TOOL_KEY, collect_deliverables=False, **wrap) for t in tools
            ], []
        except Exception as exc:
            logger.opt(exception=True).warning("Failed to bind the workspace code interpreter")
            err = cs._handle_agent_tool_error(exc)
            return [], [_failure_entry(CODE_INTERPRETER_TOOL_KEY, None, err)]

    async def _knowledge_tool() -> tuple[list[BaseTool], list[dict]]:
        discovery = request.knowledge_discovery
        if not discovery and not request.knowledge_bases_info:
            return [], []
        try:
            collector = request.citation_collector
            if collector is None:
                from bisheng.citation.domain.services.citation_prompt_helper import CitationRegistryCollector

                collector = CitationRegistryCollector()
            tool = await cs._build_knowledge_search_tool(
                knowledge_bases_info=[] if discovery else request.knowledge_bases_info,
                # Permission scope travels in the tool's closure: retrieval checks
                # this user, and for the Open API the selected bases are the whitelist.
                login_user=request.login_user,
                citation_collector=collector,
                image_registry=request.image_registry,
                citation_scope=request.citation_scope,
                kb_image_stage=request.kb_image_stage,
                allow_discovery=discovery,
            )
            listing = [cs._build_knowledge_list_tool(request.login_user)] if discovery else []
            return [*listing, *([tool] if tool is not None else [])], []
        except Exception as exc:
            logger.opt(exception=True).warning("Failed to build the knowledge search tool")
            err = cs._handle_agent_tool_error(exc)
            return [], [_failure_entry(KNOWLEDGE_SEARCH_TOOL_NAME, None, err, tool_type="knowledge")]

    # Each coroutine catches its own errors, so gather needs no return_exceptions.
    parts = await asyncio.gather(_workspace_code_tool(), *(_one(item) for item in selected), _knowledge_tool())
    assembly = ToolAssembly()
    for tools, failures in parts:
        assembly.tools.extend(tools)
        assembly.failures.extend(failures)
    assembly.tools.extend(_data_source_tools(request))
    if request.plan is not None and request.channel == "workbench":
        assembly.deferred = build_deferred_pool(request.plan, request)
    return assembly


# --------------------------------------------------------------------------- #
# F006 decision 17: the three lists of a run.
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PinnedTool:
    """One tool mounted directly. ``require_personal_switch`` False exempts it from the switch (decision 4)."""

    tool_id: int
    require_personal_switch: bool = True
    tool_key: str | None = None


@dataclass
class RunToolPlan:
    """``pinned`` is mounted; ``searchable`` and ``dependency`` go to ``DeferredToolsMiddleware``.

    ``skill_dependencies`` maps a skill directory name to the ids (pinned or in
    a pool) of the tools its SKILL.md declares; ``tool_aliases`` maps a name a
    SKILL.md wrote (an MCP or API tool's own name) to the ``tool_key`` the model
    calls.
    """

    pinned: list[PinnedTool] = field(default_factory=list)
    searchable: list[PoolEntry] = field(default_factory=list)
    dependency: list[PoolEntry] = field(default_factory=list)
    skill_dependencies: dict[str, list[int]] = field(default_factory=dict)
    tool_aliases: dict[str, str] = field(default_factory=dict)

    def snapshot(self) -> dict:
        """The ids written to ``deferred_tools_plan``; a relay intersects with them."""
        return {
            "pinned": [item.tool_id for item in self.pinned],
            "searchable": [entry.tool_id for entry in self.searchable],
            "dependency": [entry.tool_id for entry in self.dependency],
        }

    def pins(self, tool_key: str) -> bool:
        return any(item.tool_key == tool_key for item in self.pinned)


def _selected_refs(tool_payloads: list | None, tool_tree: list | None) -> list[tuple[int | None, str | None]]:
    """(id, tool_key) of each selected tool row, from either selection shape."""
    refs: list[tuple[int | None, str | None]] = []
    for item in _selected_from_payloads(tool_payloads):
        try:
            tool_id = int(item.tool_id) if item.tool_id else None
        except (TypeError, ValueError):
            tool_id = None
        refs.append((tool_id, item.tool_key))
    if tool_tree:
        refs.extend((int(tool_id), None) for tool_id in _workbench()._extract_tool_ids(tool_tree))
    return refs


async def _visible_groups(login_user: Any) -> list:
    """Tool groups the user may use (F048 ``visible``), each with its non-deleted children.

    A fixed number of queries and BatchChecks whatever the number of tools.
    """
    from bisheng.tool.domain.services.tool import ToolServices

    return await ToolServices(login_user=login_user).get_tool_list(action="visible", include_management=False)


async def _legacy_auto_refs() -> tuple[set[int], set[str]]:
    """Auto-enabled tools of the pre-F006 workstation config, until phase A writes the columns.

    Without this an upgraded tenant loses its auto-enabled tools (e.g. the code interpreter) between
    the deploy and phase A, and for good if phase A fails (design decision 3)."""
    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.workstation.domain.services.capability_usage_mode_backfill import (
        alegacy_auto_tool_refs,
        read_marker_phase,
    )

    if await read_marker_phase(get_current_tenant_id()) is not None:
        return set(), set()
    return await alegacy_auto_tool_refs()


async def _opened_state(user_id: int) -> tuple[dict[int | str, bool], bool]:
    from bisheng.core.context.tenant import get_current_tenant_id
    from bisheng.tool.domain.services.user_availability import UserToolAvailabilityService, ausage_modes_migrated

    explicit = await UserToolAvailabilityService(user_id).explicit_states()
    return explicit, await ausage_modes_migrated(get_current_tenant_id())


def read_skill_allowed_tools(skill_root: str | None) -> dict[str, list[str]]:
    """``allowed-tools`` of every ``<skill_root>/skills/<name>/SKILL.md`` already copied for this run."""
    if not skill_root:
        return {}
    from deepagents.middleware.skills import _parse_skill_metadata

    from bisheng.linsight.domain.services.skill_provisioning import WORKSPACE_SKILLS_DIR

    base = os.path.join(skill_root, WORKSPACE_SKILLS_DIR)
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return {}
    result: dict[str, list[str]] = {}
    for name in names:
        path = os.path.join(base, name, "SKILL.md")
        try:
            with open(path, encoding="utf-8") as handle:
                content = handle.read()
        except OSError:
            continue
        meta = _parse_skill_metadata(content, path, name)
        if meta and meta.get("allowed_tools"):
            result[name] = list(meta["allowed_tools"])
    return result


def _entry(tool: Any, group: Any, mode: str) -> PoolEntry:
    return PoolEntry(
        tool_id=int(tool.id),
        tool_key=tool.tool_key or "",
        name=tool.name or "",
        desc=getattr(tool, "desc", "") or "",
        group_name=getattr(group, "name", "") or "",
        group_desc=getattr(group, "description", "") or "",
        mode=mode,
        is_preset=int(getattr(tool, "is_preset", 0) or 0),
    )


def _match_dependency(written: str, by_key: dict[str, Any], by_name: dict[str, list[Any]]) -> Any | None:
    """Decision 17: a written name matches a ``tool_key`` first, then a unique tool ``name``."""
    from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_TOOL_KEYS

    if written.removeprefix("mcp__bisheng__") in IMAGE_TOOL_KEYS:
        return by_key.get(written.removeprefix("mcp__bisheng__"))
    if written in by_key:
        return by_key[written]
    candidates = by_name.get(written) or []
    if len(candidates) > 1:
        logger.info("skill dependency {!r} names {} tools; not treated as a dependency", written, len(candidates))
        return None
    return candidates[0] if candidates else None


async def plan_run_tools(
    login_user: Any,
    *,
    channel: Channel,
    tool_payloads: list | None = None,
    tool_tree: list | None = None,
    skill_root: str | None = None,
    prior_plan: dict | None = None,
) -> RunToolPlan:
    """Decision 17: compute ``pinned`` / ``searchable`` / ``dependency`` from one snapshot.

    Workbench: pinned = auto-enabled tools, plus the selection that is opened,
    plus the fixed-wired tools a skill depends on (use permission only).
    Searchable = opened tools not pinned, without the dedicated entry and the
    fixed-wired tools. Dependency = tools the copied skills declare, with use
    permission, not pinned, not searchable, not fixed-wired.

    Open API: pinned = the selection with use permission, every item exempt from
    the personal switch; both pools are empty (AC-47).

    ``prior_plan`` (a relay, decision 17): every list is cut to the ids of that
    first-run snapshot, so a running conversation gains no tool.
    """
    from bisheng.tool.domain.services.user_availability import is_opened, switch_of, usage_mode_of

    user_id = login_user.user_id
    groups = await _visible_groups(login_user)
    tools_by_id: dict[int, tuple[Any, Any, str]] = {}
    for group in groups:
        if getattr(group, "is_preset", 1) != 1 and getattr(group, "creation_state", "READY") != "READY":
            # An API/MCP group still being created cannot be initialised yet (``assert_tool_ready``).
            continue
        mode = usage_mode_of(group)
        for tool in group.children or []:
            if getattr(tool, "is_delete", 0) or tool.tool_key in (KNOWLEDGE_SEARCH_TOOL_KEY, IMAGE_VIEW_TOOL_KEY):
                continue
            tools_by_id[int(tool.id)] = (tool, group, mode)
    from bisheng_langchain.gpts.tools.image_generation.tool import IMAGE_TOOL_KEYS

    image_rows = [(tool, group) for tool, group, _ in tools_by_id.values() if tool.tool_key in IMAGE_TOOL_KEYS]
    if image_rows:
        if (
            len(image_rows) != 1
            or getattr(image_rows[0][0], "is_preset", None) != 1
            or getattr(image_rows[0][1], "is_preset", 1) != 1
        ):
            logger.warning("Ambiguous image preset. Resolve duplicate tool names before activation")
            for tool, _ in image_rows:
                tools_by_id.pop(int(tool.id))
            image_rows = []
    by_key = {tool.tool_key: tool for tool, _, _ in tools_by_id.values() if tool.tool_key}
    if image_rows:
        by_key.update(dict.fromkeys(IMAGE_TOOL_KEYS, image_rows[0][0]))

    selected_ids: list[int] = []
    for tool_id, tool_key in _selected_refs(tool_payloads, tool_tree):
        if tool_id is None and tool_key in by_key:
            tool_id = int(by_key[tool_key].id)
        if tool_id is not None and tool_id in tools_by_id and tool_id not in selected_ids:
            selected_ids.append(tool_id)

    pinned: dict[int, bool] = {}

    def pin(tool_id: int, require: bool) -> None:
        # Any exempt source wins (decision 17).
        pinned[tool_id] = pinned.get(tool_id, True) and require

    if channel == "open_api":
        for tool_id in selected_ids:
            pin(tool_id, False)
        plan = RunToolPlan(
            pinned=[PinnedTool(i, r, tools_by_id[i][0].tool_key) for i, r in pinned.items()],
        )
        return _cut_to_prior(plan, prior_plan)

    explicit, migrated = await _opened_state(user_id)
    opened = {
        tool_id
        for tool_id, (_, group, mode) in tools_by_id.items()
        if is_opened(mode, switch_of(explicit, tool_id, group.id), migrated)
    }
    for tool_id, (_, _, mode) in tools_by_id.items():
        if mode == "auto":
            pin(tool_id, True)
    legacy_ids, legacy_keys = await _legacy_auto_refs()
    for tool_id, (tool, _, _) in tools_by_id.items():
        if tool_id in legacy_ids or tool.tool_key in legacy_keys:
            # Pre-F006 auto-enabled tools ignored the personal switch (F005 AC-23).
            pin(tool_id, False)
    for tool_id in selected_ids:
        if tool_id in opened:
            pin(tool_id, True)

    by_name: dict[str, list[Any]] = {}
    for tool, _, _ in tools_by_id.values():
        if tool.name:
            by_name.setdefault(tool.name, []).append(tool)
    skill_deps: dict[str, list[int]] = {}
    aliases: dict[str, str] = {}
    for skill, written_names in read_skill_allowed_tools(skill_root).items():
        for written in written_names:
            tool = _match_dependency(written, by_key, by_name)
            if tool is None:
                continue
            tool_id = int(tool.id)
            if tool.tool_key in FIXED_WIRED_TOOL_KEYS:
                pin(tool_id, False)
            skill_deps.setdefault(skill, [])
            if tool_id not in skill_deps[skill]:
                skill_deps[skill].append(tool_id)
            if written != tool.tool_key:
                aliases[written] = tool.tool_key

    pinned_keys = {tools_by_id[i][0].tool_key for i in pinned}
    seen_keys = set(pinned_keys)

    def pool_entry(tool_id: int) -> PoolEntry | None:
        tool, group, mode = tools_by_id[tool_id]
        if tool_id in pinned or tool.tool_key in FIXED_WIRED_TOOL_KEYS:
            return None
        if tool.tool_key in seen_keys:
            # Pitfall 34: two tools with one name would clash at the provider.
            logger.info("tool id={} key={} duplicates a mounted name; left out of the pool", tool_id, tool.tool_key)
            return None
        seen_keys.add(tool.tool_key)
        return _entry(tool, group, mode)

    searchable = [e for tool_id in sorted(opened) if (e := pool_entry(tool_id)) is not None]
    dependency_ids = [tool_id for ids in skill_deps.values() for tool_id in ids]
    dependency = [e for tool_id in dict.fromkeys(dependency_ids) if (e := pool_entry(tool_id)) is not None]
    plan = RunToolPlan(
        pinned=[PinnedTool(i, r, tools_by_id[i][0].tool_key) for i, r in pinned.items()],
        searchable=searchable,
        dependency=dependency,
        skill_dependencies=skill_deps,
        tool_aliases=aliases,
    )
    return _cut_to_prior(plan, prior_plan)


def _cut_to_prior(plan: RunToolPlan, prior_plan: dict | None) -> RunToolPlan:
    if not prior_plan:
        return plan
    allowed = {int(i) for ids in prior_plan.values() if isinstance(ids, list) for i in ids}
    plan.pinned = [item for item in plan.pinned if item.tool_id in allowed]
    plan.searchable = [entry for entry in plan.searchable if entry.tool_id in allowed]
    plan.dependency = [entry for entry in plan.dependency if entry.tool_id in allowed]
    plan.skill_dependencies = {
        skill: [i for i in ids if i in allowed] for skill, ids in plan.skill_dependencies.items()
    }
    return plan


def build_deferred_pool(plan: RunToolPlan, request: ToolAssemblyRequest):
    """The pools of ``plan`` for ``DeferredToolsMiddleware``.

    Returned even when both pools are empty: the middleware then binds nothing
    but still writes this run's plan snapshot and clears the previous send's
    loads, so a later relay never reads an older send's snapshot.

    Searchable tools keep the personal switch; skill dependencies are exempt (AC-45).
    Each tool is initialised with the request's citation and image wiring.
    """
    from bisheng.linsight.domain.services.deferred_tools_middleware import DeferredToolPool

    wrap = {
        "citation_collector": request.citation_collector,
        "image_registry": request.image_registry,
        "citation_scope": request.citation_scope,
        "kb_image_stage": request.kb_image_stage,
    }
    exempt = {entry.tool_id for entry in plan.dependency}

    async def init_tool(entry: PoolEntry) -> BaseTool:
        try:
            tool = await ToolExecutor.init_by_tool_id(
                tool_id=entry.tool_id,
                app_id=request.app_type.value,
                app_name=request.app_type.value,
                app_type=request.app_type,
                user_id=request.user_id,
                require_personal_switch=entry.tool_id not in exempt,
            )
        except Exception as exc:
            raise RuntimeError(_chat_service()._handle_agent_tool_error(exc)) from exc
        return _finish_selected(tool, entry.tool_key, **wrap)

    return DeferredToolPool(
        searchable=list(plan.searchable),
        dependency=list(plan.dependency),
        skill_dependencies=dict(plan.skill_dependencies),
        tool_aliases=dict(plan.tool_aliases),
        snapshot=plan.snapshot(),
        init_tool=init_tool,
    )


class _DeferredWorkspaceExecutor:
    """A code executor whose workspace is prepared right before its first run (F004 决策 10).

    Every attribute other than ``run`` / ``arun`` is the wrapped executor's, so
    code that reads or sets ``workspace_prefix``, ``local_sync_path`` or calls
    ``close`` keeps working. Deep agents shallow-copy tools and share the
    executor, so the preparation is attached here and not to the tool object.
    """

    def __init__(self, inner: Any, prepare: Any):
        object.__setattr__(self, "_inner", inner)
        object.__setattr__(self, "_prepare", prepare)

    def __getattr__(self, name: str) -> Any:
        # Only reached for names this object does not have. Dunder lookups on a
        # half-built copy must fail here instead of recursing through ``_inner``.
        if name in ("_inner", "_prepare") or (name.startswith("__") and name.endswith("__")):
            raise AttributeError(name)
        return getattr(self._inner, name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._inner, name, value)

    async def arun(self, code: str, **options: Any) -> Any:
        await self._prepare()
        inner_arun = getattr(self._inner, "arun", None)
        if inner_arun is None:
            return await asyncio.to_thread(self._inner.run, code, **options)
        return await inner_arun(code, **options)

    def run(self, code: str) -> Any:
        # The unified runtime drives tools with ``ainvoke``, which reaches ``arun``.
        # A synchronous call cannot await the preparation: refuse it loudly, because
        # running without the workspace would write the files to a temporary directory.
        raise RuntimeError("the workspace-bound code interpreter of a direct run must be called asynchronously")


def _executor_owner(tool: BaseTool) -> BaseTool:
    """The tool object that really holds ``executor``.

    A platform tool reaches the model as ``ToolExecutor(tool_instance=<interpreter>)``.
    ``ToolExecutor.__getattr__`` forwards reads to the inner tool, so ``tool.executor``
    reads fine, but assigning it on the pydantic wrapper raises "object has no field".
    Walk down ``tool_instance`` to the object that declares the attribute.
    """
    owner = tool
    for _ in range(8):
        if "executor" in getattr(type(owner), "model_fields", {}) or "executor" in getattr(owner, "__dict__", {}):
            return owner
        inner = getattr(owner, "__dict__", {}).get("tool_instance")
        if not isinstance(inner, BaseTool):
            break
        owner = inner
    raise TypeError(f"cannot find the object holding the executor of tool {getattr(tool, 'name', tool)!r}")


def defer_workspace_preparation(tools: list[BaseTool], prepare: Any) -> int:
    """Run ``await prepare()`` before the first execution of each code interpreter in ``tools``.

    ``prepare`` must be idempotent: it is awaited before every execution. A run
    that never executes code never calls it, so nothing local is created and the
    workspace is not read (AC-34). Returns how many tools were wrapped.
    """
    wrapped = 0
    for tool in tools:
        executor = getattr(tool, "executor", None)
        if getattr(tool, "name", None) != CODE_INTERPRETER_TOOL_KEY or executor is None:
            continue
        if isinstance(executor, _DeferredWorkspaceExecutor):
            continue
        _executor_owner(tool).executor = _DeferredWorkspaceExecutor(executor, prepare)
        wrapped += 1
    return wrapped
