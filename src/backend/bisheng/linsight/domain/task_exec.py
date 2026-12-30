import asyncio
import os
import re
import shutil
import time
import traceback
from collections.abc import Callable
from contextlib import asynccontextmanager
from contextvars import Token
from datetime import datetime

from langchain_core.language_models import BaseChatModel
from langgraph.errors import GraphRecursionError
from loguru import logger

from bisheng.api.services.invite_code.invite_code import InviteCodeService
from bisheng.common.services.config_service import settings
from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.common.services.llm_error_classifier import ErrorType, classify_for_event, unwrap
from bisheng.core.cache.utils import CACHE_DIR, create_cache_folder_async, resolve_inside
from bisheng.core.context.tenant import bypass_tenant_filter, current_tenant_id, set_current_tenant_id
from bisheng.core.external.http_client.http_client_manager import get_http_client
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.linsight.domain import utils as linsight_execute_utils
from bisheng.linsight.domain.models.linsight_execute_task import (
    ExecuteTaskStatusEnum,
    ExecuteTaskTypeEnum,
    LinsightExecuteTask,
    LinsightExecuteTaskDao,
)
from bisheng.linsight.domain.models.linsight_session_version import (
    LinsightSessionVersion,
    LinsightSessionVersionDao,
    SessionVersionStatusEnum,
    get_run_thread_id,
    has_stored_run_thread_id,
    set_run_thread_id,
)
from bisheng.linsight.domain.services import run_metrics
from bisheng.linsight.domain.services.agent_factory import _resolve_model, create_linsight_agent
from bisheng.linsight.domain.services.binary_content_guard import CODE_INTERPRETER_TOOL
from bisheng.linsight.domain.services.memory_turns import LinsightMemoryRound, redact_exec_step
from bisheng.linsight.domain.services.resilience_middleware import _MAX_STATE_ONLY_REFUNDS
from bisheng.linsight.domain.services.run_event_stream import EventWriter, RunEventStream
from bisheng.linsight.domain.services.state_message_manager import (
    LinsightStateMessageManager,
    MessageData,
    MessageEventType,
)
from bisheng.linsight.domain.services.stream_event_mapper import StreamEventMapper, UnifiedEventOutput
from bisheng.linsight.domain.services.text_handle_rewriter import TextHandleRewriter
from bisheng.linsight.domain.services.tool_loop_middleware import LinsightToolLoopError
from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl
from bisheng.linsight.domain.services.workspace_backend import (
    LARGE_TOOL_RESULTS_DIR,
    OUTPUT_DIR,
    UPLOADS_DIR,
    copy_workspace_prefix,
    workspace_prefix_for,
)
from bisheng.llm.domain.services.privacy_settings import pin_async_policy, privacy_turn
from bisheng_langchain.gpts.tools.code_interpreter.local_run_registry import release_local_run
from bisheng_langchain.linsight.const import TaskStatus
from bisheng_langchain.linsight.event import BaseEvent, ExecStep, GenerateSubTask, NeedUserInput, TaskEnd, TaskStart


class TaskExecutionError(Exception):
    """Task Execution Exception"""

    pass


class UserTerminationError(Exception):
    """User proactively terminates exceptions"""

    pass


# Task already in progress Exception
class TaskAlreadyInProgressError(Exception):
    """Task already in progress Exception"""

    pass


# Exclusive driver lock per session_version_id: a ``LEASE_SECONDS`` key the run
# renews together with its conversation lease (``_unified_run_scope``).
LINSIGHT_RUN_LOCK_KEY_PREFIX = "linsight:run_lock:"
# Pause between attempts of a resume that found the driver lock still held.
_RESUME_LOCK_RETRY_SECONDS = 1.0


class ConversationBusyError(TaskAlreadyInProgressError):
    """Another run holds the conversation; this run's queue item now waits for it (F004).

    Not a failure: the run record stays as it is and the run starts when the
    holder ends (``RunDispatchService.claim_or_wait``). A subclass of
    ``TaskAlreadyInProgressError`` so every entry point leaves the record alone.
    """


async def ensure_linsight_permission_runtime(manager=None) -> dict:
    """Initialize and verify Linsight's single F048 runtime pin."""

    if manager is None:
        if not settings.openfga.enabled:
            raise RuntimeError("linsight permission runtime is disabled")
        from bisheng.permission.application.process_runtime import ensure_f048_process_runtime_ready

        return await ensure_f048_process_runtime_ready(expected_role="linsight")

    instance = await manager.async_get_instance()
    healthy = bool(instance) and await manager.heartbeat()
    readiness = manager.readiness()
    if not healthy or not readiness.get("ready") or readiness.get("instance_role") != "linsight":
        raise RuntimeError("linsight permission runtime is not ready")
    return readiness


# Apology preambles prepended to a salvaged partial result, keyed to the REAL
# abort cause. Followed by the model's intermediate analysis so the user still
# gets meaningful output instead of a raw error.
#
# Why two: a single "模型未能正确调用写入工具" string used to cover both causes,
# and it was wrong every time it shipped — in the whole worker log the salvage
# path fired only on GraphRecursionError, never once on the tool-loop breaker.
# Blaming the write tool for a step-budget exhaustion sent everyone (users and
# us) down the wrong diagnostic path.
_PARTIAL_RESULT_PREAMBLE_TOOL_LOOP = (
    "抱歉，在生成报告文件时遇到问题，模型未能正确调用写入工具。以下是已完成的分析内容："
)
_PARTIAL_RESULT_PREAMBLE_STEP_LIMIT = "抱歉，任务执行步骤数已达上限，未能完全收尾。以下是已完成的内容："
# Third cause, same lesson as above: a repeat loop is NOT a failed tool call. The
# tool succeeded every time — the model kept re-sending identical arguments and
# ignoring the result. Saying "未能正确调用工具" here would be plainly false.
_PARTIAL_RESULT_PREAMBLE_REPEAT_LOOP = (
    "抱歉，模型在同一个步骤上重复提交了完全相同的调用且没有推进，任务已提前收尾。以下是已完成的分析内容："
)

# Friendly failure copy when the abort left nothing salvageable (no analysis text
# and no captured answer) — still a classified friendly card, never a raw dump.
# Same two-cause split as the preambles above.
_PARTIAL_NO_SALVAGE_TOOL_LOOP = (
    "任务未能完成：模型多次未能正确调用工具，且没有可供返回的中间结果。建议简化任务范围，或更换能力更强的模型后重试。"
)
_PARTIAL_NO_SALVAGE_REPEAT_LOOP = (
    "任务未能完成：模型在同一个步骤上反复提交完全相同的调用，没有取得进展，且没有可供返回的中间结果。"
    "建议简化任务范围，或更换能力更强的模型后重试。"
)
# Appended to a NORMAL (successful) result when the turn budget made the agent
# wrap up ahead of schedule. Not an apology — the deliverables are real; the user
# just deserves to know the content was closed out on the materials already
# gathered rather than everything the task might have explored.
_SOFT_LANDING_NOTE = "任务步骤已接近模型调用次数上限，内容基于现有材料收尾。"

_PARTIAL_NO_SALVAGE_STEP_LIMIT = (
    "任务未能完成：任务执行步骤数已达上限，且没有可供返回的中间结果。建议简化任务范围，或拆成多轮执行。"
)


# Super-steps consumed per model turn on the main graph. Measured, not guessed:
# replaying a real run's Redis checkpoints yields the node cycle
#   model -> LinsightToolLoopBreakerMain.after_model -> TodoListMiddleware.after_model -> tools
# (213 checkpoints / 53 model turns, step counter ending at 211). Every middleware
# that implements before_model/after_model becomes its OWN graph node — and its own
# super-step — so adding one raises this number.
_STEPS_PER_MODEL_TURN = 4
# Headroom for the once-per-run before_agent nodes and the closing turn.
_RECURSION_LIMIT_MARGIN = 20

# Machine name on the attachment-ingest progress row. The client matches on it (and
# on extra_info.ingest_progress) to render localized copy, so it is a CONTRACT: this
# string is mirrored in client/src/components/Linsight/Execution/execTypes.ts and
# changing one side alone leaves the row rendering its raw token to the user.
_INGEST_STEP_NAME = "ingest_uploads"
# Phases that close the row (status="end"); anything else keeps it spinning.
_INGEST_TERMINAL_PHASES = frozenset({"done", "failed", "aborted"})
# Same contract, for the row saying a selected skill could not be loaded. Mirrored
# in the client's execTypes.ts alongside the ingest row.
_SKILL_LOAD_FAILED_STEP_NAME = "skill_load_failed"


# ==================== Unified channel of a planned run (F004 T034) ====================

PLANNED_PROFILE = "planned"
# Key inside ``api_meta`` holding the run id the send entry gave a planned run,
# when that id is not the session version id. Like the thread id, it sits next
# to the Open API keys; ``is_unattended_run`` only looks at ``channel``.
RUN_ID_META_KEY = "run_id"
# LinsightTaskExecutionError: the umbrella code of "the task failed with an
# internal error". Used for a run whose executor stopped renewing its lease.
EXECUTOR_GONE_ERROR_CODE = 11091
EXECUTOR_GONE_ERROR_TYPE = ErrorType.TASK_ABORTED.value
EXECUTOR_GONE_MESSAGE = "The run stopped renewing its lease; the process that executed it is gone."
# How often a running planned run looks at its stop flag (design 决策 3).
UNIFIED_STOP_POLL_SECONDS = 1


# KEYS[1]=driver lock  ARGV[1]=run id that set it
_DROP_OWN_LOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""


async def _run_redis():
    """The asyncio Redis connection that holds the run state (lease, inbox, event stream)."""
    from bisheng.core.cache.redis_manager import get_redis_client

    return (await get_redis_client()).async_connection


async def _find_run_record(conversation_id: str, run_id: str) -> LinsightSessionVersion | None:
    """The run record of a planned run: its id is the run id, or it stores the run id."""
    version = await LinsightSessionVersionDao.get_by_id(run_id)
    if version is not None and version.session_id == conversation_id:
        return version
    for candidate in await LinsightSessionVersionDao.get_session_versions_by_session_id(conversation_id):
        meta = candidate.api_meta if isinstance(candidate.api_meta, dict) else {}
        if meta.get(RUN_ID_META_KEY) == run_id:
            return candidate
    return None


async def mark_run_expired(conversation_id: str, run_id: str) -> None:
    """``on_run_expired`` of ``RunDispatchService``: a run stopped renewing its lease.

    Writes ``run_failed`` to the conversation's event stream and, when the run
    has a run record (a planned run), marks that record failed and tells the
    legacy WebSocket subscribers. A direct run has no run record: what it had
    written is saved as a failed answer row (T043).
    """
    from bisheng.workstation.domain.services import run_message_persist

    redis = await _run_redis()
    failure = {
        "code": EXECUTOR_GONE_ERROR_CODE,
        "reason": "lease_expired",
        "detail": EXECUTOR_GONE_MESSAGE,
        "reference_id": run_id,
    }
    # Before run_failed is appended: the snapshot must still be this run's own.
    # A no-op for a planned run; never raises.
    await run_message_persist.persist_expired_direct_answer(conversation_id, run_id, failure, redis=redis)
    await RunEventStream(redis).append(conversation_id, {"type": "run_failed", "run_id": run_id, "data": failure})
    # The caller may be an API request of the conversation's tenant or a worker
    # without tenant context; the record is addressed by id either way.
    with bypass_tenant_filter():
        version = await _find_run_record(conversation_id, run_id)
        if version is None:
            return
        if version.status not in (SessionVersionStatusEnum.NOT_STARTED, SessionVersionStatusEnum.IN_PROGRESS):
            logger.info(
                "expired run={} of conversation={}: record {} is already {}; left as it is",
                run_id,
                conversation_id,
                version.id,
                version.status,
            )
            return
        version.status = SessionVersionStatusEnum.FAILED
        version.output_result = {
            **(version.output_result or {}),
            "error_message": EXECUTOR_GONE_MESSAGE,
            "error_code": EXECUTOR_GONE_ERROR_CODE,
            "error_type": EXECUTOR_GONE_ERROR_TYPE,
            "detail": EXECUTOR_GONE_MESSAGE,
        }
        await LinsightSessionVersionDao.insert_one(version)
        await LinsightExecuteTaskDao.batch_update_status_by_session_version_id(
            session_version_ids=[version.id],
            status=ExecuteTaskStatusEnum.FAILED,
            where=(
                LinsightExecuteTask.status != ExecuteTaskStatusEnum.SUCCESS,
                LinsightExecuteTask.status != ExecuteTaskStatusEnum.FAILED,
            ),
        )
        await linsight_execute_utils.announce_stranded_session_failure(version.id)
    logger.warning("expired run={} of conversation={}: record {} marked failed", run_id, conversation_id, version.id)


async def build_run_dispatch(redis=None, clock: Callable[[], float] | None = None):
    """``RunDispatchService`` with its production wiring.

    Relay runs go to the Linsight worker queue, an expired run is reported by
    ``mark_run_expired``, the queue position of a new planned run is read from
    the worker queue. Imported lazily: the workstation package imports linsight.
    """
    from bisheng.linsight.worker import enqueue_relay_run, enqueue_waiting_item, planned_queue_position
    from bisheng.workstation.domain.services.run_dispatch import RunDispatchService

    return RunDispatchService(
        redis if redis is not None else await _run_redis(),
        clock=clock or time.time,
        enqueue_relay=enqueue_relay_run,
        on_run_expired=mark_run_expired,
        queue_position=planned_queue_position,
        enqueue_item=enqueue_waiting_item,
    )


class _UnifiedRun:
    """One execution of a planned run on the unified channel.

    Holds only handles and translation bookkeeping of this execution in this
    process. The run state itself (lease, stop flag, events, accumulated state)
    is in Redis.
    """

    def __init__(
        self,
        *,
        conversation_id: str,
        run_id: str,
        session_version_id: str,
        redis,
        lease,
        dispatch,
        stream: RunEventStream,
    ):
        self.conversation_id = conversation_id
        self.run_id = run_id
        self.session_version_id = session_version_id
        self.redis = redis
        self.lease = lease
        self.dispatch = dispatch
        self.stream = stream
        self.lock_key = f"{LINSIGHT_RUN_LOCK_KEY_PREFIX}{session_version_id}"
        self.writer = EventWriter(stream, conversation_id, run_id)
        self.output = UnifiedEventOutput(StreamEventMapper(svid=session_version_id), self.emit, run_id=run_id)
        # A terminal event was written (or must not be written any more).
        self.terminal = False
        # T038: which terminal event was written; whether the run parked on ask_user.
        self.terminal_kind: str | None = None
        self.parked = False
        self.stop_requested = False
        self.lease_lost = False
        self.cancelled = False
        # F006 decision 20: this run answers messages sent during the previous one.
        self.relay = False
        # T055: writes the ``file`` events of this execution; created with the
        # first workspace backend (``LinsightWorkflowTask._unified_file_relay``).
        self.file_relay = None
        # ``[Sn]`` in the streamed answer becomes the citation marker before the
        # text is written, as on the direct profile. Set once the citation scope of
        # the execution exists (``bind_citation_scope``); None under the verbatim
        # contract, where the model writes no handles.
        self.text: TextHandleRewriter | None = None

    def bind_citation_scope(self, scope) -> None:
        if scope is not None and getattr(scope, "enabled", False):
            self.text = TextHandleRewriter(scope.handles)

    async def emit(self, event: dict) -> None:
        # A run that lost the conversation must not write into its successor's stream.
        if self.lease_lost:
            return
        for out in self.text.rewrite(event) if self.text is not None else [event]:
            await self._write(out)

    async def _write(self, event: dict) -> None:
        await self.writer.emit(event)
        if event.get("type") == "steer_read":
            # T043 (AC-14): this sink has no event hooks, and the run executes in
            # the worker, so the "queued" mark of the message's row is cleared here.
            from bisheng.workstation.domain.services import run_message_persist

            await run_message_persist.on_run_event(self.conversation_id, event, redis=self.redis)

    async def claim(self, queue_item: dict) -> None:
        """Take the conversation for this run, or make the run wait for it.

        The send entry already reserved the conversation when the run came
        through ``run_dispatch.submit`` (queued lease, or the "answer" branch);
        the reservation becomes the normal short lease here. A run queued by an
        entry that does not reserve (Open API, ``/workbench/*``) takes an idle
        conversation here. When another run holds the conversation, ``queue_item``
        (the worker-queue item that starts this execution again) is stored in the
        conversation's pending list and ``ConversationBusyError`` is raised: the
        run starts when the holder ends (design §7 item 4). Taking and waiting
        are one Redis script, so the hand-over cannot be missed.
        """
        result = await self.dispatch.claim_or_wait(self.conversation_id, self.run_id, PLANNED_PROFILE, queue_item)
        if not result.held:
            raise ConversationBusyError(
                f"Conversation {self.conversation_id} is held by run {result.holder_run_id}; "
                f"run {self.run_id} waits for it"
            )
        if result.expired_run_id and result.expired_run_id != self.run_id:
            await mark_run_expired(self.conversation_id, result.expired_run_id)

    async def open(self, *, resume: bool, answer=None) -> None:
        """First event of this execution: ``run_started``, or ``ask_user_answered`` on a resume."""
        snapshot = await self.stream.snapshot(self.conversation_id) if resume else None
        if snapshot is not None and snapshot.get("run_id") == self.run_id and not snapshot.get("ended"):
            self.output.seed_plan(snapshot.get("plan") or [])
            # seed_plan also seeds the mapper's todos. The planned executor must
            # keep emitting what it emits today on a resume (the replayed plan is
            # announced again and saved idempotently), so the mapper starts empty;
            # the output keeps the row ids, cancelled rows and previous wordings.
            self.output.mapper.ctx.todos = []
            pending = snapshot.get("pending_question") or {}
            await self.output.ask_user_answered(call_id=pending.get("call_id"), answer=answer)
            return
        # A relay run answers messages that were sent during the previous run
        # (design §7 item 1); the worker that created this run's record left their ids.
        from bisheng.linsight.domain.schemas import run_events
        from bisheng.workstation.domain.services import run_message_persist

        relay_ids = (
            []
            if resume
            else await run_message_persist.take_relay_messages(self.redis, self.conversation_id, self.run_id)
        )
        started = {"profile": PLANNED_PROFILE, "session_version_id": self.session_version_id}
        self.relay = bool(relay_ids)
        if relay_ids:
            started["relay"] = True
        # run_started clears the stream: it holds the events of the current run only.
        await self.output.run_started(started)
        for message_id in relay_ids:
            # Same event a message read mid-run gets: its "queued" mark is cleared (AC-14).
            await self.emit(
                run_events.make_event(
                    run_events.STEER_READ, run_events.SteerData(message_id=message_id), run_id=self.run_id
                )
            )
        if resume:
            # The stream of the parked run is gone (expired); the answer still shows.
            await self.output.ask_user_answered(answer=answer)


def _resolve_recursion_limit(linsight_conf) -> int:
    """LangGraph ``recursion_limit`` for one task run — always above the turn budget.

    ``max_steps`` is only a fuse; ``max_model_turns`` is the real gate, and the
    soft-landing ladder can only work if the fuse blows LATER than the budget.
    That is not automatic: ``get_linsight_conf()`` overlays values from the DB
    (``initdb_config``), which on any pre-existing deployment still holds the old
    ``max_steps: 200`` — far below the ~460 super-steps 115 turns needs. Raising
    the floor here means existing installs get the new behaviour without a DBA
    touching the config; an operator who deliberately raises ``max_steps`` still
    wins, since we only ever take the max.
    """
    configured = int(getattr(linsight_conf, "max_steps", 500) or 0)
    turn_limit = int(getattr(linsight_conf, "max_model_turns", 115) or 0)
    # Pure state-maintenance turns (a model call that only re-published the todo list)
    # are refunded, up to ``_MAX_STATE_ONLY_REFUNDS`` per budget bucket, so a run may
    # legitimately make more model calls than ``max_model_turns``. The fuse must still
    # blow LATER than the budget, or the soft-landing ladder is bypassed and the run
    # aborts into the partial-salvage path instead of finishing normally.
    floor = (turn_limit + _MAX_STATE_ONLY_REFUNDS) * _STEPS_PER_MODEL_TURN + _RECURSION_LIMIT_MARGIN
    if configured >= floor:
        return configured
    logger.warning(
        "linsight max_steps={} is below the {} super-steps needed by max_model_turns={}; "
        "raising the recursion ceiling so the turn budget stays the effective gate",
        configured,
        floor,
        turn_limit,
    )
    return floor


