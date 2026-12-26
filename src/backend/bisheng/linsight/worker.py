import argparse
import asyncio
import logging
import socket
import uuid
from functools import partial
from multiprocessing import Manager, Process, set_start_method
from multiprocessing.managers import ValueProxy
from typing import Any, Union

from bisheng.common.services.config_service import settings
from bisheng.core.cache.redis_conn import RedisClient
from bisheng.core.cache.redis_manager import get_redis_client, get_redis_client_sync
from bisheng.core.cache.serialization import decode_redis_value
from bisheng.core.context.tenant import bypass_tenant_filter, current_tenant_id, set_current_tenant_id
from bisheng.core.logger import set_logger_config
from bisheng.linsight.domain.models.linsight_execute_task import (
    ExecuteTaskStatusEnum,
    LinsightExecuteTask,
    LinsightExecuteTaskDao,
)
from bisheng.linsight.domain.models.linsight_session_version import (
    LinsightSessionVersionDao,
    SessionVersionStatusEnum,
)
from bisheng.linsight.domain.task_exec import LinsightWorkflowTask
from bisheng.linsight.domain.utils import announce_stranded_session_failure
from bisheng_langchain.gpts.tools.code_interpreter.local_isolation import sweep_on_startup

logger = logging.getLogger(__name__)

# Session-version statuses that are terminal: a queue item pointing at such a
# session must be discarded (never run / never resumed). Used by the worker's
# pre-flight non-terminal guard so a stale resume payload cannot revive a task
# that was terminated/completed/failed during its park (waiting) period.
_TERMINAL_SESSION_STATUSES = frozenset(
    {
        SessionVersionStatusEnum.COMPLETED,
        SessionVersionStatusEnum.FAILED,
        SessionVersionStatusEnum.SOP_GENERATION_FAILED,
        SessionVersionStatusEnum.TERMINATED,
    }
)


# F004 queue item types. An item without ``type`` is a deep-research (planned)
# item addressed by ``session_version_id``, exactly as before F004.
ITEM_TYPE_KEY = "type"
ITEM_TYPE_DIRECT_RELAY = "direct_relay"
ITEM_TYPE_PLANNED_RELAY = "planned_relay"
_RELAY_ITEM_TYPES = frozenset({ITEM_TYPE_DIRECT_RELAY, ITEM_TYPE_PLANNED_RELAY})
# How often a worker looks for runs that wait for a conversation (design §7 item 4).
PENDING_SWEEP_SECONDS = 30


def encode_queue_item(
    session_version_id: str,
    resume: bool = False,
    user_input: Any = None,
    continue_question: str | None = None,
    tenant_id: int | None = None,
    run_id: str | None = None,
    selection_note: str | None = None,
) -> dict:
    """Build a Linsight queue item.

    park-and-release uses JSON-shaped dict items so a resume pick-up can be told
    apart from a fresh task. ``resume=True`` items carry the user's answer and are
    lpush'd to the head of the queue by the /workbench/user-input endpoint so the
    parked task continues ahead of newly-queued tasks (PRD §4.4.4).

    ``continue_question`` (F035 multi-turn) carries a follow-up user turn for an
    already-finished conversation: the worker feeds it as a new HumanMessage into
    the SAME thread (thread_id = session_version_id) so the agent keeps prior
    context. Distinct from ``resume`` (which answers a parked ask_user interrupt).
    """
    item = {
        "session_version_id": session_version_id,
        "resume": resume,
        "user_input": user_input,
        "continue_question": continue_question,
    }
    if tenant_id is not None:
        item["tenant_id"] = tenant_id
    if run_id is not None:
        # F004: the run id the send entry (``run_dispatch.submit``) gave this run.
        # Without it the executor uses the session version id as the run id.
        item["run_id"] = run_id
    if selection_note is not None:
        # F021: what the user picked together with ``user_input``, written for the model.
        item["selection_note"] = selection_note
    return item


def parse_queue_item(raw: Any) -> dict:
    """Normalise a raw queue item into ``{session_version_id, resume, user_input, continue_question}``.

    Backward compatible: a bare ``session_version_id`` string (the legacy queue
    format) is treated as a new task (``resume=False``).
    """
    if isinstance(raw, dict):
        return {
            "session_version_id": raw.get("session_version_id"),
            "resume": bool(raw.get("resume", False)),
            "user_input": raw.get("user_input"),
            "continue_question": raw.get("continue_question"),
            "tenant_id": raw.get("tenant_id"),
            "run_id": raw.get("run_id"),
            "selection_note": raw.get("selection_note"),
        }
    # Legacy bare-string item == new task.
    return {
        "session_version_id": raw,
        "resume": False,
        "user_input": None,
        "continue_question": None,
        "tenant_id": None,
        "run_id": None,
        "selection_note": None,
    }


