"""F035 Track A · TA-2: LangGraph chunk -> BaseEvent normalization layer.

``StreamEventMapper`` is a **pure translator**. It sits between
``agent.astream(stream_mode=["updates","messages","values"], subgraphs=True)``
and the existing ``LinsightWorkflowTask._handle_event`` dispatch table. It
converts raw LangGraph/deepagents chunks into the existing ``BaseEvent`` family
(``GenerateSubTask`` / ``TaskStart`` / ``TaskEnd`` / ``ExecStep`` /
``NeedUserInput``), which ``_handle_event`` then maps onto the 10 frozen
``MessageEventType`` values. The frontend LPOP side is therefore unchanged.

Design references (features/v2.6.0/035-linsight-task-mode/design.md):
- §3.2 position & responsibility
- §3.3 full mapping table + §3.3.1 task_id stability
- §3.4 ordering / idempotency
- §3.5 termination收口
- §3.7 boundary anomalies (reordering, orphan end, namespace, dedup)
- §4.3 interrupt -> NeedUserInput

Hard rule: this module touches **no Redis and no MySQL**. All side effects
remain in ``_handle_event`` so ordering and dual-write semantics stay
single-sourced.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from loguru import logger

from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.common.services.llm_error_classifier import classify_for_event
from bisheng.common.utils.think_tags import strip_reasoning_tags
from bisheng.linsight.domain.schemas import run_events
from bisheng_langchain.linsight.event import (
    BaseEvent,
    ExecStep,
    GenerateSubTask,
    NeedUserInput,
    TaskEnd,
    TaskStart,
)

# Output longer than this is truncated and flagged via extra_info.truncated
# (design §3.7 "超长截断"). Conservative default; the real value can be tuned.
_MAX_OUTPUT_CHARS = 8000

# Tool names whose ExecStep should render as a "knowledge" step_type
# (design §3.3 step_type variants; §5.2 knowledge RAG).
_KNOWLEDGE_TOOL_HINTS = ("search_knowledge", "knowledge_base", "knowledge_search")

# A reasoning model occasionally *writes* a tool call as plain text at the tail of
# its reasoning (e.g. ``play_search\n{"search_query": ...}``) instead of emitting a
# real function call. That leaks into the thinking row as raw text. Match a trailing
# ``<identifier>\n<json-object>`` block so we can strip only genuine pseudo-calls.
_PSEUDO_TOOL_TAIL = re.compile(r"\n[ \t]*[A-Za-z_][A-Za-z0-9_]*[ \t]*\n[ \t]*(\{.*\})[ \t]*$", re.DOTALL)


def _strip_pseudo_tool_call(text: str) -> str:
    """Drop a trailing ``toolname\\n{json}`` block a model wrote into its reasoning.

    Conservative: only strips when the tail's braces parse as JSON, so normal
    thinking that merely ends with prose (or unbalanced braces) is left intact.
    """
    if not text:
        return text
    match = _PSEUDO_TOOL_TAIL.search(text)
    if not match:
        return text
    try:
        json.loads(match.group(1))
    except (ValueError, TypeError):
        return text
    return text[: match.start()].rstrip()


def _stable_task_id(svid: str, content: str) -> str:
    """``md5(svid + ":" + content)[:8]`` — design §3.3.1 rule 1."""
    return hashlib.md5(f"{svid}:{content}".encode()).hexdigest()[:8]


# Todo statuses that count as delivered. A todo dropped from the plan AFTER it was
# completed stays completed — pruning the plan does not un-deliver work.
_TODO_DONE_STATUSES = frozenset({"completed", "done"})

# Status carried by the TaskEnd emitted for a todo the model pruned. Matches
# ``ExecuteTaskStatusEnum.TERMINATED`` (imported as a literal to keep this pure
# mapper free of the persistence layer); ``task_exec._handle_task_end`` maps it back.
_TODO_DROPPED_STATUS = "terminated"


def _truncate(text: str | None) -> tuple[str | None, bool]:
    if text is None:
        return None, False
    if len(text) <= _MAX_OUTPUT_CHARS:
        return text, False
    return text[:_MAX_OUTPUT_CHARS] + "…", True


_FILE_TITLE_RE = re.compile(r"<file_title>([^<]*)</file_title>")


def _knowledge_hit_titles(text: str | None) -> list[str]:
    """File titles a knowledge search hit, in order, without repeats.

    Read from the complete output before ``_truncate``: the client lists the hits
    from these titles, and a cut output would drop the hits past the cut.
    """
    titles: list[str] = []
    for match in _FILE_TITLE_RE.finditer(text or ""):
        title = match.group(1).strip()
        if title and title not in titles:
            titles.append(title)
    return titles


@dataclass
class _TodoProjection:
    """One projected todo item kept across ``write_todos`` updates."""

    task_id: str
    content: str
    status: str
    # Wording this row had before the update that produced this projection
    # rewrote it. Set only on that one update; None otherwise.
    previous_content: str | None = None


@dataclass
class _OpenCall:
    """Buffered tool-call *start* frame, keyed by call_id (design §3.4)."""

    # Emitted/persisted id — globally unique for this svid, see ``StreamContext.tool_seq``.
    call_id: str
    # The provider's own tool_call id. Every in-memory bookkeeping dict
    # (``open_calls`` / ``orphan_ends`` / ``tool_arg_buffers``) stays keyed by THIS,
    # because that is what comes back on ``ToolMessage.tool_call_id``.
    raw_call_id: str
    task_id: str
    name: str
    params: Any
    step_type: str
    call_reason: str | None
    namespace: str | None
    # B2: delegation goal of a main-graph ``task`` call, carried so the merged
    # end frame keeps the same extra_info["delegate_goal"] as its start frame.
    delegate_goal: str | None = None


@dataclass
class StreamContext:
    """Mutable per-run state carried by the mapper.

    Holds only translation bookkeeping — no I/O handles. Design §3.2.
    """

    svid: str
    # content/positional projection of the latest write_todos snapshot
    todos: list[_TodoProjection] = field(default_factory=list)
    # call_id -> open start frame, awaiting its end frame
    open_calls: dict[str, _OpenCall] = field(default_factory=dict)
    # call_id -> buffered orphan end payload (end arrived before start, §3.7)
    orphan_ends: dict[str, dict[str, Any]] = field(default_factory=dict)
    # call_id -> raw tool-call args JSON, REASSEMBLED from the token-delta
    # tool_call_chunks of the `messages` stream (§3.7 streamed tool-call
    # reassembly). A provider like DeepSeek streams a tool call's args across many
    # chunks; only the FIRST carries name+id (with args still empty), the rest
    # carry id='' arg-string deltas. Without this, a `task` delegation's goal
    # (args.description) is lost — the start frame is built from the first,
    # argless chunk. Keyed by call_id so a parallel multi-call burst stays split.
    tool_arg_buffers: dict[str, str] = field(default_factory=dict)
    # tool_call_chunks delta `index` -> call_id (the id is only present on the
    # FIRST delta of each call; later deltas carry only the index).
    tool_arg_index_to_id: dict[int, str] = field(default_factory=dict)
    # call_id of the OPEN thinking segment, keyed by namespace ("" == main graph,
    # ns None). A contiguous thinking stream within ONE namespace shares a call_id;
    # the segment is closed by any non-thinking chunk IN THAT namespace. Parallel
    # subagents (subgraphs=True) interleave their token streams, so a single shared
    # id folded every subagent's reasoning into one row, producing the char-level
    # interleaved garble ("The user用户 wants要求..."). Keyed by namespace so each
    # subagent's (and the main graph's) thinking accumulates in its own row.
    thinking_call_ids: dict[str, str] = field(default_factory=dict)
    # monotonic counter giving each thinking segment a distinct, stable call_id
    thinking_seq: int = 0
    # Per-mapper-instance discriminator mixed into every thinking call_id.
    #
    # ``thinking_seq`` restarts at 0 for every new mapper, and a mapper is built
    # fresh per RUN of the same session version (first execute, ask_user resume,
    # follow-up turn — all share one svid). Without this token the resumed run's
    # first thinking segment reuses ``thinking:<svid>:1``, and the persistence
    # layer treats a colliding call_id as the SAME segment: it concatenates the
    # new text onto the first run's and rewrites the row IN PLACE. That is what
    # welded reasoning from different runs into one block, spliced new text into
    # the middle of old text, and left history ordered against its own timestamps.
    run_token: str = field(default_factory=lambda: uuid4().hex[:8])
    # monotonic counter giving each TOOL call a distinct, stable call_id.
    #
    # A provider only has to make ``tool_calls[].id`` unique WITHIN one response —
    # the OpenAI contract is just "the id a ToolMessage refers back to", never a
    # cross-request guarantee. tokenrouter/kimi-k3 mints ``<tool_name>:<index>``
    # and restarts the index at 0 every turn, so ``bisheng_code_interpreter:0``
    # came back 156 times in one run. ``add_execution_task_step`` upserts by
    # call_id across the WHOLE history, so all 156 collapsed onto one row and the
    # step flow showed "运行代码 1 次". Mixed with ``run_token`` for the same reason
    # thinking ids are (see above): a mapper is per-RUN, so the counter alone would
    # collide again after an ask_user resume.
    tool_seq: int = 0
    # terminal收口 dedup: first terminal wins, later ones dropped (§3.7)
    terminated: bool = False


class StreamEventMapper:
    """Translate ``(mode, chunk)`` tuples into ``BaseEvent`` instances."""

    def __init__(self, svid: str):
        self.ctx = StreamContext(svid=svid)
        # F004: call_id -> the complete output of a main-graph tool call whose
        # event output was truncated. None (default) keeps nothing. A run driver
        # that stores the complete result sets this to a dict and pops each entry
        # when it has used it (``DirectRunner``); the emitted events do not change.
        self.full_outputs: dict[str, str] | None = None

    # -- public entry ------------------------------------------------------

    def normalize(
        self,
        mode: str,
        chunk: Any,
        namespace: tuple[str, ...] | None = None,
    ) -> list[BaseEvent]:
        """Map a single stream chunk to 0..N events.

        ``mode`` is one of ``updates`` / ``messages`` / ``values``. When
        ``subgraphs=True`` the caller threads the subgraph ``namespace`` tuple
        so subagent steps can be归并 under ``step_type="subagent"`` (§3.7).
        """
        # No more events are emitted after a terminal frame (§3.7 dedup;
        # interrupt交织 tail-chunk discard §3.7).
        if self.ctx.terminated:
            return []

        ns = self._namespace_str(namespace)
        try:
            if mode == "updates":
                result = self._handle_updates(chunk, ns)
            elif mode == "messages":
                result = self._handle_messages(chunk, ns)
            elif mode == "values":
                result = self._handle_values(chunk, ns)
            else:
                logger.warning("stream_event_mapper: unknown stream_mode=%s", mode)
                return []
        except Exception:
            # A malformed chunk must not crash the executor; log and skip.
            # Termination收口 is driven explicitly via terminate().
            logger.exception("stream_event_mapper failed on mode=%s", mode)
            return []

        # A contiguous thinking stream keeps one call_id; any other chunk
        # (tool call, answer text, todo update, …) closes the segment so the
        # next thinking block starts a fresh row. Close ONLY the segment of the
        # chunk's own namespace — parallel subagents interleave, and closing a
        # peer's open segment would re-merge their reasoning. Thinking chunks emit
        # a thinking ExecStep and must not reset their own segment.
        if not self._is_thinking_continuation(result):
            self.ctx.thinking_call_ids.pop(ns or "", None)
        return result

    @staticmethod
    def _is_thinking_continuation(events: list[BaseEvent]) -> bool:
        # A chunk that produced a thinking step continues its segment, even when a
        # refreshed delegation start frame (enriched) rides ahead of it in the same
        # result. A single chunk never yields both a thinking and a tool/knowledge
        # step, so presence of a thinking step is a sufficient signal.
        return any(isinstance(e, ExecStep) and e.step_type == "thinking" for e in events)

    def terminate(self, error: str | None = None, reason: str | None = None) -> list[tuple[str, dict[str, Any]]]:
        """Produce the terminal收口 pair (design §3.5).

        Returns a list of ``(message_event_type_value, data)`` tuples to be
        pushed by the executor. These have no 1:1 ``BaseEvent`` (mapping table
        rows 8 & 10) so they are emitted as raw event-type/data pairs rather
        than ``BaseEvent`` instances. Idempotent: the first call wins, later
        calls return ``[]`` so ``task_terminated`` is the single last frame.
        """
        if self.ctx.terminated:
            return []
        self.ctx.terminated = True

        out: list[tuple[str, dict[str, Any]]] = []
        if error is not None:
            out.append(("error_message", {"error": error}))
        out.append(
            (
                "task_terminated",
                {
                    "message": reason or error or "Task terminated",
                    "session_id": self.ctx.svid,
                },
            )
        )
        return out

    # -- updates mode ------------------------------------------------------

    def _handle_updates(self, chunk: Any, ns: str | None) -> list[BaseEvent]:
        if not isinstance(chunk, dict):
            return []

        # __interrupt__ surfaces at the tail of the updates stream (§4.3)
        if "__interrupt__" in chunk:
            return self._handle_interrupt(chunk["__interrupt__"])

        events: list[BaseEvent] = []
        # Each value is a per-node state delta; look for a todos write.
        for node_output in chunk.values():
            if not isinstance(node_output, dict):
                continue
            todos = node_output.get("todos")
            if todos is not None:
                # design #1 §5.2(a): a subagent carries its OWN write_todos
                # (TodoListMiddleware). Its todos arrive namespaced (ns set) and
                # would otherwise be merged into the main graph's single
                # ``ctx.todos`` via _diff_todos, polluting the main plan with
                # bogus GenerateSubTask/TaskStart/TaskEnd. Only the main graph
                # (ns is None) may drive the plan. Dropping namespaced updates is
                # also safe re: __interrupt__: subagents have NO interrupt source
                # by construction (design §3.1), so no __interrupt__ ever surfaces
                # under a namespace — only subagent *tool-call* steps do (those
                # are routed via the messages stream and still surface). This keeps
                # main-graph behavior identical.
                if ns:
                    continue
                events.extend(self._diff_todos(todos))
        return events

    def _handle_interrupt(self, interrupts: Any) -> list[BaseEvent]:
        """``{"__interrupt__": (Interrupt(value=...),)}`` -> NeedUserInput."""
        if not interrupts:
            return []
        first = interrupts[0] if isinstance(interrupts, (list, tuple)) else interrupts
        payload = getattr(first, "value", first)
        if not isinstance(payload, dict):
            payload = {"reason": str(payload)}

        # B2 segment-stream (段流重构 2026-06): all main-graph steps land in the
        # session pseudo task (id == svid). The implicit in_progress cursor is
        # gone — interrupts route to svid like every other main-graph step (§4.3).
        task_id = self.ctx.svid
        return [
            NeedUserInput(
                task_id=task_id,
                call_reason=payload.get("reason") or payload.get("call_reason") or "",
                params=payload.get("params"),
                step_type="call_user_input",
            )
        ]

    def _diff_todos(self, new_todos: list[dict[str, Any]]) -> list[BaseEvent]:
        """Two-pass diff alignment of write_todos snapshots (design §3.3.1; F004 决策 6).

        Pass 1 gives every new item whose wording is unchanged its old row back.
        Pass 2 lets the remaining new items inherit, by position, an old row that
        pass 1 left unclaimed (the model reworded it). Whatever is still unmatched
        is a new row. Doing both in ONE loop was wrong once users could edit the
        plan mid-run: an item inserted in the middle took the next row's id by
        position before that row had the chance to match by content, and every
        untouched row after it changed id.
        """
        old = self.ctx.todos
        used_old_idx: set[int] = set()
        items = [(str(item.get("content", "")), str(item.get("status", "pending"))) for item in new_todos]
        matched_old: list[_TodoProjection | None] = [None] * len(items)

        # Pass 1: exact content match
        for pos, (content, _status) in enumerate(items):
            for i, o in enumerate(old):
                if i not in used_old_idx and o.content == content:
                    matched_old[pos] = o
                    used_old_idx.add(i)
                    break
        # Pass 2: positional alignment (content rewritten)
        for pos in range(len(items)):
            if matched_old[pos] is None and pos < len(old) and pos not in used_old_idx:
                matched_old[pos] = old[pos]
                used_old_idx.add(pos)

        new_projection: list[_TodoProjection] = []
        newly_generated: list[_TodoProjection] = []
        renamed: list[_TodoProjection] = []
        status_events: list[BaseEvent] = []

        for (content, status), matched in zip(items, matched_old, strict=True):
            if matched is not None:
                proj = _TodoProjection(task_id=matched.task_id, content=content, status=status)
                new_projection.append(proj)
                if matched.content != content:
                    # Positional alignment reused an existing row id while the model
                    # REWROTE the wording. Re-announce it so the DB row's task_data
                    # (and therefore the panel after a refresh) follows the current
                    # plan instead of keeping the very first draft's title. The old
                    # wording rides along so the panel can show what was replaced.
                    proj.previous_content = matched.content
                    renamed.append(proj)
                status_events.extend(self._status_transition(matched.status, status, proj))
            else:
                proj = _TodoProjection(
                    task_id=_stable_task_id(self.ctx.svid, content),
                    content=content,
                    status=status,
                )
                new_projection.append(proj)
                newly_generated.append(proj)
                status_events.extend(self._status_transition(None, status, proj))

        # Todos that vanished from the new snapshot: the model pruned them from its
        # plan. Emit a terminal event so the DB row converges instead of sitting at
        # NOT_STARTED/IN_PROGRESS forever — measured on 180, a COMPLETED session left
        # 1 IN_PROGRESS + 2 NOT_STARTED behind and the panel was stuck at "4/7".
        # Rows that already reached a done state are left alone: they were delivered,
        # dropping them from the plan afterwards does not un-deliver them.
        terminated_events: list[BaseEvent] = [
            TaskEnd(
                task_id=o.task_id,
                name=o.content,
                status=_TODO_DROPPED_STATUS,
                answer="",
                # Non-empty data on purpose: _handle_task_end only refreshes
                # ``task_data`` when the event carries some, so this also repairs the
                # row's title on the way out.
                data={"id": o.task_id, "task_id": o.task_id, "name": o.content, "status": _TODO_DROPPED_STATUS},
            )
            for i, o in enumerate(old)
            if i not in used_old_idx and o.status not in _TODO_DONE_STATUSES
        ]
        # The todo projection drives TaskPanel signals (GenerateSubTask / TaskStart /
        # TaskEnd); it needs no in_progress cursor because steps are no longer
        # attributed to a todo (B2 段流重构 2026-06).
        self.ctx.todos = new_projection

        events: list[BaseEvent] = []
        if newly_generated or renamed:
            events.append(
                GenerateSubTask(
                    task_id=self.ctx.svid,
                    subtask=[
                        {
                            "id": p.task_id,
                            "task_id": p.task_id,
                            "name": p.content,
                            "status": p.status,
                            **({"previous_name": p.previous_content} if p.previous_content else {}),
                        }
                        for p in (*newly_generated, *renamed)
                    ],
                )
            )
        events.extend(status_events)
        events.extend(terminated_events)
        return events

    def _status_transition(self, old_status: str | None, new_status: str, proj: _TodoProjection) -> list[BaseEvent]:
        """Map a todo status change to TaskStart / TaskEnd (design §3.3.1.5)."""
        if old_status == new_status:
            return []
        if new_status == "in_progress":
            return [TaskStart(task_id=proj.task_id, name=proj.content)]
        if new_status in ("completed", "done"):
            return [
                TaskEnd(
                    task_id=proj.task_id,
                    name=proj.content,
                    status="success",
                    answer="",
                    data={},
                )
            ]
        return []

    # -- messages mode -----------------------------------------------------

    def _handle_messages(self, chunk: Any, ns: str | None) -> list[BaseEvent]:
        """``messages`` mode chunk is ``(message, metadata)``."""
        message = chunk[0] if isinstance(chunk, (list, tuple)) else chunk

        # Reassemble streamed tool-call args (token-delta tool_call_chunks). The
        # model streams a tool call's args across many chunks and only the FIRST
        # carries name+id; the start frame built from it therefore has empty args
        # (a `task` delegation lost its goal). Accumulate the deltas here.
        self._accumulate_tool_args(message)
        # A delegation whose streamed args JUST completed gets a refreshed start
        # frame carrying the now-known goal/params. Persistence upserts by call_id
        # (state_message_manager.add_execution_task_step), so this REPLACES the
        # goal-less start emitted when the call first surfaced — fixing both the
        # live WS view and the persisted history with one frame and no duplicate.
        enriched = self._reconcile_open_delegations()

        # Thinking stream: reasoning_content (DeepSeek-R1) or thinking blocks.
        if info := FailureContextAdapter.from_payload(getattr(message, "additional_kwargs", None)):
            enriched.append(
                ExecStep(
                    task_id=self.ctx.svid,
                    call_id=f"model_failure:{info['failure_id']}",
                    name="model_call",
                    call_reason="",
                    params=None,
                    output="Model call failed.",
                    step_type="tool",
                    status="end",
                    extra_info={"failure_info": info, **({"namespace": ns} if ns else {})},
                )
            )
        thinking = self._extract_thinking(message)
        # A whitespace-only delta is the model's own line break and MUST survive:
        # dropping it split the segment (``normalize`` closes a segment on any
        # non-thinking chunk, and a dropped chunk emitted nothing to keep it open),
        # and the frontend re-joins segments with "" — so the newline was gone for
        # good. "13. 未来展望" + "14. 封底" then read as one sentence whose "14. "
        # looked like a terminator, which is how the narration surfaced the bare
        # fragment "未来展望14.". Only forward it while a segment is already OPEN,
        # so leading whitespace never mints an empty thinking row of its own.
        if thinking and (thinking.strip() or self._has_open_thinking(ns)):
            return [*enriched, self._build_thinking_step(thinking, ns)]

        # Tool-call start frames live on AIMessage.tool_calls.
        tool_calls = getattr(message, "tool_calls", None)
        if tool_calls:
            return [*enriched, *self._handle_tool_starts(tool_calls, ns)]

        # Tool result -> end frame, keyed by tool_call_id.
        tool_call_id = getattr(message, "tool_call_id", None)
        if tool_call_id:
            return [*enriched, *self._handle_tool_end(message, tool_call_id, ns)]

        return enriched

    def _accumulate_tool_args(self, message: Any) -> None:
        """Append this chunk's tool_call_chunks arg-string deltas to per-call
        buffers (see ``StreamContext.tool_arg_buffers``).

        Only the first delta of a call carries ``id``; later deltas carry only
        ``index``, so an index->call_id map threads them together. Plain
        (non-chunk) messages have no tool_call_chunks and are skipped, so a
        provider that ships full args in one shot is unaffected.
        """
        chunks = getattr(message, "tool_call_chunks", None)
        if not chunks:
            return
        for tcc in chunks:
            if not isinstance(tcc, dict):
                continue
            index = tcc.get("index")
            cid = tcc.get("id")
            if cid:
                if index is not None:
                    self.ctx.tool_arg_index_to_id[index] = cid
                self.ctx.tool_arg_buffers.setdefault(cid, "")
            elif index is not None:
                cid = self.ctx.tool_arg_index_to_id.get(index)
            if not cid:
                continue
            self.ctx.tool_arg_buffers[cid] = self.ctx.tool_arg_buffers.get(cid, "") + (tcc.get("args") or "")

    def _parse_arg_buffer(self, raw_call_id: str) -> dict[str, Any] | None:
        """Parse a call's reassembled arg buffer once it is a complete JSON object.

        Returns ``None`` while the buffer is still partial (mid-stream JSON does
        not parse) — strict ``json.loads`` succeeds only when the object closes,
        so this fires exactly once per call, when its args finish streaming.
        """
        raw = self.ctx.tool_arg_buffers.get(raw_call_id)
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return data if isinstance(data, dict) else None

    def _enrich_delegation_from_buffer(self, open_call: _OpenCall) -> bool:
        """Fill an open ``task`` delegation's goal/params from its reassembled args.

        Idempotent: returns ``False`` (no-op) once the goal is already set, for a
        non-delegation call, or while the args buffer is still incomplete. Returns
        ``True`` only on the transition empty -> goal-known, so the caller emits
        exactly one refreshed start frame per delegation.
        """
        if open_call.step_type != "subagent" or open_call.delegate_goal:
            return False
        # RAW id: ``tool_arg_buffers`` is filled by _accumulate_tool_args from the
        # provider's own chunk ids, so the minted call_id would never hit.
        args = self._parse_arg_buffer(open_call.raw_call_id)
        if not args:
            return False
        goal = args.get("description") or args.get("instruction") or ""
        if not goal:
            return False
        open_call.delegate_goal = goal
        open_call.call_reason = goal
        open_call.params = args
        open_call.name = str(args.get("subagent_type") or open_call.name or "general-purpose")
        return True

    def _reconcile_open_delegations(self) -> list[BaseEvent]:
        """Emit a refreshed start frame for each delegation whose args just completed."""
        events: list[BaseEvent] = []
        for open_call in self.ctx.open_calls.values():
            if not self._enrich_delegation_from_buffer(open_call):
                continue
            extra_info: dict[str, Any] = {"truncated": False, "delegate_goal": open_call.delegate_goal}
            if open_call.namespace:
                extra_info["namespace"] = open_call.namespace
            events.append(
                ExecStep(
                    task_id=open_call.task_id,
                    call_id=open_call.call_id,
                    name=open_call.name,
                    call_reason=open_call.call_reason or "",
                    params=open_call.params,
                    output=None,
                    step_type=open_call.step_type,
                    status="start",
                    extra_info=extra_info,
                )
            )
        return events

    def _handle_tool_starts(self, tool_calls: list[dict[str, Any]], ns: str | None) -> list[BaseEvent]:
        events: list[BaseEvent] = []
        # B2: every tool step (write_todos included) lands in the session bucket;
        # write_todos surfaces as a visible ExecStep and serves as the frontend's
        # segment boundary (段流重构 2026-06).
        task_id = self.ctx.svid
        for tc in tool_calls:
            raw_call_id = tc.get("id") or tc.get("call_id")
            if not raw_call_id:
                continue
            # Mint the id we emit and persist. The provider's id is only unique
            # within one response (see StreamContext.tool_seq), and the persistence
            # layer upserts by call_id across the whole history — so a colliding id
            # silently overwrites an earlier, unrelated call. Keeping the raw id as
            # the prefix leaves the row greppable ("which tool, which turn").
            self.ctx.tool_seq += 1
            call_id = f"{raw_call_id}#{self.ctx.run_token}:{self.ctx.tool_seq}"
            name = tc.get("name", "")
            args = tc.get("args")
            step_type = self._infer_step_type(name, ns)
            # call_reason is no longer model-injected — deepagents' native output
            # carries no per-step title, so for ordinary tool rows we leave it
            # empty and let the frontend fall back to the tool display name.
            call_reason = ""

            # B2: the main-graph (ns is None) ``task`` tool IS the delegation
            # boundary. Re-shape that single row into a subagent delegation:
            # surface the delegated subagent name (subagent_type, default
            # "general-purpose") instead of the literal "task", and carry the
            # delegation goal (description/instruction) into both call_reason and
            # extra_info["delegate_goal"] so the frontend can label the team
            # group header. This is NOT a precise goal<->subgraph-ns binding
            # (deepagents bursts parallel delegations with no shared id); it is
            # only the per-row delegation goal of THIS task call.
            extra_info: dict[str, Any] = {"truncated": False}
            delegate_goal: str | None = None
            if ns is None and (name or "").lower() == "task":
                args_dict = args if isinstance(args, dict) else {}
                subagent_type = args_dict.get("subagent_type") or "general-purpose"
                # deepagents' TaskToolSchema uses "description"; tolerate the
                # legacy "instruction" key as a safe fallback.
                delegate_goal = args_dict.get("description") or args_dict.get("instruction") or ""
                name = str(subagent_type)
                call_reason = delegate_goal
                extra_info["delegate_goal"] = delegate_goal

            open_call = _OpenCall(
                call_id=call_id,
                raw_call_id=raw_call_id,
                task_id=task_id,
                name=name,
                params=args,
                step_type=step_type,
                call_reason=call_reason,
                namespace=ns,
                delegate_goal=delegate_goal,
            )
            # An earlier call with the SAME provider id is still open — it never got
            # an end frame (HITL park, recursion cut, budget refusal) and is now
            # being displaced. Its half-written arg buffer would otherwise keep
            # accumulating under this call's deltas: usually that just fails
            # json.loads and the delegation goal degrades to empty, but a leftover
            # that happens to CLOSE against this call's first fragment parses fine
            # and hands us the previous call's goal. Drop it here — this is the one
            # moment we can tell "stale" from "mid-stream", because a normally
            # finished call was popped by its end frame. Deltas that follow refill
            # the buffer from scratch.
            if raw_call_id in self.ctx.open_calls:
                self.ctx.tool_arg_buffers.pop(raw_call_id, None)
            # Keyed by the RAW id: the end frame arrives as ToolMessage.tool_call_id,
            # which carries the provider's value, not ours.
            self.ctx.open_calls[raw_call_id] = open_call

            if ns:
                extra_info["namespace"] = ns

            events.append(
                ExecStep(
                    task_id=task_id,
                    call_id=call_id,
                    name=name,
                    call_reason=call_reason or "",
                    params=args,
                    output=None,
                    step_type=step_type,
                    status="start",
                    extra_info=extra_info,
                )
            )

            # An orphan end may already be buffered for this call_id (§3.7).
            buffered = self.ctx.orphan_ends.pop(raw_call_id, None)
            if buffered is not None:
                events.append(self._build_end_step(open_call, buffered))
        return events

    def _handle_tool_end(self, message: Any, raw_call_id: str, ns: str | None) -> list[BaseEvent]:
        """Close the open call ``ToolMessage.tool_call_id`` points at.

        ``raw_call_id`` is the PROVIDER's id — every dict touched here is keyed by
        it. The emitted frame's id comes from ``open_call.call_id`` (the minted,
        globally-unique one), so start and end still merge into a single history row.
        """
        # A string artifact is the tool's full output for display (F028: the
        # knowledge tool); the content may be an offloaded preview by now.
        artifact = getattr(message, "artifact", None)
        output = artifact if isinstance(artifact, str) else self._message_text(message)
        payload = {"output": output}

        open_call = self.ctx.open_calls.pop(raw_call_id, None)
        if open_call is None:
            # End arrived before start — buffer it (§3.7 reordering).
            self.ctx.orphan_ends[raw_call_id] = payload
            return []
        # Last-chance goal/params fill: if _reconcile_open_delegations never ran
        # for this call (e.g. the args finished streaming in the same chunk that
        # also carried the tool result), recover them from the buffer so the end
        # frame still carries the delegation goal. The buffer is then disposable.
        self._enrich_delegation_from_buffer(open_call)
        # A streamed ordinary tool call surfaced with empty args (only the first
        # delta carries name+id); its reassembled args are complete by now.
        if not open_call.params:
            open_call.params = self._parse_arg_buffer(raw_call_id) or open_call.params
        self.ctx.tool_arg_buffers.pop(raw_call_id, None)
        return [self._build_end_step(open_call, payload)]

    def _build_end_step(self, open_call: _OpenCall, payload: dict[str, Any]) -> ExecStep:
        output, truncated = _truncate(payload.get("output"))
        if truncated and self.full_outputs is not None and not open_call.namespace:
            self.full_outputs[open_call.call_id] = payload["output"]
        extra_info: dict[str, Any] = {"truncated": truncated}
        if open_call.step_type == "knowledge" and (hits := _knowledge_hit_titles(payload.get("output"))):
            extra_info["hits"] = hits
        if info := FailureContextAdapter.from_payload(payload.get("output")):
            extra_info["failure_info"] = info
        if open_call.delegate_goal is not None:
            extra_info["delegate_goal"] = open_call.delegate_goal
        if open_call.namespace:
            extra_info["namespace"] = open_call.namespace
        return ExecStep(
            task_id=open_call.task_id,
            call_id=open_call.call_id,
            name=open_call.name,
            call_reason=open_call.call_reason or "",
            params=open_call.params,
            output=output,
            step_type=open_call.step_type,
            status="end",
            extra_info=extra_info,
        )

    def _build_thinking_step(self, text: str, ns: str | None) -> ExecStep:
        output, truncated = _truncate(text)
        extra_info: dict[str, Any] = {"is_thinking": True, "truncated": truncated}
        if ns:
            extra_info["namespace"] = ns
        # B2: thinking rows land in the session bucket (id == svid) too.
        task_id = self.ctx.svid
        # thinking has no tool call_id. ``messages`` mode streams it token-by-token,
        # so hashing the per-chunk delta would mint a new id every frame and the
        # frontend (merge-by-call_id) would render one row per token. Instead keep
        # a single id for the whole contiguous thinking stream of THIS namespace;
        # ``normalize`` resets that namespace's segment once a non-thinking chunk
        # closes it, so a thinking block resuming after a tool call gets a fresh
        # row, and parallel subagents never share an id (no interleaved garble).
        # ``run_token`` keeps the id unique across RUNS of the same svid as well —
        # see StreamContext.run_token for why a collision there is destructive.
        key = ns or ""
        call_id = self.ctx.thinking_call_ids.get(key)
        if call_id is None:
            self.ctx.thinking_seq += 1
            call_id = f"thinking:{task_id}:{self.ctx.run_token}:{self.ctx.thinking_seq}"
            self.ctx.thinking_call_ids[key] = call_id
        return ExecStep(
            task_id=task_id,
            call_id=call_id,
            name="thinking",
            call_reason="",
            params={},
            output=output,
            step_type="thinking",
            status="end",
            extra_info=extra_info,
        )

    # -- values mode -------------------------------------------------------

    def _handle_values(self, chunk: Any, ns: str | None) -> list[BaseEvent]:
        """Full state snapshot. Used as fallback/裁决 source by the executor's
        terminal收口; no incremental events are emitted from it here to avoid
        duplicate frames (§3.4). The snapshot is consumed by the executor for
        final_result assembly outside the mapper.
        """
        return []

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _namespace_str(namespace: tuple[str, ...] | None) -> str | None:
        if not namespace:
            return None
        # langgraph subgraph namespace is a tuple of "<node>:<idx>" segments.
        return "|".join(str(n) for n in namespace) if len(namespace) > 1 else str(namespace[0])

    def _infer_step_type(self, name: str, ns: str | None) -> str:
        # The deepagents `task` tool IS the delegation boundary — it spawns the
        # "general-purpose" researcher subagent. ONLY that call renders as a
        # subagent delegation row.
        #
        # Everything a subagent then runs *inside* its subgraph carries a namespace
        # (subgraphs=True), but those are ordinary tool/knowledge calls — NOT
        # delegations. Tagging each one step_type="subagent" made the UI render a
        # bogus "委派 1 个 ls/glob 子智能体" row per internal tool. Keep their real
        # type instead; the namespace still rides in extra_info so the frontend can
        # attribute them to their owning subagent.
        lowered = (name or "").lower()
        if lowered == "task":
            return "subagent"
        if any(hint in lowered for hint in _KNOWLEDGE_TOOL_HINTS):
            return "knowledge"
        return "tool"

    def _has_open_thinking(self, ns: str | None) -> bool:
        """Is a thinking segment currently accumulating for this namespace?"""
        return (ns or "") in self.ctx.thinking_call_ids

    @staticmethod
    def _extract_thinking(message: Any) -> str | None:
        # DeepSeek-R1 style
        kwargs = getattr(message, "additional_kwargs", None)
        if isinstance(kwargs, dict) and kwargs.get("reasoning_content"):
            # Filter out a pseudo tool-call the model may have written into its
            # reasoning text (偶现) so it doesn't show as a raw blob in the thinking row.
            reasoning = _strip_pseudo_tool_call(str(kwargs["reasoning_content"]))
            # qwen3.5 & co. leave <think>/</think> boundary markers inside the
            # reasoning stream (a reasoning-parser boundary artifact); strip the
            # markers while keeping the reasoning, so they don't leak as bare
            # tags into the narration. A marker-only chunk (e.g. a lone "<think>",
            # or a stream-truncated "<think") reduces to EMPTY -> emit nothing.
            # Whitespace is NOT empty: a "\n" delta is a real line break in the
            # model's reasoning and is forwarded (the caller decides whether a
            # segment is open to receive it).
            reasoning = strip_reasoning_tags(reasoning)
            return reasoning or None
        # Anthropic thinking blocks in content list
        content = getattr(message, "content", None)
        if isinstance(content, list):
            chunks = [
                b.get("thinking") or b.get("text")
                for b in content
                if isinstance(b, dict) and b.get("type") == "thinking"
            ]
            chunks = [c for c in chunks if c]
            if chunks:
                joined = strip_reasoning_tags("".join(chunks))
                return joined or None
        return None

    @staticmethod
    def _message_text(message: Any) -> str:
        content = getattr(message, "content", message)
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for block in content:
                if isinstance(block, dict):
                    parts.append(block.get("text", ""))
                else:
                    parts.append(str(block))
            return "".join(parts)
        return str(content)


# ==========================================================================
# F004 unified run events — the mapper's second, opt-in output (design §4.3)
# ==========================================================================

# Receives one unified event ``{type, data, run_id?}``. In production this is
# ``EventWriter.emit`` (or a wrapper around ``RunEventStream.append``); the mapper
# itself still touches no Redis.
UnifiedSink = Callable[[dict[str, Any]], Awaitable[Any]]

_PLAN_STATUS_BY_TODO_STATUS = {
    "pending": run_events.PLAN_PENDING,
    "in_progress": run_events.PLAN_IN_PROGRESS,
    "completed": run_events.PLAN_COMPLETED,
    "done": run_events.PLAN_COMPLETED,
}

_ASK_USER_TOOL_NAME = "ask_user"


class UnifiedEventOutput:
    """Turn what a ``StreamEventMapper`` produces into unified run events.

    The legacy output is untouched: ``feed`` calls ``mapper.normalize`` exactly as
    the WebSocket path does and returns the same ``BaseEvent`` list, so a run
    driver can keep persisting with them (design 决策 8) while every event also
    goes to the unified channel through ``sink``.

    Mapping:

    - ``GenerateSubTask`` / ``TaskStart`` / ``TaskEnd`` -> one ``plan`` event
      carrying the WHOLE plan, read from the mapper's own ``ctx.todos``;
    - ``ExecStep`` -> ``thinking`` (a delta) or ``tool_call`` (start / end);
    - ``NeedUserInput`` -> ``ask_user``;
    - answer text of the main graph -> ``text`` (the legacy output has no event
      for it: deep research takes its answer from the final state instead).

    Run lifecycle and the events the mapper cannot see (``queued``, ``steer_*``,
    ``file``, ``ask_user_answered``) are emitted through the helper methods.
    After a terminal event nothing else is sent.

    State kept here is translation bookkeeping of ONE run in ONE process, like
    ``StreamContext``. The accumulated run state lives in the Redis snapshot the
    sink maintains.
    """

    def __init__(self, mapper: StreamEventMapper, sink: UnifiedSink, *, run_id: str | None = None):
        self.mapper = mapper
        self.run_id = run_id
        self._sink = sink
        self._ended = False
        # task_id -> wording before the most recent rewrite. The mapper reports it
        # only on the update that reworded the row; a full snapshot must keep
        # showing it afterwards (AC-10).
        self._previous_content: dict[str, str] = {}
        # task_id -> (position in the last emitted plan, row) for rows the model
        # dropped. They are gone from ``ctx.todos`` but stay in the plan as
        # ``cancelled`` (AC-11).
        self._cancelled: dict[str, tuple[int, run_events.PlanItem]] = {}
        self._plan_ids: list[str] = []

    def seed_plan(self, items: list[Any] | None) -> None:
        """Take over the plan of a run that continues with a new mapper.

        A run that resumes after ``ask_user`` gets a fresh mapper and a fresh
        output. ``items`` is the plan of the Redis snapshot (the last ``plan``
        event). Seeding keeps row ids stable across the pause and keeps the
        cancelled rows and the ``previous_content`` of reworded rows.
        """
        todos: list[_TodoProjection] = []
        self._plan_ids = []
        for position, raw in enumerate(items or []):
            item = raw if isinstance(raw, run_events.PlanItem) else run_events.PlanItem.model_validate(raw)
            self._plan_ids.append(item.id)
            if item.previous_content:
                self._previous_content[item.id] = item.previous_content
            if item.status == run_events.PLAN_CANCELLED:
                self._cancelled[item.id] = (position, item)
            else:
                todos.append(_TodoProjection(task_id=item.id, content=item.content, status=item.status))
        self.mapper.ctx.todos = todos

    # -- stream ------------------------------------------------------------

    async def feed(self, mode: str, chunk: Any, namespace: tuple[str, ...] | None = None) -> list[BaseEvent]:
        """Normalize one stream chunk, publish its unified events, return the legacy ones."""
        if self._ended or self.mapper.ctx.terminated:
            return []
        events = self.mapper.normalize(mode, chunk, namespace)
        unified = self.convert(events)
        text = self._answer_text(mode, chunk, namespace)
        if text:
            # Reasoning of the same chunk comes before the answer it led to; a tool
            # call announced by the same message comes after its lead-in text.
            position = max(
                (i + 1 for i, event in enumerate(unified) if event["type"] == run_events.THINKING),
                default=0,
            )
            unified.insert(position, self._event(run_events.TEXT, run_events.TextData(text=text)))
        for event in unified:
            await self._emit(event)
        return events

    def convert(self, events: list[BaseEvent]) -> list[dict[str, Any]]:
        """Map the mapper's ``BaseEvent`` output of one chunk to unified events."""
        out: list[dict[str, Any]] = []
        plan_position: int | None = None
        for event in events:
            if isinstance(event, (GenerateSubTask, TaskStart, TaskEnd)):
                if isinstance(event, TaskEnd) and event.status == _TODO_DROPPED_STATUS:
                    self._note_cancelled(event)
                if plan_position is None:
                    plan_position = len(out)
            elif isinstance(event, NeedUserInput):
                out.append(self._ask_user_event(event))
            elif isinstance(event, ExecStep):
                out.append(self._step_event(event))
        if plan_position is not None:
            # One snapshot per chunk, however many rows changed in it.
            out.insert(plan_position, self._plan_event())
        return out

    # -- lifecycle and events the mapper cannot see -------------------------

    async def run_started(self, data: dict[str, Any] | None = None) -> None:
        await self._emit(self._event(run_events.RUN_STARTED, data))

    async def run_finished(self, data: dict[str, Any] | None = None) -> None:
        await self._emit_terminal(self._event(run_events.RUN_FINISHED, data))

    async def run_stopped(self, reason: str | None = None, unread_messages: list[dict[str, Any]] | None = None) -> None:
        """``run_stopped`` with ``{reason, status: "stopped", unread_messages}`` (design §7 items 2, 6)."""
        await self._emit_terminal(
            self._event(run_events.RUN_STOPPED, run_events.stopped_data(unread_messages, reason=reason or "user"))
        )

    async def run_failed(self, error: BaseException | str) -> None:
        """Publish ``run_failed`` with deep research's error-card fields.

        Same classification and redaction as ``task_exec._handle_task_failure``:
        ``code`` / ``reason`` come from ``classify_for_event`` (a registered
        business error code in the cause chain wins), ``detail`` and
        ``reference_id`` from ``FailureContextAdapter``.
        """
        classified = classify_for_event(error)
        if isinstance(error, BaseException):
            payload = FailureContextAdapter.public_payload(
                {"error_code": classified.error_code, "error_type": classified.error_type}, exc=error
            )
            failure_info = payload.get("failure_info")
            data = run_events.RunFailedData(
                code=payload["error_code"],
                reason=payload["error_type"],
                detail=payload["detail"],
                # A dependency failure is found by its failure_id; a business error
                # code needs no reference, so that case stays None.
                reference_id=payload.get("reference_id") or (failure_info or {}).get("failure_id"),
                failure_info=failure_info,
            )
        else:
            data = run_events.RunFailedData(
                code=classified.error_code,
                reason=classified.error_type,
                detail=FailureContextAdapter.public_text(error),
                reference_id=None,
            )
        await self._emit_terminal(self._event(run_events.RUN_FAILED, data))

    async def queued(self, position: int) -> None:
        await self._emit(self._event(run_events.QUEUED, run_events.QueuedData(position=position)))

    async def steer_accepted(self, message_id: str) -> None:
        await self._emit(self._event(run_events.STEER_ACCEPTED, run_events.SteerData(message_id=message_id)))

    async def steer_read(self, message_id: str) -> None:
        await self._emit(self._event(run_events.STEER_READ, run_events.SteerData(message_id=message_id)))

    async def ask_user_answered(self, call_id: str | None = None, answer: Any = None) -> None:
        await self._emit(
            self._event(run_events.ASK_USER_ANSWERED, run_events.AskUserAnsweredData(call_id=call_id, answer=answer))
        )

    async def file(
        self, *, file_id: str, name: str, path: str, size: int | None = None, source: str | None = None
    ) -> None:
        await self._emit(
            self._event(
                run_events.FILE, run_events.FileData(file_id=file_id, name=name, path=path, size=size, source=source)
            )
        )

    # -- internals ----------------------------------------------------------

    def _event(self, event_type: str, data: Any = None) -> dict[str, Any]:
        return run_events.make_event(event_type, data, run_id=self.run_id)

    async def _emit(self, event: dict[str, Any]) -> None:
        if self._ended:
            return
        await self._sink(event)

    async def _emit_terminal(self, event: dict[str, Any]) -> None:
        # First terminal event wins, like ``StreamEventMapper.terminate``.
        if self._ended:
            return
        await self._sink(event)
        self._ended = True

    def _plan_event(self) -> dict[str, Any]:
        items: list[run_events.PlanItem] = []
        for todo in self.mapper.ctx.todos:
            if todo.previous_content:
                self._previous_content[todo.task_id] = todo.previous_content
            # The model put a dropped row back with the same wording (same id).
            self._cancelled.pop(todo.task_id, None)
            if not todo.content.strip():
                # A model that writes a plan row without text is misbehaving
                # (measured once with qwen3.8-max, design 决策 6). Show it as it is
                # and leave a trace; do not invent a title.
                logger.warning(
                    "unified_event_output: plan row without text svid={} task_id={}",
                    self.mapper.ctx.svid,
                    todo.task_id,
                )
            items.append(
                run_events.PlanItem(
                    id=todo.task_id,
                    content=todo.content,
                    previous_content=self._previous_content.get(todo.task_id),
                    status=_PLAN_STATUS_BY_TODO_STATUS.get(todo.status, run_events.PLAN_PENDING),
                )
            )
        cancelled_ids = set(self._cancelled)
        for position, item in sorted(self._cancelled.values(), key=lambda entry: entry[0]):
            items.insert(min(position, len(items)), item)
        self._plan_ids = [item.id for item in items]
        self._cancelled = {item.id: (i, item) for i, item in enumerate(items) if item.id in cancelled_ids}
        return self._event(run_events.PLAN, run_events.PlanData(items=items))

    def _note_cancelled(self, event: TaskEnd) -> None:
        """Keep a row the model dropped, at the place it had in the last plan."""
        task_id = event.task_id
        position = self._plan_ids.index(task_id) if task_id in self._plan_ids else len(self._plan_ids)
        self._cancelled[task_id] = (
            position,
            run_events.PlanItem(
                id=task_id,
                content=event.name,
                previous_content=self._previous_content.get(task_id),
                status=run_events.PLAN_CANCELLED,
            ),
        )

    def _step_event(self, step: ExecStep) -> dict[str, Any]:
        extra_info = dict(step.extra_info or {})
        if step.step_type == "thinking":
            return self._event(
                run_events.THINKING,
                run_events.TextData(
                    text=step.output or "", call_id=step.call_id, namespace=extra_info.get("namespace")
                ),
            )
        return self._event(
            run_events.TOOL_CALL,
            run_events.ToolCallData(
                call_id=step.call_id,
                name=step.name,
                status="end" if step.status == "end" else "start",
                step_type=step.step_type or "tool",
                call_reason=step.call_reason or "",
                params=step.params,
                output=step.output,
                extra_info=extra_info,
            ),
        )

    def _ask_user_event(self, event: NeedUserInput) -> dict[str, Any]:
        params = event.params if isinstance(event.params, dict) else {}
        questions = []
        for call in params.get("tool_calls") or []:
            if not isinstance(call, dict):
                continue
            args = call.get("args") if isinstance(call.get("args"), dict) else {}
            when = args.get("when")
            questions.append(
                run_events.AskUserQuestion(
                    id=str(call["id"]) if call.get("id") is not None else None,
                    question=str(args.get("question") or ""),
                    options=[str(option) for option in args.get("options") or []],
                    multiple=bool(args.get("multiple")),
                    when=run_events.AskUserCondition(**when) if isinstance(when, dict) else None,
                )
            )
        return self._event(
            run_events.ASK_USER,
            run_events.AskUserData(
                call_id=self._ask_user_call_id(), reason=event.call_reason or "", questions=questions
            ),
        )

    def _ask_user_call_id(self) -> str:
        """Id of the ``ask_user`` tool call that is waiting for the answer.

        An interrupt carries no tool-call id, but the call that raised it is the
        one the mapper still holds open (it got a start frame and no end frame).
        """
        ctx = self.mapper.ctx
        for open_call in reversed(list(ctx.open_calls.values())):
            if open_call.name == _ASK_USER_TOOL_NAME and not open_call.namespace:
                return open_call.call_id
        # An interrupt that did not come from the ask_user tool.
        return f"ask_user:{ctx.svid}:{ctx.run_token}"

    @staticmethod
    def _answer_text(mode: str, chunk: Any, namespace: tuple[str, ...] | None) -> str | None:
        """Answer text of a main-graph model message in the ``messages`` stream.

        A subagent's text is an intermediate result for the main graph, not the
        answer, so namespaced chunks are skipped. Thinking blocks are not text.
        """
        if mode != "messages" or namespace:
            return None
        message = chunk[0] if isinstance(chunk, (list, tuple)) and chunk else chunk
        if getattr(message, "type", None) not in ("ai", "AIMessageChunk"):
            return None
        content = getattr(message, "content", None)
        if isinstance(content, str):
            return content or None
        if isinstance(content, list):
            parts = [
                str(block.get("text") or "")
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            ]
            return "".join(parts) or None
        return None