class LinsightWorkflowTask:
    """Workflow Task Executor - Responsible for managing the entire mission lifecycle"""

    # Poll interval (s) for the background termination monitor. Kept tight so a
    # stop request is detected promptly: at 2s a task that finishes within the
    # window escapes the cancel entirely (terminate-vs-complete race, 2026-06-18).
    USER_TERMINATION_CHECK_INTERVAL = 1
    # How often (s) a running agent stream looks at the termination flag
    # (``_run_until_terminated``): the delay between the flag and the cancel.
    TERMINATION_RACE_INTERVAL = 0.5

    # F004: clock and sleep of the lease watcher, replaceable in tests.
    _unified_clock = staticmethod(time.time)
    _unified_sleep = staticmethod(asyncio.sleep)

    def __init__(self):
        self._state_manager: LinsightStateMessageManager | None = None
        self._is_terminated = False
        self._termination_task: asyncio.Task | None = None
        self._final_result: TaskEnd | None = None
        # Fallback answer captured from the agent's final message when no
        # TaskEnd is emitted (direct-answer/greeting short-circuit, F035).
        self._last_assistant_text: str | None = None
        # Set when an ask_user interrupt parked the task (WAITING_FOR_USER_INPUT).
        # astream then halts with no TaskEnd, but this is NOT a direct-answer
        # completion — the task must stay parked, not push a FINAL_RESULT.
        self._waiting_for_input: bool = False
        # Set when the run was aborted by the L3 tool-loop breaker or the L4
        # recursion ceiling: instead of a raw failure, salvage the intermediate
        # analysis + retrieved knowledge and render it as a normal (partial)
        # result. ``_partial_salvage`` is the middleware-assembled body (empty for
        # a bare GraphRecursionError, which falls back to _last_assistant_text).
        self._partial_pending: bool = False
        self._partial_salvage: str | None = None
        self._partial_error: BaseException | None = None
        # Whether the LAST AIMessage of the most recent values snapshot still had
        # tool calls waiting to run. False means the model produced its closing
        # answer, so an abort raised right after it (a recursion ceiling hit on
        # the very step that would have ended the graph) must NOT be rendered as
        # a failed/partial run. Defaults True (conservative: assume mid-loop).
        self._last_ai_has_pending_tool_calls: bool = True
        # Shared with the MAIN graph's resilience middleware, which sets
        # ``soft_landing`` when the turn budget forced the run to wrap up early.
        # The result then carries a one-line note so the user knows the content
        # was closed out on the materials already gathered.
        self._turn_budget: dict = {}
        # F087: the context window this run uses, filled by create_linsight_agent;
        # logged when the task fails on a context overflow (spec AC-15).
        self._context_window: dict = {}
        self.file_dir: str | None = None
        # Path → md5 of files present in ``file_dir`` before the agent ran
        # (set by _init_file_directory). The deliverable scan diffs against it
        # so an inherited output/*.md is not republished as this turn's result.
        self._baseline_files: dict[str, str] = {}
        # Set per run in _create_agent; gates every prompt hint that names the
        # code interpreter (prompt ⟺ tool lockstep).
        self._has_code_interpreter: bool = False
        # Filled by create_linsight_agent (``supports_vision``); gates the image
        # wording of the uploaded-files pointer block, in lockstep with the guards.
        self._model_facts: dict = {}
        self.session_version_id: str | None = None
        self.llm: BaseChatModel | None = None  # For storageLLMInstances
        # F132: long-term memory state of this run's round (begin at round start,
        # end once in the entry's finally; a no-op for unregistered / unattended runs).
        self._memory = LinsightMemoryRound()
        # F004: set while this execution holds its run scope (``_unified_run_scope``).
        self._unified: _UnifiedRun | None = None
        # F006: the run's on-demand tool pools, set by ``_generate_tools``.
        self._deferred_pool = None
        # Run id the send entry gave this run (queue item ``run_id``); None = not given.
        self._run_id_hint: str | None = None
        # This execution answers a parked ask_user (async_resume) with ``_unified_answer``.
        self._unified_resume: bool = False
        self._unified_answer = None
        # The worker-queue item of this execution (set by the three entry points).
        # Stored in the conversation's pending list when another run holds the
        # conversation, so the same execution starts when it is free.
        self._queue_item: dict | None = None

    def _encode_own_queue_item(self, **fields) -> dict:
        from bisheng.linsight.worker import encode_queue_item

        return encode_queue_item(self.session_version_id, **fields)

    # ==================== Resource Management ====================

    @asynccontextmanager
    async def _acquire_session_run_lock(self):
        """Hold the right to drive this run for the duration of the block.

        The conversation-level lease plus the per-run driver lock, see
        ``_unified_run_scope`` (F004).
        """
        async with self._unified_run_scope(await self._open_unified_run()):
            yield

    # ==================== Unified channel (F004 T034) ====================

    async def _open_unified_run(self) -> "_UnifiedRun":
        """The unified-channel handles of this execution."""
        session_model = await self._get_session_model(self.session_version_id)
        # ``session_id`` is a NOT NULL column: every run record belongs to a conversation.
        conversation_id = session_model.session_id
        from bisheng.workstation.domain.services.run_lease import RunLeaseService

        meta = session_model.api_meta if isinstance(session_model.api_meta, dict) else {}
        hint = getattr(self, "_run_id_hint", None)
        run_id = str(hint or meta.get(RUN_ID_META_KEY) or session_model.id)
        if hint and meta.get(RUN_ID_META_KEY) != run_id and run_id != session_model.id:
            # A later execution of this run (resume through an entry that passes no
            # run id) and mark_run_expired find the run by this.
            session_model.api_meta = {**meta, RUN_ID_META_KEY: run_id}
            await LinsightSessionVersionDao.insert_one(session_model)
        redis = await _run_redis()
        clock = self._unified_clock
        return _UnifiedRun(
            conversation_id=conversation_id,
            run_id=run_id,
            session_version_id=session_model.id,
            redis=redis,
            lease=RunLeaseService(redis, clock=clock),
            dispatch=await build_run_dispatch(redis, clock),
            stream=RunEventStream(redis, wall_clock=clock),
        )

    @asynccontextmanager
    async def _unified_run_scope(self, run: "_UnifiedRun"):
        """Drive one execution of a planned run under the conversation lease (design 决策 3, 9).

        Replaces the fixed 4-hour run lock:

        * the conversation is held through ``run_lease`` and renewed every 10 s;
        * ``linsight:run_lock:{svid}`` stays as the guard against two workers
          driving the SAME run (a duplicate queue item), but as a 30 s key renewed
          with the lease, so a dead worker frees it within the lease time;
        * the stop flag of the run is polled every second;
        * every exit ends in ``on_run_finished`` (idle or relay), except a run
          parked on ask_user (``park``) and a cancelled worker (the lease lapses).
        """
        from bisheng.tool.domain.services.mcp_turn import planned_turn, turn_scope
        from bisheng.workstation.domain.services.run_lease import LEASE_SECONDS

        # T038: the acceptance time must be read before ``claim`` renews the lease.
        metrics = run_metrics.RunMetrics(
            PLANNED_PROFILE, clock=self._unified_clock, resume=bool(getattr(self, "_unified_resume", False))
        )
        metrics.submitted_at = await run_metrics.read_submitted_at(run.redis, run.conversation_id, run.run_id)
        if not await run.redis.set(run.lock_key, run.run_id, nx=True, ex=LEASE_SECONDS):
            raise TaskAlreadyInProgressError("Task already in progress")
        try:
            await run.claim(self._waiting_queue_item(run))
        except BaseException:
            await self._drop_driver_lock(run)
            raise

        self._unified = run
        metrics_token = run_metrics.activate(metrics)
        watch = asyncio.create_task(self._unified_watch(run))
        try:
            await run.open(
                resume=bool(getattr(self, "_unified_resume", False)), answer=getattr(self, "_unified_answer", None)
            )
            with turn_scope(await planned_turn(run)):
                yield
        except (UserTerminationError, TaskAlreadyInProgressError):
            raise
        except asyncio.CancelledError:
            # The worker is going down. No terminal event and no release: the lease
            # lapses and the next access to the conversation reports the run as failed.
            run.cancelled = True
            logger.warning("planned run={} conversation={} was cancelled", run.run_id, run.conversation_id)
            raise
        except Exception as exc:
            # The entry point records the failure on the run record after this
            # block. The event must be in the stream BEFORE the conversation is
            # released, or it would land in the stream of a relay run.
            await self._emit_unified_terminal("failed", exc)
            raise
        finally:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
            self._unified = None
            run_metrics.deactivate(metrics_token)
            if not run.cancelled:
                await asyncio.shield(self._close_unified_run(run))
                await self._emit_unified_metric(run, metrics)

    def _waiting_queue_item(self, run: "_UnifiedRun") -> dict:
        """The worker-queue item that starts this execution again once the conversation is free."""
        from bisheng.linsight.worker import encode_queue_item

        item = dict(getattr(self, "_queue_item", None) or encode_queue_item(run.session_version_id))
        if item.get("tenant_id") is None:
            # The worker must not run the item without a tenant.
            item["tenant_id"] = current_tenant_id.get()
        item["run_id"] = run.run_id
        return item

    @staticmethod
    async def _discard_unread_on_stop(run: "_UnifiedRun") -> list[dict]:
        """The unread inbox of a run the user stopped, removed from the inbox (design §7 item 6).

        When the removal fails the stop still completes: the error is logged and
        the messages that stayed in the inbox are answered by a relay run.
        """
        from bisheng.workstation.domain.services import run_message_persist

        try:
            return await run_message_persist.discard_unread(run.dispatch, run.conversation_id, redis=run.redis)
        except Exception:
            logger.exception(
                "planned run={} conversation={}: could not take back the unread messages on stop",
                run.run_id,
                run.conversation_id,
            )
            return []

    @staticmethod
    async def _emit_unified_metric(run: "_UnifiedRun", metrics: "run_metrics.RunMetrics") -> None:
        """T038: the ``agent_run`` metric line of this execution. Never raises."""
        if run.lease_lost:
            status = "lease_lost"
        elif run.parked:
            status = "waiting"
        else:
            status = run.terminal_kind or "unknown"
        checkpoint_bytes = None
        if metrics.thread_id:
            from bisheng.linsight.domain.services.checkpointer import make_checkpointer

            checkpoint_bytes = await run_metrics.checkpoint_size(make_checkpointer(), metrics.thread_id)
        run_metrics.emit_run_metric(metrics, status, checkpoint_bytes)

    async def _unified_watch(self, run: "_UnifiedRun") -> None:
        """Poll the stop flag every second and renew the lease every 10 s.

        A stop request does not end the watcher. The run keeps the conversation
        (and its driver lock) until it has written its terminal event and
        ``_unified_run_scope`` cancels this task; otherwise the lease would lapse
        while the stopped run is still closing and a new run could start beside it.
        Only a lost lease ends the watcher early.
        """
        from bisheng.workstation.domain.services.run_lease import LEASE_SECONDS, RENEW_INTERVAL_SECONDS

        clock, sleep = self._unified_clock, self._unified_sleep
        next_renew = clock() + RENEW_INTERVAL_SECONDS
        while True:
            await sleep(UNIFIED_STOP_POLL_SECONDS)
            try:
                if not run.stop_requested and await run.lease.should_stop(run.run_id):
                    logger.info("planned run={} conversation={}: stop requested", run.run_id, run.conversation_id)
                    run.stop_requested = True
                    # ``_run_until_terminated`` turns this into a cancelled agent stream.
                    self._is_terminated = True
                if clock() < next_renew:
                    continue
                next_renew = clock() + RENEW_INTERVAL_SECONDS
                if not await run.lease.renew(run.conversation_id, run.run_id):
                    logger.warning(
                        "planned run={} lost conversation={}; the run is stopped", run.run_id, run.conversation_id
                    )
                    run.lease_lost = True
                    self._is_terminated = True
                    return
                await run.redis.expire(run.lock_key, LEASE_SECONDS)
            except asyncio.CancelledError:
                raise
            except Exception:
                # One failed poll (Redis hiccup) must not end the run; if renewals
                # keep failing the lease lapses and the run is reported as failed.
                logger.exception(
                    "planned run={} conversation={}: stop/lease poll failed", run.run_id, run.conversation_id
                )

    async def _close_unified_run(self, run: "_UnifiedRun") -> None:
        """Park the run or hand the conversation on. Never raises."""
        from bisheng.workstation.domain.services.run_lease import stop_key

        try:
            await run.writer.aclose()
        except Exception:
            logger.exception("planned run={}: could not flush the event writer", run.run_id)
        parked = bool(getattr(self, "_waiting_for_input", False)) and not run.terminal and not run.lease_lost
        if parked and not run.stop_requested:
            # A stop that arrived after the question was asked and before the
            # watcher's next poll: parking would keep the flag, and the resumed
            # run (same run_id) would stop on the user's answer.
            try:
                run.stop_requested = await run.lease.should_stop(run.run_id)
            except Exception:
                logger.exception("planned run={}: could not read the stop flag before parking", run.run_id)
        if run.stop_requested:
            parked = False
        run.parked = parked
        if run.stop_requested and not parked and not run.terminal and not run.lease_lost:
            # The stop was seen before the run reached the point that writes its
            # terminal event (e.g. while attachments were ingested). The client
            # still gets ``run_stopped`` with the unread messages, and no relay
            # run starts for them.
            if getattr(self, "_waiting_for_input", False):
                # The stop cancelled a park: the record says it waits for the
                # user's answer. End it like a user stop, or it stays waiting.
                try:
                    session_model = await self._state_manager.get_session_version_info()
                    if session_model is not None:
                        await self._handle_user_termination(session_model)
                except Exception:
                    logger.exception("planned run={}: could not record the stop of a run that asked", run.run_id)
            try:
                await run.output.run_stopped("user", await self._discard_unread_on_stop(run))
                await run.writer.flush()
                run.terminal = True
                run.terminal_kind = "stopped"
            except Exception:
                logger.exception("planned run={}: could not write the stopped event", run.run_id)
        try:
            if parked:
                # Waiting for the user's answer: the lease is dropped, the state
                # keeps the run id so the answer resumes this run (AC-22).
                if not await run.lease.park(run.conversation_id, run.run_id):
                    logger.warning(
                        "planned run={} asked the user but no longer holds conversation={}",
                        run.run_id,
                        run.conversation_id,
                    )
            else:
                await run.dispatch.on_run_finished(run.conversation_id, run.run_id)
        except Exception:
            # The inbox is kept; the lease lapses and the next access to the
            # conversation recovers it (run_dispatch contract).
            logger.exception(
                "planned run={} conversation={}: releasing the conversation failed", run.run_id, run.conversation_id
            )
        if not parked:
            try:
                # The flag is per run id, and a later round of the same session
                # version reuses the id: a consumed stop must not stop that round.
                await run.redis.delete(stop_key(run.run_id))
            except Exception:
                logger.exception("planned run={}: could not clear the stop flag", run.run_id)
        await self._drop_driver_lock(run)

    @staticmethod
    async def _drop_driver_lock(run: "_UnifiedRun") -> None:
        try:
            # Only the lock this execution set. When this run lost its lease the
            # key expired with it and may belong to another driver by now.
            await run.redis.eval(_DROP_OWN_LOCK_LUA, 1, run.lock_key, run.run_id)
        except Exception as e:
            # It expires on its own within the lease time.
            logger.warning("planned run={}: driver lock release failed: {}", run.run_id, e)

    async def _emit_unified_terminal(self, kind: str, error: BaseException | str | None = None) -> None:
        """Write the terminal event of this run to the unified channel. No-op outside the run scope.

        The run record is the authority on the outcome and is written by the
        caller; a failure to write the event is logged and does not change it.
        """
        run = getattr(self, "_unified", None)
        if run is None or run.terminal or run.lease_lost:
            return
        if run.file_relay is not None:
            try:
                # T055: a file announced from an executor thread gets its event
                # before the terminal event closes the stream of this run.
                await run.file_relay.drain()
            except Exception:
                logger.exception("planned run={}: could not flush the file events", run.run_id)
        try:
            if kind == "finished":
                await run.output.run_finished()
            elif kind == "stopped":
                await run.output.run_stopped("user", await self._discard_unread_on_stop(run))
            else:
                await run.output.run_failed(error if error is not None else "Task execution failed.")
            await run.writer.flush()
            run.terminal = True
            run.terminal_kind = kind
        except Exception:
            logger.exception("planned run={}: could not write the {} event", run.run_id, kind)

    async def _finish_unified_run(self, session_model: LinsightSessionVersion) -> None:
        """The run completed: announce its deliverables, then ``run_finished``."""
        run = getattr(self, "_unified", None)
        if run is None or run.terminal or run.lease_lost:
            return
        try:
            if run.file_relay is not None:
                await run.file_relay.drain()
            # T055: reconcile against the directory scan the run already made
            # (``final_files``). A deliverable that was announced while the run
            # wrote it keeps its ``file_id`` and now points at the stored result;
            # one that was never announced is announced here.
            for info in (session_model.output_result or {}).get("final_files") or []:
                if not isinstance(info, dict) or not info.get("file_id"):
                    continue
                size = None
                local_path = info.get("file_path")
                if local_path and os.path.isfile(local_path):
                    size = os.path.getsize(local_path)
                await run.output.file(
                    file_id=self._live_file_id(session_model, info),
                    name=str(info.get("file_name") or ""),
                    path=str(info.get("file_url") or ""),
                    size=size,
                    source="final_result",
                )
        except Exception:
            logger.exception("planned run={}: could not write the file events", run.run_id)
        await self._emit_unified_terminal("finished")

    def _live_file_id(self, session_model: LinsightSessionVersion, info: dict) -> str:
        """Id of a final file in the ``file`` events: the id its workspace path has.

        A final file outside ``output/`` of the local cache (the synthesized
        fallback report) was never a workspace file and keeps its own id.
        """
        from bisheng.linsight.domain.services import file_events

        local_path = info.get("file_path")
        file_dir = getattr(self, "file_dir", None)
        if local_path and file_dir:
            try:
                rel = os.path.relpath(local_path, file_dir).replace(os.sep, "/")
            except ValueError:
                rel = ""
            if file_events.is_deliverable_path(rel):
                return file_events.workspace_file_id(self._workspace_prefix(session_model), rel)
        return str(info["file_id"])

    async def _emit_unified_steps(self, steps: list[BaseEvent]) -> None:
        """Mirror steps the executor itself produces (not the model stream) to the unified channel."""
        run = getattr(self, "_unified", None)
        if run is None or run.terminal or run.lease_lost:
            return
        for event in run.output.convert(steps):
            await run.emit(event)

    def _stream_mapper(self, session_model: LinsightSessionVersion) -> StreamEventMapper:
        """The mapper of this execution's model stream."""
        run = getattr(self, "_unified", None)
        if run is not None:
            return run.output.mapper
        return StreamEventMapper(svid=session_model.id)

    async def _normalize_chunk(self, mapper: StreamEventMapper, mode, raw, namespace) -> list[BaseEvent]:
        """Translate one stream chunk into the legacy events.

        On the unified channel the same translation also publishes the unified
        events of the chunk (``UnifiedEventOutput.feed``); the returned list is
        what ``mapper.normalize`` returns either way.
        """
        run = getattr(self, "_unified", None)
        if run is None or run.output.mapper is not mapper:
            return mapper.normalize(mode, raw, namespace=namespace)
        return await run.output.feed(mode, raw, namespace)

    async def _pin_run_privacy(self, session_model, *, resume):
        # Only the driver holding the run lease may change the policy fingerprint.
        meta = getattr(session_model, "api_meta", None) or {}
        previous = meta.get("privacy_policy") if isinstance(meta, dict) else None
        fingerprint = await pin_async_policy(getattr(session_model, "session_id", None), previous, resume)
        if fingerprint != previous:
            session_model.api_meta = {**(meta if isinstance(meta, dict) else {}), "privacy_policy": fingerprint}
            await LinsightSessionVersionDao.insert_one(session_model)

    @asynccontextmanager
    async def _managed_execution(self):
        """Context manager for managing execution resources"""

        self._state_manager = LinsightStateMessageManager(self.session_version_id)
        session_model = await self._get_session_model(self.session_version_id)

        async with self._acquire_session_run_lock():
            session_model = await self._get_session_model(self.session_version_id)
            if await self._is_session_in_progress(session_model):
                raise TaskAlreadyInProgressError("Task already in progress")

            try:
                await self._pin_run_privacy(session_model, resume=False)
                # Start Termination Monitoring
                await self._start_termination_monitor(session_model)

                # Claim the session BEFORE the (now possibly multi-minute) attachment
                # ingest: a duplicate queue item for the same svid — submit enqueues
                # AND the browser's start-execute may still land — is rejected by
                # _is_session_in_progress, which keys only on IN_PROGRESS. It also
                # brings the row into the worker-startup crash sweep's scan, which
                # force-FAILs an IN_PROGRESS row whose owner node is dead; a worker
                # killed mid-ingest is thus reported as failed instead of sitting at
                # NOT_STARTED forever with nobody to pick it up (the attachments
                # survive on pending_files, and /workbench/continue re-ingests them).
                await self._update_session_status(session_model, SessionVersionStatusEnum.IN_PROGRESS)

                # F035 problem 2: ensure the session-level pseudo task row exists so
                # planning/wrap-up/direct-answer steps (mapper routes them to
                # task_id = svid) are persisted and survive a refresh. It also carries
                # the ingest progress steps pushed just below.
                await self._ensure_session_pseudo_task(session_model)

                await self._ingest_pending_attachments(session_model)
                # The ingest can hold the run for minutes, and _execute_workflow opens
                # with an UNCONDITIONAL IN_PROGRESS write. A stop that landed inside
                # that window would be overwritten by it, and nothing writes a
                # terminal status afterwards — the session then shows as running
                # forever, unstoppable. Re-read the authoritative status here rather
                # than trusting the monitor's polling interval to have caught up.
                await self._check_termination_now()

                # Initialization file directory
                self.file_dir = await self._init_file_directory(session_model)

                yield session_model

            finally:
                await self._cleanup_resources()

    async def _cleanup_resources(self):
        """Clean up resources"""
        # First and in its own try: a failure further down must not skip it, and it
        # must run even when file_dir is already gone (the run dir lives elsewhere).
        try:
            if self.file_dir:
                # Shielded: a second cancel during cleanup must not abandon a half-done
                # release (it kills the task's leftover processes and frees the uid).
                await asyncio.shield(asyncio.to_thread(release_local_run, self.file_dir))
        except Exception as e:
            logger.error(f"Local code run release failed: {e}")
        try:
            # Stop Terminating Monitoring
            await self._stop_termination_monitor()

            # Clean File Directory
            if self.file_dir and os.path.exists(self.file_dir):
                shutil.rmtree(self.file_dir, ignore_errors=True)

        except Exception as e:
            logger.error(f"Resource cleanup failed: {e}")

    # ==================== Core Execution Logic ====================

    @privacy_turn("deep_research")
    async def async_run(
        self,
        session_version_id: str,
        tenant_id: int | None = None,
        run_id: str | None = None,
    ) -> None:
        """Asynchronous Task Execution Entry"""

        self.session_version_id = session_version_id
        self._run_id_hint = run_id
        self._queue_item = self._encode_own_queue_item(tenant_id=tenant_id)
        trace_id_var.set(self.session_version_id)
        logger.info(f"Start the task: session_version_id={self.session_version_id}")
        tenant_context_token: Token | None = None
        try:
            tenant_context_token = await self._restore_tenant_context(
                session_version_id,
                task_tenant_id=tenant_id,
            )
            await ensure_linsight_permission_runtime()

            async with self._managed_execution() as session_model:
                await self._execute_workflow(session_model)

        except UserTerminationError:
            logger.info(f"Task was actively terminated by the user: session_version_id={self.session_version_id}")
        except TaskAlreadyInProgressError:
            logger.warning(f"Task already in progress: session_version_id={self.session_version_id}")
        except TaskExecutionError as e:
            # NEVER pass exc_info= to loguru: it has no such kwarg, so ANY kwarg makes
            # it str.format() the message. Provider errors embed literal braces
            # (``Error code: 429 - {'error': {...}}``), which format() reads as a
            # replacement field -> KeyError raised inside this except clause, skipping
            # _handle_execution_error and stranding the session IN_PROGRESS forever.
            logger.exception(f"Task execution failed: {e} : session_version_id={self.session_version_id}")
            await self._handle_execution_error(e)
        except Exception as e:
            logger.exception(f"Unknown error: session_version_id={self.session_version_id}")
            await self._handle_execution_error(e)
        finally:
            await self._end_memory_round()
            if tenant_context_token is not None:
                current_tenant_id.reset(tenant_context_token)

    async def _restore_tenant_context(
        self,
        session_version_id: str,
        *,
        task_tenant_id: int | None,
    ) -> Token:
        """Verify the queue payload against the row and restore ContextVar."""

        current_tenant_id.set(None)
        if isinstance(task_tenant_id, bool):
            raise TaskExecutionError("Linsight task tenant_id must be a positive integer")
        try:
            payload_tenant_id = int(task_tenant_id)
        except (TypeError, ValueError) as exc:
            raise TaskExecutionError("Linsight task tenant_id must be a positive integer") from exc
        if payload_tenant_id <= 0:
            raise TaskExecutionError("Linsight task tenant_id must be a positive integer")

        try:
            with bypass_tenant_filter():
                session_model = await LinsightSessionVersionDao.get_by_id(session_version_id)
        except Exception as e:
            raise TaskExecutionError(f"Failed to restore tenant context: {e}") from e

        if not session_model:
            raise TaskExecutionError(f"Session version not found: {session_version_id}")

        persisted_tenant_id = session_model.tenant_id
        if persisted_tenant_id is None:
            raise TaskExecutionError(f"Session version {session_version_id} is missing tenant_id")
        try:
            persisted_tenant_id = int(persisted_tenant_id)
        except (TypeError, ValueError) as exc:
            raise TaskExecutionError(f"Session version {session_version_id} has invalid tenant_id") from exc
        if persisted_tenant_id <= 0 or persisted_tenant_id != payload_tenant_id:
            raise TaskExecutionError(f"Linsight task tenant mismatch for session {session_version_id}")
        return set_current_tenant_id(payload_tenant_id)

    # ==================== Resume (park-and-release, Track B) ====================

    @privacy_turn("deep_research")
    async def async_resume(
        self,
        session_version_id: str,
        user_input=None,
        tenant_id: int | None = None,
        run_id: str | None = None,
        selection_note: str | None = None,
    ) -> None:
        """Resume a parked (WAITING_FOR_USER_INPUT) task after the user answered.

        park-and-release entry point (design §4.4 / §4.6): a parked task holds no
        worker slot; once the user answers, /workbench/user-input lpush'es a
        resume payload to the queue head and an idle worker picks it up and calls
        this method. We rebuild the agent on the SAME LangGraph ``thread_id =
        session_version_id`` (so the persisted interrupt checkpoint is found) and
        drive ``Command(resume=user_input)``. thread_id reuse + a Redis-backed
        checkpointer let resume run in any worker process at any time.
        """
        self.session_version_id = session_version_id
        self._run_id_hint = run_id
        self._unified_resume = True
        self._unified_answer = user_input
        self._answer_note = selection_note
        self._queue_item = self._encode_own_queue_item(
            tenant_id=tenant_id, resume=True, user_input=user_input, selection_note=selection_note
        )
        trace_id_var.set(self.session_version_id)
        logger.info(f"Resume the task: session_version_id={self.session_version_id}")
        tenant_context_token: Token | None = None
        try:
            tenant_context_token = await self._restore_tenant_context(
                session_version_id,
                task_tenant_id=tenant_id,
            )
            await ensure_linsight_permission_runtime()
            await self._resume_after_park_closes(user_input)
        except UserTerminationError:
            logger.info(f"Resumed task terminated by user: session_version_id={self.session_version_id}")
        except TaskAlreadyInProgressError:
            logger.warning(f"Resumed task already in progress: session_version_id={self.session_version_id}")
        except TaskExecutionError as e:
            logger.error(f"Resume task execution failed: session_version_id={self.session_version_id}, error={e}")
            await self._handle_execution_error(e)
        except Exception as e:
            logger.error(f"Unknown error on resume: session_version_id={self.session_version_id}, error={e}")
            await self._handle_execution_error(e)
        finally:
            await self._end_memory_round()
            if tenant_context_token is not None:
                current_tenant_id.reset(tenant_context_token)

    async def _resume_after_park_closes(self, user_input) -> None:
        """Resume the parked run, waiting while the run that parked still holds its driver lock.

        The parking run pushes the question before it closes and drops the lock, so an
        answer given in that window used to be discarded and the task never resumed.
        Retry while the record still waits for input, for at most one lease: by then the
        parking run has closed, or a dead holder's lock has lapsed. A busy conversation
        (``ConversationBusyError``) already waits in the pending list and is not retried.
        """
        from bisheng.workstation.domain.services.run_lease import LEASE_SECONDS

        deadline = time.monotonic() + LEASE_SECONDS + _RESUME_LOCK_RETRY_SECONDS
        while True:
            entered = False
            try:
                async with self._managed_resume() as session_model:
                    entered = True
                    await self._resume_workflow(session_model, user_input)
                return
            except ConversationBusyError:
                raise
            except TaskAlreadyInProgressError:
                if entered or time.monotonic() >= deadline:
                    raise
                session_model = await self._get_session_model(self.session_version_id)
                if session_model is None or session_model.status != SessionVersionStatusEnum.WAITING_FOR_USER_INPUT:
                    raise
                logger.info("resume of {} waits for the parking run to release its lock", self.session_version_id)
            await asyncio.sleep(_RESUME_LOCK_RETRY_SECONDS)

    @asynccontextmanager
    async def _managed_resume(self):
        """Like ``_managed_execution`` but for continue / ask_user resume.

        Mutual exclusion here is the Redis run lock ONLY. The DB status must
        not be used as a guard: /workbench/continue flips the row to
        ``IN_PROGRESS`` before it enqueues the continue item (so the worker
        pre-flight non-terminal check accepts it), so every follow-up turn
        arrives with status ``IN_PROGRESS`` — a status guard would reject all
        of them and leave the session stuck as running. A second
        continue/resume while another worker is already driving the same
        session is rejected by the lock — both workers used to finalize the
        same ChatMessage row and the later write overwrote a cited report with
        a marker-less wrap-up.
        """
        self._state_manager = LinsightStateMessageManager(self.session_version_id)
        async with self._acquire_session_run_lock():
            session_model = await self._get_session_model(self.session_version_id)
            try:
                await self._pin_run_privacy(session_model, resume=getattr(self, "_unified_resume", False))
                await self._start_termination_monitor(session_model)
                # F035 problem 2: resume/continue can also produce session-level
                # (task_id = svid) steps; ensure the pseudo task row is present. It
                # now has to precede the ingest, which hangs its progress steps off it.
                await self._ensure_session_pseudo_task(session_model)
                # Normally a no-op: the fresh run already drained pending_files. It is
                # NOT dead code, because this is the only second chance the column
                # ever gets — a worker killed mid-ingest leaves the row FAILED with
                # pending_files intact, and FAILED is one of the two statuses
                # /workbench/continue accepts. Without this the follow-up turn would
                # run with no attachments at all and the refs would sit there forever.
                await self._ingest_pending_attachments(session_model)
                self.file_dir = await self._init_file_directory(session_model)
                yield session_model
            finally:
                await self._cleanup_resources()

    @staticmethod
    def _billing_scope(session_model: LinsightSessionVersion):
        from bisheng.dsh.domain.services import chat_credits
        from bisheng.linsight.domain.services.unattended_run import OPEN_API_CHANNEL

        api_meta = getattr(session_model, "api_meta", None) or {}
        is_open_api = isinstance(api_meta, dict) and api_meta.get("channel") == OPEN_API_CHANNEL
        return chat_credits.billing_context(
            source_type="linsight",
            source_id=str(getattr(session_model, "id", "") or ""),
            open_api_unbilled=is_open_api,
        )

    async def _resume_workflow(self, session_model: LinsightSessionVersion, user_input) -> None:
        """Rebuild the agent on the same thread (Redis checkpointer) and drive resume."""
        from bisheng.dsh.domain.services import chat_credits
        from bisheng.linsight.domain.services.checkpointer import make_checkpointer

        with self._billing_scope(session_model), chat_credits.unmetered():
            # The task was parked as WAITING_FOR_USER_INPUT; resuming means it is
            # actively running again. Flip it back to IN_PROGRESS so status reflects
            # reality (and the worker-startup crash sweep, which scans IN_PROGRESS,
            # again covers it while a worker is genuinely driving it).
            await self._update_session_status(session_model, SessionVersionStatusEnum.IN_PROGRESS)
            # F132: an ask_user resume continues the round that parked (same turn id).
            await self._begin_memory_round(session_model, resume=True)

            # Single-lifecycle exemption: ask_user resume never performs a secondary quota probe.
            self.llm = await self._get_llm(session_model)
            # The previous round deleted file_dir. Put this session's output/ back
            # before the code interpreter copies the directory into the sandbox.
            await self._merge_run_uploads(session_model)
            await self._sync_workspace_originals(session_model)
            # Before the code interpreter snapshots file_dir into the E2B file_list.
            await self._provision_session_skills(session_model)
            tools = await self._generate_tools(session_model, keep_plan=True)
            try:
                # Rebuild the SAME tool set the parked graph had, the knowledge tool
                # and its whitelist included (F002: one builder for all three paths).
                tools.extend(await self._build_task_knowledge_tool(session_model))
                # Rebuild on the SAME thread_id with a durable checkpointer so the
                # parked interrupt checkpoint is located (design §4.4).
                agent = await self._create_agent(session_model, tools, checkpointer=make_checkpointer())
                self._check_termination()
                await self._drive_resume(agent, session_model, user_input)
                # F035 reload parity: the resume re-stream above may have rewritten the
                # session pseudo task's history, dropping the is_completed/user_input
                # stamp on the answered clarify steps. Re-apply the persisted answers
                # (task_data.clarify_answers) so a refreshed turn still shows the
                # answered "已明确用户意图" rows. This is the last history write of the
                # turn, so it wins over anything the re-stream did.
                await self._state_manager.restamp_clarify_answers(session_model.id)
                # Finalize the resumed turn. Without this the resumed task never
                # pushes FINAL_RESULT (the frontend keeps spinning on the answered
                # ask_user) — the fresh/continue paths finalize, the resume path
                # historically did not. _handle_task_completion no-ops if the agent
                # parked AGAIN (another ask_user this round) via _waiting_for_input.
                await self._handle_task_completion(session_model)
            finally:
                for one in tools:
                    if one.name == "bisheng_code_interpreter":
                        one.close()
                        break

    async def _drive_resume(self, agent, session_model: LinsightSessionVersion, user_input) -> None:
        """Resume driver — reuses the Track-A astream + StreamEventMapper pipeline.

        Feeds ``Command(resume=user_input)`` into the same LangGraph thread
        (``thread_id = session_version_id``) so resumed chunks are normalised and
        rendered identically to the fresh path (design §4.4). The durable
        checkpointer is already bound to the agent at construction; thread_id
        reuse locates the persisted interrupt checkpoint.

        A stop request (or a lost lease) cancels the stream; see ``_drive_turn``.
        """
        from langgraph.types import Command

        await self._drive_turn(agent, session_model, Command(resume=user_input))

    # ==================== Continue (multi-turn conversation) ====================

    @privacy_turn("deep_research")
    async def async_continue(
        self,
        session_version_id: str,
        question: str,
        tenant_id: int | None = None,
        run_id: str | None = None,
    ) -> None:
        """Continue a finished conversation with a new user turn (F035 multi-turn).

        Unlike ``async_resume`` (which answers a parked ask_user interrupt via
        ``Command(resume=...)``), this feeds a brand-new ``HumanMessage`` into the
        SAME LangGraph thread (``thread_id = session_version_id``). Because the
        Redis checkpointer persists the full message history, the agent keeps the
        prior context — the follow-up is interpreted against everything said
        before, not in isolation. One task-mode conversation therefore stays a
        single session_version + single thread across every round (the legacy
        "new version per submit" model is bypassed for follow-ups).
        """
        self.session_version_id = session_version_id
        self._run_id_hint = run_id
        self._queue_item = self._encode_own_queue_item(tenant_id=tenant_id, continue_question=question)
        trace_id_var.set(self.session_version_id)
        logger.info(f"Continue the conversation: session_version_id={self.session_version_id}")
        tenant_context_token: Token | None = None
        try:
            tenant_context_token = await self._restore_tenant_context(
                session_version_id,
                task_tenant_id=tenant_id,
            )
            await ensure_linsight_permission_runtime()
            async with self._managed_resume() as session_model:
                await self._continue_workflow(session_model, question)
        except UserTerminationError:
            logger.info(f"Continued task terminated by user: session_version_id={self.session_version_id}")
        except TaskAlreadyInProgressError:
            logger.warning(f"Continued task already in progress: session_version_id={self.session_version_id}")
        except TaskExecutionError as e:
            logger.error(f"Continue task execution failed: session_version_id={self.session_version_id}, error={e}")
            await self._handle_execution_error(e)
        except Exception as e:
            logger.error(f"Unknown error on continue: session_version_id={self.session_version_id}, error={e}")
            await self._handle_execution_error(e)
        finally:
            await self._end_memory_round()
            if tenant_context_token is not None:
                current_tenant_id.reset(tenant_context_token)

    async def _continue_workflow(self, session_model: LinsightSessionVersion, question: str) -> None:
        """Rebuild the agent on the same thread and drive a new user turn."""
        from bisheng.linsight.domain.services.checkpointer import make_checkpointer

        with self._billing_scope(session_model):
            # A continued round starts from COMPLETED; flip back to IN_PROGRESS so the
            # frontend leaves the "done" state and re-opens the WS event stream.
            await self._update_session_status(session_model, SessionVersionStatusEnum.IN_PROGRESS)
            # F132: a /continue follow-up is a new round, never auto-consolidated (P-01 option C).
            await self._begin_memory_round(session_model, follow_up=True)

            self.llm = await self._get_round_llm(session_model)
            # Same session workspace, new local dir: output/ from the previous round
            # is still in MinIO and must be back in file_dir before copy-in.
            await self._merge_run_uploads(session_model)
            await self._sync_workspace_originals(session_model)
            # Before the code interpreter snapshots file_dir into the E2B file_list.
            await self._provision_session_skills(session_model)
            tools = await self._generate_tools(session_model)
            try:
                tools.extend(await self._build_task_knowledge_tool(session_model))
                agent = await self._create_agent(session_model, tools, checkpointer=make_checkpointer())
                self._check_termination()
                await self._drive_continue(agent, session_model, question)
                await self._handle_task_completion(session_model)
            finally:
                for one in tools:
                    if one.name == "bisheng_code_interpreter":
                        one.close()
                        break

    async def _drive_continue(self, agent, session_model: LinsightSessionVersion, question: str) -> None:
        """Continue driver — feeds a new HumanMessage into the same thread.

        Shares the astream + StreamEventMapper pipeline with the fresh/resume
        paths so continued chunks render identically. ``thread_id`` reuse +
        durable checkpointer mean the new turn appends to the persisted message
        history and the agent answers with full prior context.
        """
        # Prepend the current-time block (same rationale as _build_agent_input):
        # per-task time awareness without busting the static system-prompt cache.
        agent_input = {
            "messages": [{"role": "user", "content": f"{self._current_time_block()}\n# 用户问题\n{question}"}]
        }
        await self._drive_turn(agent, session_model, agent_input)

    async def _drive_turn(self, agent, session_model: LinsightSessionVersion, agent_input) -> None:
        """Drive one resumed or continued turn; a stop cancels the stream.

        Returns normally in every handled case, and the caller goes on to
        ``_handle_task_completion``. After a stop (or a lost lease) the stream
        was cancelled and ``_is_terminated`` is set, so that call takes its
        termination branch (``_handle_user_termination``): the same terminal
        handling a stop gets on the fresh path.
        """
        try:
            await self._run_until_terminated(self._stream_agent(agent, agent_input, session_model))
        except (LinsightToolLoopError, GraphRecursionError) as e:
            # L3/L4 on the resume/continue path: stash the salvage; the caller's
            # _handle_task_completion renders it as a partial result.
            self._stash_partial_abort(e)

    async def _stream_agent(self, agent, agent_input, session_model: LinsightSessionVersion) -> None:
        """One ``astream`` of the agent, translated by the mapper and dispatched to ``_handle_event``.

        Shared by the fresh, resume and continue paths, so their chunks are
        normalised and rendered identically.
        """
        mapper = self._stream_mapper(session_model)
        config = run_metrics.with_metric_callback(
            {
                "configurable": {"thread_id": self._thread_id(session_model)},
                # max_steps -> recursion_limit (design §2.5)
                "recursion_limit": _resolve_recursion_limit(settings.get_linsight_conf()),
            },
            # T038: on the unified channel the config also marks the first model
            # request (None outside the run scope).
            run_metrics.current(),
        )
        # subgraphs=True so subagent (子图) events冒泡父流 with a namespace
        # prefix the mapper uses to归并 nested step cards (design §3.1/§3.7).
        # LIVE (design #1, 2026-06-17): the `task` subagent tool is RE-ENABLED —
        # agent_factory now registers a single "general-purpose" researcher
        # subagent and no longer strips `task`, so subgraph events ARE emitted
        # with a non-empty namespace. The mapper drops namespaced todos (the main
        # plan stays clean) and tags namespaced tool steps step_type="subagent".
        async for chunk in agent.astream(
            agent_input,
            config=config,
            stream_mode=["updates", "messages", "values"],
            subgraphs=True,
        ):
            mode, raw, namespace = self._unpack_stream_chunk(chunk)
            # Capture the agent's latest top-level reply as a fallback
            # answer for the no-TaskEnd case (e.g. a greeting the planner
            # answers directly without spawning sub-tasks), plus whether it
            # left tool calls pending (drives the abort classification).
            if mode == "values" and not namespace and isinstance(raw, dict):
                self._capture_values_snapshot(raw)
            for event in await self._normalize_chunk(mapper, mode, raw, namespace):
                await self._handle_event(agent, event, session_model)

    async def _run_until_terminated(self, execution) -> bool:
        """Run the coroutine ``execution`` until it ends or the run is terminated.

        ``_is_terminated`` is set by the termination monitor (the record was
        stopped) and by ``_unified_watch`` (stop flag, or the lease was lost).
        It is looked at every ``TERMINATION_RACE_INTERVAL`` seconds; once set,
        ``execution`` is cancelled and awaited. Returns True when ``execution``
        completed and False when it was cancelled for a termination. An
        exception of ``execution`` propagates unchanged.

        When the caller itself is cancelled (the worker is going down),
        ``execution`` is cancelled with it instead of being left running.
        """

        async def termination_monitor():
            while True:
                await asyncio.sleep(self.TERMINATION_RACE_INTERVAL)
                self._check_termination()

        agent_task = asyncio.create_task(execution)
        monitor_task = asyncio.create_task(termination_monitor())
        try:
            await asyncio.wait([agent_task, monitor_task], return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (agent_task, monitor_task):
                if not task.done():
                    task.cancel()
            # Both have ended after this line; their outcome is read below.
            await asyncio.gather(agent_task, monitor_task, return_exceptions=True)

        if agent_task.cancelled():
            monitor_error = None if monitor_task.cancelled() else monitor_task.exception()
            if monitor_error is not None and not isinstance(monitor_error, UserTerminationError):
                # The monitor itself broke; that is not a stop request.
                raise monitor_error
            logger.info("Agent task terminated by user")
            return False
        error = agent_task.exception()
        if isinstance(error, UserTerminationError):
            logger.info("Agent task terminated by user")
            return False
        if error is not None:
            raise error
        logger.info("The agent task is completed normally")
        return True

    async def _execute_workflow(self, session_model: LinsightSessionVersion):
        """Execute the core logic of the workflow"""
        from bisheng.linsight.domain.services.checkpointer import make_checkpointer

        # F004: select the conversation thread before persisting the run status.
        await self._enter_conversation_thread(session_model)

        with self._billing_scope(session_model):
            # Update session status to in progress
            await self._update_session_status(session_model, SessionVersionStatusEnum.IN_PROGRESS)

            # F035 Track J: write a placeholder task turn at start so a refresh
            # mid-execution (incl. parked HITL) still sees the in-flight turn in the
            # unified conversation stream; completion upserts the same row with the
            # final answer. The live state (running / waiting_for_user_input) is read
            # by SV from the linsight detail endpoints on reload.
            await linsight_execute_utils.persist_task_turn_message(session_model)
            # F132: the round starts once its task message row exists (summary row bound to it).
            await self._begin_memory_round(session_model)

            # Cross-turn continuity: seed this turn's workspace from the previous turn
            # so a follow-up (e.g. "convert the report to HTML") can read and build on
            # the prior turn's deliverables. New-turn path only (resume reuses the same
            # svid workspace). Best-effort — never blocks the turn. F004: a run on the
            # conversation thread prepares the conversation workspace instead.
            await self._prepare_run_workspace(session_model)
            # Must run between the seed and tool construction: the code interpreter's
            # file list is snapshotted from file_dir when the tool is built.
            await self._sync_workspace_originals(session_model)
            # Skill bundles land in that same directory before the snapshot, so the
            # E2B file_list includes /skills/. _create_agent provisions again and
            # skips any directory this call already recorded.
            await self._provision_session_skills(session_model)

            # Initialization Execution Component
            self.llm = await self._get_round_llm(session_model)
            tools = await self._generate_tools(session_model)
            try:
                # Build Tool List. The knowledge tool only searches the bases the
                # user selected (its whitelist); file permission is checked per search.
                tools.extend(await self._build_task_knowledge_tool(session_model))
                # Create agent (deepagents CompiledStateGraph, F035 §2.1).
                # Durable Redis checkpointer (same as the resume path) so a HITL
                # interrupt parked here is locatable on resume — which rebuilds the
                # agent on the same thread_id in a possibly different worker process.
                agent = await self._create_agent(session_model, tools, checkpointer=make_checkpointer())

                # Check if terminated during initialization
                self._check_termination()

                # F035: the legacy `agent.generate_task` precall is removed. With the
                # deepagents kernel the task清单 is produced by the planner during
                # `astream` (write_todos) and emitted as GenerateSubTask by the
                # StreamEventMapper -> _handle_generate_subtask -> _save_task_info
                # (design §3.3 row 2). Tasks are no longer pre-generated/saved here.
                success = await self._execute_agent_tasks(agent, session_model)
            finally:
                # Clean the sandbox of the code interpreter
                for one in tools:
                    if one.name == "bisheng_code_interpreter":
                        one.close()
                        break

            if success:
                await self._handle_task_completion(session_model)
            else:
                await self._handle_user_termination(session_model)
                raise UserTerminationError("Task terminated by user")

    # ==================== Long-term memory (F132) ====================

    def _memory_round(self) -> LinsightMemoryRound:
        # Tests build the executor with __new__; keep the hooks safe there.
        if getattr(self, "_memory", None) is None:
            self._memory = LinsightMemoryRound()
        return self._memory

    async def _begin_memory_round(self, session_model: LinsightSessionVersion, **kwargs) -> None:
        await self._memory_round().begin(session_model, push=self._push_memory_signal, **kwargs)

    async def _push_memory_signal(self, data: dict) -> None:
        await self._state_manager.push_message(MessageData(event_type=MessageEventType.MEMORY, data=data))

    async def _end_memory_round(self) -> None:
        await self._memory_round().end(getattr(self, "_waiting_for_input", False))

    # ==================== Session and State Management ====================

    async def _get_session_model(self, session_version_id: str) -> LinsightSessionVersion:
        """Get session model"""
        try:
            return await LinsightSessionVersionDao.get_by_id(session_version_id)
        except Exception as e:
            raise TaskExecutionError(f"Failed to get session model: {e}")

    async def _is_session_in_progress(self, session_model: LinsightSessionVersion) -> bool:
        """Check if the session is already in progress"""
        if session_model.status == SessionVersionStatusEnum.IN_PROGRESS:
            logger.info(f"Sessions {session_model.id} Already in progress")
            return True
        return False

    async def _update_session_status(self, session_model: LinsightSessionVersion, status: SessionVersionStatusEnum):
        """Update session status"""
        session_model.status = status
        await self._state_manager.set_session_version_info(session_model)

    # ==================== Component Initialization ====================

    async def _get_round_llm(self, session_model: LinsightSessionVersion) -> BaseChatModel:
        """Resolve the round's LLM and check the DSH monthly allowance once.

        With ``dsh.enabled`` every model call is still settled in the credit
        ledger, but only this round-start check compares usage with the limit,
        so a round that has started runs to completion. Outside the
        ``_get_llm`` try so a credit error keeps its own type and error_type.
        """
        from bisheng.dsh.domain.services.chat_credits import admit_round

        llm = await self._get_llm(session_model)
        await admit_round(llm)
        return llm

    async def _get_llm(self, session_model: LinsightSessionVersion) -> BaseChatModel:
        """Resolve the per-task execution LLM (tool init / helper calls).

        Reuses ``agent_factory._resolve_model`` so this helper LLM and the agent
        itself share one model-resolution path: the per-task ``model`` chosen at
        submit time (``session_model.model``), falling back to the tenant
        ``linsight_default_model_id`` only when it is empty. Previously this
        ignored the per-task model and always pulled the tenant default, so a
        task with a valid frontend-selected model still failed when the tenant
        default was missing/deleted/offline. F022 INV-T18: tenant resolution +
        share fallback are threaded inside ``_resolve_model`` via
        ``session_model.tenant_id`` (admin-scope ContextVar is unset in the
        Worker subprocess).
        """
        try:
            # ``_resolve_model`` also reports the model's declared vision capability,
            # which only the agent's guards consume — this helper LLM never carries
            # attachments, so the flag is dropped here.
            model, _supports_vision = await _resolve_model(session_model, getattr(session_model, "model", None))
            return model
        except Exception as e:
            # Keep the generic user-facing message, but chain + log the real
            # cause so the original stack trace surfaces (project error-handling
            # rule: never launder exceptions into a flat message).
            logger.exception(f"Linsight LLM resolution failed: session_version_id={self.session_version_id}")
            raise TaskExecutionError(
                "The task has been terminated, please contact the administrator to check the status of the Ideas task execution model"
            ) from e

    async def _push_ingest_step(
        self,
        svid: str,
        call_id: str,
        *,
        phase: str,
        done: int,
        total: int,
        file_name: str = "",
        output: str = "",
        failure_info: dict | None = None,
    ) -> None:
        """Publish one attachment-ingest progress frame on the session pseudo task.

        Carries only DATA — the row's wording lives in the client's locale files.
        A backend-formatted label would be a Chinese string on a Japanese user's
        timeline, and it lands in persisted history, so it would stay wrong after
        a language switch. ``ExecStep.extra_info`` is the documented channel for
        exactly this ("额外信息，包含文件上传等其他信息") and the client already
        threads it through to ``MergedStep.extraInfo``.

        Stable ``call_id`` on purpose: ``add_execution_task_step`` upserts by it,
        so the twelve progress frames of a twelve-file batch collapse into ONE
        history row that keeps re-rendering, instead of twelve dead rows.
        """
        try:
            step = ExecStep(
                task_id=svid,
                call_id=call_id,
                call_reason="",
                name=_INGEST_STEP_NAME,
                step_type="tool",
                status="end" if phase in _INGEST_TERMINAL_PHASES else "start",
                output=output,
                extra_info={
                    "ingest_progress": {"phase": phase, "done": done, "total": total, "file_name": file_name},
                    **({"failure_info": failure_info} if failure_info else {}),
                },
            )
            await self._state_manager.add_execution_task_step(svid, step=step)
            await self._state_manager.push_message(
                MessageData(event_type=MessageEventType.TASK_EXECUTE_STEP, data=step.model_dump())
            )
            await self._emit_unified_steps([step])
        except Exception as e:
            # Progress rendering is not worth failing an ingest over.
            logger.warning(f"Failed to push ingest progress step for {svid}: {e}")

    async def _ingest_pending_attachments(self, session_model: LinsightSessionVersion) -> None:
        """Materialize deferred attachments before anything reads them.

        Deadline: this MUST complete before ``_init_file_directory`` (the local
        prefetch), before ``_generate_tools`` (the code interpreter snapshots
        ``os.walk(file_dir)``) and before ``prepare_file_list`` (the 可用文件
        pointer block) — and before WorkspaceBackend serves ``read_file``, since
        ingestion is what physically PUTs ``workspace/{svid}/uploads/*``.

        A per-file failure never gets here: ``_process_submitted_files`` degrades
        it to ``valid=False`` and carries on, so a ten-file task still runs when
        one attachment is unreadable. Anything that DOES escape is systemic —
        storage unreachable, a malformed ref — and is raised, not swallowed.
        Swallowing it would leave ``files`` empty and let the agent answer a
        question about "the attached report" with no attachment at all: a
        confident answer about a document it never saw, with one muted timeline
        row as the only trace. ``pending_files`` is left intact so
        /workbench/continue can retry the same batch.
        """
        pending = session_model.pending_files
        if not pending:
            return

        svid = session_model.id
        total = len(pending)
        call_id = f"ingest_uploads_{svid}"

        async def on_progress(done: int, count: int, file_name: str) -> None:
            await self._push_ingest_step(svid, call_id, phase="running", done=done, total=count, file_name=file_name)

        # The progress frames render as ordinary tool rows (step_type="tool"), which
        # the step logger deliberately does not spell out; log the boundaries here
        # so "where did the 19 minutes go" stays greppable from the worker log.
        logger.info(f"Ingesting {total} deferred attachment(s): session_version_id={svid}")
        try:
            # First frame before any byte is touched: the worker has already taken
            # the task off the queue, so without this the timeline sits empty for
            # however long the first file takes to parse.
            await self._push_ingest_step(svid, call_id, phase="running", done=0, total=total)

            ingested = await LinsightWorkbenchImpl.ingest_pending_files(
                session_model,
                on_progress=on_progress,
                should_abort=lambda: self._is_terminated,
            )
            if not ingested:
                return

            # Writes the row and THEN the Redis snapshot (set_session_version_info
            # is DB-first). The order is load-bearing: the IN_PROGRESS flip above
            # already cached a snapshot carrying files=None, and
            # get_session_version_info reads Redis first — skipping this refresh
            # would shadow the freshly ingested files for the whole run.
            await self._state_manager.set_session_version_info(session_model)
        except Exception as e:
            logger.exception(f"Pending attachment ingest failed: session_version_id={svid}: {e}")
            # Keep provider diagnostics in logs and expose safe provenance only.
            await self._push_ingest_step(
                svid,
                call_id,
                phase="failed",
                done=0,
                total=total,
                output=FailureContextAdapter.safe_detail(e),
                failure_info=FailureContextAdapter.from_error(e),
            )
            raise TaskExecutionError(f"Failed to ingest uploaded attachments: {e}") from e

        # The chips on the question row were persisted before anything was known
        # about these files; stamp the parse result onto them now that it exists.
        # Best-effort by design — a history nicety must not fail a run whose
        # attachments are already in place.
        try:
            await linsight_execute_utils.annotate_task_user_turn_files(session_model)
        except Exception as e:
            logger.warning(f"Failed to annotate question attachments for {svid}: {e}")

        done = len(session_model.files or [])
        phase = "aborted" if self._is_terminated else "done"
        logger.info(f"Deferred attachment ingest {phase} {done}/{total}: session_version_id={svid}")
        failure_info = next(
            (
                info
                for item in (session_model.files or [])
                if (info := FailureContextAdapter.validate(item.get("failure_info")))
            ),
            None,
        )
        await self._push_ingest_step(svid, call_id, phase=phase, done=done, total=total, failure_info=failure_info)

    @create_cache_folder_async
    async def _init_file_directory(self, session_model: LinsightSessionVersion) -> str:
        """Initialization file directory"""
        file_dir = os.path.join(CACHE_DIR, "linsight", session_model.id[:8])
        file_dir = os.path.normpath(file_dir)
        os.makedirs(file_dir, exist_ok=True)

        if session_model.files:
            # Only entries that carry a parsed-markdown object can be prefetched. A
            # file without ``markdown_file_path`` (e.g. an org-KB reference, or a file
            # still parsing) must be SKIPPED — not crash task startup. (The agent reads
            # uploaded sources through the WorkspaceBackend ``uploads/`` keys anyway, so
            # this local prefetch is best-effort cache warming, not the access path.)
            entries = [f for f in session_model.files if isinstance(f, dict) and f.get("markdown_file_path")]
            skipped = len(session_model.files) - len(entries)
            if skipped:
                logger.warning(f"{skipped} uploaded file(s) without markdown_file_path skipped for local prefetch")

            # A passthrough file (text, or an Excel original) has no separate
            # markdown view — its seed object and its original are the same bytes. It is fetched by the raw track below,
            # which lands it under ``uploads/`` where the pointer block says it is;
            # letting it through here as well would ALSO drop a flat copy at the task
            # root, and the code interpreter's file list (``os.walk``) would show the
            # same file twice under two different paths.
            downloadable = [
                f for f in entries if f.get("ingest_mode") not in LinsightWorkbenchImpl._ORIGINAL_ONLY_MODES
            ]

            # Concurrent downloads
            download_tasks = [self._download_file(file_info, file_dir) for file_info in downloadable]

            results = await asyncio.gather(*download_tasks, return_exceptions=True)

            # Record Download Failed Files
            for i, result in enumerate(results):
                if isinstance(result, Exception):
                    file_name = os.path.basename(downloadable[i].get("markdown_file_path") or "")
                    logger.error(f"This content failed to load {file_name}: {result}")

            # Second track: the ORIGINAL spreadsheets / documents. The code
            # interpreter's file list is built from ``os.walk(file_dir)``
            # (workbench_impl._init_bisheng_code_tool), so an original that never
            # lands here is invisible to pandas / python-docx / fitz — which is the
            # whole point of keeping it. Best-effort: a miss costs the precise-data
            # track, never the task.
            # Selected from ``entries``, not ``downloadable``: passthrough files are
            # excluded from the markdown track precisely so they arrive here.
            raw_files = [f for f in entries if f.get("raw_filename") and f.get("original_file_path")]
            if raw_files:
                raw_results = await asyncio.gather(
                    *[self._download_raw_original(f, file_dir) for f in raw_files], return_exceptions=True
                )
                for i, result in enumerate(raw_results):
                    if isinstance(result, Exception):
                        logger.warning(f"Original not prefetched {raw_files[i].get('raw_filename')}: {result}")

        # Baseline for deliverable detection: everything present BEFORE the agent
        # runs (i.e. the prefetched upload sources). Captured here — after the
        # prefetch, at the single point every driver goes through — so the
        # completion scan can tell what the agent actually produced.
        self._baseline_files = linsight_execute_utils.snapshot_file_fingerprints(file_dir)

        return file_dir

    async def _download_file(self, file_info: dict, target_dir: str) -> str:
        """Download individual files"""
        object_name = file_info.get("markdown_file_path")
        if not object_name:
            raise ValueError("file entry missing markdown_file_path")
        file_name = file_info.get("markdown_filename", os.path.basename(object_name))
        # ``markdown_filename`` carries the folder-upload sub-path (``年报/2024/Q1.md``)
        # for files that came in as part of a directory, so the parent dirs have to
        # exist before the write -- which is exactly what would turn a traversing
        # name into a write anywhere on disk. Producers sanitize the name today;
        # this refuses one that escaped anyway, instead of trusting every future
        # producer to remember.
        file_path = str(resolve_inside(target_dir, file_name))
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        minio_client = await get_minio_storage()
        try:
            file_url = await minio_client.get_share_link(object_name, clear_host=False)
            http_client = await get_http_client()

            with open(file_path, "wb") as f:
                async for chunk in http_client.stream(method="GET", url=str(file_url)):
                    f.write(chunk)

            if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
                raise ValueError(f"File download failed or empty: {object_name}")

            return file_path

        except Exception as e:
            logger.error(f"Download failed {object_name}: {e}")
            raise

    async def _download_raw_original(self, file_info: dict, target_dir: str) -> str:
        """Prefetch the ORIGINAL upload next to its markdown view.

        Mirrors ``_download_file`` but reads ``original_file_path`` (formal bucket)
        and lands under ``uploads/<raw_filename>``. The subdirectory is load-bearing:
        the workspace key is ``uploads/x.xlsx`` and that is the path the pointer
        block hands the model, while the code interpreter resolves paths relative to
        ``file_dir``. Landing the original flat here (the original implementation)
        meant the one path the model was told about did not exist in the sandbox —
        the whole point of carrying the original was lost. The markdown track stays
        flat on purpose: it is only ever read through ``read_file``, which goes to
        the workspace, so it needs no local path parity.
        """
        object_name = file_info["original_file_path"]
        file_path = str(resolve_inside(target_dir, UPLOADS_DIR, file_info["raw_filename"]))
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        minio_client = await get_minio_storage()
        file_url = await minio_client.get_share_link(object_name, clear_host=False)
        http_client = await get_http_client()

        with open(file_path, "wb") as f:
            async for chunk in http_client.stream(method="GET", url=str(file_url)):
                f.write(chunk)

        if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
            raise ValueError(f"Original download failed or empty: {object_name}")
        return file_path

    async def _generate_tools(self, session_model: LinsightSessionVersion, keep_plan: bool = False) -> list:
        """Resolve authorized task infrastructure and the run's tool plan (F006 decision 17).

        The pinned tools are bound here; the searchable and skill-dependency pools
        go to the agent through ``self._deferred_pool``. A tool that fails to
        initialise becomes a failed step and the task goes on (AC-40).
        """
        await self._sync_workspace_originals(session_model)

        assembly = await self._assemble_run_tools(session_model, keep_plan=keep_plan)
        for failure in assembly.failures:
            await self._push_tool_init_failure(session_model.id, failure)
        self._deferred_pool = assembly.deferred
        tools = list(assembly.tools)
        self._retarget_code_interpreter(tools, session_model)
        self._attach_file_events(tools, session_model)
        # F132: memory_write / memory_search for this round (one place covers the
        # fresh, continue and resume paths); empty when memory is off.
        return [*tools, *self._memory_round().tools()]

    async def _assemble_run_tools(self, session_model: LinsightSessionVersion, keep_plan: bool = False):
        """Plan and bind this run's tools. ``keep_plan`` (ask_user resume) and a relay keep the first run's lists."""
        from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
        from bisheng.common.dependencies.user_deps import UserPayload
        from bisheng.linsight.domain.services.checkpointer import make_checkpointer
        from bisheng.linsight.domain.services.deferred_tools_middleware import read_prior_plan
        from bisheng.linsight.domain.services.tool_assembly import (
            ToolAssemblyRequest,
            assemble_tools,
            plan_run_tools,
        )
        from bisheng.linsight.domain.services.unattended_run import is_unattended_run

        login_user = await UserPayload.init_login_user(
            user_id=session_model.user_id, user_name="", tenant_id=current_tenant_id.get()
        )
        channel = "open_api" if is_unattended_run(session_model) else "workbench"
        prior_plan = None
        if channel == "workbench" and (keep_plan or getattr(getattr(self, "_unified", None), "relay", False)):
            prior_plan = await read_prior_plan(make_checkpointer(), self._thread_id(session_model))
            if prior_plan is None:
                logger.info(
                    "task {}: no plan snapshot on the thread; planning from the current state", session_model.id
                )
        plan = await plan_run_tools(
            login_user,
            channel=channel,
            tool_tree=list(session_model.tools or []),
            skill_root=self.file_dir,
            prior_plan=prior_plan,
        )
        return await assemble_tools(
            ToolAssemblyRequest(
                user_id=session_model.user_id,
                login_user=login_user,
                plan=plan,
                channel=channel,
                # AC-35: deep research always has a workspace, so the interpreter is bound.
                file_dir=self.file_dir,
                session_version_id=session_model.id,
                app_type=ApplicationTypeEnum.LINSIGHT,
                data_source_id=session_model.data_source_id,
                tenant_id=session_model.tenant_id,
                app_id=session_model.session_id,
            )
        )

    # ==================== Conversation thread (F004 decision 7) ====================

    @staticmethod
    def _thread_id(session_model) -> str:
        """The LangGraph thread of this run: the stored one, else ``session_version_id``."""
        return get_run_thread_id(session_model)

    @classmethod
    def _on_conversation_thread(cls, session_model) -> bool:
        session_id = getattr(session_model, "session_id", None)
        return (
            bool(session_id) and has_stored_run_thread_id(session_model) and cls._thread_id(session_model) == session_id
        )

    @classmethod
    def _workspace_prefix(cls, session_model) -> str:
        """``workspace/{conversation_id}`` on the conversation thread, else ``workspace/{svid}``."""
        if cls._on_conversation_thread(session_model):
            return workspace_prefix_for(session_model.session_id)
        return workspace_prefix_for(session_model.id)

    def _workspace_backend(self, session_model, minio, citation_scope=None):
        from bisheng.linsight.domain.services.workspace_backend import WorkspaceBackend

        return WorkspaceBackend(
            svid=session_model.id,
            minio=minio,
            file_dir=self.file_dir,
            citation_scope=citation_scope,
            workspace_prefix=self._workspace_prefix(session_model),
            # T055: None outside the run scope.
            on_output_file=self._unified_file_relay(session_model),
        )

    def _unified_file_relay(self, session_model):
        """The writer of this execution's ``file`` events, or None outside the run scope (T055)."""
        run = getattr(self, "_unified", None)
        if run is None or run.terminal or run.lease_lost:
            return None
        if run.file_relay is None:
            from bisheng.linsight.domain.services.file_events import FileEventRelay

            try:
                run.file_relay = FileEventRelay(
                    run.emit, run_id=run.run_id, workspace_prefix=self._workspace_prefix(session_model)
                )
            except RuntimeError:
                # Built outside the event loop of the run (a synchronous caller):
                # no live file events; the files are still announced at the end.
                logger.warning("planned run={}: file events are off, no running event loop", run.run_id)
                return None
        return run.file_relay

    def _attach_file_events(self, tools: list, session_model) -> None:
        """Have the code interpreter report the files it mirrored into the workspace (T055)."""
        relay = self._unified_file_relay(session_model)
        if relay is None:
            return
        for tool in tools:
            executor = getattr(tool, "executor", None)
            if getattr(tool, "name", None) == CODE_INTERPRETER_TOOL and getattr(executor, "workspace_prefix", None):
                executor.on_workspace_file = relay.synced

    def _retarget_code_interpreter(self, tools: list, session_model) -> None:
        """Make the code interpreter mirror its files into the workspace the file tools read.

        The tool binder addresses ``workspace/{svid}``. On the conversation thread
        the file tools read ``workspace/{conversation_id}``; both must be the same prefix.
        """
        if not self._on_conversation_thread(session_model):
            return
        for tool in tools:
            executor = getattr(tool, "executor", None)
            if getattr(tool, "name", None) == CODE_INTERPRETER_TOOL and getattr(executor, "workspace_prefix", None):
                executor.workspace_prefix = self._workspace_prefix(session_model)

    async def _enter_conversation_thread(self, session_model: LinsightSessionVersion) -> None:
        """New-turn path: put this run on the conversation thread.

        Only sets the field; the caller's next status write persists the record.
        A record that already stores a thread id keeps it.
        """
        if has_stored_run_thread_id(session_model):
            return
        set_run_thread_id(session_model, session_model.session_id)
        logger.info("Run {} uses the conversation thread {}", session_model.id, session_model.session_id)

    async def _thread_has_checkpoint(self, thread_id: str) -> bool:
        from bisheng.linsight.domain.services.checkpointer import make_checkpointer

        return await make_checkpointer().aget_tuple({"configurable": {"thread_id": thread_id}}) is not None

    async def _prepare_run_workspace(self, session_model: LinsightSessionVersion) -> None:
        """New-turn path: bring earlier files into this run's workspace.

        The run is on the conversation thread (``_enter_conversation_thread`` ran
        before), whose workspace is shared by every run of the conversation.
        When the thread has no checkpoint (the conversation predates the unified
        runtime, or the checkpoint expired), mark the run for a history rebuild
        and take over the latest version's workspace.
        """
        self._thread_checkpoint_found = await self._thread_has_checkpoint(self._thread_id(session_model))
        # This run's uploads replace same-named files of earlier runs (``_merge_run_uploads``).
        # The takeover below runs after it and never overwrites, so these uploads
        # also win over the files of the previous version.
        await self._merge_run_uploads(session_model)
        if self._thread_checkpoint_found:
            return
        try:
            versions = await LinsightSessionVersionDao.get_session_versions_by_session_id(session_model.session_id)
            prev = next((v for v in versions if v.id != session_model.id), None)
            if prev is not None:
                await self._merge_into_workspace(session_model, self._workspace_prefix(prev))
        except Exception as e:
            # Best-effort: a failure here never blocks the turn.
            logger.opt(exception=True).warning("latest-version workspace takeover skipped (non-fatal): {}", e)

    async def _merge_run_uploads(self, session_model: LinsightSessionVersion) -> None:
        """Merge the files ingested under ``workspace/{svid}`` into the conversation workspace.

        Attachment ingest still addresses the run's own prefix. No-op on the legacy
        thread, where that prefix is the workspace. Best-effort.

        An attachment replaces a same-named file an earlier run left in the
        conversation workspace (``uploads/合同.md`` of run 1 against the edited
        ``合同.docx`` of run 2): the pointer block of this run names that path, so
        the agent must read this run's file. Only a NEWER source object replaces
        (``copy_workspace_prefix(replace_older=True)``), so calling this again on
        resume / continue does not undo what was written to the workspace since.
        """
        if not self._on_conversation_thread(session_model):
            return
        try:
            await self._merge_into_workspace(session_model, workspace_prefix_for(session_model.id), replace_older=True)
        except Exception as e:
            logger.opt(exception=True).warning("run uploads merge skipped (non-fatal): {}", e)

    async def _merge_into_workspace(
        self, session_model: LinsightSessionVersion, src_prefix: str, *, replace_older: bool = False
    ) -> None:
        """Merge ``src_prefix`` into this run's workspace.

        ``replace_older=False``: an existing file is never overwritten (the source
        is older: the previous version's workspace). ``True``: a newer source
        file replaces it (the source is this run's attachments).
        """
        dst_prefix = self._workspace_prefix(session_model)
        minio = await get_minio_storage()
        copied = await copy_workspace_prefix(
            minio, src_prefix=src_prefix, dst_prefix=dst_prefix, only_if_empty=False, replace_older=replace_older
        )
        if copied:
            logger.info("Merged {} file(s) from {} into {}", copied, src_prefix, dst_prefix)

    async def _prior_context_for_run(self, session_model: LinsightSessionVersion) -> str:
        """Earlier turns rebuilt from ``ChatMessage`` for the first message of this run.

        A conversation thread that already has a checkpoint carries the earlier
        messages itself; adding the rebuilt summary would repeat them.
        """
        if self._on_conversation_thread(session_model) and getattr(self, "_thread_checkpoint_found", False):
            return ""
        return await linsight_execute_utils.build_prior_conversation_summary(session_model.session_id)

    async def _provision_session_skills(self, session_model: LinsightSessionVersion):
        """Copy task-candidate bundles, then record which row owns each directory.

        Fresh, resume, continue and agent rebuild all call
        ``materialize_session_skills``. The first call in a workflow runs before
        the code interpreter walks ``file_dir``. A later call in the same run
        sees ``skill_snapshot`` and does not write another skill into those
        directories.
        """
        from bisheng.linsight.domain.services.skill_provisioning import materialize_session_skills
        from bisheng.linsight.domain.services.unattended_run import is_unattended_run

        minio = await get_minio_storage()
        backend = self._workspace_backend(session_model, minio)
        result = await materialize_session_skills(
            backend,
            session_model.tenant_id,
            getattr(session_model, "skills", None),
            user_id=getattr(session_model, "user_id", None),
            skill_snapshot=getattr(session_model, "skill_snapshot", None),
            strict=is_unattended_run(session_model),
        )
        if getattr(session_model, "user_id", None) is not None:
            session_model.skill_snapshot = list(result.snapshot or [])
            if result.selected_names is not None:
                session_model.skills = result.selected_names
            if getattr(self, "_state_manager", None) is not None:
                await self._state_manager.set_session_version_info(session_model)
        return result

    async def _run_citation_scope(self, session_model: LinsightSessionVersion):
        """F069: one citation scope per run, shared by the knowledge tool and the agent.

        Created on first use in a run (fresh / resume / continue) and hydrated from
        Redis so the completion audit still knows the sources seen before a park or
        a worker restart. P1 contract: the system setting decides for a NEW session;
        a session that already has a handle table keeps the contract pinned in it
        (scope.load reads meta:enabled), so a resume / follow-up after a switch
        flip never changes contract mid-way (design decision 6).
        """
        scope = getattr(self, "_citation_scope", None)
        if scope is not None and scope.svid == session_model.id:
            return scope
        from bisheng.citation.domain.services.linsight_citation_scope import LinsightCitationScope

        try:
            handles_enabled = bool((await settings.aget_linsight_conf()).citation_handles_enabled)
        except Exception:
            logger.opt(exception=True).warning("citation_handles_enabled lookup failed; defaulting to on")
            handles_enabled = True
        scope = LinsightCitationScope(
            svid=session_model.id, session_id=session_model.session_id, enabled=handles_enabled
        )
        await scope.load()
        await scope.pin_contract()
        self._citation_scope = scope
        return scope

    async def _build_task_knowledge_tool(self, session_model: LinsightSessionVersion) -> list:
        """The knowledge tools of this run, from the same builders as daily chat (F002).

        A workbench run always gets the list and the search tool (F021). An Open API
        run gets the search tool only when it selected knowledge bases: they are the
        whitelist and the pinned tag scopes the search. The run's citation scope
        numbers the hits. Images are read by KbImageViewMiddleware, so no image
        registry is passed.
        """
        from bisheng.citation.domain.services.citation_prompt_helper import CitationRegistryCollector
        from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
        from bisheng.linsight.domain.services.unattended_run import is_unattended_run
        from bisheng.workstation.domain.services.chat_service import (
            _build_knowledge_list_tool,
            _build_knowledge_search_tool,
            _knowledge_bases_info,
        )

        try:
            if not is_unattended_run(session_model):
                login_user = await self._knowledge_search_user(session_model)
                if login_user is None:
                    return []
                tool = await _build_knowledge_search_tool(
                    [],
                    login_user,
                    CitationRegistryCollector(),
                    citation_scope=await self._run_citation_scope(session_model),
                    app_type=ApplicationTypeEnum.LINSIGHT,
                    allow_discovery=True,
                )
                return [_build_knowledge_list_tool(login_user), tool]
            kbs = await self._resolve_user_knowledge_bases(session_model)
            login_user = await self._knowledge_search_user(session_model) if kbs else None
            if login_user is None:
                return []

            # Queued and resumed runs may outlive a grant. Filter before building model-visible metadata.
            from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag

            allowed = await KnowledgeRag.afilter_usable_knowledge_ids(login_user, [kb.id for kb in kbs])
            info = _knowledge_bases_info(
                [kb for kb in kbs if kb.id in allowed], getattr(session_model, "knowledge_space_tag_filters", None)
            )
            if not info:
                return []
            tool = await _build_knowledge_search_tool(
                info,
                login_user,
                CitationRegistryCollector(),
                citation_scope=await self._run_citation_scope(session_model),
                app_type=ApplicationTypeEnum.LINSIGHT,
            )
        except Exception as exc:
            # F006 AC-40: a failed tool is a failed step, not a failed task.
            logger.opt(exception=True).warning("task {}: knowledge search tool unavailable", session_model.id)
            await self._push_tool_init_failure(
                session_model.id,
                {"tool_key": "search_knowledge_bases", "error": FailureContextAdapter.safe_detail(exc)},
            )
            return []
        return [tool] if tool is not None else []

    async def _selection_note(self, session_model: LinsightSessionVersion) -> str:
        """What the user picked for this turn, written for the model (F021). "" for the Open API."""
        from bisheng.linsight.domain.services.unattended_run import is_unattended_run
        from bisheng.workstation.domain.services.knowledge_selection import build_selection_note, selected_ids

        if is_unattended_run(session_model):
            return ""
        knowledge = {
            "organization_knowledge_ids": getattr(session_model, "organization_knowledge_ids", None),
            "knowledge_space_ids": getattr(session_model, "knowledge_space_ids", None),
            "knowledge_space_tag_filters": getattr(session_model, "knowledge_space_tag_filters", None),
        }
        login_user = await self._knowledge_search_user(session_model) if selected_ids(knowledge)[0] else None
        if login_user is None:
            knowledge = None
        return await build_selection_note(login_user, knowledge, getattr(session_model, "skills", None))

    async def _create_agent(self, session_model: LinsightSessionVersion, tools: list, checkpointer=None):
        """Create the deepagents-backed agent (F035 §2.1).

        Returns a LangGraph ``CompiledStateGraph`` driven by ``agent.astream``.
        Model selection follows the per-task ``model`` persisted on the session
        (design §2.2.1); tenant resolution + share fallback live inside the
        factory's call to ``LLMService.get_bisheng_linsight_llm``. We inject the
        REAL WorkspaceBackend (MinIO truth + write-through cache, design §9) so
        the agent's write_file/read_file tools actually persist — the factory's
        FakeWorkspaceBackend default is a test stub with no ``awrite``. The
        resume path passes a Redis-backed ``checkpointer`` so the parked
        interrupt checkpoint (thread_id = session_version_id) is located.
        """

        # Whether the code interpreter is actually bound this run (it is injected
        # through the current user permission policy). Everything that points the model at it —
        # the uploaded-files pointer block and the binary read guard — must stay in
        # lockstep with this flag, or we recreate the "told to call a tool that
        # isn't there" failure mode.
        self._has_code_interpreter = any(getattr(t, "name", None) == CODE_INTERPRETER_TOOL for t in tools)

        minio = await get_minio_storage()
        citation_scope = await self._run_citation_scope(session_model)
        unified = getattr(self, "_unified", None)
        if unified is not None:
            unified.bind_citation_scope(citation_scope)
        backend = self._workspace_backend(session_model, minio, citation_scope=citation_scope)
        from bisheng.linsight.domain.services.image_files import workspace_session

        images = workspace_session(
            backend,
            getattr(session_model, "files", None) or [],
            user_id=getattr(session_model, "user_id", None),
            tenant_id=current_tenant_id.get(),
            scope=f"planned:{session_model.id}:{getattr(unified, 'run_id', '')}",
            text=getattr(session_model, "question", None) or "",
        )
        tools = [images.bind(tool) for tool in tools]
        # Directories already recorded by the pre-tool provision are left as they
        # are. skills_present stays true when that earlier copy filled the snapshot.
        skills = await self._provision_session_skills(session_model)
        # The backend was built before this provision. Reads look up the row by
        # the snapshot id, so the copy has to be the one just written.
        backend.skill_snapshot = list(getattr(session_model, "skill_snapshot", None) or [])
        if skills.failed:
            await self._push_skill_load_failure(session_model.id, skills.failed)
        # F004 决策 15: the workbench persona leads deep research's prompt too.
        from bisheng.workstation.domain.services.custom_system_prompt import custom_system_prompt

        persona = await custom_system_prompt()
        return await create_linsight_agent(
            session_model=session_model,
            tools=tools,
            model_id=getattr(session_model, "model", None),
            file_dir=self.file_dir,
            svid=session_model.id,
            checkpointer=checkpointer,
            backend=backend,
            skills_present=bool(skills.copied),
            turn_budget_sink=self._turn_budget,
            context_window_sink=self._context_window,
            model_facts_sink=self._model_facts,
            citation_scope=citation_scope,
            memory_prompt=self._memory_round().prompt(),
            inbox=self._inbox_middleware(),
            custom_system_prompt=persona,
            # F006 decisions 18 / 20: on-demand tools; a relay keeps what was loaded.
            deferred=images.bind_pool(getattr(self, "_deferred_pool", None)),
            keep_loaded=bool(getattr(unified, "relay", False)),
        )

    def _inbox_middleware(self):
        """T041: the inbox middleware of this execution, or None outside the run scope."""
        run = getattr(self, "_unified", None)
        if run is None:
            return None
        from bisheng.linsight.domain.services.inbox_middleware import InboxMiddleware

        async def emit(event: dict) -> None:
            await run.emit(event)

        async def drain(conversation_id: str) -> list[dict]:
            # The inbox belongs to whoever holds the conversation. Between the
            # failed renewal and the cancel of the stream, this run takes nothing.
            if run.lease_lost:
                return []
            return await run.dispatch.drain_inbox(conversation_id)

        metrics = run_metrics.current()
        return InboxMiddleware(
            run.conversation_id,
            run_id=run.run_id,
            drain=drain,
            emit=emit,
            clock=self._unified_clock,
            record_wait=metrics.record_steer_wait if metrics is not None else None,
            on_read=self._push_user_message_step,
            answer_note=getattr(self, "_answer_note", None),
        )

    async def _push_user_message_step(self, message_id: str, text: str) -> None:
        """Record a message sent into the run at the point the run read it.

        The step sits in the same ordered history as the run's own steps, so the
        client shows the message there and what the run writes next renders below
        it, live and after a reload alike. ``InboxMiddleware`` logs a failure.
        """
        from bisheng.linsight.domain.services.inbox_middleware import USER_MESSAGE_STEP_TYPE, user_message_call_id

        svid = self.session_version_id
        step = ExecStep(
            task_id=svid,
            call_id=user_message_call_id(message_id),
            call_reason="",
            name=USER_MESSAGE_STEP_TYPE,
            params={"text": text},
            step_type=USER_MESSAGE_STEP_TYPE,
            status="end",
            output=text,
            extra_info={"tool_type": USER_MESSAGE_STEP_TYPE, "message_id": message_id},
        )
        await self._state_manager.add_execution_task_step(svid, step=step)
        await self._state_manager.push_message(
            MessageData(event_type=MessageEventType.TASK_EXECUTE_STEP, data=step.model_dump())
        )
        await self._emit_unified_steps([step])

    async def _push_skill_load_failure(self, svid: str, names: list[str]) -> None:
        """Tell the user a skill they picked is not available for this run.

        Silence here is what made the local-disk era so hard to diagnose: the
        model just behaved as if the skill had never been selected. The task
        still runs — one unavailable skill is not worth discarding the work — but
        the gap is now on the timeline instead of only in a worker log.

        Carries only DATA (the skill names); wording lives in the client's locale
        files, because this row is persisted and a backend-formatted string would
        stay in the wrong language after a language switch.
        """
        try:
            step = ExecStep(
                task_id=svid,
                call_id=f"{svid}-skill-load-failed",
                call_reason="",
                name=_SKILL_LOAD_FAILED_STEP_NAME,
                step_type="tool",
                status="end",
                output="",
                extra_info={"skill_load_failed": {"names": names}},
            )
            await self._state_manager.add_execution_task_step(svid, step=step)
            await self._state_manager.push_message(
                MessageData(event_type=MessageEventType.TASK_EXECUTE_STEP, data=step.model_dump())
            )
            await self._emit_unified_steps([step])
        except Exception as e:
            logger.warning(f"Failed to push skill-load-failure step for {svid}: {e}")

    async def _push_tool_init_failure(self, svid: str, failure: dict) -> None:
        """One step per tool that could not be initialised; the task goes on (F006 AC-40).

        Same shape as ``_push_skill_load_failure``: data only, so the client words it.
        """
        tool_key = failure.get("tool_key") or ""
        try:
            step = ExecStep(
                task_id=svid,
                call_id=f"{svid}-tool-init-failed-{tool_key}",
                call_reason="",
                name=tool_key,
                step_type="tool",
                status="end",
                output=failure.get("error") or "",
                extra_info={"tool_init_failed": {"tool_key": tool_key, "error": failure.get("error") or ""}},
            )
            await self._state_manager.add_execution_task_step(svid, step=step)
            await self._state_manager.push_message(
                MessageData(event_type=MessageEventType.TASK_EXECUTE_STEP, data=step.model_dump())
            )
            await self._emit_unified_steps([step])
        except Exception as e:
            logger.warning(f"Failed to push tool-init-failure step for {svid}: {e}")

    async def _sync_workspace_originals(self, session_model: LinsightSessionVersion) -> None:
        """Make workspace originals reachable by the code interpreter this turn.

        ``_init_file_directory`` prefetches originals from THIS turn's ``files``.
        A later round of the same session (``/workbench/continue`` or ask_user
        resume) deletes that local directory and creates an empty one. The
        workspace in MinIO still holds ``output/``, ``uploads/`` and
        ``large_tool_results/``. ``ls`` reads MinIO, so those paths look present,
        but the code interpreter only copy-ins ``file_dir``. Without this step
        ``open('output/金额表.xlsx')`` raises FileNotFoundError.

        Called on the first start (after the cross-version seed) and again at the
        start of continue and resume, before tools are built. Idempotent: a file
        already in ``file_dir`` is left untouched and is not added to the baseline.
        Best-effort — a sync failure must never fail the turn.
        """
        try:
            minio = await get_minio_storage()
            backend = self._workspace_backend(session_model, minio)
            # output/: deliverables from an earlier round of this same workspace.
            # uploads/: raw xlsx/docx the code interpreter computes on. Markdown
            # views stay on read_file. large_tool_results/: offloaded tool dumps.
            synced: list[str] = []
            for zone, skip_md in (
                (OUTPUT_DIR, False),
                (UPLOADS_DIR, True),
                (LARGE_TOOL_RESULTS_DIR, False),
            ):
                ls_res = await backend.als(zone)
                if getattr(ls_res, "error", None):
                    continue
                for entry in ls_res.entries or []:
                    rel = str(entry.get("path") or "").lstrip("/")
                    if not rel.startswith(f"{zone}/"):
                        continue
                    # Markdown views of uploads are read through read_file (MinIO).
                    if skip_md and rel.endswith(".md"):
                        continue
                    local_path = os.path.join(self.file_dir, rel)
                    if os.path.exists(local_path):
                        continue
                    if await asyncio.to_thread(backend.ensure_local, rel):
                        synced.append(local_path)

            if synced:
                # These arrived AFTER _init_file_directory took the baseline, so
                # without this they would look like files the agent produced and be
                # delivered back to the user as this turn's output.
                for path in synced:
                    self._baseline_files[path] = linsight_execute_utils.fingerprint_file(path)
                logger.info(
                    "Synced {} workspace original(s) into the local task dir for the code interpreter",
                    len(synced),
                )
        except Exception as e:
            logger.warning(f"workspace original sync skipped (non-fatal): {e}")

    # ==================== Mission Execution ====================

    async def _ensure_session_pseudo_task(self, session_model: LinsightSessionVersion) -> None:
        """Create the session-level pseudo task row (F035 problem 2).

        The StreamEventMapper routes steps to ``task_id = svid`` whenever no todo
        is in_progress (planning phase, wrap-up, or a direct answer that plans no
        todo). Without a DB row whose id == svid, those steps hit the orphan
        branch in ``add_execution_task_step`` / ``update_execution_task_status``
        and are dropped — invisible after a refresh. This inserts one pseudo task
        (id == svid) to carry them. Idempotent: skips when it already exists, so
        resume/continue re-entry and concurrent workers are safe. tenant_id is
        injected by the SQLAlchemy tenant event (worker has restored the context).
        """
        svid = session_model.id
        try:
            existing = await LinsightExecuteTaskDao.get_by_id(svid)
            if existing:
                return
            pseudo = LinsightExecuteTask(
                id=svid,
                session_version_id=svid,
                parent_task_id=None,
                previous_task_id=None,
                next_task_id=None,
                task_type=ExecuteTaskTypeEnum.SINGLE,
                task_data={"name": "执行准备", "is_session_global": True},
                status=ExecuteTaskStatusEnum.IN_PROGRESS,
                history=[],
            )
            await LinsightExecuteTaskDao.batch_create_tasks([pseudo])
            logger.info(f"Created session-level pseudo task for {svid}")
        except Exception as e:
            # A concurrent worker may have created it first; non-fatal — orphan
            # steps simply fall back to the (now rare) skip branch.
            logger.warning(f"Failed to ensure session pseudo task for {svid}: {e}")

    async def _complete_session_pseudo_task(self, session_model: LinsightSessionVersion) -> None:
        """Mark the session pseudo task SUCCESS on normal completion (best-effort).

        Empty-history pseudo tasks are dropped by ``get_execute_task_detail`` so a
        SUCCESS flip on an empty one is harmless; one that carried orphan steps
        then shows as a completed "执行准备" node instead of a stuck in_progress.
        """
        try:
            await self._state_manager.update_execution_task_status(
                task_id=session_model.id, status=ExecuteTaskStatusEnum.SUCCESS
            )
        except Exception as e:
            logger.warning(f"Failed to finalize session pseudo task: {e}")

    async def _converge_task_rows_on_completion(self) -> None:
        """Close out task rows a NORMALLY finished run left hanging.

        ``linsight_execute_task`` used to be append-only: rows were inserted from the
        first ``write_todos`` snapshot and only ever updated on a status flip, so a run
        that finished after the model reshaped its plan left rows stuck at
        NOT_STARTED/IN_PROGRESS forever. The panel then reported a fake ratio on a
        COMPLETED session — measured on 180: "任务已完成 4/7" with 1 IN_PROGRESS and 2
        NOT_STARTED still in the table.

        ⚠️ ORDERING: must run AFTER ``_complete_session_pseudo_task``. The sweep walks
        every row including the svid pseudo task; finalizing that one first is what
        makes the sweep skip it instead of marking the session's own row TERMINATED.
        """
        await self._terminate_unfinished_tasks()

    async def _save_task_info(self, session_model: LinsightSessionVersion, task_info: list[dict]):
        """Save Task Information.

        Idempotent on replay: on a HITL resume LangGraph replays the graph from
        the persisted checkpoint, so ``write_todos`` (and thus this method) can
        fire again with the SAME task ids that were already persisted before the
        park. A plain batch INSERT then hits a duplicate-PK IntegrityError and
        kills the resume. So we only insert task ids that don't yet exist for this
        session_version, and reuse the persisted rows (which carry the latest
        status/result) for the ones that do — keeping the pushed task list whole.
        """
        try:
            tasks = []
            # step_idIt doesn't have to be regular.step_int, FROMagentGot ittask_infoThe order is the execution order
            sorted_data = task_info

            for index, task_info in enumerate(sorted_data):
                previous_task_id = sorted_data[index - 1]["id"] if index > 0 else None
                next_task_id = sorted_data[index + 1]["id"] if index < len(sorted_data) - 1 else None
                task = LinsightExecuteTask(
                    id=task_info["id"],
                    parent_task_id=task_info.get("parent_id"),
                    session_version_id=session_model.id,
                    previous_task_id=previous_task_id,
                    next_task_id=next_task_id,
                    task_type=ExecuteTaskTypeEnum.COMPOSITE
                    if task_info.get("node_loop")
                    else ExecuteTaskTypeEnum.SINGLE,
                    task_data=task_info,
                )
                tasks.append(task)

            # Skip rows already persisted for this SV (resume replay) — insert only
            # the new ones, but keep the full ordered list (persisted row preferred,
            # so its status/result survives) for the state push.
            existing = await LinsightExecuteTaskDao.get_by_session_version_id(session_model.id)
            existing_by_id = {t.id: t for t in (existing or [])}
            new_tasks = [t for t in tasks if t.id not in existing_by_id]
            if new_tasks:
                await LinsightExecuteTaskDao.batch_create_tasks(new_tasks)

            # Positional alignment reuses an existing row id when the model REWRITES a
            # todo's wording, so without this the row would keep the title from the
            # very first plan for the rest of the run. Status/result are untouched.
            for task in tasks:
                prev = existing_by_id.get(task.id)
                if prev is None:
                    continue
                if (prev.task_data or {}).get("name") == (task.task_data or {}).get("name"):
                    continue
                # DAO directly (like the batch insert above): the state-manager helper
                # requires a ``status`` and returns a plain dict, both of which would
                # be wrong here — the status must not move, and ``merged`` below has
                # to stay a list of models. Redis is refreshed by the
                # ``set_execution_tasks(merged)`` call a few lines down.
                refreshed = await LinsightExecuteTaskDao.update_by_id(task.id, task_data=task.task_data)
                if refreshed is not None:
                    existing_by_id[task.id] = refreshed

            merged = [existing_by_id.get(t.id, t) for t in tasks]
            await self._state_manager.set_execution_tasks(merged)

            # Push Generate Task Message
            await self._state_manager.push_message(
                MessageData(
                    event_type=MessageEventType.TASK_GENERATE, data={"tasks": [task.model_dump() for task in merged]}
                )
            )

            logger.info(f"Set {len(merged)} execution tasks ({len(new_tasks)} newly inserted)")

        except Exception as e:
            logger.error(f"Failed to save task information: {e}")
            raise TaskExecutionError(f"Failed to save task information: {e}")

    async def _execute_agent_tasks(self, agent, session_model) -> bool:
        """Perform agent tasks - deepagents astream + StreamEventMapper (F035 §3.2).

        Replaces the legacy ``agent.ainvoke`` generator with the LangGraph
        ``agent.astream`` protocol. Each raw chunk is translated by the pure
        ``StreamEventMapper.normalize`` into 0..N ``BaseEvent`` instances, which
        the existing ``_handle_event`` dispatch table consumes unchanged. The
        mapper holds only translation bookkeeping (call_id merge, todo task_id
        diff, terminal dedup) — all Redis/MySQL side effects stay in
        ``_handle_event`` (design §3.2 / §3.4).
        """

        async def agent_execution():
            """Agent performs a task via astream + mapper."""
            file_list = await LinsightWorkbenchImpl.prepare_file_list(
                session_model,
                has_code_interpreter=self._has_code_interpreter,
                supports_vision=bool(self._model_facts.get("supports_vision")),
            )
            # F035 Track J: rebuild prior conversation context (by chat_id) so a
            # fresh task turn answers with the whole conversation in view, not just
            # this turn's question (the per-session checkpointer can't see earlier
            # daily/task turns — design §3.2).
            history_summary = await self._prior_context_for_run(session_model)
            # First-message input: prior context + question + what the user picked (F021)
            # + file pointer block.
            task_input = self._build_agent_input(
                session_model, file_list, history_summary, await self._selection_note(session_model)
            )
            await self._stream_agent(agent, task_input, session_model)

        try:
            # The agent races the termination flag; a stop cancels it.
            return await self._run_until_terminated(agent_execution())
        except UserTerminationError:
            logger.info("Agent task terminated by user")
            return False
        except (LinsightToolLoopError, GraphRecursionError) as e:
            # L3/L4: a same-tool failure loop (LinsightToolLoopError, carries a
            # salvaged partial_result) or the recursion ceiling (GraphRecursionError,
            # bare) aborted the run. Do NOT surface a raw recursion error — stash the
            # salvage and return True so _handle_task_completion renders the
            # intermediate analysis as a normal (partial) result. See _handle_task_partial.
            self._stash_partial_abort(e)
            return True
        except Exception as e:
            logger.error(f"task_exec_error {traceback.format_exc()}")
            # ``from e`` preserves the original provider exception as __cause__ so
            # the failure classifier can unwrap it (e.g. an aliyun content-filter
            # BadRequestError) and emit a precise error_type to the frontend.
            raise TaskExecutionError(f"Agent task execution failed: {e}") from e

    @staticmethod
    def _current_time_block() -> str:
        """Current server-local time block for the first user message.

        Injected into the dynamic first message (NOT the static system prompt)
        so the system prompt stays byte-identical across tasks and remains
        prefix-cacheable by the model provider, while the agent still gets
        per-task time awareness. Uses server-local time, consistent with the
        repo-wide ``default_factory=datetime.now``.
        """
        now = datetime.now()
        weekday = "一二三四五六日"[now.weekday()]
        return f"# 当前时间\n{now.strftime('%Y-%m-%d %H:%M')} 周{weekday}（服务器本地时区）"

    @staticmethod
    def _build_agent_input(
        session_model: LinsightSessionVersion,
        file_list,
        history_summary: str | None = None,
        selection_note: str | None = None,
    ) -> dict:
        """Assemble the first-message input for the deepagents graph.

        LangGraph agents take ``{"messages": [...]}``. We seed the user turn with
        the prior conversation context (F035 Track J, by chat_id) + question; the
        file pointer block (offload-first, design §9) is appended when present. The deepagents kernel plans the todo清单 from this
        seed during astream.
        """
        # Lead with the current-time block so the agent is time-aware. Placing it
        # in the (already dynamic) first user message keeps the system prompt
        # static and prefix-cacheable.
        parts: list[str] = [LinsightWorkflowTask._current_time_block()]
        if history_summary:
            parts.append(history_summary)
        if session_model.question:
            # Header the question like every other block (# 当前时间 / # 可用文件 /
            # # 前情回顾) so it is clearly delimited from the time
            # block above it instead of bleeding into it.
            parts.append(f"# 用户问题\n{session_model.question}")
        if selection_note:
            parts.append(f"\n{selection_note}")
        if file_list:
            # file_list is a list[str] (prepare_file_list returns a single-element
            # list holding the <uploaded_files> block). Join it — interpolating the
            # list directly emits its Python repr (brackets/quotes + escaped "\n"),
            # mangling the pointer block the model has to parse.
            files_block = "\n".join(file_list) if isinstance(file_list, list | tuple) else str(file_list)
            parts.append(f"\n# 可用文件\n{files_block}")
        content = "\n".join(parts) if parts else (session_model.question or "")
        return {"messages": [{"role": "user", "content": content}]}

    async def _resolve_user_knowledge_bases(self, session_model: LinsightSessionVersion) -> list:
        """Resolve the EXACT knowledge bases the user picked in the daily picker.

        Mirrors daily mode (``_resolve_user_kb_selection``): load precisely the
        selected organization-KB ids + knowledge-space ids — NOT every KB of a
        coarse type. The deprecated ``org_knowledge_enabled`` /
        ``personal_knowledge_enabled`` booleans are intentionally NOT consulted
        here; an empty id selection means the user picked none. Both the
        knowledge tool's advertised list and its whitelist derive from this list
        (``_build_task_knowledge_tool``), so what the model is told it may search
        and what it may actually search stay in lockstep.
        """
        from bisheng.knowledge.domain.models.knowledge import KnowledgeDao

        org_ids = [int(x) for x in (session_model.organization_knowledge_ids or [])]
        space_ids = [int(x) for x in (session_model.knowledge_space_ids or [])]
        ids = org_ids + space_ids
        if not ids:
            return []
        try:
            from bisheng.knowledge.domain.models.knowledge import KnowledgeTypeEnum

            # The retired personal knowledge base (type=2) is never searchable, as in daily mode.
            rows = await KnowledgeDao.aget_list_by_ids(ids)
            return [kb for kb in rows if kb.type != KnowledgeTypeEnum.PRIVATE.value]
        except Exception as e:
            logger.warning(f"Failed to load selected knowledge bases {ids}: {e}")
            return []

    @staticmethod
    async def _knowledge_search_user(session_model: LinsightSessionVersion):
        """The user the knowledge tools search as, or None for a run without an owner."""
        if getattr(session_model, "user_id", None) is None:
            return None
        from bisheng.common.dependencies.user_deps import UserPayload

        return await UserPayload.init_login_user(
            user_id=session_model.user_id, user_name="", tenant_id=current_tenant_id.get()
        )

    @staticmethod
    def _unpack_stream_chunk(chunk):
        """Normalize an astream chunk into ``(mode, raw, namespace)``.

        With ``subgraphs=True`` + multi ``stream_mode`` LangGraph yields
        ``(namespace, mode, data)`` triples; without subgraphs it yields
        ``(mode, data)`` pairs. This tolerates both shapes so the mapper always
        receives a consistent ``(mode, raw, namespace)`` (design §3.1).
        """
        if isinstance(chunk, tuple) and len(chunk) == 3:
            namespace, mode, raw = chunk
            return mode, raw, namespace
        if isinstance(chunk, tuple) and len(chunk) == 2:
            mode, raw = chunk
            return mode, raw, None
        # Defensive: unexpected shape — treat as a values snapshot with no ns.
        return "values", chunk, None

    @staticmethod
    def _is_assistant_message(msg) -> bool:
        """True iff ``msg`` is an assistant/AI message (not Tool/Human/System).

        Uses the LangChain ``.type`` discriminator ("ai" / "tool" / "human" /
        "system"; "AIMessageChunk" for streamed chunks) and falls back to the
        ``type``/``role`` key on dict-shaped messages.
        """
        t = getattr(msg, "type", None)
        if t is None and isinstance(msg, dict):
            t = msg.get("type") or msg.get("role")
        return t in ("ai", "assistant", "AIMessageChunk")

    @staticmethod
    def _message_text(msg) -> str | None:
        """Plain text of a single message's content (str or content-block list).

        Tolerates LangChain message objects and dicts, and content that is a
        string or a list of content blocks (multimodal/tool-call shape).
        """
        content = getattr(msg, "content", None)
        if content is None and isinstance(msg, dict):
            content = msg.get("content")
        if isinstance(content, str):
            return content.strip() or None
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if isinstance(block, str):
                    parts.append(block)
                elif isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
            return "".join(parts).strip() or None
        return None

    @staticmethod
    def _extract_last_message_text(messages) -> str | None:
        """Pull plain text from the last *assistant* message of a values snapshot.

        Walks backward to the last AIMessage carrying text, skipping
        ToolMessage / HumanMessage / etc. This matters on the L3/L4 abort paths:
        when a run is cut off mid tool-loop the trailing message is usually a raw
        ToolMessage — e.g. a ``bisheng_code_interpreter`` ``{"exitcode":..,
        "log":..}`` blob. Returning that as "the model's last words" leaked raw
        tool output into the user-facing partial-result salvage (apology preamble
        + body). Only genuine assistant text is eligible; when the model never
        produced any, return None so the caller degrades to a friendly failure
        instead of dumping tool JSON.
        """
        if not messages:
            return None
        for msg in reversed(messages):
            if not LinsightWorkflowTask._is_assistant_message(msg):
                continue
            text = LinsightWorkflowTask._message_text(msg)
            if text:
                return text
        return None

    @staticmethod
    def _last_ai_pending_tool_calls(messages) -> bool:
        """True when the LAST AIMessage still has tool calls waiting to run.

        This is the "did the model actually finish?" test. It must look at the
        *last* AIMessage — NOT the last one carrying text, which is what
        ``_extract_last_message_text`` walks back to. A closing turn ends with a
        text-only AIMessage (no tool_calls); a run cut off mid-loop ends with a
        ToolMessage whose preceding AIMessage still carries the pending call. If
        we reused the text-based walk, a tool-call-only AIMessage would be
        skipped and an unfinished run would look finished.

        Returns True (assume mid-loop) when no AIMessage exists at all, so the
        conservative partial-salvage path stays the default.
        """
        for msg in reversed(messages or []):
            if not LinsightWorkflowTask._is_assistant_message(msg):
                continue
            tool_calls = msg.get("tool_calls") if isinstance(msg, dict) else getattr(msg, "tool_calls", None)
            return bool(tool_calls)
        return True

    def _capture_values_snapshot(self, raw: dict) -> None:
        """Record what the agent's latest top-level ``values`` snapshot tells us.

        Two things, both consumed only on the completion paths: the last
        assistant text (fallback answer when no TaskEnd is emitted) and whether
        that turn left tool calls pending (see ``_last_ai_pending_tool_calls``).
        """
        messages = raw.get("messages")
        text = self._extract_last_message_text(messages)
        if text:
            self._last_assistant_text = text
        self._last_ai_has_pending_tool_calls = self._last_ai_pending_tool_calls(messages)

    # ==================== Event processing ====================

    async def _handle_event(self, agent, event: BaseEvent, session_model: LinsightSessionVersion):
        """handle incidents"""

        event_handlers: dict[type[BaseEvent], Callable] = {
            GenerateSubTask: self._handle_generate_subtask,
            TaskStart: self._handle_task_start,
            TaskEnd: self._handle_task_end,
            NeedUserInput: self._handle_need_user_input,
            ExecStep: self._handle_exec_step,
        }

        handler = event_handlers.get(type(event))
        if handler:
            await handler(agent, event, session_model)
        else:
            logger.warning(f"Unknown event type: {type(event)}")

    async def _handle_generate_subtask(self, agent, event: GenerateSubTask, session_model: LinsightSessionVersion):
        """Handle build subtask events"""
        await self._save_task_info(session_model, event.subtask)
        logger.debug(f"Generate subtasks: {event}")

    async def _handle_task_start(self, agent, event: TaskStart, session_model: LinsightSessionVersion):
        """Handle task start events"""
        task_data = await self._state_manager.update_execution_task_status(
            task_id=event.task_id, status=ExecuteTaskStatusEnum.IN_PROGRESS
        )

        await self._state_manager.push_message(MessageData(event_type=MessageEventType.TASK_START, data=task_data))

    async def _handle_task_end(self, agent, event: TaskEnd, session_model: LinsightSessionVersion):
        """Handle task end events"""
        # A "terminated" TaskEnd is a todo the model DROPPED from its plan (see
        # StreamEventMapper._diff_todos), not a task that failed. Mapping it to FAILED
        # would paint an error row in the panel — and, far worse, feed
        # ``self._final_result`` below, which ``_handle_task_completion`` routes into
        # ``_handle_task_failure`` for anything != success: a pruned todo arriving last
        # would fail the WHOLE session.
        if event.status == ExecuteTaskStatusEnum.TERMINATED.value:
            status = ExecuteTaskStatusEnum.TERMINATED
        elif event.status == TaskStatus.SUCCESS.value:
            status = ExecuteTaskStatusEnum.SUCCESS
        else:
            status = ExecuteTaskStatusEnum.FAILED

        # F035 fix: TaskEnd.data is frequently empty for deepagents tasks; passing
        # it as task_data would OVERWRITE the task_data stored at write_todos time
        # (which holds the task name), leaving completed tasks with an empty
        # task_data — so the history view rebuilt from the DB shows blank task
        # rows. Only overwrite task_data when the event actually carries it;
        # otherwise preserve the write_todos task_data (and its name).
        update_kwargs = {"status": status, "result": {"answer": event.answer}}
        if event.data:
            update_kwargs["task_data"] = event.data
        task_data = await self._state_manager.update_execution_task_status(task_id=event.task_id, **update_kwargs)

        await self._state_manager.push_message(MessageData(event_type=MessageEventType.TASK_END, data=task_data))

        # Save Final Result — a dropped todo is never the run's outcome.
        if status is not ExecuteTaskStatusEnum.TERMINATED:
            self._final_result = event

    async def _handle_need_user_input(self, agent, event: NeedUserInput, session_model: LinsightSessionVersion):
        """Handle events that require user input (park-and-release, F035 §4.6).

        With the deepagents kernel, ``interrupt()`` halts ``astream`` after the
        ``__interrupt__`` chunk. We no longer spawn a polling coroutine: this
        handler just records the call-user-input step, flips the task to
        WAITING_FOR_USER_INPUT and pushes the ``user_input`` event. The agent
        loop then ends naturally; the task驻留 in the checkpointer. Re-queue +
        ``Command(resume)``续跑 is owned by Track B (worker.py +
        /workbench/user-input endpoint), not by an in-place wait here.
        """
        # Record the interrupt as a history step so set_user_input can locate
        # the matching call_user_input entry later.
        await self._state_manager.add_execution_task_step(event.task_id, step=event)

        await self._state_manager.update_execution_task_status(
            event.task_id,
            status=ExecuteTaskStatusEnum.WAITING_FOR_USER_INPUT,
        )

        await self._state_manager.push_message(
            MessageData(event_type=MessageEventType.USER_INPUT, data=event.model_dump())
        )

        # The agent loop ends naturally after this interrupt. Mark the task as
        # parked so _handle_task_completion does NOT mistake the missing TaskEnd
        # for a direct-answer completion and push a FINAL_RESULT (which would
        # close the session and hide the clarify card).
        self._waiting_for_input = True

        # Flip the SESSION-version status to WAITING_FOR_USER_INPUT too. Without
        # this the parked session stays IN_PROGRESS, and the worker-startup crash
        # sweep (check_and_terminate_incomplete_tasks scans IN_PROGRESS) sees a
        # parked task whose owner key was released by park-and-release and wrongly
        # marks it FAILED ("Worker node crash detected"). The dedicated WAITING
        # status keeps parked tasks out of that IN_PROGRESS sweep; resume flips it
        # back to IN_PROGRESS.
        await self._update_session_status(session_model, SessionVersionStatusEnum.WAITING_FOR_USER_INPUT)

    async def _handle_exec_step(self, agent, event: ExecStep, session_model: LinsightSessionVersion):
        """Handle execution step events.

        Files written by a step are persisted by the deepagents WorkspaceBackend
        (MinIO truth + write-through cache) and surfaced as deliverables by
        ``get_final_result_file`` (output/ zone scan), so no per-step file upload
        is done here. The legacy ``handle_step_event_extra`` hook (which keyed off
        the retired local_file tool names) is removed.

        F132: memory tool frames are redacted here, once, before the DB history,
        the Redis task key and the WS list see them (R3, AC-09).
        """
        from bisheng.memory.domain.services.redaction import is_memory_tool

        memory_step = event.name if is_memory_tool(event.name) else None
        event = redact_exec_step(event)
        await self._state_manager.add_execution_task_step(event.task_id, step=event)
        await self._state_manager.push_message(
            MessageData(event_type=MessageEventType.TASK_EXECUTE_STEP, data=event.model_dump())
        )
        if memory_step and event.status == "end":
            await self._memory_round().push_signal()

    # F035 §4.5/§4.6: the legacy `_wait_for_user_input` coroutine and the
    # `_wait_for_input_completion` 1s polling loop are REMOVED. Under
    # park-and-release there is no in-place wait: `interrupt()` halts `astream`,
    # `_handle_need_user_input` pushes the `user_input` event and releases the
    # worker. The /workbench/user-input endpoint persists the answer and
    # re-queues the task; an idle worker resumes via `Command(resume)` (Track B).

    # ==================== Terminate Inspection ====================

    def _check_termination(self):
        """Check if terminated"""
        if self._is_terminated:
            logger.info("Termination signal detected, ready to terminate agent task")
            raise UserTerminationError("Task terminated by user")

    async def _check_termination_now(self):
        """``_check_termination`` against the authoritative status, not the flag.

        The monitor only samples every ``USER_TERMINATION_CHECK_INTERVAL``, so
        right after a step that can run for minutes the in-process flag may still
        say "running" for a session the user already stopped. Callers that are
        about to write status unconditionally need the fresh answer.
        """
        if await self._check_user_termination():
            self._is_terminated = True
        self._check_termination()

    async def _start_termination_monitor(self, session_model: LinsightSessionVersion):
        """Start Termination Monitoring"""

        async def monitor():
            while not self._is_terminated:
                try:
                    if await self._check_user_termination():
                        self._is_terminated = True
                        break
                    await asyncio.sleep(self.USER_TERMINATION_CHECK_INTERVAL)
                except Exception as e:
                    logger.error(f"Terminate Monitoring Exception: {e}")
                    await asyncio.sleep(self.USER_TERMINATION_CHECK_INTERVAL)

        self._termination_task = asyncio.create_task(monitor())

    async def _stop_termination_monitor(self):
        """Stop Terminating Monitoring"""
        if self._termination_task and not self._termination_task.done():
            self._termination_task.cancel()
            try:
                await self._termination_task
            except asyncio.CancelledError:
                pass

    async def _check_user_termination(self) -> bool:
        """Check if the user is actively terminating"""
        if self._is_terminated:
            return True

        try:
            current_session = await self._state_manager.get_session_version_info()
            return current_session and current_session.status == SessionVersionStatusEnum.TERMINATED
        except Exception as e:
            logger.error(f"Failed to check user termination status: {e}")
            return False

    async def _handle_user_termination(self, session_model: LinsightSessionVersion):
        """Handling user unsolicited termination"""
        logger.info(f"Handling User Termination {session_model.id}")

        run = getattr(self, "_unified", None)
        if run is not None and run.lease_lost:
            # Not a user stop: the conversation was taken from this run (its lease
            # lapsed, or the state was reset). Whoever took it over reports the run
            # as failed (mark_run_expired); record the failure here only when that
            # has not happened, so the record never stays "in progress".
            current = await self._state_manager.get_session_version_info()
            if current is None or current.status != SessionVersionStatusEnum.FAILED:
                await self._handle_task_failure(session_model, EXECUTOR_GONE_MESSAGE)
            return

        session_model.status = SessionVersionStatusEnum.TERMINATED
        session_model.output_result = {"answer": "Task has been actively stopped by the user"}

        await self._state_manager.set_session_version_info(session_model)

        # Converge every task row the run never finished
        await self._terminate_unfinished_tasks()

        # Push termination message
        await self._state_manager.push_message(
            MessageData(
                event_type=MessageEventType.TASK_TERMINATED,
                data={
                    "message": "Task has been actively stopped by the user",
                    "session_id": session_model.id,
                    "terminated_at": datetime.now().isoformat(),
                },
            )
        )
        await self._emit_unified_terminal("stopped")

    # ==================== Task Completion Processing ====================

    async def _handle_task_completion(self, session_model: LinsightSessionVersion):
        """Processing Task Completion"""
        # Terminate-vs-complete race (2026-06-18): a stop request can land while
        # the agent is finishing its last step. The periodic monitor may miss a
        # task that completes inside the poll window, so the agent returns
        # "success" and this path would overwrite the user's TERMINATED status
        # with COMPLETED. Re-read the authoritative status (fresh from Redis) and
        # honor a termination that arrived before completion instead of clobbering
        # it. Covers the fresh-run, resume, and continue completion entry points.
        if await self._check_user_termination():
            logger.info("Termination detected at completion; honoring stop over completion")
            await self._handle_user_termination(session_model)
            return

        if self._waiting_for_input:
            # An ask_user interrupt parked the task; astream halted with no
            # TaskEnd on purpose. Leave it WAITING — the user-input endpoint
            # will re-queue and resume it. Do not push any completion message.
            logger.info("Task parked on user input; skipping completion handling")
            return

        if self._partial_pending and self._last_ai_has_pending_tool_calls:
            # L3/L4: aborted by the tool-loop breaker or recursion ceiling while
            # the model was still mid-loop. Render the salvaged intermediate
            # result instead of a raw failure.
            await self._handle_task_partial(session_model)
            return

        if self._partial_pending:
            # The abort landed AFTER the model had already produced its closing
            # answer: LangGraph's ``tick()`` checks ``step > stop`` BEFORE it
            # computes whether any task remains, so the very step that would have
            # ended the graph raises GraphRecursionError instead. Falling through
            # here hands the run to the normal completion paths below (TaskEnd ->
            # success, otherwise direct-answer), which collect the ``output/``
            # deliverables the model did write. No apology: nothing failed.
            logger.info(
                "Step ceiling hit after the model had already closed out "
                f"({type(self._partial_error).__name__}); completing normally"
            )

        if not self._final_result:
            # No TaskEnd was emitted — the agent answered directly without
            # planning sub-tasks (e.g. a greeting). Don't leave the frontend
            # stuck on '规划中': fall back to the agent's final message so the
            # user still gets a reply and the session closes.
            logger.warning("No final task result; using direct-answer fallback")
            await self._handle_direct_answer_completion(session_model)
            return

        if self._final_result.status == TaskStatus.SUCCESS.value:
            await self._handle_task_success(session_model)
        else:
            # NB: ``<g id='1'></g>`` here was a machine-translation artifact that
            # clobbered the ``{...}`` interpolation (same class of bug fixed in
            # 54be7498e for the async_run error log). Restore the real failure
            # reason — TaskEnd.answer carries the agent's final result/message.
            await self._handle_task_failure(session_model, f"Task execution failed: {self._final_result.answer}")

    async def _handle_direct_answer_completion(self, session_model: LinsightSessionVersion):
        """Complete a session that produced no TaskEnd event.

        The deepagents planner can answer trivial inputs (greetings, plain Q&A)
        directly without emitting sub-tasks, so ``self._final_result`` stays
        unset. Push the agent's final message as the result and close the
        session COMPLETED so the user still gets feedback instead of an endless
        '规划中'. Fall back to a clean failure if no text was captured, so the
        frontend still unsticks.
        """
        answer = (self._last_assistant_text or "").strip()
        if not answer:
            await self._handle_task_failure(session_model, "Task produced no result")
            return
        answer = self._canonicalize_answer_citations(self._with_soft_landing_note(answer))

        session_model.status = SessionVersionStatusEnum.COMPLETED
        # A direct-answer completion with NO sub-tasks is a genuine trivial reply
        # (greeting / plain Q&A) — no deliverable expected, keep final_files empty.
        # But a weak model can plan (write_todos) yet finish without a TaskEnd or any
        # output/ file; that still warrants a report. So when todos were generated,
        # collect any output/ deliverable and otherwise synthesize one from the
        # answer (F035 backstop) — same as the _handle_task_success path.
        final_files = []
        execution_tasks = await self._state_manager.get_execution_tasks()
        # Only REAL planned todos warrant a *synthesized* report. The always-present
        # session-level pseudo task (F035 problem 2) must NOT count here, otherwise
        # a trivial greeting/Q&A that planned no todo would wrongly get a report.
        planned_tasks = [
            t for t in execution_tasks if not (getattr(t, "task_data", None) or {}).get("is_session_global")
        ]
        # Always collect real ``output/`` deliverables, even with no planned todos:
        # a simple "把报告转成 docx/pdf" turn calls export_docx/export_pdf (or
        # write_file) and finishes WITHOUT planning a todo. Gating collection on
        # planned_tasks dropped those files from the result panel ("暂无产物文件")
        # though they were written to the workspace. read_file_directory returns []
        # for an empty output/, so a greeting still yields nothing here.
        file_details = await linsight_execute_utils.read_file_directory(self.file_dir)
        final_files = await linsight_execute_utils.get_final_result_file(
            session_model=session_model, file_details=file_details, baseline_paths=self._baseline_files
        )
        # Synthesize a fallback report ONLY when the model actually planned work but
        # produced no deliverable — never for a trivial greeting/Q&A with no output.
        if not final_files and planned_tasks:
            final_files = await linsight_execute_utils.build_fallback_report_file(
                session_model=session_model, answer=answer, file_dir=self.file_dir
            )
        citation_audit = self._audit_report_citations(session_model, answer, final_files)
        session_model.output_result = {
            "answer": answer,
            "final_files": final_files,
            "all_from_session_files": [],
            "citation_audit": citation_audit,
        }
        self._flag_phantom_deliverables(session_model, answer, final_files)
        self._flag_invalid_deliverables(session_model, file_details)
        await self._state_manager.set_session_version_info(session_model)
        # F035 problem 2: finalize the session pseudo task carrying any
        # planning/direct-answer steps so it isn't left stuck in_progress.
        await self._complete_session_pseudo_task(session_model)
        await self._converge_task_rows_on_completion()
        # F035 Track J: land the answer in the unified conversation stream.
        msg = await linsight_execute_utils.persist_task_turn_message(session_model)
        await self._persist_report_citations(session_model, msg, final_files)
        await self._state_manager.push_message(
            MessageData(event_type=MessageEventType.FINAL_RESULT, data=session_model.model_dump())
        )
        await self._finish_unified_run(session_model)
        logger.info(f"Task completed via direct-answer fallback ({len(final_files)} report files)")

    def _flag_phantom_deliverables(self, session_model, answer: str, final_files: list[dict]) -> None:
        """Record deliverables the answer claims but the run never produced.

        Diagnosis only — deliberately does NOT repair. The prompt already forbids
        claiming a save without write_file, so a phantom means the model ignored
        it, and that is worth measuring: an earlier revision answered the false
        claim by creating the file, which made the run look healthy and left no
        trace of how often it happens.
        """
        phantom = linsight_execute_utils.detect_phantom_deliverables(answer, final_files)
        if not phantom:
            return
        logger.warning(
            "[linsight-phantom-deliverable] session={} answer claims {} file(s) the run never wrote: {}",
            session_model.id,
            len(phantom),
            ", ".join(phantom),
        )
        session_model.output_result["phantom_deliverables"] = phantom

    def _flag_invalid_deliverables(self, session_model, file_details: list[dict]) -> None:
        """Record deliverables dropped for not being the format their name claims.

        ``get_final_result_file`` already refuses to publish them — a .pptx that is
        really prose opens nowhere — but a silent drop turns into "暂无产物文件" with
        no explanation, and the run afterwards looks like the model simply wrote
        nothing. Same contract as the phantom flag: describe, never repair.
        """
        invalid = linsight_execute_utils.detect_invalid_deliverables(file_details, self._baseline_files)
        if not invalid:
            return
        logger.warning(
            "[linsight-invalid-deliverable] session={} dropped {} file(s) whose bytes contradict their name: {}",
            session_model.id,
            len(invalid),
            "; ".join(f"{f['file_name']}: {f['reason']}" for f in invalid),
        )
        session_model.output_result["invalid_deliverables"] = invalid

    _FOOTNOTE_REF_RE = re.compile(r"\[\^\d+\](?!:)")
    _FOOTNOTE_DEF_RE = re.compile(r"^[ \t]*\[\^\d+\]:", re.M)
    _BRACKET_NUMBER_RE = re.compile(r"(?<![\[\w])\[\d{1,3}\](?!\()")

    def _canonicalize_answer_citations(self, answer: str) -> str:
        """F069 P1: turn the model's ``[Sn]`` handles in the final answer into markers.

        Same converter as the workspace write boundary, applied before the
        fallback report is built from the answer (so 报告.md carries markers
        too). No-op under the verbatim contract or without a handle table.
        """
        scope = getattr(self, "_citation_scope", None)
        if not answer or scope is None or not getattr(scope, "enabled", False):
            return answer
        text = answer
        try:
            from bisheng.citation.domain.services.citation_handle_service import (
                attach_web_url_markers,
                convert_handles_to_markers,
            )

            if getattr(scope, "handles", None):
                result = convert_handles_to_markers(text, scope.handles)
                scope.note_conversion(result.converted, result.unknown)
                text = result.text
            return attach_web_url_markers(text, getattr(scope, "entries", None))
        except Exception:
            logger.opt(exception=True).warning(
                "answer citation handle conversion failed; keeping the answer as written"
            )
            return answer

    def _audit_report_citations(self, session_model, answer: str, final_files: list[dict] | None) -> dict:
        """F069 P0: measure "sources retrieved vs sources cited" for this run.

        Runs on every completion path AFTER the fallback report is built (so the
        real deliverable is inspected) and BEFORE ``output_result`` is assembled
        (so the result carries the verdict). Purely observational: never touches
        the answer, never adds citations, never blocks completion. The frontend
        renders a one-line notice from ``status == "uncited"``; ``sources_seen``
        comes from the tool-level scope, so retrieval done inside the researcher
        sub-graph counts too (design §3 decision 3).
        """
        try:
            scope = getattr(self, "_citation_scope", None)
            sources_seen = len(getattr(scope, "seen_keys", None) or ())
            from bisheng.citation.domain.services.citation_prompt_helper import extract_citation_ids_from_text

            texts = [answer or ""]
            scanned_files: list[str] = []
            has_md = False
            has_html = False
            for file_info in final_files or []:
                path = (file_info or {}).get("file_path") or ""
                if not isinstance(path, str):
                    continue
                lowered = path.lower()
                if lowered.endswith((".html", ".htm")):
                    has_html = True
                if not lowered.endswith((".md", ".markdown")):
                    continue
                has_md = True
                if not os.path.isfile(path):
                    continue
                try:
                    with open(path, encoding="utf-8") as handle:
                        texts.append(handle.read())
                    if len(scanned_files) < 20:
                        scanned_files.append(os.path.basename(path))
                except OSError:
                    logger.warning("citation audit could not read {}", path)
            corpus = "\n".join(texts)
            cited_ids = {cid for cid in extract_citation_ids_from_text(corpus) if cid}
            footnote_refs = len(self._FOOTNOTE_REF_RE.findall(corpus))
            footnote_defs = len(self._FOOTNOTE_DEF_RE.findall(corpus))
            unknown_handles = sorted((getattr(scope, "unknown_handles", None) or {}).keys())[:50]
            audit = {
                "sources_seen": sources_seen,
                "cited": len(cited_ids),
                "unknown_handles": unknown_handles,
                "converted": int(getattr(scope, "converted_count", 0) or 0),
                "handles_enabled": bool(getattr(scope, "enabled", False)) if scope is not None else False,
                "bracket_numbers": len(self._BRACKET_NUMBER_RE.findall(corpus)),
                "footnotes_without_defs": max(0, footnote_refs - footnote_defs),
                "scanned_files": scanned_files,
                "html_only": bool(has_html and not has_md),
            }
            if sources_seen == 0:
                audit["status"] = "no_sources"
            elif cited_ids:
                audit["status"] = "cited"
            else:
                audit["status"] = "uncited"
            line = (
                f"[linsight-citation-audit] session={session_model.id} "
                f"model={getattr(session_model, 'model', None)} status={audit['status']} "
                f"sources_seen={sources_seen} cited={audit['cited']} unknown_handles={len(unknown_handles)} "
                f"converted={audit['converted']} handles_enabled={audit['handles_enabled']} "
                f"footnotes_without_defs={audit['footnotes_without_defs']} "
                f"bracket_numbers={audit['bracket_numbers']} html_only={audit['html_only']}"
            )
            if audit["status"] == "uncited":
                logger.warning(line)
            else:
                logger.info(line)
            return audit
        except Exception:
            logger.opt(exception=True).warning("citation audit failed; task continues")
            return {}

    async def _persist_report_citations(self, session_model, msg, final_files: list[dict] | None) -> None:
        """Best-effort: bind report-cited sources to the task ChatMessage (F047).

        Also writes the same filtered items onto ``output_result.citations`` so
        FINAL_RESULT / history can render badges without a second fetch. The
        answer text itself is left as the model wrote it — the report file is
        the cited deliverable, and copying its marked paragraphs into the
        answer only duplicated them on the result page.
        Failures must not abort task completion — the user still gets the report.
        """
        try:
            from bisheng.citation.domain.services.citation_prompt_helper import (
                persist_linsight_report_citations,
                serialize_citation_items_for_page,
            )

            texts = [(session_model.output_result or {}).get("answer") or ""]
            for file_info in final_files or []:
                path = file_info.get("file_path") or ""
                if not isinstance(path, str) or not path.endswith(".md") or not os.path.isfile(path):
                    continue
                try:
                    with open(path, encoding="utf-8") as handle:
                        texts.append(handle.read())
                except OSError:
                    logger.warning("could not read report markdown {}", path)
            items = await persist_linsight_report_citations(
                message_id=getattr(msg, "id", None),
                chat_id=session_model.session_id,
                report_texts=texts,
            )
            payloads = serialize_citation_items_for_page(items)
            # Copy + reassign. JsonType in-place mutation is not dirty: the
            # subsequent set_session_version_info does add/commit/refresh and
            # would reload the old output_result, so FINAL_RESULT and the
            # version-list API (which the client reconciles onto) never saw
            # the citations.
            output_result = dict(session_model.output_result or {})
            if isinstance(output_result.get("citation_audit"), dict):
                audit = dict(output_result["citation_audit"])
                audit["persisted"] = len(payloads)
                output_result["citation_audit"] = audit
            if payloads:
                output_result["citations"] = payloads
                logger.info("linsight citations session={} saved={}", session_model.id, len(payloads))
            else:
                logger.info("linsight citations session={} none referenced in report/answer", session_model.id)
            session_model.output_result = output_result
            # Saved in both branches: the persisted count on the audit must reach
            # the DB row too (history / version-list), not only the FINAL_RESULT push.
            state_manager = getattr(self, "_state_manager", None)
            if state_manager is not None:
                await state_manager.set_session_version_info(session_model)
        except Exception:
            logger.opt(exception=True).warning("persist linsight citations failed; task continues")

    def _with_soft_landing_note(self, answer: str) -> str:
        """Append the wrap-up note when the turn budget cut the run short.

        Applied to the NORMAL completion paths only: the partial-salvage path
        already carries its own step-limit preamble.
        """
        if not self._turn_budget.get("soft_landing"):
            return answer
        return f"{answer}\n\n{_SOFT_LANDING_NOTE}" if answer else _SOFT_LANDING_NOTE

    def _stash_partial_abort(self, e: BaseException) -> None:
        """Record an L3/L4 abort so ``_handle_task_completion`` renders a salvaged
        partial result instead of a raw failure. Shared by the fresh / resume /
        continue drivers so a tool loop or recursion ceiling is handled uniformly.
        """
        logger.warning(f"task aborted, salvaging partial result: {type(e).__name__}: {e}")
        self._partial_pending = True
        self._partial_error = e
        self._partial_salvage = getattr(e, "partial_result", None)

    async def _handle_task_partial(self, session_model: LinsightSessionVersion):
        """Render a salvaged partial result after an L3/L4 abort.

        The L3 tool-loop breaker (``LinsightToolLoopError``) carries a
        middleware-assembled ``partial_result`` (analysis conclusions + a trimmed
        digest of retrieved knowledge). A bare L4 ``GraphRecursionError`` has no
        such body, so we fall back to the last streamed assistant text. Either
        way, surface it as a NORMAL (COMPLETED) result with an apology preamble —
        the user gets meaningful output instead of a raw recursion error. Mirrors
        ``_handle_direct_answer_completion``. If nothing is salvageable, degrade to
        a friendly classified failure (never a raw dump).
        """
        # Copy follows the REAL cause, three ways: a failure loop means "the model
        # kept calling a tool wrong"; a REPEAT loop means the tool kept succeeding
        # and the model kept ignoring the result (blaming the tool there is simply
        # false); a recursion ceiling means the step budget ran out, which has
        # nothing to do with the write tools.
        is_tool_loop = isinstance(self._partial_error, LinsightToolLoopError)
        is_repeat_loop = is_tool_loop and getattr(self._partial_error, "reason", "failure") == "repeat"
        body = (self._partial_salvage or "").strip() or (self._last_assistant_text or "").strip()
        if not body:
            if is_repeat_loop:
                no_salvage = _PARTIAL_NO_SALVAGE_REPEAT_LOOP
            elif is_tool_loop:
                no_salvage = _PARTIAL_NO_SALVAGE_TOOL_LOOP
            else:
                no_salvage = _PARTIAL_NO_SALVAGE_STEP_LIMIT
            await self._handle_task_failure(session_model, no_salvage, exc=self._partial_error)
            return

        if is_repeat_loop:
            preamble = _PARTIAL_RESULT_PREAMBLE_REPEAT_LOOP
        elif is_tool_loop:
            preamble = _PARTIAL_RESULT_PREAMBLE_TOOL_LOOP
        else:
            preamble = _PARTIAL_RESULT_PREAMBLE_STEP_LIMIT
        answer = self._canonicalize_answer_citations(f"{preamble}\n\n{body}")
        session_model.status = SessionVersionStatusEnum.COMPLETED
        # Collect any output/ deliverable the model managed to write before looping;
        # otherwise synthesize a report from the salvaged answer (same backstop as
        # the success / direct-answer paths).
        file_details = await linsight_execute_utils.read_file_directory(self.file_dir)
        final_files = await linsight_execute_utils.get_final_result_file(
            session_model=session_model, file_details=file_details, baseline_paths=self._baseline_files
        )
        if not final_files:
            final_files = await linsight_execute_utils.build_fallback_report_file(
                session_model=session_model, answer=answer, file_dir=self.file_dir
            )
        citation_audit = self._audit_report_citations(session_model, answer, final_files)
        session_model.output_result = {
            "answer": answer,
            "final_files": final_files,
            "all_from_session_files": [],
            # Marker so the frontend/analytics can tell this was a degraded run
            # even though it renders as a normal result (no frontend change required).
            "partial": True,
            "citation_audit": citation_audit,
        }
        self._flag_phantom_deliverables(session_model, answer, final_files)
        self._flag_invalid_deliverables(session_model, file_details)
        await self._state_manager.set_session_version_info(session_model)
        await self._complete_session_pseudo_task(session_model)
        await self._converge_task_rows_on_completion()
        msg = await linsight_execute_utils.persist_task_turn_message(session_model)
        await self._persist_report_citations(session_model, msg, final_files)
        await self._state_manager.push_message(
            MessageData(event_type=MessageEventType.FINAL_RESULT, data=session_model.model_dump())
        )
        await self._finish_unified_run(session_model)
        logger.info(f"Task completed via partial-result salvage ({len(final_files)} files)")

    async def _handle_task_success(self, session_model: LinsightSessionVersion):
        """Processing task successful"""
        try:
            # Read File Directory File Details
            file_details = await linsight_execute_utils.read_file_directory(self.file_dir)
            logger.debug(f"Read File Directory File Details: {file_details}")

            # The TaskEnd answer can be empty when the model delegates to `task`
            # sub-agents (the parent's final message carries no text). Fall back to
            # the last streamed assistant text so the answer field — and the
            # synthesized report below — still carry the real content.
            answer = (self._final_result.answer or "").strip() or (self._last_assistant_text or "").strip()
            answer = self._canonicalize_answer_citations(self._with_soft_landing_note(answer))

            final_result_files = await linsight_execute_utils.get_final_result_file(
                session_model=session_model, file_details=file_details, baseline_paths=self._baseline_files
            )
            # F035 backstop: weak models can finish without ever writing an output/
            # deliverable (they loop on write_todos), leaving no report. Synthesize
            # one from the final answer so the task always yields a report file.
            if not final_result_files:
                final_result_files = await linsight_execute_utils.build_fallback_report_file(
                    session_model=session_model, answer=answer, file_dir=self.file_dir
                )
            execution_tasks = await self._state_manager.get_execution_tasks()
            all_from_session_files = await linsight_execute_utils.get_all_files_from_session(
                execution_tasks=execution_tasks, file_details=file_details
            )

            citation_audit = self._audit_report_citations(session_model, answer, final_result_files)

            # Update session status
            session_model.status = SessionVersionStatusEnum.COMPLETED
            session_model.output_result = {
                "answer": answer,
                "final_files": final_result_files,
                "all_from_session_files": all_from_session_files,
                "citation_audit": citation_audit,
            }
            self._flag_phantom_deliverables(session_model, answer, final_result_files)
            self._flag_invalid_deliverables(session_model, file_details)

            # Save session information and push messages
            await self._state_manager.set_session_version_info(session_model)
            # F035 problem 2: finalize the session pseudo task carrying any
            # planning/wrap-up steps so it isn't left stuck in_progress.
            await self._complete_session_pseudo_task(session_model)
            await self._converge_task_rows_on_completion()
            # F035 Track J: land the answer in the unified conversation stream.
            msg = await linsight_execute_utils.persist_task_turn_message(session_model)
            await self._persist_report_citations(session_model, msg, final_result_files)
            await self._state_manager.push_message(
                MessageData(event_type=MessageEventType.FINAL_RESULT, data=session_model.model_dump())
            )
            await self._finish_unified_run(session_model)

            logger.info(f"Task completed successfully, processed {len(final_result_files)} files")

        except Exception as e:
            logger.error(f"An error occurred while processing the task successfully: {e}")
            raise TaskExecutionError(f"An error occurred while processing the task successfully: {e}")

    # Modify All Task Failure Processing Logic
    async def _terminate_unfinished_tasks(self):
        """Converge every non-terminal task row to TERMINATED.

        Named for what it DOES — the old name (``_set_tasks_failed``) described
        neither the action nor the status it writes. Three callers, three meanings,
        one action: user stop, task failure, and normal completion, where the model
        simply stopped updating todos it never finished.

        Rows already SUCCESS / FAILED / TERMINATED are left alone, so this is
        idempotent and can never downgrade a delivered result.
        """
        try:
            # Get All Execute Tasks
            execution_tasks = await self._state_manager.get_execution_tasks()

            for task in execution_tasks:
                # Update each task status to Terminated
                if task.status not in [
                    ExecuteTaskStatusEnum.TERMINATED,
                    ExecuteTaskStatusEnum.SUCCESS,
                    ExecuteTaskStatusEnum.FAILED,
                ]:
                    task_data = await self._state_manager.update_execution_task_status(
                        task_id=task.id, status=ExecuteTaskStatusEnum.TERMINATED
                    )
                    # The live panel only learns about status via TASK_END. The
                    # sweep used to write DB/Redis only, so FINAL_RESULT could
                    # flip the session to COMPLETED while leftover rows stayed
                    # in_progress / not_started — "任务已完成 0/8" with spinners.
                    if task_data:
                        await self._state_manager.push_message(
                            MessageData(event_type=MessageEventType.TASK_END, data=task_data)
                        )
        except Exception as e:
            logger.warning("Error converging unfinished task rows: {}", e)

    async def _handle_task_failure(
        self, session_model: LinsightSessionVersion, error_msg: str, *, exc: Exception | None = None
    ):
        """Processing task failed.

        Classifies the failure (灵思LLM容错) into a stable ``error_type`` (e.g.
        ``content_filter`` / ``quota_exhausted`` / ``network_timeout``) so the
        frontend can render a localized, user-friendly card instead of the raw
        provider message. ``exc`` (the original exception) is preferred for
        precise classification; without it the message string is classified
        best-effort. The raw provider text is kept in ``detail`` for the
        "view details" disclosure. Vendor-agnostic — see ``llm_error_classifier``.
        """
        classified = classify_for_event(exc if exc is not None else error_msg)
        if classified.error_type == ErrorType.CONTEXT_OVERFLOW.value:
            logger.warning(
                "[linsight-context-window] task failed on context overflow svid={} window={} source={} "
                "usable_input={} reported_input_tokens={}",
                session_model.id,
                self._context_window.get("window"),
                self._context_window.get("source"),
                self._context_window.get("usable_input"),
                getattr(unwrap(exc), "reported_input_tokens", None) if exc is not None else None,
            )
        session_model.status = SessionVersionStatusEnum.FAILED
        public_error = FailureContextAdapter.safe_detail(exc) if exc is not None else "Task execution failed."
        # With an exception, public_payload adds the redacted detail; a message-only
        # failure (e.g. the agent reported one) carries its redacted message instead.
        message_detail = {} if exc is not None else {"detail": FailureContextAdapter.public_text(error_msg)}
        session_model.output_result = (
            FailureContextAdapter.public_payload(
                {
                    **(session_model.output_result or {}),
                    "error_message": public_error,
                    "error_code": classified.error_code,
                    "error_type": classified.error_type,
                },
                exc=exc,
            )
            | message_detail
        )
        await self._state_manager.set_session_version_info(session_model)
        # F035 Track J: still land a (failed) task turn in the unified stream so the
        # conversation isn't left with a dangling question; extra points to the SV
        # whose detail panel shows the failure.
        await linsight_execute_utils.persist_task_turn_message(session_model)

        # Converge every task row the run never finished
        await self._terminate_unfinished_tasks()

        # error_message event: keep ``error`` for backward compatibility (old
        # clients display it raw); new fields drive the classified friendly card.
        await self._state_manager.push_message(
            MessageData(
                event_type=MessageEventType.ERROR_MESSAGE,
                data=FailureContextAdapter.public_payload(
                    {
                        "error": public_error,
                        "error_code": classified.error_code,
                        "error_type": classified.error_type,
                    },
                    exc=exc,
                )
                | message_detail,
            )
        )
        # F004. Looked up on the instance: a test runs this handler with a stand-in
        # ``self`` and its own globals, so only attribute access is safe here.
        emit_terminal = getattr(self, "_emit_unified_terminal", None)
        if emit_terminal is not None:
            await emit_terminal("failed", exc if exc is not None else error_msg)
        system_config = await settings.aget_all_config()
        # DapatkanLinsight_invitation_code
        linsight_invitation_code = system_config.get("linsight_invitation_code", False)
        if linsight_invitation_code:
            await InviteCodeService.revoke_invite_code(user_id=session_model.user_id)

    async def _handle_execution_error(self, error: Exception):
        """Processing execution error"""
        try:
            session_model = await LinsightSessionVersionDao.get_by_id(self.session_version_id)
            # Pass the exception object (not just str) so the classifier can unwrap
            # TaskExecutionError -> original provider cause for a precise error_type.
            await self._handle_task_failure(session_model, str(error), exc=error)
        except Exception as e:
            logger.error(f"Processing execution error failed: session_version_id={self.session_version_id}, error={e}")