def relay_item_type(raw: Any) -> str | None:
    """``direct_relay`` / ``planned_relay`` for an F004 relay item, else None."""
    if isinstance(raw, dict) and raw.get(ITEM_TYPE_KEY) in _RELAY_ITEM_TYPES:
        return raw[ITEM_TYPE_KEY]
    return None


def _positive_tenant_id(value: Any) -> int | None:
    """The tenant id of a queue item, or None when it is not a positive integer."""
    if isinstance(value, bool):
        return None
    try:
        tenant_id = int(value)
    except (TypeError, ValueError):
        return None
    return tenant_id if tenant_id > 0 else None


def _item_session_version_id(raw: Any) -> str | None:
    """Extract the session_version_id from a queue item (dict or legacy string)."""
    return parse_queue_item(raw)["session_version_id"]


def _item_is_resume(raw: Any) -> bool:
    return parse_queue_item(raw)["resume"]


class NodeManager:
    _instance = None

    def __init__(self, redis_client, node_id, fga_manager=None):
        # generate unique node ID
        self.node_id = node_id
        self.redis: RedisClient = redis_client
        self.fga_manager = fga_manager
        self.heartbeat_key = f"linsight:node:heartbeat:{self.node_id}"
        # Heartbeat interval (seconds)
        self.interval = 5
        # Redis key expiration time (seconds)
        self.ttl = 15

    @classmethod
    def get_instance(cls, node_id, fga_manager=None):
        if not cls._instance:
            redis_client = get_redis_client_sync()
            cls._instance = cls(redis_client, node_id, fga_manager)
        elif fga_manager is not None:
            cls._instance.fga_manager = fga_manager
        return cls._instance

    async def start_heartbeat(self):
        """Start the heartbeat task to indicate node liveness"""
        logger.info(f"Starting heartbeat for node: {self.node_id}")
        while True:
            try:
                # set heartbeat key with expiration
                await self.redis.aset(self.heartbeat_key, "1", expiration=self.ttl)
                if self.fga_manager is not None:
                    healthy = await self.fga_manager.heartbeat()
                    if not healthy:
                        raise RuntimeError("Linsight F048 runtime heartbeat is not ready")
            except Exception as e:
                logger.error(f"Heartbeat failed: {e}")
            await asyncio.sleep(self.interval)

    async def register_task_ownership(self, session_version_id):
        """Register task ownership to this node.

        The key is never deleted explicitly — it expires via its TTL, and a
        re-queued task (resume / follow-up) overwrites it with the node that
        picked it up. Do NOT add a release-on-park counterpart: park-and-release
        frees the concurrency semaphore, not the ownership key. Deleting the key
        while the session row is still IN_PROGRESS makes the worker-startup sweep
        (``check_and_terminate_incomplete_tasks``) hit its ``not owner_node_id``
        branch and fail the task with "Worker node crash detected". Parked tasks
        stay out of that sweep via the WAITING_FOR_USER_INPUT session status
        instead (see ``task_exec._handle_need_user_input``).
        """
        key = f"linsight:task:owner:{session_version_id}"
        # Set the node ID as the owner of the task with a TTL
        await self.redis.aset(key, self.node_id, expiration=86400)  # 1 day expiration

    async def is_node_alive(self, target_node_id):
        """Check if a target node is alive based on its heartbeat"""
        if not target_node_id:
            return False
        key = f"linsight:node:heartbeat:{target_node_id}"
        exists = await self.redis.aexists(key)
        return exists > 0


