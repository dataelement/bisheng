"""F132 T064: workflow session registration and end of turn.

Covers AC-10, AC-37, AC-42. Only the logged-in workflow WebSocket endpoint hands
the client a registration callback (R2); the client calls it when the message
carries a ``chat_id`` (V8). The Celery task ends a turn every time it yields
(waiting for input, success, failure) (§4.4 "工作流：一轮结束").
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlmodel import select

from bisheng.database.models.message import ChatMessage
from bisheng.database.models.session import MessageSession
from bisheng.memory.domain.models.memory_item import MemoryItem
from bisheng.memory.domain.models.memory_session_cursor import MemorySessionCursor
from bisheng.memory.domain.services.activity import MemoryActivity
from bisheng.memory.domain.services.consolidator import Consolidator
from bisheng.memory.domain.services.metrics import MemoryMetrics
from bisheng.workflow.common.workflow import WorkflowStatus
from test.workflow.memory_fixtures import (  # noqa: F401  (fixtures)
    TENANT_A,
    USER_1,
    details,
    import_worker_tasks,
    index,
    kv,
    make_message,
    memory_db,
    memory_runtime_config,
    register_chat,
    run_tasks_in_flow_tenant,
    seed_online_workflow,
    seed_user,
    service,
    wired,
)

CHAT = "wf-chat-1"


def _login(user_id=USER_1):
    return SimpleNamespace(user_id=user_id, tenant_id=TENANT_A, user_name="u")


def _cursor(memory_db, chat_id=CHAT):
    with memory_db.session() as s:
        return s.get(MemorySessionCursor, chat_id)


def _cursors(memory_db):
    with memory_db.session() as s:
        return list(s.exec(select(MemorySessionCursor)).all())


# ---- registration ------------------------------------------------------------------------


@pytest.fixture
def logged_in_callback(monkeypatch):
    """The registration callback the logged-in workflow WebSocket endpoint hands to dispatch_client."""
    from bisheng.api.v1 import workflow as wf_api

    dispatch = AsyncMock()
    monkeypatch.setattr(wf_api.chat_manager, "dispatch_client", dispatch)
    monkeypatch.setattr(wf_api, "require_business_action", AsyncMock())

    @asynccontextmanager
    async def _scope(identity, _workflow_id, **_kwargs):
        # Tenant binding of the connection is covered by test_browser_scope.
        yield identity

    monkeypatch.setattr(wf_api, "browser_workflow_scope", _scope)
    login = _login()
    return SimpleNamespace(dispatch=dispatch, login=login, endpoint=wf_api.workflow_ws)


async def test_ac10_logged_in_endpoint_passes_a_register_callback(memory_db, logged_in_callback):
    """AC-10: the logged-in workflow endpoint passes memory_register; calling it registers the chat."""
    seed_user(memory_db)
    ws = Mock()
    await logged_in_callback.endpoint(
        workflow_id="wf-1", websocket=ws, chat_id=None, login_user=logged_in_callback.login
    )
    register = logged_in_callback.dispatch.await_args.kwargs["memory_register"]
    assert callable(register)
    await register(CHAT)
    row = _cursor(memory_db)
    assert (row.tenant_id, row.user_id, row.eligible) == (TENANT_A, USER_1, True)


async def test_ac10_guest_workflow_endpoint_passes_no_register_callback(monkeypatch):
    """AC-10: the guest-link workflow endpoint never passes memory_register."""
    from bisheng.public_endpoints.api.endpoints import workflow as public_wf

    dispatch = AsyncMock()
    snapshot = Mock()
    snapshot.model_copy.return_value.model_dump.return_value = {}

    @asynccontextmanager
    async def _execution(*args, **kwargs):
        yield SimpleNamespace(session_subject=object(), snapshot=snapshot, operator=_login(9))

    monkeypatch.setattr(public_wf.chat_manager, "dispatch_client", dispatch)
    monkeypatch.setattr(public_wf, "public_execution", _execution)
    monkeypatch.setattr(public_wf.PublishedWorkflowService, "validate_websocket_session", AsyncMock())
    import uuid

    await public_wf.workflow_ws(workflow_id=uuid.uuid4(), websocket=Mock(), chat_id=CHAT)
    dispatch.assert_awaited_once()
    assert "memory_register" not in dispatch.await_args.kwargs


def _client(monkeypatch, register):
    from bisheng.chat_session.application.chat.clients import workflow_client as wc
    from bisheng.common.chat.types import WorkType

    monkeypatch.setattr(wc.ChatMessageDao, "aget_latest_message_by_chatid", AsyncMock(return_value=None))
    monkeypatch.setattr(wc.AuditLogService, "create_chat_workflow", Mock())
    monkeypatch.setattr(wc, "get_request_ip", Mock(return_value="127.0.0.1"))
    monkeypatch.setattr(wc, "RedisCallback", Mock())
    monkeypatch.setattr(wc.WorkflowClient, "ensure_workflow_available", AsyncMock(return_value=False))
    monkeypatch.setattr(wc, "require_business_action", AsyncMock())
    monkeypatch.setattr(
        wc.ChatSessionService,
        "get_subject_session_if_exists",
        AsyncMock(return_value=SimpleNamespace(flow_id="wf-1")),
    )
    client = wc.WorkflowClient(Mock(), "key", "wf-1", "", USER_1, _login(), WorkType.WORKFLOW, Mock())
    client.memory_register = register
    return client


async def test_ac10_client_registers_when_message_carries_chat_id(monkeypatch):
    """AC-10: the client calls the injected callback with the chat_id from the message."""
    register = AsyncMock()
    client = _client(monkeypatch, register)
    await client.check_status({"flow_id": "wf-1", "chat_id": CHAT}, is_init=True)
    register.assert_awaited_once_with(CHAT)
    await client.check_status({"flow_id": "wf-1", "chat_id": "chat-2"}, is_init=True)
    assert register.await_args.args == ("chat-2",)


async def test_ac10_debug_run_without_chat_id_does_not_register(monkeypatch):
    """AC-10: canvas debug / evaluation (empty chat_id) never registers."""
    register = AsyncMock()
    client = _client(monkeypatch, register)
    await client.check_status({"flow_id": "wf-1", "chat_id": ""}, is_init=True)
    register.assert_not_awaited()


async def test_ac10_client_without_callback_never_registers(memory_db, monkeypatch):
    """AC-10: guest and open connections get no callback, so no registration row appears."""
    client = _client(monkeypatch, None)
    await client.check_status({"flow_id": "wf-1", "chat_id": CHAT}, is_init=True)
    assert _cursors(memory_db) == []


async def test_registration_failure_does_not_break_the_client(monkeypatch):
    """Registration is best effort: a failing callback leaves the workflow run untouched."""
    client = _client(monkeypatch, AsyncMock(side_effect=RuntimeError("db down")))
    flag, unique_id = await client.check_status({"flow_id": "wf-1", "chat_id": CHAT}, is_init=True)
    assert unique_id == f"{CHAT}_async_task_id"


# ---- end of turn in the Celery task ---------------------------------------------------------


class FakeRedisCallback:
    user_input = {"input_1": {"user_input": "继续"}}

    def __init__(self, unique_id, workflow_id, chat_id, user_id, source="platform", tenant_id=None):
        self.unique_id, self.workflow_id, self.chat_id = unique_id, workflow_id, chat_id
        self.workflow = None

    def set_workflow_status(self, status, reason=""):
        pass

    def get_workflow_data(self):
        return {"nodes": [], "edges": []}

    def get_user_input(self):
        return FakeRedisCallback.user_input


class FakeWorkflow:
    """Stands in for Workflow; ``outcome`` drives the status or raises."""

    outcome = WorkflowStatus.SUCCESS.value

    def __init__(self, workflow_id="", *args, chat_id="", memory_enabled=False, tenant_id=None, **kwargs):
        self.workflow_id = workflow_id
        self.tenant_id = tenant_id
        self.graph_engine = SimpleNamespace(graph_state=SimpleNamespace(chat_id=chat_id, memory_enabled=memory_enabled))
        self._status = WorkflowStatus.RUNNING.value

    def run(self, input_data=None):
        if isinstance(FakeWorkflow.outcome, Exception):
            raise FakeWorkflow.outcome
        self._status = FakeWorkflow.outcome
        return self._status, ""

    def status(self):
        return self._status

    def reason(self):
        return ""


@pytest.fixture
def worker(monkeypatch, memory_db):
    tasks = import_worker_tasks()
    monkeypatch.setattr(tasks, "RedisCallback", FakeRedisCallback)
    monkeypatch.setattr(tasks, "Workflow", FakeWorkflow)
    monkeypatch.setattr(
        tasks.FlowDao, "get_flow_by_id", Mock(return_value=SimpleNamespace(name="报销流程", tenant_id=1, user_id=1))
    )
    monkeypatch.setattr(
        type(tasks.settings),
        "get_workflow_conf",
        lambda self: SimpleNamespace(max_steps=10, timeout=10),
        raising=False,
    )
    calls = []
    original = MemoryActivity.end_turn_sync.__func__

    def _spy(cls, chat_id, last_message_id, enabled, now=None):
        calls.append((chat_id, enabled))
        return original(cls, chat_id, last_message_id, enabled, now)

    monkeypatch.setattr(MemoryActivity, "end_turn_sync", classmethod(_spy))
    monkeypatch.setattr(tasks, "_global_workflow", {})
    run_tasks_in_flow_tenant(monkeypatch, tasks)
    FakeWorkflow.outcome = WorkflowStatus.SUCCESS.value
    return SimpleNamespace(tasks=tasks, calls=calls)


def _seed_session(memory_db, messages=2, switch=True):
    seed_online_workflow(memory_db, "wf-1", switch=switch)
    register_chat(memory_db, CHAT)
    with memory_db.session() as s:
        s.add(MessageSession(chat_id=CHAT, flow_id="wf-1", flow_type=10, user_id=USER_1, name="c"))
        ids = []
        for i in range(messages):
            m = make_message(CHAT, USER_1, f"第{i}条", category="question" if i % 2 == 0 else "output_msg")
            s.add(m)
            s.flush()
            ids.append(m.id)
        s.commit()
    return ids


@pytest.mark.parametrize(
    "outcome",
    [WorkflowStatus.SUCCESS.value, WorkflowStatus.FAILED.value, WorkflowStatus.INPUT.value, RuntimeError("boom")],
)
async def test_ac37_each_yield_marks_activity_once(memory_db, worker, outcome):
    """AC-37: success, failure, waiting for input and an exception each end the turn exactly once."""
    ids = _seed_session(memory_db)
    FakeWorkflow.outcome = outcome
    await asyncio.to_thread(worker.tasks._execute_workflow, "u-1", "wf-1", CHAT, USER_1)
    assert worker.calls == [(CHAT, True)]
    row = _cursor(memory_db)
    assert row.state == "pending" and row.last_message_id == ids[-1] and row.last_activity_at is not None


async def test_ac37_continue_after_input_marks_activity_again(memory_db, worker):
    """AC-37: a run that stopped for input and is resumed ends a turn again at the next yield."""
    _seed_session(memory_db)
    FakeWorkflow.outcome = WorkflowStatus.INPUT.value
    await asyncio.to_thread(worker.tasks._execute_workflow, "u-1", "wf-1", CHAT, USER_1)
    FakeWorkflow.outcome = WorkflowStatus.SUCCESS.value
    await asyncio.to_thread(worker.tasks._continue_workflow, "u-1", "wf-1", CHAT, USER_1)
    assert worker.calls == [(CHAT, True), (CHAT, True)]


async def test_ac39_continue_with_lost_run_object_leaves_the_session_alone(memory_db, worker):
    """AC-39 / AC-45: the resumed run object is gone, so its switch is unknown; the session is
    left as it is, and earlier enabled turns that are still pending get consolidated later."""
    _seed_session(memory_db)
    before = _cursor(memory_db)
    await asyncio.to_thread(worker.tasks._continue_workflow, "gone", "wf-1", CHAT, USER_1)
    assert worker.calls == []
    after = _cursor(memory_db)
    assert (after.watermark_message_id, after.state) == (before.watermark_message_id, before.state)


async def test_memory_off_advances_the_watermark(memory_db, worker):
    """AC-41 / decision 7: memory not enabled for the run (switch off) -> watermark moves past it."""
    ids = _seed_session(memory_db, switch=False)
    await asyncio.to_thread(worker.tasks._execute_workflow, "u-1", "wf-1", CHAT, USER_1)
    assert worker.calls == [(CHAT, False)]
    row = _cursor(memory_db)
    assert row.watermark_message_id == ids[-1] and row.state != "pending"


async def test_ac10_runs_without_chat_id_do_not_touch_memory(memory_db, worker):
    """AC-10: evaluation / debug runs (empty chat_id) never end a memory turn."""
    await asyncio.to_thread(worker.tasks._execute_workflow, "u-1", "wf-1", "", USER_1)
    assert worker.calls == [] and _cursors(memory_db) == []


async def test_end_turn_failure_does_not_change_the_run(memory_db, worker, monkeypatch):
    """Ending the memory turn is best effort and never fails the workflow task."""
    _seed_session(memory_db)
    monkeypatch.setattr(MemoryActivity, "end_turn_sync", classmethod(Mock(side_effect=RuntimeError("db"))))
    await asyncio.to_thread(worker.tasks._execute_workflow, "u-1", "wf-1", CHAT, USER_1)


class FakeContent:
    def __init__(self):
        self.calls = []

    async def __call__(self, ctx, cursor, end_id):
        self.calls.append((cursor.chat_id, ctx.scene, ctx.app_id))
        return [{"op": "add", "content": "用户的成本中心是 C-100", "type": "fact"}]


async def test_ac42_workflow_session_is_consolidated_after_quiet_period(memory_db, worker, service, kv):
    """AC-37, AC-42: after a workflow turn and the quiet period, the session is consolidated into items."""
    _seed_session(memory_db)
    await asyncio.to_thread(worker.tasks._execute_workflow, "u-1", "wf-1", CHAT, USER_1)
    content = FakeContent()
    consolidator = Consolidator(service=service, kv=kv, metrics=MemoryMetrics(kv), content_fn=content)
    await consolidator.consolidate_user(TENANT_A, USER_1, now=datetime.now() + timedelta(days=1))
    assert content.calls == [(CHAT, "workflow", "wf-1")]
    with memory_db.session() as s:
        items = list(s.exec(select(MemoryItem)).all())
        assert len(s.exec(select(ChatMessage)).all()) == 2
    assert [(i.content, i.source_scene, i.source_app_name) for i in items] == [
        ("用户的成本中心是 C-100", "workflow", "报销流程")
    ]
    assert _cursor(memory_db).state == "idle"


# ---- open API runs (features/v3.2.0-beta2/024-workflow-api-memory) ---------------------------------


def _snapshot(channel="open_api_v2", actor_kind="natural_person", effective_user_id=USER_1):
    from bisheng.open_api.domain.context import OpenApiExecutionSnapshot

    is_user = effective_user_id is not None
    return OpenApiExecutionSnapshot(
        tenant_id=TENANT_A,
        actor_kind=actor_kind,
        actor_id=7,
        authorization_subject_type="user" if is_user else "service_account",
        authorization_subject_id=effective_user_id or 7,
        resource_owner_user_id=USER_1,
        effective_user_id=effective_user_id,
        mode="D" if actor_kind == "service_account" and is_user else "S",
        credential_id=1,
        trace_id="t",
        channel=channel,
    )


NOT_A_PLATFORM_USER = [
    None,
    {"actor_kind": "service_account", "effective_user_id": None},
    {"channel": "public_v3"},
    {"actor_kind": "hosted_app"},
]


@pytest.mark.parametrize("actor_kind", ["natural_person", "service_account"])
async def test_api_run_for_a_platform_user_ends_turns_and_is_consolidated(memory_db, worker, service, kv, actor_kind):
    """API AC-01, AC-02, AC-05: execute and resume each end one turn; the session is then consolidated."""
    _seed_session(memory_db)
    snapshot = _snapshot(actor_kind=actor_kind)
    FakeWorkflow.outcome = WorkflowStatus.INPUT.value
    await asyncio.to_thread(
        worker.tasks._execute_workflow, "u-1", "wf-1", CHAT, USER_1, "api", False, snapshot=snapshot
    )
    FakeWorkflow.outcome = WorkflowStatus.SUCCESS.value
    await asyncio.to_thread(worker.tasks._continue_workflow, "u-1", "wf-1", CHAT, USER_1, "api", snapshot=snapshot)
    assert worker.calls == [(CHAT, True), (CHAT, True)]
    assert _cursor(memory_db).state == "pending"

    consolidator = Consolidator(service=service, kv=kv, metrics=MemoryMetrics(kv), content_fn=FakeContent())
    await consolidator.consolidate_user(TENANT_A, USER_1, now=datetime.now() + timedelta(days=1))
    with memory_db.session() as s:
        assert [i.user_id for i in s.exec(select(MemoryItem)).all()] == [USER_1]


@pytest.mark.parametrize("fields", NOT_A_PLATFORM_USER)
async def test_api_run_without_a_platform_user_never_touches_memory(memory_db, worker, fields):
    """API AC-03: even a chat_id that is already registered stays untouched."""
    _seed_session(memory_db)
    before = _cursor(memory_db)
    snapshot = None if fields is None else _snapshot(**fields)
    await asyncio.to_thread(
        worker.tasks._execute_workflow, "u-1", "wf-1", CHAT, USER_1, "api", False, snapshot=snapshot
    )
    assert worker.calls == []
    after = _cursor(memory_db)
    assert (after.state, after.watermark_message_id) == (before.state, before.watermark_message_id)


async def test_api_run_follows_the_online_workflow_switch(memory_db, worker):
    """API AC-06: the switch of the online version is off, so the turn is skipped for good."""
    ids = _seed_session(memory_db, switch=False)
    await asyncio.to_thread(
        worker.tasks._execute_workflow, "u-1", "wf-1", CHAT, USER_1, "api", False, snapshot=_snapshot()
    )
    assert worker.calls == [(CHAT, False)]
    assert _cursor(memory_db).watermark_message_id == ids[-1]


async def _retrieved_by_api_run(memory_db, worker, monkeypatch, service, user_id, snapshot):
    """Run the real engine with a retriever node through the real Celery task body."""
    from bisheng.memory.domain.ports import MemoryContext
    from bisheng.workflow.callback.base_callback import BaseCallback
    from bisheng.workflow.graph.workflow import Workflow
    from bisheng.workflow.nodes.start import start
    from test.workflow.memory_fixtures import USER_2, graph, retriever_node

    seed_online_workflow(memory_db, "wf-1", switch=True)
    register_chat(memory_db, CHAT, user_id=user_id)
    for owner, text in ((USER_1, "用户喜欢川菜"), (USER_2, "用户喜欢川菜火锅")):
        seed_user(memory_db, owner)
        ctx = MemoryContext(tenant_id=TENANT_A, user_id=owner, timezone="Asia/Shanghai", scene="daily", chat_id="x")
        await service.add_manual(ctx, text, "preference", None)

    # The start node looks up the runner's profile; it is unrelated to memory.
    monkeypatch.setattr(start.UserDao, "get_user", Mock(return_value=None))
    monkeypatch.setattr(start.UserGroupDao, "get_user_group", Mock(return_value=[]))
    monkeypatch.setattr(start.UserRoleDao, "get_user_roles", Mock(return_value=[]))
    monkeypatch.setattr(start.UserDepartmentDao, "get_user_primary_department", Mock(return_value=None))

    class EngineCallback(BaseCallback, FakeRedisCallback):
        def __init__(self, *args, **kwargs):
            FakeRedisCallback.__init__(self, *args, **kwargs)

        def get_workflow_data(self):
            return graph(retriever_node("mr_1", query="川菜"), memory_enabled=True)

    runs = []

    def _workflow(*args, **kwargs):
        runs.append(Workflow(*args, **kwargs))
        return runs[-1]

    monkeypatch.setattr(worker.tasks, "RedisCallback", EngineCallback)
    monkeypatch.setattr(worker.tasks, "Workflow", _workflow)
    await asyncio.to_thread(
        worker.tasks._execute_workflow, "u-1", "wf-1", CHAT, user_id, "api", False, snapshot=snapshot
    )
    engine = runs[0].graph_engine
    assert engine.status == "SUCCESS", engine.reason
    return [i["text"].split("］", 1)[1] for i in engine.graph_state.get_variable("mr_1", "retrieved_memory")]


async def test_api_run_reads_only_the_callers_memory(memory_db, worker, monkeypatch, wired):
    """API AC-01: the retriever node returns the caller's items and nobody else's."""
    got = await _retrieved_by_api_run(memory_db, worker, monkeypatch, wired.service, USER_1, _snapshot())
    assert got == ["用户喜欢川菜"]


async def test_api_run_of_a_service_account_reads_nothing(memory_db, worker, monkeypatch, wired):
    """API AC-03: the retriever node outputs an empty list and the run succeeds."""
    snapshot = _snapshot(actor_kind="service_account", effective_user_id=None)
    assert await _retrieved_by_api_run(memory_db, worker, monkeypatch, wired.service, USER_1, snapshot) == []


@pytest.mark.parametrize(
    ("task", "runner"), [("execute_workflow", "_execute_workflow"), ("continue_workflow", "_continue_workflow")]
)
def test_task_hands_the_restored_snapshot_to_the_runner(monkeypatch, task, runner):
    """The identity decision uses the validated snapshot, not the raw message payload."""
    tasks = import_worker_tasks()
    restored = _snapshot()

    from contextlib import contextmanager, nullcontext

    @contextmanager
    def _restore(data):
        yield restored

    called = Mock()
    monkeypatch.setattr(tasks, "restore_execution_context", _restore)
    monkeypatch.setattr(tasks, "_authorize_workflow_use", Mock())
    monkeypatch.setattr(tasks, "_log_workflow_telemetry", Mock())
    monkeypatch.setattr(tasks, runner, called)
    # The tenant check itself is covered by test_workflow_tasks.
    monkeypatch.setattr(tasks, "durable_workload_scope", lambda *_: nullcontext(TENANT_A))
    monkeypatch.setattr(tasks, "get_current_tenant_id", lambda: TENANT_A)
    getattr(tasks, task).run("u-1", "wf-1", CHAT, USER_1, "api", {})
    assert called.call_args.kwargs["snapshot"] is restored
