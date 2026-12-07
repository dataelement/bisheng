"""AC-03, AC-05, AC-07, AC-21: best-effort context and indexed identity."""

import importlib
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from bisheng.common.constants.enums.telemetry import BaseTelemetryTypeEnum
from bisheng.common.errcode.telemetry import UsageScopeDeniedError
from bisheng.common.schemas.telemetry.base_telemetry_schema import UserContext
from bisheng.common.schemas.telemetry.client_usage import UserSubmissionEventData
from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    current_tenant_id,
    get_current_tenant_id,
    set_current_tenant_id,
    tenant_execution_scope,
)

for name in (
    "bisheng.common.services.telemetry.telemetry_service",
    "bisheng.common.services.telemetry",
    "bisheng.common.services",
):
    if isinstance(sys.modules.get(name), MagicMock):
        sys.modules.pop(name)
ts = importlib.import_module("bisheng.common.services.telemetry.telemetry_service")
Service = ts.BaseTelemetryService


def service():
    value = Service()
    value._es_client_sync = MagicMock()
    value._index_initialized = True
    return value


@pytest.fixture(autouse=True)
def reset_provider():
    Service.configure_context_provider(None)
    yield
    Service.configure_context_provider(None)


def test_sync_propagates_captured_tenant_without_leaking_thread_mutation():
    observed = []

    class Provider:
        def load_sync(self, tenant_id, user_id):
            observed.append((tenant_id, current_tenant_id.get()))
            set_current_tenant_id(999)
            return UserContext(tenant_id=tenant_id, user_id=user_id, user_name="test")

    Service.configure_context_provider(Provider())
    value = service()
    pending = []
    submit = value.thread_pool.submit

    def capture(*args, **kwargs):
        future = submit(*args, **kwargs)
        pending.append(future)
        return future

    value.thread_pool.submit = capture
    with tenant_execution_scope(7):
        assert value.log_event_sync(42, BaseTelemetryTypeEnum.USER_LOGIN, "test")
        pending[0].result(timeout=5)
        assert current_tenant_id.get() == 7
    assert observed == [(7, 7)]
    document = value._es_client_sync.index.call_args.kwargs["document"]
    assert document["user_context"]["tenant_id"] == 7
    value.thread_pool.shutdown()


def test_context_provider_cannot_relabel_a_verified_tenant():
    class Provider:
        def load_sync(self, tenant_id, user_id):
            return UserContext(tenant_id=1, user_id=user_id, user_name="wrong")

    Service.configure_context_provider(Provider())
    with pytest.raises(UsageScopeDeniedError):
        Service._init_user_context_sync(42, tenant_id=6)


def test_explicit_invalid_identity_never_defaults_to_one():
    with pytest.raises(UsageScopeDeniedError):
        Service._init_user_context_sync(42, tenant_id=0)


def test_cross_tenant_job_needs_an_explicit_source_tenant():
    with tenant_execution_scope(1), bypass_tenant_filter():
        with pytest.raises(UsageScopeDeniedError):
            Service._resolve_tenant()
        assert Service._resolve_tenant(6) == 6


def test_user_owned_loader_restores_strict_source_context(monkeypatch):
    from bisheng.core.context.tenant import is_strict_tenant_filter, is_tenant_filter_bypassed
    from bisheng.user.application import telemetry_context as owner

    closed = False

    @contextmanager
    def session():
        nonlocal closed
        yield object()
        closed = True

    class Repository:
        def __init__(self, session):
            pass

        def get_user_with_groups_and_roles_by_user_id_sync(self, user_id):
            assert get_current_tenant_id() == 6
            assert is_strict_tenant_filter() and not is_tenant_filter_bypassed()
            return SimpleNamespace(user_id=user_id, user_name="member", groups=[], roles=[], departments=[])

    monkeypatch.setattr(owner, "get_sync_db_session", session)
    monkeypatch.setattr(owner, "UserRepositoryImpl", Repository)

    def mounted_departments(tenant_id, user_id):
        assert closed, "Do not hold the user session while acquiring another connection"
        assert (tenant_id, user_id) == (6, 42)
        assert get_current_tenant_id() == 6
        return [{"department_id": "10", "department_name": "mounted-root-department"}]

    monkeypatch.setattr(owner, "statistics_member_departments_sync", mounted_departments)
    with tenant_execution_scope(1), bypass_tenant_filter():
        result = owner.UserTelemetryContextProvider().load_sync(6, 42)
        assert get_current_tenant_id() == 1 and is_tenant_filter_bypassed()
    assert result.tenant_id == 6 and result.user_id == 42
    assert result.user_department_infos[0].department_id == 10


