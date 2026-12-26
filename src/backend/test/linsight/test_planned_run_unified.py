"""The ``planned`` run on the unified channel (F004 T033/T034; design 决策 3, 4, 9).

A deep-research run executed by the Linsight worker

* holds the conversation through the short lease of ``run_lease`` (renewed
  while it runs) instead of the fixed 4-hour run lock,
* writes unified events to the conversation's event stream,
* stops when the run's stop flag is set,
* ends through ``RunDispatchService.on_run_finished`` (idle or relay),

while the legacy WebSocket list keeps receiving the event types it gets today.
The worker also executes ``direct`` relay runs taken from its queue.

The agent is the REAL graph of ``create_linsight_agent`` driven by a scripted
model. Redis is fakeredis; the database is replaced by in-memory fakes.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import pickle
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import fakeredis.aioredis
import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.checkpoint.memory import InMemorySaver

from bisheng.core.context.tenant import current_tenant_id
from bisheng.linsight import worker as worker_mod
from bisheng.linsight.domain import task_exec
from bisheng.linsight.domain import utils as linsight_utils
from bisheng.linsight.domain.models.linsight_session_version import (
    LinsightSessionVersion,
    SessionVersionStatusEnum,
)
from bisheng.linsight.domain.services import agent_factory
from bisheng.linsight.domain.services.run_event_stream import RunEventStream
from bisheng.linsight.domain.services.workspace_backend import WorkspaceBackend
from bisheng.linsight.domain.task_exec import ConversationBusyError, LinsightWorkflowTask, TaskAlreadyInProgressError
from bisheng.linsight.worker import LinsightQueue, ScheduleCenterProcess, encode_queue_item
from bisheng.workstation.domain.services import run_lease, run_message_persist, run_send
from bisheng.workstation.domain.services.run_dispatch import RunDispatchService, inbox_key, pending_key
from bisheng.workstation.domain.services.run_lease import RunLeaseService

CHAT = "chat-9001"
SVID = "sv-9001"
TENANT = 7
TODOS = [{"content": "1. 收集资料", "status": "in_progress"}]
TODOS_DONE = [{"content": "1. 收集资料", "status": "completed"}]


def _call(name: str, args: dict[str, Any], call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}])


class _PlannedUnifiedModel(BaseChatModel):
    """Replays a script. The item ``"hold"`` waits until the run is cancelled."""

    script: list[Any]
    calls: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _get_ls_params(self, stop: Any = None, **kwargs: Any) -> dict[str, str]:
        # A provider of its own (design §5 pitfall 17).
        return {"ls_provider": "f004-planned-unified", "ls_model_name": "scripted"}

    def bind_tools(self, tools: Any, **kwargs: Any) -> _PlannedUnifiedModel:
        return self

    def _generate(self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kw: Any) -> Any:
        raise AssertionError("the planned run streams asynchronously")

    async def _agenerate(
        self, messages: list[BaseMessage], stop: Any = None, run_manager: Any = None, **kw: Any
    ) -> Any:
        item = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if item == "hold":
            await asyncio.sleep(60)
            raise AssertionError("the stopped run was not cancelled")
        return ChatResult(generations=[ChatGeneration(message=item)])


class FakeClock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class _MemoryObjectStore:
    bucket = "bisheng"

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.minio_client_sync = self

    async def put_object(self, bucket_name: str = None, object_name: str = None, file: bytes = b"", **_: Any) -> None:
        self.objects[object_name] = file

    def put_object_sync(self, bucket_name: str = None, object_name: str = None, file: bytes = b"", **_: Any) -> None:
        self.objects[object_name] = file

    async def get_object(self, bucket_name: str = None, object_name: str = None) -> bytes:
        return self.objects[object_name]

    def get_object_sync(self, bucket_name: str = None, object_name: str = None) -> bytes:
        return self.objects[object_name]

    def list_objects(self, bucket: str, prefix: str = "", recursive: bool = False):
        return [
            SimpleNamespace(object_name=name, size=len(data), is_dir=False)
            for name, data in sorted(self.objects.items())
            if name.startswith(prefix)
        ]


class _FakeStateManager:
    """What ``LinsightStateMessageManager`` does for a run, kept in memory.

    ``pushes`` is the legacy WebSocket list (``linsight_tasks:{svid}:messages``).
    """

    def __init__(self, session: LinsightSessionVersion) -> None:
        self.session = session
        self.pushes: list[Any] = []
        self.tasks: dict[str, Any] = {}

    async def push_message(self, message: Any) -> None:
        self.pushes.append(message)

    async def set_session_version_info(self, session_model: Any) -> None:
        self.session = session_model

    async def get_session_version_info(self) -> Any:
        return self.session

    async def set_execution_tasks(self, tasks: list[Any]) -> None:
        for task in tasks:
            self.tasks[task.id] = task

    async def get_execution_tasks(self) -> list[Any]:
        return list(self.tasks.values())

    async def update_execution_task_status(self, task_id: str, status: Any, **kwargs: Any) -> dict:
        task = self.tasks.get(task_id)
        if task is None:
            return {}
        task.status = status
        return task.model_dump()

    async def add_execution_task_step(self, task_id: str, step: Any) -> None:
        return None

    def types(self) -> list[str]:
        return [str(message.event_type.value) for message in self.pushes]


def _version(**fields: Any) -> LinsightSessionVersion:
    return LinsightSessionVersion(
        id=SVID, session_id=CHAT, user_id=1, tenant_id=TENANT, question="写一份报告", **fields
    )


class _Env:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
        from bisheng.core.config.settings import LinsightConf

        self.monkeypatch = monkeypatch
        self.tmp_path = tmp_path
        self.clock = FakeClock()
        self.redis = fakeredis.aioredis.FakeRedis()
        self.saver = InMemorySaver()
        self.store = _MemoryObjectStore()
        self.version = _version()
        self.state = _FakeStateManager(self.version)
        self.lease = RunLeaseService(self.redis, clock=self.clock)
        self.stream = RunEventStream(self.redis, wall_clock=self.clock)
        self.relays: list[dict] = []
        # Queue items of runs that waited for the conversation and were handed it.
        self.waiting: list[dict] = []
        self.finished: list[tuple[str, str | None]] = []
        self.expired: list[tuple[str, str]] = []
        self.ticks = 0
        self.on_tick: Any = None
        self.rows: dict[str, Any] = {}

        conf = SimpleNamespace(get_linsight_conf=lambda: LinsightConf())
        monkeypatch.setattr(agent_factory, "settings", conf)
        monkeypatch.setattr(task_exec, "settings", conf)
        monkeypatch.setattr(task_exec, "_run_redis", AsyncMock(return_value=self.redis))
        monkeypatch.setattr(task_exec, "build_run_dispatch", self._build_dispatch)
        monkeypatch.setattr(task_exec, "get_minio_storage", AsyncMock(return_value=self.store))
        # Nothing here may reach the process-wide Redis client: the run state is in ``self.redis``.
        monkeypatch.setattr(
            importlib.import_module("bisheng.core.cache.redis_manager"),
            "get_redis_client",
            AsyncMock(side_effect=RuntimeError("no redis")),
        )
        monkeypatch.setattr(
            "bisheng.linsight.domain.services.checkpointer.make_checkpointer", lambda *a, **k: self.saver
        )
        monkeypatch.setattr(
            task_exec.LinsightSessionVersionDao,
            "get_session_versions_by_session_id",
            AsyncMock(side_effect=lambda _sid: [self.version]),
        )
        monkeypatch.setattr(task_exec.LinsightWorkbenchImpl, "prepare_file_list", AsyncMock(return_value=[]))
        self.saved_versions: list[Any] = []
        monkeypatch.setattr(
            task_exec.LinsightSessionVersionDao,
            "insert_one",
            AsyncMock(side_effect=lambda version: self.saved_versions.append(version) or version),
        )
        monkeypatch.setattr(linsight_utils.ChatMessageDao, "aget_messages_by_chat_id", AsyncMock(return_value=[]))

        async def get_rows(session_version_id: str = None, **_: Any) -> list[Any]:
            return list(self.rows.values())

        async def create_rows(tasks: list[Any]) -> list[Any]:
            for task in tasks:
                self.rows[task.id] = task
            return tasks

        monkeypatch.setattr(task_exec.LinsightExecuteTaskDao, "get_by_session_version_id", get_rows)
        monkeypatch.setattr(task_exec.LinsightExecuteTaskDao, "batch_create_tasks", create_rows)

    async def _build_dispatch(self, redis: Any = None, clock: Any = None) -> RunDispatchService:
        dispatch = RunDispatchService(
            self.redis,
            clock=self.clock,
            enqueue_relay=self._enqueue,
            on_run_expired=self._on_expired,
            enqueue_item=self._enqueue_waiting,
        )
        real_finish = dispatch.on_run_finished

        async def on_run_finished(conversation_id: str, run_id: str | None = None):
            self.finished.append((conversation_id, run_id))
            return await real_finish(conversation_id, run_id)

        dispatch.on_run_finished = on_run_finished
        return dispatch

    async def _enqueue(self, item: dict) -> None:
        self.relays.append(item)

    async def _enqueue_waiting(self, item: dict) -> None:
        self.waiting.append(item)

    async def _on_expired(self, conversation_id: str, run_id: str) -> None:
        self.expired.append((conversation_id, run_id))

    async def _sleep(self, seconds: float) -> None:
        # One watcher tick: the fake clock moves by the requested time.
        self.clock.now += seconds
        self.ticks += 1
        if self.on_tick is not None:
            await self.on_tick(self.ticks)
        await asyncio.sleep(0.002)

    def task(self, run_id: str | None = None) -> LinsightWorkflowTask:
        task = LinsightWorkflowTask()
        task.session_version_id = SVID
        task.file_dir = str(self.tmp_path)
        task._state_manager = self.state
        task._get_session_model = AsyncMock(return_value=self.version)
        task._unified_clock = self.clock
        task._unified_sleep = self._sleep
        task._run_id_hint = run_id
        return task

    async def run(self, script: list[Any], *, run_id: str | None = None) -> tuple[LinsightWorkflowTask, bool]:
        """One fresh run: claim, stream, and the exit the stream's result calls for."""
        task = self.task(run_id)
        model = _PlannedUnifiedModel(script=script)
        self.monkeypatch.setattr(agent_factory, "_resolve_model", AsyncMock(return_value=(model, False)))
        async with task._acquire_session_run_lock():
            await task._enter_conversation_thread(self.version)
            backend = WorkspaceBackend(
                workspace_prefix=task._workspace_prefix(self.version), minio=self.store, file_dir=str(self.tmp_path)
            )
            agent = await agent_factory.create_linsight_agent(
                self.version, [], backend=backend, file_dir=str(self.tmp_path), checkpointer=self.saver
            )
            completed = await task._execute_agent_tasks(agent, self.version)
            if completed:
                await task._finish_unified_run(self.version)
            else:
                await task._handle_user_termination(self.version)
        return task, completed

    async def events(self) -> list[dict]:
        return [event async for event in self.stream.read(CHAT)]

    async def run_keys(self) -> list[bytes]:
        return [key async for key in self.redis.scan_iter("bisheng:run:*")]