# LinsightQueue queue
class LinsightQueue:
    def __init__(self, name, namespace, redis):
        self.__db: RedisClient = redis
        self.key = f"{namespace}:{name}"

    async def qsize(self):
        return await self.__db.allen(self.key)  # Back to queuelistNumber of inner elements

    async def put(self, data, timeout=None):
        await self.__db.arpush(self.key, data, expiration=timeout)  # Add a new element to the far right of the queue

    async def put_head(self, data, timeout=None):
        # Add a new element to the far LEFT (head) of the queue so it is picked
        # up before any tail-queued task. Used by park-and-release for resume
        # items (PRD §4.4.4: an answered task continues ahead of new tasks).
        await self.__db.alpush(self.key, data, expiration=timeout)

    async def get_wait(self, timeout=None):
        # Returns the first element of the queue, if empty, wait until an element is queued (the timeout threshold istimeout, if isNonehas been waiting)
        item = await self.__db.ablpop(self.key, timeout=timeout)
        return item

    async def get_nowait(self):
        # Returns the first element of the queue directly, if the queue is emptyNone
        item = await self.__db.alpop(self.key)
        return decode_redis_value(self.key, item) if item is not None else None

    # Get the position of a task's data in the queue
    async def index(self, session_version_id):
        """
        Get the queue position of a task addressed by its session_version_id.

        Position semantics (C1, consumed by frontend Track H): the returned
        1-based index counts ONLY new (resume=False) tasks ahead of the target,
        because resume items are lpush'd to the head to jump the queue and must
        NOT inflate other users' perceived wait position. A resume item itself
        has no queue position (returns 0). Items are addressed by
        session_version_id, tolerating both dict and legacy bare-string entries.

        :param session_version_id: the session_version_id to locate
        :return: 1-based position among new tasks; 0 if not found / not a new task
        """
        items = await self.__db.alrange(self.key)
        position = 0
        for item in items:
            if _item_is_resume(item):
                # Resume items jump the queue; they don't count toward position.
                continue
            position += 1
            if _item_session_version_id(item) == session_version_id:
                return position
        return 0

    # Delete a task data
    async def remove(self, session_version_id):
        """
        Delete all queue items (new or resume) for a session_version_id.

        Addresses items by session_version_id so callers (e.g. terminate) need
        not reconstruct the exact payload. Tolerates legacy bare-string entries.
        """
        items = await self.__db.alrange(self.key)
        for item in items:
            if _item_session_version_id(item) == session_version_id:
                await self.__db.alrem(self.key, item)

    async def waiting_count(self) -> int:
        """Number of runs waiting in the queue, counted as ``index`` counts them.

        Resume items jump the queue and are not counted.
        """
        items = await self.__db.alrange(self.key)
        return sum(1 for item in items if not _item_is_resume(item))


async def _linsight_queue() -> LinsightQueue:
    return LinsightQueue("queue", namespace="linsight", redis=await get_redis_client())


async def enqueue_relay_run(item: dict) -> None:
    """Put a relay run into the Linsight worker queue (F004, design 决策 9).

    This is the ``enqueue_relay`` of ``RunDispatchService``. ``item`` is what
    ``RunDispatchService._relay_item`` builds; it must carry ``tenant_id``, which
    the worker restores before it executes the run.
    """
    if _positive_tenant_id(item.get("tenant_id")) is None:
        raise ValueError(f"relay run {item.get('run_id')} has no tenant_id; it is not queued")
    item_type = ITEM_TYPE_PLANNED_RELAY if item.get("profile") == "planned" else ITEM_TYPE_DIRECT_RELAY
    queue = await _linsight_queue()
    await queue.put({**item, ITEM_TYPE_KEY: item_type})
    logger.info(
        "relay run=%s of conversation=%s queued as %s tenant=%s",
        item.get("run_id"),
        item.get("conversation_id"),
        item_type,
        item.get("tenant_id"),
    )


async def enqueue_waiting_item(item: dict) -> None:
    """Put a run that waited for its conversation back into the worker queue (F004, design §7 item 4).

    This is the ``enqueue_item`` of ``RunDispatchService``. ``item`` is the
    queue item the worker stored when it found the conversation held by another
    run; it carries the run id the conversation is now reserved for. It goes to
    the head of the queue: the run already waited for its turn once.
    """
    if not item.get("session_version_id") or not item.get("run_id"):
        raise ValueError(f"waiting queue item is not a planned run item: {item!r}")
    queue = await _linsight_queue()
    await queue.put_head(item)
    logger.info("waiting run=%s session_version=%s queued again", item.get("run_id"), item.get("session_version_id"))


async def planned_queue_position(conversation_id: str, run_id: str, message: dict) -> int | None:
    """The ``queue_position`` of ``RunDispatchService``: where a new planned run will wait.

    Returns None when no run waits in the queue (a worker takes the run at once).
    Otherwise the 1-based position the run gets when it is queued now, counted
    like ``LinsightQueue.index``.
    """
    waiting = await (await _linsight_queue()).waiting_count()
    return waiting + 1 if waiting > 0 else None


async def _prepare_reference_runtime() -> None:
    """Prepare process-local model and knowledge readers before accepting work."""
    if settings.openfga.enabled:
        from bisheng.permission.application.process_runtime import get_f048_process_runtime

        await get_f048_process_runtime()

    from bisheng.resource_reference.composition import register

    register()


