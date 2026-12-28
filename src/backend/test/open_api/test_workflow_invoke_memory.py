"""POST /api/v2/workflow/invoke registers a memory session only for platform users.

Spec: features/v3.2.0-beta2/024-workflow-api-memory/spec.md (AC-01 to AC-04, AC-07).
"""

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlmodel import select

from bisheng.memory.domain.models.memory_session_cursor import MemorySessionCursor
from bisheng.memory.domain.services.gate import MemoryGate
from bisheng.open_api.domain.context import (
    OpenApiExecutionSnapshot,
    reset_current_open_api_principal,
    set_current_open_api_principal,
)
from bisheng.open_endpoints.api.endpoints import workflow as endpoint
from bisheng.open_endpoints.domain.schemas.workflow import OpenWorkflowInvokeRequest
from bisheng.workflow.common.workflow import WorkflowStatus
from test.open_api.test_dependencies import natural_person_principal, service_account_principal
from test.workflow.memory_fixtures import memory_db, memory_runtime_config  # noqa: F401  (fixtures)

WORKFLOW_ID = uuid.UUID(int=1)
CHAT_ID = "c" * 32
SERVICE = "bisheng.workflow.domain.services.published_workflow_service"
DELEGATED_USER = 55


def pat():
    return natural_person_principal()


def delegated():
    """What resolve_request_identity returns for X-On-Behalf-Of."""
    return service_account_principal().model_copy(
        update={
            "mode": "D",
            "authorization_subject_type": "user",
            "authorization_subject_id": DELEGATED_USER,
            "effective_user_id": DELEGATED_USER,
            "resource_owner_user_id": DELEGATED_USER,
            "on_behalf_of_user_id": DELEGATED_USER,
        }
    )


def service_account():
    return service_account_principal()


def end_user():
    return service_account_principal().model_copy(update={"end_user_id": "crm-1"})


def hosted_app():
    return service_account_principal().model_copy(update={"actor_kind": "hosted_app", "effective_user_id": 12})


def _rows(memory_db):
    with memory_db.session() as s:
        return list(s.exec(select(MemorySessionCursor)).all())


@pytest.fixture
def invoke(monkeypatch, memory_db):
    """Call the real endpoint and service; Redis, Celery and session storage are doubles."""
    registered_at_dispatch = []

    def _dispatch(*args, **kwargs):
        registered_at_dispatch.append(len(_rows(memory_db)))

    execute, resume = MagicMock(), MagicMock()
    execute.apply_async.side_effect = _dispatch
    resume.apply_async.side_effect = _dispatch
    callback = MagicMock()
    callback.async_set_user_input = AsyncMock()
    callback.async_set_workflow_status = AsyncMock()
    callback.async_get_workflow_status = AsyncMock(return_value=None)

    async def _no_events():
        return
        yield

    callback.get_response_until_break = _no_events
    workflow = SimpleNamespace(id=WORKFLOW_ID.hex, name="wf", data={})
    monkeypatch.setattr(f"{SERVICE}.PublishedWorkflowService.get_workflow", AsyncMock(return_value=workflow))
    monkeypatch.setattr(f"{SERVICE}.ChatSessionService.get_subject_session_if_exists", AsyncMock(return_value=None))
    monkeypatch.setattr(f"{SERVICE}.ChatSessionService.create_subject_session", AsyncMock())
    monkeypatch.setattr(f"{SERVICE}.workflow_stateful_worker", SimpleNamespace(find_task_node=AsyncMock()))
    monkeypatch.setattr(f"{SERVICE}.RedisCallback", lambda *a, **kw: callback)
    monkeypatch.setattr(f"{SERVICE}.prepare_saved", AsyncMock(return_value=SimpleNamespace(graph={})))
    monkeypatch.setattr(
        endpoint.DepartmentFlowService, "ensure_lease", AsyncMock(return_value=(endpoint.SlotOutcome.HELD, None))
    )
    monkeypatch.setattr(f"{SERVICE}.execute_workflow", execute)
    monkeypatch.setattr(f"{SERVICE}.continue_workflow", resume)
    monkeypatch.setattr(endpoint, "require_business_action", AsyncMock())
    monkeypatch.setattr(endpoint, "telemetry_service", SimpleNamespace(log_event=AsyncMock()))

    async def _invoke(principal, status=None, **body):
        callback.get_workflow_status.return_value = status
        user_id = principal.effective_user_id or principal.resource_owner_user_id
        monkeypatch.setattr(
            endpoint, "get_open_api_operator", lambda: SimpleNamespace(user_id=user_id, tenant_id=principal.tenant_id)
        )
        token = set_current_open_api_principal(principal)
        try:
            return await endpoint.invoke_workflow(
                OpenWorkflowInvokeRequest(workflow_id=WORKFLOW_ID, stream=False, **body)
            )
        finally:
            reset_current_open_api_principal(token)

    return SimpleNamespace(call=_invoke, execute=execute, resume=resume, registered_at_dispatch=registered_at_dispatch)


@pytest.mark.parametrize(("principal", "user_id"), [(pat, 12), (delegated, DELEGATED_USER)])
async def test_platform_user_call_registers_before_dispatch(memory_db, invoke, principal, user_id):
    """AC-01, AC-02, AC-04."""
    await invoke.call(principal())
    (row,) = _rows(memory_db)
    assert (row.user_id, row.eligible) == (user_id, True)
    assert invoke.execute.apply_async.call_args.args[0][2] == row.chat_id
    assert invoke.registered_at_dispatch == [1]


async def test_resumed_call_registers_a_session_opened_before_the_upgrade(memory_db, invoke):
    """Registration runs on every call, so older API sessions join at their next call."""
    await invoke.call(
        pat(),
        status={"status": WorkflowStatus.INPUT.value},
        session_id=f"{CHAT_ID}_async_task_id",
        input={"input_1": {"user_input": "hi"}},
        message_id=5,
    )
    assert [r.chat_id for r in _rows(memory_db)] == [CHAT_ID]
    assert invoke.resume.apply_async.call_count == 1 and invoke.registered_at_dispatch == [1]


@pytest.mark.parametrize("principal", [service_account, end_user, hosted_app])
async def test_call_without_a_platform_user_runs_without_registration(memory_db, invoke, principal):
    """AC-03."""
    await invoke.call(principal())
    assert _rows(memory_db) == []
    assert invoke.execute.apply_async.call_count == 1


async def test_registration_failure_does_not_stop_the_run(invoke, monkeypatch):
    """AC-07."""
    opened = AsyncMock(side_effect=RuntimeError("db down"))
    monkeypatch.setattr(MemoryGate, "open", opened)
    await invoke.call(pat())
    opened.assert_awaited_once()
    assert invoke.execute.apply_async.call_count == 1


def test_guest_link_snapshot_is_not_a_platform_user():
    """AC-03: a guest-link snapshot names the link's default operator, not the visitor."""
    snapshot = OpenApiExecutionSnapshot.from_principal(pat(), trace_id="t")
    assert snapshot.acts_as_platform_user is True
    assert snapshot.model_copy(update={"channel": "public_v3"}).acts_as_platform_user is False