SCRIPT = [
    _call("write_todos", {"todos": TODOS}, "c1"),
    _call("write_todos", {"todos": TODOS_DONE}, "c2"),
    AIMessage("研究完成"),
]


async def test_planned_writes_unified_events(monkeypatch: pytest.MonkeyPatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)

    task, completed = await env.run(SCRIPT)

    assert completed is True
    events = await env.events()
    types = [event["type"] for event in events]
    assert types[0] == "run_started" and types[-1] == "run_finished"
    assert "plan" in types and "tool_call" in types and "text" in types
    # The run id of a planned run defaults to its session version id.
    assert {event["run_id"] for event in events} == {SVID}
    assert events[0]["data"]["profile"] == "planned"

    plans = [event["data"]["items"] for event in events if event["type"] == "plan"]
    assert [item["content"] for item in plans[0]] == ["1. 收集资料"]
    assert plans[0][0]["status"] == "in_progress" and plans[-1][0]["status"] == "completed"
    assert "".join(event["data"]["text"] for event in events if event["type"] == "text") == "研究完成"

    snapshot = await env.stream.snapshot(CHAT)
    assert snapshot["ended"] and snapshot["text"] == "研究完成"

    # Every exit goes through on_run_finished; with an empty inbox the conversation is idle.
    assert env.finished == [(CHAT, SVID)]
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_IDLE
    assert task._unified is None
    # The short driver lock is gone too: the next run of this version can start.
    assert not await env.redis.exists(f"{task_exec.LINSIGHT_RUN_LOCK_KEY_PREFIX}{SVID}")