class ScheduleCenterProcess(Process):
    def __init__(
        self,
        max_concurrency: ValueProxy | None = None,
        node_id: ValueProxy | None = None,
    ):
        """
        Dispatch Center Process
        :param max_concurrency: Maximum number of concurrent tasks allowed per process
        """
        super().__init__()
        self.daemon = True
        self.queue: LinsightQueue | None = None
        # Semaphores
        self.semaphore: asyncio.Semaphore | None = None
        self.node_manager: NodeManager | None = None
        self.heartbeat_task: asyncio.Task | None = None
        self.pending_sweep_task: asyncio.Task | None = None
        # Strong refs to the fire-and-forget stranded-session repair tasks. asyncio
        # only holds a weak reference to a running task, so without this the loop is
        # free to garbage-collect a repair mid-flight and the session it was meant
        # to force-fail stays IN_PROGRESS forever — the exact state the repair exists
        # to clear.
        self.repair_tasks: set[asyncio.Task] = set()
        self.max_concurrency: Union[int, ValueProxy] | None = max_concurrency
        self.node_id: ValueProxy | None = node_id

    def handle_task_result(self, task: asyncio.Task, session_version_id: str | None = None):
        try:
            task.result()  # Re-raise task exceptions in the callback.
        except Exception as e:
            logger.exception("Task failed with exception: %s", e)
            # task_exec owns the normal failure path; reaching here means it could
            # not record a terminal status (its own handler raised, the worker was
            # cancelled, ...). Without this net the session stays IN_PROGRESS and
            # the frontend spins on it forever.
            if session_version_id:
                repair_task = asyncio.create_task(self._force_fail_stranded_session(session_version_id, e))
                self.repair_tasks.add(repair_task)
                repair_task.add_done_callback(self.repair_tasks.discard)
        finally:
            # Release semaphore
            if self.semaphore:
                logger.info("Releasing semaphore after task completion.")
                self.semaphore.release()

    async def _force_fail_stranded_session(self, session_version_id: str, error: BaseException) -> None:
        """Last-resort terminal write for a task that died without recording one.

        Deliberately re-reads the session and gives up when it is already
        terminal: task_exec's own failure path is richer (it emits the classified
        error event and fails the sub-tasks), so this must never overwrite what
        that path already wrote. Tenant filter is bypassed for the same reason as
        ``_session_is_terminal`` — the standalone worker holds no tenant context.
        """
        try:
            with bypass_tenant_filter():
                session = await LinsightSessionVersionDao.get_by_id(session_version_id)
                if session is None or session.status in _TERMINAL_SESSION_STATUSES:
                    return
                try:
                    from bisheng.common.services.llm_error_classifier import classify_for_event

                    classified = classify_for_event(error)
                    error_type, error_code, detail = (
                        classified.error_type,
                        classified.error_code,
                        classified.detail,
                    )
                except Exception:  # classification is a nicety, the terminal write is not
                    error_type, error_code, detail = "unknown", None, str(error)
                session.status = SessionVersionStatusEnum.FAILED
                session.output_result = {
                    "error_message": f"Task aborted unexpectedly: {error}",
                    "error_code": error_code,
                    "error_type": error_type,
                    "detail": detail,
                }
                await LinsightSessionVersionDao.insert_one(session)
                await LinsightExecuteTaskDao.batch_update_status_by_session_version_id(
                    session_version_ids=[session_version_id],
                    status=ExecuteTaskStatusEnum.FAILED,
                    where=(
                        LinsightExecuteTask.status != ExecuteTaskStatusEnum.SUCCESS,
                        LinsightExecuteTask.status != ExecuteTaskStatusEnum.FAILED,
                    ),
                )
                await announce_stranded_session_failure(session_version_id)
            logger.warning(
                f"Force-failed stranded session {session_version_id} (task died before recording a terminal status)"
            )
        except Exception:
            logger.exception("Failed to force-fail stranded session %s", session_version_id)

    def _release_semaphore(self):
        """Release the concurrency slot once, guarding against over-release."""
        if self.semaphore and self.semaphore._value < self.max_concurrency:
            self.semaphore.release()

    async def _session_is_terminal(self, session_version_id: str) -> bool | None:
        """Pre-flight guard: is the session terminal (or missing)?

        Returns True if terminal, None if the session does not exist, False if
        the task may run/resume. park-and-release relies on this so a stale
        resume payload (e.g. the task was terminated during its park) does not
        revive a finished task — the worker discards such items (design §4.6).
        Tenant filter is bypassed because the standalone worker has no admin
        tenant context (it is restored per-task inside task_exec).
        """
        with bypass_tenant_filter():
            session = await LinsightSessionVersionDao.get_by_id(session_version_id)
        if session is None:
            return None
        return session.status in _TERMINAL_SESSION_STATUSES

    async def process_one_item(self) -> bool:
        """Pick one queue item and dispatch it. Assumes a concurrency slot is
        already held by the caller.

        Returns True if a task coroutine was spawned (the slot will be released
        later by ``handle_task_result`` once the task finishes OR parks at an
        interrupt); False if no task was spawned (empty queue / terminal /
        missing session) — in which case the slot is released here immediately.
        """
        node_manager = self.node_manager or NodeManager.get_instance(self.node_id.value)

        raw_item = await self.queue.get_wait()
        if raw_item is None:
            logger.info("No item found in queue, waiting...")
            self._release_semaphore()
            return False

        if relay_item_type(raw_item) is not None:
            return await self._process_relay_item(raw_item)

        item = parse_queue_item(raw_item)
        session_version_id = item["session_version_id"]
        if not session_version_id:
            logger.error(f"Malformed queue item discarded: {raw_item!r}")
            self._release_semaphore()
            return False

        # Pre-flight non-terminal guard (design §4.6): discard items that point
        # at a finished/terminated/missing session so a parked task cannot be
        # revived after the user terminated it.
        terminal = await self._session_is_terminal(session_version_id)
        if terminal is None:
            logger.warning(f"Queue item for missing session {session_version_id} discarded")
            self._release_semaphore()
            return False
        if terminal:
            logger.info(f"Queue item for terminal session {session_version_id} discarded")
            if item.get("run_id") is not None:
                await self._release_reserved_conversation(session_version_id, item["run_id"])
            self._release_semaphore()
            return False

        # Register task ownership
        await node_manager.register_task_ownership(session_version_id)

        exec_task = LinsightWorkflowTask()
        tenant_kwargs = {"tenant_id": item["tenant_id"]} if item.get("tenant_id") is not None else {}
        if item.get("run_id") is not None:
            # F004: the run id the send entry reserved the conversation with.
            tenant_kwargs["run_id"] = item["run_id"]
        if item.get("continue_question") is not None:
            logger.info(
                f"Continuing conversation session_version_id: {session_version_id} on node {node_manager.node_id}"
            )
            task = asyncio.create_task(
                exec_task.async_continue(
                    session_version_id,
                    question=item["continue_question"],
                    **tenant_kwargs,
                )
            )
        elif item["resume"]:
            logger.info(f"Resuming session_version_id: {session_version_id} on node {node_manager.node_id}")
            task = asyncio.create_task(
                exec_task.async_resume(
                    session_version_id,
                    user_input=item["user_input"],
                    **({"selection_note": item["selection_note"]} if item.get("selection_note") else {}),
                    **tenant_kwargs,
                )
            )
        else:
            logger.info(f"Processing session_version_id: {session_version_id} on node {node_manager.node_id}")
            task = asyncio.create_task(exec_task.async_run(session_version_id, **tenant_kwargs))

        # When the task finishes OR parks (interrupt -> coroutine returns), the
        # done callback releases the slot. park-and-release therefore frees the
        # concurrency slot the moment the agent parks for user input — no slot
        # is held during the (possibly very long) waiting period.
        task.add_done_callback(partial(self.handle_task_result, session_version_id=session_version_id))
        return True

    # ==================== F004 relay runs ====================

    async def _process_relay_item(self, raw_item: dict) -> bool:
        """Dispatch a relay run (design 决策 9). Same slot contract as ``process_one_item``.

        A relay run has no session version: there is no terminal pre-flight and no
        ownership key. Liveness is the conversation lease the run renews.
        """
        tenant_id = _positive_tenant_id(raw_item.get("tenant_id"))
        if tenant_id is None or not raw_item.get("conversation_id") or not raw_item.get("run_id"):
            # Never run without a tenant: the run would read and write unscoped.
            logger.error("Malformed relay queue item discarded: %r", raw_item)
            if raw_item.get("conversation_id") and raw_item.get("run_id"):
                await self._fail_relay_run(raw_item, "The relay run has no tenant and was not executed.")
            self._release_semaphore()
            return False

        item = {k: v for k, v in raw_item.items() if k != ITEM_TYPE_KEY}
        item["tenant_id"] = tenant_id
        if raw_item[ITEM_TYPE_KEY] == ITEM_TYPE_DIRECT_RELAY:
            runner = self._run_direct_relay(item)
        else:
            runner = self._start_planned_relay(item)
        logger.info(
            "Processing %s run_id: %s conversation: %s",
            raw_item[ITEM_TYPE_KEY],
            item["run_id"],
            item["conversation_id"],
        )
        task = asyncio.create_task(runner)
        task.add_done_callback(self.handle_task_result)
        return True

    async def _run_direct_relay(self, item: dict) -> None:
        """Execute a ``direct`` relay run in this worker, under the item's tenant."""
        from bisheng.workstation.domain.services import direct_run, run_message_persist

        token = set_current_tenant_id(item["tenant_id"])
        try:
            try:
                if settings.openfga.enabled:
                    from bisheng.linsight.domain import task_exec

                    await task_exec.ensure_linsight_permission_runtime()
                # T043: no HTTP request owns this run, so its answer row and the
                # "queued" marks of the messages it reads are written from here.
                # This is the only attachment in this process (no hook factory).
                hooks, model_id = await run_message_persist.relay_run_hooks(item)
            except Exception as e:
                # The run never started, so nothing would end it: without this the
                # conversation stays reserved until the queued lease lapses.
                logger.exception("direct relay run %s could not start: %s", item["run_id"], e)
                await self._fail_relay_run(item, "The worker could not start the run.")
                return
            if model_id and not item.get("model_id"):
                # A relay item carries no model: answer with the conversation's model.
                item = {**item, "model_id": model_id}
            # A run that fails reports it itself (run_failed) and does not raise.
            await direct_run.execute_direct_run(item, on_event=hooks)
        finally:
            current_tenant_id.reset(token)

    async def _fail_relay_run(self, item: dict, detail: str) -> None:
        """Report a relay run that was never executed and give the conversation back.

        ``release`` and not ``on_run_finished``: the inbox still holds the unread
        messages, and finishing would start the same relay run again at once. The
        next message sent to the conversation starts a relay run for them.
        """
        from bisheng.linsight.domain.services.run_event_stream import RunEventStream
        from bisheng.workstation.domain.services.run_lease import RunLeaseService

        conversation_id, run_id = item["conversation_id"], item["run_id"]
        try:
            redis = (await get_redis_client()).async_connection
            if not await RunLeaseService(redis).release(conversation_id, run_id):
                # Another run holds the conversation by now; its stream is not ours to write.
                return
            # ``release`` skips the finish script. The inbox is not empty here, so
            # a run waiting for the conversation stays in the pending list until
            # the next finish or the pending sweep; nothing is lost.
            stream = RunEventStream(redis)
            await stream.append(conversation_id, {"type": "run_started", "run_id": run_id, "data": {"relay": True}})
            await stream.append(
                conversation_id,
                {
                    "type": "run_failed",
                    "run_id": run_id,
                    "data": {"code": 11091, "reason": "task_aborted", "detail": detail, "reference_id": run_id},
                },
            )
        except Exception as e:
            logger.exception("could not report the failed relay run %s: %s", run_id, e)

    async def _release_reserved_conversation(self, session_version_id: str, run_id: str) -> None:
        """A queued planned run was discarded: end the reservation its send entry made (F004)."""
        try:
            from bisheng.linsight.domain.task_exec import build_run_dispatch

            with bypass_tenant_filter():
                session = await LinsightSessionVersionDao.get_by_id(session_version_id)
            conversation_id = getattr(session, "session_id", None)
            if not conversation_id:
                return
            token = set_current_tenant_id(session.tenant_id) if session.tenant_id else None
            try:
                await (await build_run_dispatch()).on_run_finished(conversation_id, run_id)
            finally:
                if token is not None:
                    current_tenant_id.reset(token)
        except Exception as e:
            logger.exception("could not release the conversation of discarded run %s: %s", run_id, e)

    async def _start_planned_relay(self, item: dict) -> None:
        """Turn the unread inbox into a deep-research run (design §7 item 1).

        A planned relay item only reserves the conversation; a deep-research run
        needs a ``linsight_session_version``. The unread messages become the
        question of a new version, created and queued by the same code a normal
        deep-research send uses (``run_send.start_planned_relay`` ->
        ``submit_task_turn``). The queue item carries the relay run id, so the
        worker that executes it claims the conversation this item reserved.

        When the run cannot be created, the messages are not lost: they are
        returned to the client in ``run_failed`` (``unread_messages``) and the
        conversation is freed.
        """
        from bisheng.linsight.domain.task_exec import build_run_dispatch
        from bisheng.workstation.domain.services import run_message_persist, run_send

        conversation_id, run_id = item["conversation_id"], item["run_id"]
        token = set_current_tenant_id(item["tenant_id"])
        try:
            dispatch = await build_run_dispatch()
            redis = (await get_redis_client()).async_connection
            messages = await dispatch.drain_inbox(conversation_id)
            if not messages:
                # Another reader took the inbox (the user stopped, or a duplicate item).
                logger.warning("planned relay run %s of conversation %s found an empty inbox", run_id, conversation_id)
                await dispatch.on_run_finished(conversation_id, run_id)
                return
            try:
                if settings.openfga.enabled:
                    from bisheng.linsight.domain import task_exec

                    await task_exec.ensure_linsight_permission_runtime()
                version = await run_send.start_planned_relay(item, messages, redis=redis)
            except Exception as e:
                logger.exception(
                    "planned relay run %s of conversation %s could not be created: %s", run_id, conversation_id, e
                )
                unread = await run_message_persist.forget_steer_rows(conversation_id, messages, redis=redis)
                await self._report_planned_relay_failure(redis, conversation_id, run_id, e, unread)
                await dispatch.on_run_finished(conversation_id, run_id)
                return
            logger.info(
                "planned relay run %s of conversation %s queued as session version %s with %d message(s)",
                run_id,
                conversation_id,
                version.id,
                len(messages),
            )
        finally:
            current_tenant_id.reset(token)

    @staticmethod
    async def _report_planned_relay_failure(
        redis, conversation_id: str, run_id: str, error: BaseException, unread: list[dict]
    ) -> None:
        """``run_started`` + ``run_failed`` of a planned relay run that was never created."""
        from bisheng.common.services.failure_context import FailureContextAdapter
        from bisheng.common.services.llm_error_classifier import classify_for_event
        from bisheng.linsight.domain.services.run_event_stream import RunEventStream

        classified = classify_for_event(error)
        # Same redaction as ``UnifiedEventOutput.run_failed``: this event is shown
        # in the browser, and ``str(error)`` of a database error carries the SQL
        # text, its parameters and the database host.
        payload = FailureContextAdapter.public_payload(
            {"error_code": classified.error_code, "error_type": classified.error_type}, exc=error
        )
        stream = RunEventStream(redis)
        await stream.append(
            conversation_id, {"type": "run_started", "run_id": run_id, "data": {"profile": "planned", "relay": True}}
        )
        await stream.append(
            conversation_id,
            {
                "type": "run_failed",
                "run_id": run_id,
                "data": {
                    "code": payload.get("error_code") or 11091,
                    "reason": payload.get("error_type") or "task_aborted",
                    "detail": payload.get("detail"),
                    "reference_id": payload.get("reference_id") or run_id,
                    "failure_info": payload.get("failure_info"),
                    "unread_messages": unread,
                },
            },
        )

    async def _pending_sweep_loop(self) -> None:
        """Start runs that wait for a conversation nobody frees through the finish script (design §7 item 4).

        The normal hand-over is atomic and needs no sweep. This loop covers a
        holder whose process died (its lease lapses and nobody opens the
        conversation) and the few paths that release without finishing. Every
        worker process runs it; the hand-over itself is one Redis script, so two
        sweepers cannot start the same run twice.
        """
        from bisheng.linsight.domain.task_exec import build_run_dispatch

        while True:
            await asyncio.sleep(PENDING_SWEEP_SECONDS)
            try:
                started = await (await build_run_dispatch()).sweep_pending()
                if started:
                    logger.info("pending sweep started %d waiting run(s)", started)
            except Exception as e:
                logger.exception("pending sweep failed: %s", e)

    async def async_run(self):
        """
        Asynchronous Run Method for Process
        :return:
        """
        logger.info("ScheduleCenterProcess started...")

        while True:
            await self.semaphore.acquire()  # Acquire semaphore, limit concurrency
            try:
                await self.process_one_item()
            except Exception as e:
                logger.error(f"Error in ScheduleCenterProcess: {e}")
                self._release_semaphore()
                continue

    def run(self):
        """
        Run Process
        :return:
        """

        set_logger_config(settings.logger_conf)

        from bisheng.telemetry.composition import register as register_telemetry

        register_telemetry()

        if self.max_concurrency is not None:
            self.max_concurrency = self.max_concurrency.value  # Dapatkan ValueProxy Actual value
        else:
            self.max_concurrency = 32
            logger.warning("No max_concurrency provided, using default value of 32.")

        self.semaphore = asyncio.Semaphore(self.max_concurrency)
        logger.info(f"Semaphore initialized with max concurrency: {self.semaphore._value}")

        redis_client = get_redis_client_sync()
        self.queue = LinsightQueue("queue", namespace="linsight", redis=redis_client)

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        if settings.openfga.enabled:
            from bisheng.api.services.f048_permission_runtime import (
                initialize_f048_worker_runtime,
            )
            from bisheng.core.context import initialize_app_context
            from bisheng.department.domain.services.department_projection_scope import (
                get_department_projection_scope,
                register_department_projection_runtime_context,
            )
            from bisheng.llm.application.model_provider_projection import get_model_provider_projection_scope
            from bisheng.permission.application.process_runtime import (
                register_f048_permission_runtime_context,
            )

            loop.run_until_complete(initialize_app_context(settings, instance_role="linsight"))

            async def initialize(client):
                return await initialize_f048_worker_runtime(
                    client,
                    external_scopes={
                        "department": get_department_projection_scope(),
                        "llm_model_deletion": get_model_provider_projection_scope(),
                    },
                )

            register_f048_permission_runtime_context(initialize)
            register_department_projection_runtime_context()

        from bisheng.chat_session.domain.services.search_events import register_search_events

        register_search_events()
        loop.run_until_complete(_prepare_reference_runtime())

        # F004: a direct run executed by this worker hands its relay run to this queue.
        from bisheng.workstation.domain.services.direct_run import set_default_enqueue_relay

        set_default_enqueue_relay(enqueue_relay_run)

        # 启动心跳
        self.node_manager = NodeManager.get_instance(
            self.node_id.value,
            fga_manager=None,
        )
        self.heartbeat_task = loop.create_task(self.node_manager.start_heartbeat())
        # F004: runs waiting for a conversation whose holder died are started from here.
        self.pending_sweep_task = loop.create_task(self._pending_sweep_loop())

        # Disk-side counterpart of the incomplete-task sweep: run dirs and uids a
        # crashed worker of this host left behind. Sibling workers keep theirs.
        sweep_on_startup()

        # 启动主逻辑
        for _ in range(10000):  # 你的原始逻辑
            try:
                loop.run_until_complete(self.async_run())
            except Exception as e:
                logger.error(f"Unhandled exception in main loop: {e}")
        from bisheng.core.context import close_app_context

        loop.run_until_complete(close_app_context())
        loop.close()