def test_mapping_failure_does_not_mark_ready():
    value = service()
    value._index_initialized = False
    value._es_client_sync.indices.exists.return_value = True
    value._es_client_sync.indices.put_mapping.side_effect = RuntimeError("mapping rejected")
    with pytest.raises(RuntimeError):
        value._ensure_index_sync()
    assert not value._index_initialized
    value.thread_pool.shutdown()


@pytest.mark.parametrize(
    "mapping",
    [
        {"dynamic": False, "properties": {"user_context": {}}},
        {"properties": {"user_context": {"dynamic": "false"}}},
    ],
)
def test_logger_checks_legacy_dynamic_before_put_mapping(mapping):
    value = service()
    value._index_initialized = False
    value._es_client_sync.indices.exists.return_value = True
    value._es_client_sync.indices.get_mapping.return_value = SimpleNamespace(body={"events": {"mappings": mapping}})
    with pytest.raises(RuntimeError):
        value._ensure_index_sync()
    value._es_client_sync.indices.put_mapping.assert_not_called()
    assert not value._index_initialized
    value.thread_pool.shutdown()


@pytest.mark.parametrize("first", ["async", "sync"])
async def test_mixed_async_and_sync_writers_initialize_both_clients(monkeypatch, first):
    class Provider:
        def load_sync(self, tenant_id, user_id):
            return UserContext(tenant_id=tenant_id, user_id=user_id, user_name="test")

        async def load(self, tenant_id, user_id):
            return self.load_sync(tenant_id, user_id)

    mapping = {
        "events": {
            "mappings": {
                "properties": {"user_context": {"type": "object", "properties": {"tenant_id": {"type": "long"}}}}
            }
        }
    }
    async_es = SimpleNamespace(
        index=AsyncMock(),
        indices=SimpleNamespace(
            exists=AsyncMock(return_value=True), put_mapping=AsyncMock(), get_mapping=AsyncMock(return_value=mapping)
        ),
    )
    sync_es = MagicMock()
    sync_es.indices.exists.return_value = True
    sync_es.indices.get_mapping.return_value = mapping
    async_factory = AsyncMock(return_value=async_es)
    sync_factory = MagicMock(return_value=sync_es)
    monkeypatch.setattr(ts, "get_statistics_es_connection", async_factory)
    monkeypatch.setattr(ts, "get_statistics_es_connection_sync", sync_factory)
    Service.configure_context_provider(Provider())
    value = Service()
    if first == "async":
        await value._record_event_task(42, BaseTelemetryTypeEnum.USER_LOGIN, None, tenant_id=6)
        value._record_event_task_sync(42, BaseTelemetryTypeEnum.USER_LOGIN, None, tenant_id=6)
    else:
        value._record_event_task_sync(42, BaseTelemetryTypeEnum.USER_LOGIN, None, tenant_id=6)
        await value._record_event_task(42, BaseTelemetryTypeEnum.USER_LOGIN, None, tenant_id=6)
    async_factory.assert_awaited_once()
    sync_factory.assert_called_once()
    async_es.index.assert_awaited_once()
    sync_es.index.assert_called_once()
    value.thread_pool.shutdown()


def test_duplicate_submission_uses_create_with_namespaced_source_event_id():
    class Provider:
        def load_sync(self, tenant_id, user_id):
            return UserContext(tenant_id=tenant_id, user_id=user_id, user_name="test")

    Service.configure_context_provider(Provider())
    value = service()
    event = UserSubmissionEventData(
        submission_id="req-1",
        agent_session_id="a",
        accepted_at_ms=1000,
        query_text="本次输入",
        has_attachment=False,
    )
    key = event.storage_id(6, 42)
    for _ in range(2):
        value._record_event_task_sync(
            42, event.event_name, "test", event, tenant_id=6, event_id=key, occurred_at_ms=1000
        )
    calls = value._es_client_sync.create.call_args_list
    assert len(calls) == 2
    assert all(c.kwargs["id"] == key and c.kwargs["document"]["event_id"] == key for c in calls)
    assert calls[0].kwargs["document"]["timestamp"] == 1
    payload = calls[0].kwargs["document"]["event_data"]
    assert payload["dsh_user_submission_submission_id"] == "req-1"
    assert payload["dsh_user_submission_accepted_at_ms"] == 1000
    assert payload["dsh_user_submission_event_name"] == "dsh_user_submission"
    assert payload["dsh_user_submission_query_text"] == "本次输入"
    assert payload["dsh_user_submission_has_attachment"] is False
    value.thread_pool.shutdown()