async def test_planned_run_takes_the_lease_of_the_send_entry_and_relays(monkeypatch: pytest.MonkeyPatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    dispatch = await env._build_dispatch()
    message = {"text": "写一份报告", "task_mode": True, "user_id": 1, "tenant_id": TENANT}
    started = await dispatch.submit(CHAT, message)
    assert started.disposition == "started" and started.profile == "planned"
    # A second message arrives while the run waits in the worker queue: it joins the inbox.
    queued = await dispatch.submit(CHAT, {**message, "text": "再加一节"})
    assert queued.disposition == "queued"
    env.finished.clear()

    await env.run(SCRIPT, run_id=started.run_id)

    events = await env.events()
    assert {event["run_id"] for event in events} == {started.run_id}
    assert env.finished == [(CHAT, started.run_id)]
    # The unread message starts a relay run handed to the worker queue, with the tenant.
    assert len(env.relays) == 1
    relay = env.relays[0]
    assert relay["conversation_id"] == CHAT and relay["tenant_id"] == TENANT and relay["profile"] == "planned"
    state = await env.lease.get_state(CHAT)
    assert state.status == run_lease.STATUS_RUNNING and state.run_id == relay["run_id"]
    assert await env.redis.llen(inbox_key(CHAT)) == 1


async def test_planned_renews_and_stops(monkeypatch: pytest.MonkeyPatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    renewals: list[float] = []
    real_renew = RunLeaseService.renew

    async def counting_renew(self, conversation_id: str, run_id: str) -> bool:
        renewals.append(env.clock.now)
        return await real_renew(self, conversation_id, run_id)

    monkeypatch.setattr(RunLeaseService, "renew", counting_renew)
    lease_seen: dict[str, Any] = {}

    async def on_tick(tick: int) -> None:
        if tick == 25:
            # 25 one-second polls: the lease (30 s) would have lapsed without renewals.
            lease_seen["valid"] = await env.lease.is_lease_valid(CHAT)
            lease_seen["lock_ttl"] = await env.redis.ttl(f"{task_exec.LINSIGHT_RUN_LOCK_KEY_PREFIX}{SVID}")
            await env.lease.request_stop(SVID, CHAT)

    env.on_tick = on_tick

    task, completed = await env.run([_call("write_todos", {"todos": TODOS}, "c1"), "hold"])

    assert completed is False
    assert lease_seen["valid"] is True
    # The driver lock is a short lease as well, not the fixed 4-hour lock.
    assert 0 < lease_seen["lock_ttl"] <= run_lease.LEASE_SECONDS
    # The claim is one script of its own (``claim_or_wait``); then one renewal every 10 s.
    assert len(renewals) >= 2
    assert all(later - earlier >= run_lease.RENEW_INTERVAL_SECONDS for earlier, later in zip(renewals, renewals[1:]))

    events = await env.events()
    assert events[-1]["type"] == "run_stopped"
    assert events[-1]["data"] == {"reason": "user", "status": "stopped", "unread_messages": []}
    assert env.finished == [(CHAT, SVID)]
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_IDLE
    # The run record and the legacy channel see the stop exactly as today.
    assert env.state.session.status == SessionVersionStatusEnum.TERMINATED
    assert env.state.types()[-1] == "task_terminated"


async def test_planned_run_parks_on_ask_user(monkeypatch: pytest.MonkeyPatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    task = env.task()
    async with task._acquire_session_run_lock():
        # What _handle_need_user_input records when the stream ended on an interrupt.
        task._waiting_for_input = True

    state = await env.lease.get_state(CHAT)
    assert state.status == run_lease.STATUS_WAITING and state.run_id == SVID and state.lease_until_ms == 0
    assert env.finished == []

    # The answer resumes the SAME run: no run_started (it would clear the stream).
    resumed = env.task()
    resumed._unified_resume = True
    async with resumed._acquire_session_run_lock():
        assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_RUNNING
        await resumed._finish_unified_run(env.version)
    types = [event["type"] for event in await env.events()]
    assert types == ["run_started", "ask_user_answered", "run_finished"]
    assert env.finished == [(CHAT, SVID)]


async def test_stop_that_arrives_before_parking_ends_the_run(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """F004 review: a stop between the question and the park must not leave the flag behind.

    Parking would keep the flag, and the resumed run (same run_id) would stop
    on the user's answer.
    """
    env = _Env(monkeypatch, tmp_path)
    task = env.task()
    async with task._acquire_session_run_lock():
        task._waiting_for_input = True
        # The stop lands before the watcher's next poll.
        await env.lease.request_stop(SVID, CHAT)

    state = await env.lease.get_state(CHAT)
    assert state.status == run_lease.STATUS_IDLE
    types = [event["type"] for event in await env.events()]
    assert types[-1] == "run_stopped"
    assert env.finished == [(CHAT, SVID)]
    assert await env.lease.should_stop(SVID) is False
    # The record does not stay "waiting for the user's answer".
    assert env.state.session.status == SessionVersionStatusEnum.TERMINATED


async def test_second_driver_of_the_same_run_is_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    first = env.task()
    async with first._acquire_session_run_lock():
        with pytest.raises(TaskAlreadyInProgressError):
            async with env.task()._acquire_session_run_lock():
                raise AssertionError("two workers drove the same run")
        # The rejected worker must not have ended the run it does not own.
        assert env.finished == []
        assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_RUNNING


async def test_failure_writes_run_failed_before_the_conversation_is_released(monkeypatch: pytest.MonkeyPatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    task = env.task()
    seen: dict[str, Any] = {}
    real_build = env._build_dispatch

    async def build(redis: Any = None, clock: Any = None) -> RunDispatchService:
        dispatch = await real_build(redis, clock)
        inner = dispatch.on_run_finished

        async def on_run_finished(conversation_id: str, run_id: str | None = None):
            seen["types"] = [event["type"] for event in await env.events()]
            return await inner(conversation_id, run_id)

        dispatch.on_run_finished = on_run_finished
        return dispatch

    monkeypatch.setattr(task_exec, "build_run_dispatch", build)
    with pytest.raises(ValueError):
        async with task._acquire_session_run_lock():
            raise ValueError("model exploded")

    assert seen["types"] == ["run_started", "run_failed"]
    failed = (await env.events())[-1]["data"]
    assert set(failed) >= {"code", "reason", "detail", "reference_id"}
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_IDLE


async def test_legacy_ws_still_receives(monkeypatch: pytest.MonkeyPatch, tmp_path):
    unified = _Env(monkeypatch, tmp_path)
    await unified.run(SCRIPT)
    assert await unified.events()

    # The legacy WebSocket list (``task-message-stream``) still receives its event
    # types, in this order: the two write_todos calls each push a step start and a
    # step end; the first creates the task, the second completes it.
    assert unified.state.types() == [
        "task_execute_step",
        "task_execute_step",
        "task_generate",
        "task_start",
        "task_execute_step",
        "task_execute_step",
        "task_end",
    ]

    def generated(env: _Env) -> list[list[str]]:
        return [
            [task["task_data"]["name"] for task in message.data["tasks"]]
            for message in env.state.pushes
            if message.event_type.value == "task_generate"
        ]

    assert generated(unified) == [["1. 收集资料"]]


async def test_expired_run_marks_the_record_failed(monkeypatch: pytest.MonkeyPatch):
    redis = fakeredis.aioredis.FakeRedis()
    version = _version(status=SessionVersionStatusEnum.IN_PROGRESS)
    saved: list[Any] = []
    monkeypatch.setattr(task_exec, "_run_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(task_exec.LinsightSessionVersionDao, "get_by_id", AsyncMock(return_value=version))
    monkeypatch.setattr(
        task_exec.LinsightSessionVersionDao, "insert_one", AsyncMock(side_effect=lambda v: saved.append(v) or v)
    )
    monkeypatch.setattr(task_exec.LinsightExecuteTaskDao, "batch_update_status_by_session_version_id", AsyncMock())
    announce = AsyncMock()
    monkeypatch.setattr(linsight_utils, "announce_stranded_session_failure", announce)

    await task_exec.mark_run_expired(CHAT, SVID)

    events = [event async for event in RunEventStream(redis).read(CHAT)]
    assert [event["type"] for event in events] == ["run_failed"]
    assert events[0]["run_id"] == SVID
    assert events[0]["data"]["reason"] == "lease_expired" and events[0]["data"]["code"] == 11091
    assert saved and saved[0].status == SessionVersionStatusEnum.FAILED
    assert saved[0].output_result["error_code"] == 11091
    announce.assert_awaited_once_with(SVID)

    # A record that already ended is left alone; the event is still written.
    saved.clear()
    version.status = SessionVersionStatusEnum.COMPLETED
    await task_exec.mark_run_expired(CHAT, SVID)
    assert saved == []


# ---------------------------------------------------------------------------
# Worker queue
# ---------------------------------------------------------------------------


class _FakeRedisList:
    """The list slice of ``RedisClient`` the worker queue uses."""

    def __init__(self) -> None:
        self.lists: dict[str, list] = {}

    async def arpush(self, key, value, expiration=3600):
        self.lists.setdefault(key, []).append(pickle.dumps(value))

    async def ablpop(self, key, timeout=0):
        items = self.lists.get(key, [])
        return pickle.loads(items.pop(0)) if items else None

    async def alrange(self, key, start=0, end=-1):
        return [pickle.loads(value) for value in self.lists.get(key, [])]

    async def allen(self, key):
        return len(self.lists.get(key, []))


@pytest.fixture()
def fake_redis(monkeypatch: pytest.MonkeyPatch):
    client = _FakeRedisList()
    monkeypatch.setattr(worker_mod, "get_redis_client", AsyncMock(return_value=client))
    # The worker checks its permission runtime before a run, like the planned path does.
    monkeypatch.setattr(task_exec, "ensure_linsight_permission_runtime", AsyncMock(return_value={}))
    return client


def _make_worker(fake_redis: _FakeRedisList) -> ScheduleCenterProcess:
    worker = ScheduleCenterProcess()
    worker.queue = LinsightQueue("queue", namespace="linsight", redis=fake_redis)
    worker.max_concurrency = 5
    worker.semaphore = asyncio.Semaphore(5)
    node_manager = MagicMock()
    node_manager.node_id = "node-test"
    node_manager.register_task_ownership = AsyncMock()
    worker.node_manager = node_manager
    return worker


def _relay_item(**overrides: Any) -> dict:
    item = {
        "conversation_id": CHAT,
        "run_id": "run-relay",
        "profile": "direct",
        "relay": True,
        "tenant_id": TENANT,
        "user_id": 1,
        "message_id": "m-2",
        "task_mode": False,
        "tools": [],
        "skills": [],
        "knowledge": [],
        "files": [],
    }
    item.update(overrides)
    return item


async def _drain(worker: ScheduleCenterProcess) -> None:
    for _ in range(20):
        await asyncio.sleep(0)
        if worker.semaphore._value == worker.max_concurrency:
            return


async def test_worker_runs_direct_relay(monkeypatch: pytest.MonkeyPatch, fake_redis):
    worker = _make_worker(fake_redis)
    calls: list[dict] = []

    async def fake_execute(run_ctx: dict, **_: Any) -> None:
        calls.append(run_ctx)

    monkeypatch.setattr("bisheng.workstation.domain.services.direct_run.execute_direct_run", fake_execute)
    # T043: the persistence hooks of a relay run need a real Redis; covered in
    # test/workstation/test_direct_answer_recovery.py.
    monkeypatch.setattr(
        "bisheng.workstation.domain.services.run_message_persist.relay_run_hooks", AsyncMock(return_value=([], None))
    )
    planned = AsyncMock()
    monkeypatch.setattr(worker_mod.LinsightWorkflowTask, "async_run", planned)
    session_lookup = AsyncMock()
    monkeypatch.setattr(worker_mod.LinsightSessionVersionDao, "get_by_id", session_lookup)

    # The enqueue function RunDispatchService is wired with puts the relay run into the worker queue.
    await worker_mod.enqueue_relay_run(_relay_item())
    await worker.semaphore.acquire()
    spawned = await worker.process_one_item()
    await _drain(worker)

    assert spawned is True
    assert len(calls) == 1
    assert calls[0]["conversation_id"] == CHAT and calls[0]["run_id"] == "run-relay" and calls[0]["relay"] is True
    # A direct run has no session version: no lookup, no ownership key, no planned executor.
    planned.assert_not_called()
    session_lookup.assert_not_called()
    worker.node_manager.register_task_ownership.assert_not_called()
    # The concurrency slot is released when the relay run ends.
    assert worker.semaphore._value == worker.max_concurrency


async def test_queue_item_restores_tenant(monkeypatch: pytest.MonkeyPatch, fake_redis):
    worker = _make_worker(fake_redis)
    seen: list[Any] = []

    async def fake_execute(run_ctx: dict, **_: Any) -> None:
        seen.append(current_tenant_id.get())

    monkeypatch.setattr("bisheng.workstation.domain.services.direct_run.execute_direct_run", fake_execute)
    # T043: the persistence hooks of a relay run need a real Redis; covered in
    # test/workstation/test_direct_answer_recovery.py.
    monkeypatch.setattr(
        "bisheng.workstation.domain.services.run_message_persist.relay_run_hooks", AsyncMock(return_value=([], None))
    )
    token = current_tenant_id.set(None)
    try:
        await worker_mod.enqueue_relay_run(_relay_item())
        await worker.semaphore.acquire()
        assert await worker.process_one_item() is True
        await _drain(worker)
        # The tenant of the queue item is in place while the run executes ...
        assert seen == [TENANT]
        # ... and does not leak into the worker loop.
        assert current_tenant_id.get() is None

        # An item without a tenant is never executed, and the slot is given back.
        await worker.queue.put({"type": "direct_relay", **_relay_item(tenant_id=None)})
        await worker.semaphore.acquire()
        assert await worker.process_one_item() is False
        assert seen == [TENANT]
        assert worker.semaphore._value == worker.max_concurrency

        # The enqueue function refuses an item without a tenant instead of queueing it.
        with pytest.raises(ValueError):
            await worker_mod.enqueue_relay_run(_relay_item(tenant_id=None))
    finally:
        current_tenant_id.reset(token)


async def test_planned_queue_item_carries_tenant_and_run_id(monkeypatch: pytest.MonkeyPatch, fake_redis):
    worker = _make_worker(fake_redis)
    captured: dict[str, Any] = {}

    async def fake_async_run(self, svid, tenant_id=None, run_id=None):
        captured.update(svid=svid, tenant_id=tenant_id, run_id=run_id)

    monkeypatch.setattr(worker_mod.LinsightWorkflowTask, "async_run", fake_async_run)
    session = MagicMock()
    session.status = SessionVersionStatusEnum.NOT_STARTED
    monkeypatch.setattr(worker_mod.LinsightSessionVersionDao, "get_by_id", AsyncMock(return_value=session))

    await worker.queue.put(encode_queue_item(SVID, tenant_id=TENANT, run_id="run-1"))
    await worker.semaphore.acquire()
    assert await worker.process_one_item() is True
    await _drain(worker)

    assert captured == {"svid": SVID, "tenant_id": TENANT, "run_id": "run-1"}
    # An item without a run id stays exactly the legacy item.
    assert "run_id" not in encode_queue_item(SVID, tenant_id=TENANT)


async def test_queue_position_probe(fake_redis):
    queue = LinsightQueue("queue", namespace="linsight", redis=fake_redis)
    # An empty queue: a worker takes the run at once, no "queued" event.
    assert await worker_mod.planned_queue_position(CHAT, "run-1", {}) is None

    await queue.put(encode_queue_item("sv-a", tenant_id=TENANT))
    await queue.put(encode_queue_item("sv-b", resume=True, user_input="x", tenant_id=TENANT))
    await queue.put({"type": "direct_relay", **_relay_item()})
    # Two runs wait ahead (a resume item jumps the queue and is not counted).
    assert await worker_mod.planned_queue_position(CHAT, "run-1", {}) == 3


async def test_relay_run_that_cannot_start_gives_the_conversation_back(monkeypatch: pytest.MonkeyPatch, fake_redis):
    redis = fakeredis.aioredis.FakeRedis()
    fake_redis.async_connection = redis
    lease = RunLeaseService(redis)
    assert (await lease.acquire(CHAT, "run-relay", "direct")).acquired
    worker = _make_worker(fake_redis)
    executed = AsyncMock()
    monkeypatch.setattr("bisheng.workstation.domain.services.direct_run.execute_direct_run", executed)
    monkeypatch.setattr(
        task_exec, "ensure_linsight_permission_runtime", AsyncMock(side_effect=RuntimeError("runtime not ready"))
    )

    await worker_mod.enqueue_relay_run(_relay_item())
    await worker.semaphore.acquire()
    assert await worker.process_one_item() is True
    await _drain(worker)

    executed.assert_not_called()
    assert (await lease.get_state(CHAT)).status == run_lease.STATUS_IDLE
    events = [event async for event in RunEventStream(redis).read(CHAT)]
    assert [event["type"] for event in events] == ["run_started", "run_failed"]
    assert events[-1]["run_id"] == "run-relay"
    assert worker.semaphore._value == worker.max_concurrency


# ---------------------------------------------------------------------------
# Design §7 item 4: a run that finds the conversation held waits for it
# ---------------------------------------------------------------------------

SVID_API = "sv-9002"


def _api_task(env: _Env, *, run_id: str | None = None) -> LinsightWorkflowTask:
    """A second deep-research run of the same conversation, as the Open API submits it."""
    version = LinsightSessionVersion(
        id=SVID_API,
        session_id=CHAT,
        user_id=1,
        tenant_id=TENANT,
        question="第二个任务",
        api_meta={"channel": "open_api_v2"},
    )
    task = env.task(run_id)
    task.session_version_id = SVID_API
    task._get_session_model = AsyncMock(return_value=version)
    task._queue_item = encode_queue_item(SVID_API, tenant_id=TENANT)
    return task


async def test_run_waits_for_a_held_conversation_instead_of_failing(monkeypatch: pytest.MonkeyPatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    first = env.task()
    async with first._acquire_session_run_lock():
        # The worker dequeued the second run while the first one executes.
        with pytest.raises(ConversationBusyError):
            async with _api_task(env)._acquire_session_run_lock():
                raise AssertionError("two runs executed in one conversation")

        # Not a failure: no terminal event of the second run, the holder is untouched,
        # and the second run's queue item waits in Redis under its run id.
        assert [event["type"] for event in await env.events()] == ["run_started"]
        assert (await env.lease.get_state(CHAT)).run_id == SVID
        assert await env.redis.llen(pending_key(CHAT)) == 1
        assert env.waiting == []
        # Its driver lock is gone, so the run can start later.
        assert not await env.redis.exists(f"{task_exec.LINSIGHT_RUN_LOCK_KEY_PREFIX}{SVID_API}")
        await first._finish_unified_run(env.version)

    # The first run ended: the conversation is reserved for the waiting run and its
    # item is back in the worker queue, carrying tenant and run id.
    assert env.waiting == [
        {
            "session_version_id": SVID_API,
            "resume": False,
            "user_input": None,
            "continue_question": None,
            "tenant_id": TENANT,
            "run_id": SVID_API,
        }
    ]
    state = await env.lease.get_state(CHAT)
    assert (state.status, state.run_id, state.profile) == (run_lease.STATUS_RUNNING, SVID_API, "planned")

    # The worker takes that item: the run executes under the reservation and ends normally.
    second = _api_task(env, run_id=env.waiting[0]["run_id"])
    async with second._acquire_session_run_lock():
        await second._finish_unified_run(second._get_session_model.return_value)
    events = await env.events()
    assert [event["type"] for event in events] == ["run_started", "run_finished"]
    assert {event["run_id"] for event in events} == {SVID_API}
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_IDLE


def test_a_waiting_run_is_not_recorded_as_a_failure():
    # Every entry point (async_run / async_resume / async_continue) leaves the run
    # record alone for TaskAlreadyInProgressError; the waiting run relies on that.
    assert issubclass(ConversationBusyError, TaskAlreadyInProgressError)
    assert not issubclass(ConversationBusyError, task_exec.TaskExecutionError)


async def test_entry_points_remember_their_queue_item(monkeypatch: pytest.MonkeyPatch):
    seen: dict[str, Any] = {}

    async def stop_here(self, *args: Any, **kwargs: Any):
        seen["item"] = dict(self._queue_item)
        raise TaskAlreadyInProgressError("stop")

    monkeypatch.setattr(LinsightWorkflowTask, "_restore_tenant_context", stop_here)
    monkeypatch.setattr(LinsightWorkflowTask, "_end_memory_round", AsyncMock())

    await LinsightWorkflowTask().async_run(SVID, tenant_id=TENANT, run_id="run-1")
    assert seen["item"] == encode_queue_item(SVID, tenant_id=TENANT)
    await LinsightWorkflowTask().async_resume(SVID, user_input={"q_0": "蓝色"}, tenant_id=TENANT)
    assert seen["item"] == encode_queue_item(SVID, resume=True, user_input={"q_0": "蓝色"}, tenant_id=TENANT)
    await LinsightWorkflowTask().async_continue(SVID, question="接着做", tenant_id=TENANT)
    assert seen["item"] == encode_queue_item(SVID, continue_question="接着做", tenant_id=TENANT)


async def test_waiting_item_goes_to_the_head_of_the_worker_queue(monkeypatch: pytest.MonkeyPatch):
    pushed: list[tuple[str, Any]] = []

    class _Client:
        async def arpush(self, key, value, expiration=3600):
            pushed.append(("tail", value))

        async def alpush(self, key, value, expiration=3600):
            # The Redis client serializes the item itself (beta2 5790b992a1).
            pushed.append(("head", value))

    monkeypatch.setattr(worker_mod, "get_redis_client", AsyncMock(return_value=_Client()))
    item = encode_queue_item(SVID_API, tenant_id=TENANT, run_id="run-waiting")

    await worker_mod.enqueue_waiting_item(item)

    assert pushed == [("head", item)]
    with pytest.raises(ValueError):
        await worker_mod.enqueue_waiting_item({"conversation_id": CHAT})


# ---------------------------------------------------------------------------
# Design §7 item 6: a stopped run returns its unread messages and does not relay
# ---------------------------------------------------------------------------


async def test_stopped_planned_run_returns_unread_messages_and_starts_no_relay(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    env = _Env(monkeypatch, tmp_path)
    dispatch = await env._build_dispatch()
    queued: dict[str, Any] = {}

    async def on_tick(tick: int) -> None:
        if tick == 3:
            # Sent while the model call is in flight: the run never reads it.
            result = await dispatch.submit(
                CHAT, {"text": "顺便加一节风险", "task_mode": True, "user_id": 1, "tenant_id": TENANT}
            )
            queued["message_id"] = result.message_id
            assert result.disposition == "queued"
            await env.lease.request_stop(SVID, CHAT)

    env.on_tick = on_tick

    _task, completed = await env.run([_call("write_todos", {"todos": TODOS}, "c1"), "hold"])

    assert completed is False
    stopped = (await env.events())[-1]
    assert stopped["type"] == "run_stopped"
    assert stopped["data"] == {
        "reason": "user",
        "status": "stopped",
        "unread_messages": [{"message_id": queued["message_id"], "text": "顺便加一节风险", "files": []}],
    }
    # No relay run, an empty inbox, an idle conversation.
    assert env.relays == []
    assert await env.redis.llen(inbox_key(CHAT)) == 0
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_IDLE


async def test_stop_seen_before_the_workflow_starts_still_reports_and_does_not_relay(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    """The stop lands while the run is still preparing: the scope itself closes the run."""
    env = _Env(monkeypatch, tmp_path)
    dispatch = await env._build_dispatch()
    task = env.task()
    with pytest.raises(task_exec.UserTerminationError):
        async with task._acquire_session_run_lock():
            queued = await dispatch.submit(CHAT, {"text": "补一句", "user_id": 1, "tenant_id": TENANT})
            await env.lease.request_stop(SVID, CHAT)
            for _ in range(200):
                if task._is_terminated:
                    break
                await asyncio.sleep(0.005)
            raise task_exec.UserTerminationError("stopped while preparing")

    stopped = (await env.events())[-1]
    assert stopped["type"] == "run_stopped"
    assert [m["message_id"] for m in stopped["data"]["unread_messages"]] == [queued.message_id]
    assert env.relays == []
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_IDLE


# ---------------------------------------------------------------------------
# Design §7 item 1: a planned relay run is created from the unread inbox
# ---------------------------------------------------------------------------


class _RelayWorld:
    """A direct run that ended with one unread deep-research message in the inbox."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, fake_redis: _FakeRedisList) -> None:
        self.redis = fakeredis.aioredis.FakeRedis()
        fake_redis.async_connection = self.redis
        self.queue_client = fake_redis
        monkeypatch.setattr(task_exec, "_run_redis", AsyncMock(return_value=self.redis))
        self.dispatch = RunDispatchService(self.redis, enqueue_relay=worker_mod.enqueue_relay_run)
        self.submitted: list[tuple[Any, Any, dict]] = []
        self.submit_error: BaseException | None = None
        self.login_user = SimpleNamespace(user_id=1, tenant_id=TENANT)
        monkeypatch.setattr(run_send.UserPayload, "init_login_user", AsyncMock(return_value=self.login_user))
        monkeypatch.setattr(run_send, "_relay_model", AsyncMock(return_value="model-7"))
        monkeypatch.setattr(run_send, "_submit_task_turn", self._submit_task_turn)

    async def _submit_task_turn(self, data: Any, login_user: Any, **kwargs: Any):
        self.submitted.append((data, login_user, kwargs))
        if self.submit_error is not None:
            raise self.submit_error
        return SimpleNamespace(chat_id=CHAT), SimpleNamespace(id="sv-relay", session_id=CHAT)

    async def end_direct_run_with_unread(self, *texts: str) -> tuple[Any, list[str]]:
        message = {"text": "先问一句", "task_mode": False, "user_id": 1, "tenant_id": TENANT}
        first = await self.dispatch.submit(CHAT, message)
        ids = []
        for text in texts:
            queued = await self.dispatch.submit(
                CHAT,
                {
                    **message,
                    "text": text,
                    "task_mode": True,
                    "tools": [{"id": 5, "tool_key": "web_search", "type": "tool"}],
                    "skills": ["html-report"],
                    "knowledge": {"personal_knowledge_enabled": True, "knowledge_space_ids": [9]},
                },
            )
            ids.append(queued.message_id)
        finished = await self.dispatch.on_run_finished(CHAT, first.run_id)
        assert finished.profile == "planned"
        return finished, ids

    async def events(self) -> list[dict]:
        return [event async for event in RunEventStream(self.redis).read(CHAT)]


async def test_planned_relay_creates_a_run_from_the_unread_messages(monkeypatch: pytest.MonkeyPatch, fake_redis):
    world = _RelayWorld(monkeypatch, fake_redis)
    finished, ids = await world.end_direct_run_with_unread("改成深度研究", "再加一节竞品")
    worker = _make_worker(fake_redis)
    planned = AsyncMock()
    monkeypatch.setattr(worker_mod.LinsightWorkflowTask, "async_run", planned)
    from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag

    monkeypatch.setattr(KnowledgeRag, "afilter_usable_knowledge_ids", AsyncMock(side_effect=lambda user, ids: set(ids)))

    await worker.semaphore.acquire()
    assert await worker.process_one_item() is True
    await _drain(worker)

    # The run record is created by the send path's own code, from the unread messages.
    assert len(world.submitted) == 1
    data, login_user, kwargs = world.submitted[0]
    assert login_user is world.login_user
    assert data.conversationId == CHAT and data.task_mode is True and data.model == "model-7"
    assert data.text == "改成深度研究\n\n再加一节竞品"
    # Tools of the first unread message; knowledge and skills of all of them (F021).
    assert [(tool.id, tool.tool_key) for tool in data.tools] == [(5, "web_search")]
    assert data.skills == ["html-report"]
    assert data.use_knowledge_base.knowledge_space_ids == [9]
    # Queued under the run id the conversation is reserved for; no second question row.
    assert kwargs == {"run_id": finished.run_id, "persist_user_turn": False}

    # The messages were taken (no second relay), the conversation stays reserved for the run.
    assert await world.redis.llen(inbox_key(CHAT)) == 0
    state = await RunLeaseService(world.redis).get_state(CHAT)
    assert (state.status, state.run_id, state.profile) == (run_lease.STATUS_RUNNING, finished.run_id, "planned")
    # Nothing failed, and the executor that picks the run up finds the message ids.
    assert {event["type"] for event in await world.events()} == {"steer_accepted"}
    assert await run_message_persist.take_relay_messages(world.redis, CHAT, finished.run_id) == ids
    planned.assert_not_called()
    assert worker.semaphore._value == worker.max_concurrency


async def test_planned_relay_that_cannot_be_created_returns_the_messages(monkeypatch: pytest.MonkeyPatch, fake_redis):
    from test.workstation.run_persist_support import MessageTable

    world = _RelayWorld(monkeypatch, fake_redis)
    table = MessageTable().install(monkeypatch)
    monkeypatch.setattr(run_message_persist, "_redis", AsyncMock(return_value=world.redis))
    finished, ids = await world.end_direct_run_with_unread("改成深度研究")
    # The message's question row was written when it joined the inbox.
    from bisheng.database.models.message import ChatMessage

    row = await table.ainsert_one(ChatMessage(chat_id=CHAT, category="question", message="{}", extra="{}"))
    await run_message_persist.bind_steer_row(world.redis, CHAT, ids[0], row.id, "run-first")
    from bisheng.common.errcode.linsight import LinsightUseUpError

    world.submit_error = LinsightUseUpError()
    worker = _make_worker(fake_redis)

    await worker.semaphore.acquire()
    assert await worker.process_one_item() is True
    await _drain(worker)

    events = await world.events()
    assert [event["type"] for event in events] == ["run_started", "run_failed"]
    failed = events[-1]
    assert failed["run_id"] == finished.run_id
    assert set(failed["data"]) >= {"code", "reason", "detail", "reference_id", "unread_messages"}
    # The messages are not lost: the client gets their text back, and the rows that
    # would otherwise stay "queued" forever are gone.
    assert failed["data"]["unread_messages"] == [{"message_id": ids[0], "text": "改成深度研究", "files": []}]
    assert table.rows == []
    # The conversation is free and the next send does not start the same relay run again.
    assert (await RunLeaseService(world.redis).get_state(CHAT)).status == run_lease.STATUS_IDLE
    assert await world.redis.llen(inbox_key(CHAT)) == 0


async def test_planned_relay_run_marks_its_messages_read_when_it_starts(monkeypatch: pytest.MonkeyPatch, tmp_path):
    from bisheng.database.models.message import ChatMessage
    from test.workstation.run_persist_support import MessageTable

    env = _Env(monkeypatch, tmp_path)
    # MessageTable also replaces aget_messages_by_chat_id, which _Env stubbed; both are in-memory.
    table = MessageTable().install(monkeypatch)
    monkeypatch.setattr(run_message_persist, "_redis", AsyncMock(return_value=env.redis))
    dispatch = await env._build_dispatch()
    message = {"text": "先问一句", "task_mode": False, "user_id": 1, "tenant_id": TENANT}
    first = await dispatch.submit(CHAT, message)
    queued = await dispatch.submit(CHAT, {**message, "text": "改成深度研究", "task_mode": True})
    row = await table.ainsert_one(
        ChatMessage(
            chat_id=CHAT,
            category="question",
            message="{}",
            extra=json.dumps(run_message_persist.steer_extra(first.run_id, queued.message_id, queued=True)),
        )
    )
    await run_message_persist.bind_steer_row(env.redis, CHAT, queued.message_id, row.id, first.run_id)
    relay = await dispatch.on_run_finished(CHAT, first.run_id)
    # What the worker does for the planned_relay item (the version is created by the send path).
    await dispatch.drain_inbox(CHAT)
    await run_message_persist.remember_relay_messages(env.redis, CHAT, relay.run_id, [queued.message_id])
    env.finished.clear()

    await env.run(SCRIPT, run_id=relay.run_id)

    events = await env.events()
    assert events[0]["type"] == "run_started" and events[0]["data"]["relay"] is True
    assert events[1]["type"] == "steer_read" and events[1]["data"] == {"message_id": queued.message_id}
    assert events[-1]["type"] == "run_finished"
    assert {event["run_id"] for event in events} == {relay.run_id}
    # The "queued" mark of the message's question row is cleared (AC-14).
    assert "queued" not in table.extra(table.rows[0])
    assert env.finished == [(CHAT, relay.run_id)]
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_IDLE


async def test_start_planned_relay_goes_through_the_send_path(monkeypatch: pytest.MonkeyPatch):
    """``run_send.start_planned_relay`` with the real ``submit_task_turn``: run id in the queue item, no question row."""
    from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
    from bisheng.linsight.domain.services.workbench_impl import LinsightWorkbenchImpl
    from bisheng.workstation.domain.services import task_submit_service

    redis = fakeredis.aioredis.FakeRedis()
    version = SimpleNamespace(id="sv-relay", session_id=CHAT, tenant_id=TENANT, api_meta=None)
    submit_calls: list[dict] = []
    saved = AsyncMock()
    monkeypatch.setattr(task_submit_service.LinsightSessionVersionDao, "insert_one", saved)

    async def submit_user_question(submit_obj, login_user, **kwargs):
        assert login_user.tenant_id == 1
        assert get_current_tenant_id() == TENANT
        submit_calls.append({"question": submit_obj.question, "session_id": submit_obj.session_id, **kwargs})
        return SimpleNamespace(chat_id=CHAT), version

    enqueued = AsyncMock()
    monkeypatch.setattr(LinsightWorkbenchImpl, "submit_user_question", submit_user_question)
    monkeypatch.setattr(task_submit_service, "_consume_task_invite", AsyncMock(return_value=False))
    monkeypatch.setattr(linsight_utils, "persist_task_turn_message", AsyncMock())
    monkeypatch.setattr(linsight_utils, "enqueue_session_for_execution", enqueued)
    identity = AsyncMock(return_value=SimpleNamespace(user_id=1, tenant_id=1))
    monkeypatch.setattr(run_send.UserPayload, "init_login_user", identity)
    monkeypatch.setattr(run_send, "_relay_model", AsyncMock(return_value=""))
    item = {"conversation_id": CHAT, "run_id": "run-relay", "tenant_id": TENANT, "user_id": 1}
    messages = [{"message_id": "m-1", "text": "改成深度研究", "task_mode": True, "tools": [], "knowledge": []}]

    with tenant_execution_scope(TENANT):
        created = await run_send.start_planned_relay(item, messages, redis=redis)

    assert created is version
    identity.assert_awaited_once_with(user_id=1, user_name="", require_current_super=True)
    assert submit_calls[0]["question"] == "改成深度研究" and submit_calls[0]["session_id"] == CHAT
    assert submit_calls[0]["persist_user_turn"] is False
    enqueued.assert_awaited_once_with(version, run_id="run-relay")
    # The record of the queued run is found by its run id (stop, answer).
    saved.assert_awaited_once_with(version)
    assert version.api_meta == {task_exec.RUN_ID_META_KEY: "run-relay"}
    assert await run_message_persist.take_relay_messages(redis, CHAT, "run-relay") == ["m-1"]
    # Taken once; another run id never sees it.
    assert await run_message_persist.take_relay_messages(redis, CHAT, "run-relay") == []


async def test_planned_relay_takes_the_picks_of_every_message(monkeypatch: pytest.MonkeyPatch):
    """F021 AC-14: union of both message shapes; a base whose grant is gone does not fail the turn."""
    from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag

    submit = AsyncMock(return_value=(None, "version"))
    monkeypatch.setattr(run_send, "_submit_task_turn", submit)
    monkeypatch.setattr(run_send.UserPayload, "init_login_user", AsyncMock(return_value=SimpleNamespace(user_id=1)))
    monkeypatch.setattr(run_send, "_relay_model", AsyncMock(return_value=""))
    monkeypatch.setattr(
        KnowledgeRag, "afilter_usable_knowledge_ids", AsyncMock(side_effect=lambda user, ids: set(ids) - {9})
    )
    messages = [
        {"message_id": "m-1", "text": "一", "knowledge": [{"id": 5, "selected_tag_id": 3}, {"id": 9}], "skills": ["a"]},
        {"message_id": "m-2", "text": "二", "knowledge": {"knowledge_space_ids": [6]}, "skills": ["b", "a"]},
    ]
    item = {"conversation_id": CHAT, "run_id": "run-relay", "tenant_id": TENANT, "user_id": 1}
    await run_send.start_planned_relay(item, messages, redis=fakeredis.aioredis.FakeRedis())
    data = submit.await_args.args[0]
    assert data.use_knowledge_base.knowledge_space_ids == [5, 6]
    assert data.use_knowledge_base.knowledge_space_tag_filters == {5: 3}
    assert data.skills == ["a", "b"]


# ---------------------------------------------------------------------------
# A stop (or a lost lease) cancels a RESUMED and a CONTINUED run as well
# ---------------------------------------------------------------------------

ASK = _call("ask_user", {"reason": "需要确认", "questions": [{"question": "哪一年？", "options": ["2024"]}]}, "ask-1")
TERMINAL_TYPES = {"run_finished", "run_stopped", "run_failed"}
# The model item "hold" waits 60 s. A driver that does not cancel it fails here first.
DRIVE_TIMEOUT = 10


async def _agent_for(env: _Env, task: LinsightWorkflowTask, script: list[Any]):
    model = _PlannedUnifiedModel(script=script)
    env.monkeypatch.setattr(agent_factory, "_resolve_model", AsyncMock(return_value=(model, False)))
    await task._enter_conversation_thread(env.version)
    backend = WorkspaceBackend(
        workspace_prefix=task._workspace_prefix(env.version), minio=env.store, file_dir=str(env.tmp_path)
    )
    agent = await agent_factory.create_linsight_agent(
        env.version, [], backend=backend, file_dir=str(env.tmp_path), checkpointer=env.saver
    )
    return agent, model


def _once_in_flight(env: _Env, holder: dict, calls: int, action) -> None:
    """Run ``action`` once, at the first watcher poll after model call number ``calls`` started."""
    done: list[bool] = []

    async def on_tick(tick: int) -> None:
        model = holder.get("model")
        if not done and model is not None and model.calls >= calls:
            done.append(True)
            await action()

    env.on_tick = on_tick


async def _park_on_ask_user(env: _Env) -> None:
    """A fresh run that ends on the ask_user interrupt and parks, as ``_execute_workflow`` orders it."""
    task = env.task()
    task._update_session_status = AsyncMock()
    async with task._acquire_session_run_lock():
        agent, _model = await _agent_for(env, task, [ASK])
        assert await task._execute_agent_tasks(agent, env.version) is True
        await task._handle_task_completion(env.version)
    assert task._waiting_for_input is True
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_WAITING
    env.finished.clear()


async def _assert_stopped_once(env: _Env) -> None:
    events = await env.events()
    assert [event["type"] for event in events if event["type"] in TERMINAL_TYPES] == ["run_stopped"]
    assert events[-1]["type"] == "run_stopped"
    assert env.finished == [(CHAT, SVID)]
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_IDLE
    assert env.state.session.status == SessionVersionStatusEnum.TERMINATED
    assert env.state.types()[-1] == "task_terminated"
    assert not await env.redis.exists(f"{task_exec.LINSIGHT_RUN_LOCK_KEY_PREFIX}{SVID}")


async def test_stop_cancels_a_resumed_run(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """The user answered the clarification, the run is on the resume path, then the user stops it."""
    env = _Env(monkeypatch, tmp_path)
    await _park_on_ask_user(env)

    task = env.task()
    task.TERMINATION_RACE_INTERVAL = 0.01
    task._unified_resume = True
    task._unified_answer = "2024"
    holder: dict[str, Any] = {}
    _once_in_flight(env, holder, 1, lambda: env.lease.request_stop(SVID, CHAT))
    async with task._acquire_session_run_lock():
        agent, model = await _agent_for(env, task, ["hold"])
        holder["model"] = model
        # What _resume_workflow does after building the agent.
        await asyncio.wait_for(task._drive_resume(agent, env.version, "2024"), DRIVE_TIMEOUT)
        await task._handle_task_completion(env.version)

    # The model call that was in flight was cancelled; no further call was made.
    assert model.calls == 1
    assert "ask_user_answered" in [event["type"] for event in await env.events()]
    await _assert_stopped_once(env)


async def test_stop_cancels_a_continued_run(monkeypatch: pytest.MonkeyPatch, tmp_path):
    env = _Env(monkeypatch, tmp_path)
    dispatch = await env._build_dispatch()
    queued: dict[str, Any] = {}

    async def stop() -> None:
        # Sent while the model call is in flight: the run never reads it.
        result = await dispatch.submit(
            CHAT, {"text": "顺便加一节风险", "task_mode": True, "user_id": 1, "tenant_id": TENANT}
        )
        queued["message_id"] = result.message_id
        await env.lease.request_stop(SVID, CHAT)

    task = env.task()
    task.TERMINATION_RACE_INTERVAL = 0.01
    holder: dict[str, Any] = {}
    _once_in_flight(env, holder, 2, stop)
    async with task._acquire_session_run_lock():
        agent, model = await _agent_for(env, task, [_call("write_todos", {"todos": TODOS}, "c1"), "hold"])
        holder["model"] = model
        # What _continue_workflow does after building the agent.
        await asyncio.wait_for(task._drive_continue(agent, env.version, "继续写第二章"), DRIVE_TIMEOUT)
        await task._handle_task_completion(env.version)

    assert model.calls == 2
    await _assert_stopped_once(env)
    # Same terminal handling as the fresh path: the unread message goes back, no relay run.
    stopped = (await env.events())[-1]
    assert [m["message_id"] for m in stopped["data"]["unread_messages"]] == [queued["message_id"]]
    assert env.relays == []
    assert await env.redis.llen(inbox_key(CHAT)) == 0


async def test_continued_run_that_lost_its_lease_is_cancelled_and_leaves_the_new_holder_alone(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    env = _Env(monkeypatch, tmp_path)
    dispatch = await env._build_dispatch()
    lock_key = f"{task_exec.LINSIGHT_RUN_LOCK_KEY_PREFIX}{SVID}"

    async def taken_over() -> None:
        # Run B holds the conversation now, drives the same record, and has an unread message.
        await env.redis.hset(run_lease.state_key(CHAT), mapping={"run_id": "run-B"})
        await env.redis.set(lock_key, "run-B")
        result = await dispatch.submit(
            CHAT, {"text": "给 B 的插话", "task_mode": True, "user_id": 1, "tenant_id": TENANT}
        )
        assert result.disposition == "queued"

    task = env.task()
    task.TERMINATION_RACE_INTERVAL = 0.01
    task._handle_task_failure = AsyncMock()
    holder: dict[str, Any] = {}
    _once_in_flight(env, holder, 1, taken_over)
    async with task._acquire_session_run_lock():
        agent, model = await _agent_for(env, task, ["hold"])
        holder["model"] = model
        run = task._unified
        await asyncio.wait_for(task._drive_continue(agent, env.version, "继续"), DRIVE_TIMEOUT)
        await task._handle_task_completion(env.version)

    assert run.lease_lost is True and model.calls == 1
    # Not a user stop: the record is failed, and nothing is written for the client of run B.
    task._handle_task_failure.assert_awaited_once_with(env.version, task_exec.EXECUTOR_GONE_MESSAGE)
    assert not [event for event in await env.events() if event["type"] in TERMINAL_TYPES]
    assert env.state.types().count("task_terminated") == 0
    # Run B keeps the conversation, its inbox and its driver lock.
    state = await env.lease.get_state(CHAT)
    assert state.status == run_lease.STATUS_RUNNING and state.run_id == "run-B"
    assert await env.redis.llen(inbox_key(CHAT)) == 1
    assert await env.redis.get(lock_key) == b"run-B"
    assert env.relays == [] and env.waiting == []


async def test_stopped_run_keeps_its_lease_until_it_has_closed(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """The watcher keeps renewing after the stop request: no second run starts beside a run that is still closing."""
    env = _Env(monkeypatch, tmp_path)
    renewals: list[float] = []
    real_renew = RunLeaseService.renew

    async def counting_renew(self, conversation_id: str, run_id: str) -> bool:
        renewals.append(env.clock.now)
        return await real_renew(self, conversation_id, run_id)

    monkeypatch.setattr(RunLeaseService, "renew", counting_renew)
    task = env.task()
    async with task._acquire_session_run_lock():
        await env.lease.request_stop(SVID, CHAT)
        for _ in range(400):
            if task._is_terminated:
                break
            await asyncio.sleep(0.005)
        assert task._is_terminated and task._unified.stop_requested
        stopped_at = env.clock.now
        # The run takes 45 more (fake) seconds to close: longer than the 30 s lease.
        for _ in range(2000):
            if env.clock.now >= stopped_at + 45:
                break
            await asyncio.sleep(0.005)
        assert env.clock.now >= stopped_at + 45, "the watcher ended with the stop request"
        assert [at for at in renewals if at > stopped_at]
        assert await env.lease.is_lease_valid(CHAT)
        state = await env.lease.get_state(CHAT)
        assert state.status == run_lease.STATUS_RUNNING and state.run_id == SVID

    await _assert_stopped_once_without_record(env)


async def _assert_stopped_once_without_record(env: _Env) -> None:
    events = await env.events()
    assert [event["type"] for event in events if event["type"] in TERMINAL_TYPES] == ["run_stopped"]
    assert env.finished == [(CHAT, SVID)]
    assert (await env.lease.get_state(CHAT)).status == run_lease.STATUS_IDLE