def start_schedule_center_process(
    worker_num: int = 4,
    max_concurrency: ValueProxy | None = None,
    node_id: ValueProxy | None = None,
):
    """

    Start Schedule Center Process Workers
    :param worker_num: Number of worker processes to start
    :param max_concurrency: Maximum number of concurrent tasks allowed per process
    :return:

    Args:
        node_id:
    """
    logger.info(f"Starting {worker_num} ScheduleCenterProcess workers...")
    if worker_num <= 0:
        logger.error("worker_num must be greater than 0")
        return
    processes = []
    for _ in range(worker_num):
        process = ScheduleCenterProcess(max_concurrency, node_id)
        process.start()
        logger.info(f"Started ScheduleCenterProcess with PID: {process.pid}")
        processes.append(process)

    logger.info(f"Started {len(processes)} ScheduleCenterProcess workers successfully.")
    return processes


if __name__ == "__main__":
    set_start_method("spawn", force=True)  # make sure that people are using the spawn Method Starts a New Process

    parser = argparse.ArgumentParser()
    parser.add_argument("--worker_num", type=int, default=4, help="Number of processes, defaults to4")
    # Maximum number of concurrency for a single process
    parser.add_argument(
        "--max_concurrency",
        type=int,
        default=32,
        help="Maximum number of concurrency for a single process, defaults to32",
    )

    args = parser.parse_args()

    process_manager = Manager()

    node_id = process_manager.Value("s", f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}")

    max_concurrency = process_manager.Value("i", args.max_concurrency)

    # Check for incomplete tasks and terminate
    from bisheng.linsight.domain.utils import check_and_terminate_incomplete_tasks

    asyncio.run(check_and_terminate_incomplete_tasks(node_id.value))

    try:
        processes = start_schedule_center_process(
            worker_num=args.worker_num, max_concurrency=max_concurrency, node_id=node_id
        )
        if processes:
            for p in processes:
                p.join()  # Wait for all processes to end
    except KeyboardInterrupt:
        logger.info("ScheduleCenterProcess interrupted by user.")
        logger.info("Stopping ScheduleCenterProcess workers...")
