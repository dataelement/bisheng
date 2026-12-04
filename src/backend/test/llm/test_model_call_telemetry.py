"""AC-03/18/40: actual accounting IDs reach existing model-invoke telemetry."""

import asyncio
from datetime import UTC, datetime
from time import monotonic
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

from bisheng.dsh.domain.schemas.contracts import DshTokenUsage
from bisheng.dsh.domain.services import chat_credits
from bisheng.llm.domain import utils


@pytest.fixture
def telemetry(monkeypatch):
    records, admissions = [], []

    async def start(model, **kwargs):
        event = SimpleNamespace(request_id=str(uuid4()))
        admissions.append(event.request_id)
        return None, event, SimpleNamespace(usage=DshTokenUsage(), provider_request_id=None)

    monkeypatch.setattr(chat_credits, "governed", lambda model: model.app_type == "daily_chat")
    monkeypatch.setattr(chat_credits, "start", start)
    monkeypatch.setattr(chat_credits, "finish", AsyncMock())
    monkeypatch.setattr(utils, "refresh_provider_daily_limit", lambda model: None)
    monkeypatch.setattr(utils, "refresh_provider_daily_limit_async", AsyncMock())
    monkeypatch.setattr(utils, "sync_bisheng_model_limit_check", lambda model: None)
    monkeypatch.setattr(utils, "bisheng_model_limit_check", AsyncMock())
    monkeypatch.setattr(utils.telemetry_service, "log_event_sync", lambda **kwargs: records.append(kwargs))
    monkeypatch.setattr(utils, "emit_metric", lambda *args, **kwargs: None)
    model = SimpleNamespace(
        app_type="daily_chat",
        app_id="e2e-model-name-app",
        app_name="test",
        user_id=42,
        model_id=8,
        model_name="call-time-name",
        model_info=SimpleNamespace(model_type="llm"),
        server_info=SimpleNamespace(id=3, name="provider"),
        sync_update_model_status=lambda *args: None,
        update_model_status=AsyncMock(),
    )
    return model, records, admissions


def response():
    return ChatResult(generations=[ChatGeneration(message=AIMessage(content="ok"))])


def chunk():
    return ChatGenerationChunk(message=AIMessageChunk(content="ok"))


@pytest.mark.parametrize("stream", [False, True])
def test_sync_call_keeps_request_identity_and_drops_private_keyword(telemetry, stream):
    model, records, admissions = telemetry
    if stream:

        @utils.wrapper_bisheng_model_generator
        @chat_credits.account_sync_stream
        def invoke(model, **kwargs):
            assert kwargs == {}
            yield chunk()

        list(invoke(model))
    else:

        @utils.wrapper_bisheng_model_limit_check
        @chat_credits.account_sync
        def invoke(model, **kwargs):
            assert kwargs == {}
            return response()

        invoke(model)
    assert len(records) == len(admissions) == 1
    assert records[0]["event_data"].request_id == admissions[0]
    assert records[0]["event_data"].model_name == "call-time-name"


@pytest.mark.parametrize("stream", [False, True])
async def test_async_calls_on_shared_model_do_not_share_request_identity(telemetry, stream):
    model, records, admissions = telemetry
    if stream:

        @utils.wrapper_bisheng_model_generator_async
        @chat_credits.account_async_stream
        async def invoke(model, **kwargs):
            assert kwargs == {}
            yield chunk()
            await asyncio.sleep(0)
            yield chunk()

        async def call():
            return [item async for item in invoke(model)]
    else:

        @utils.wrapper_bisheng_model_limit_check_async
        @chat_credits.account_async
        async def invoke(model, **kwargs):
            assert kwargs == {}
            await asyncio.sleep(0)
            return response()

        async def call():
            return await invoke(model)

    token = utils.trace_id_var.set("parent-graph-trace")
    try:
        await asyncio.gather(*(call() for _ in range(8)))
    finally:
        utils.trace_id_var.reset(token)
    assert len(records) == len(admissions) == 8
    assert {record["event_data"].request_id for record in records} == set(admissions)
    assert {record["trace_id"] for record in records} == {"parent-graph-trace"}


async def test_desktop_uses_existing_server_request_trace(telemetry):
    model, records, admissions = telemetry
    model.app_type = "dsh_desktop"

    @utils.wrapper_bisheng_model_limit_check_async
    @chat_credits.account_async
    async def invoke(model, **kwargs):
        assert kwargs == {}
        return response()

    token = utils.trace_id_var.set("server-request")
    try:
        await invoke(model)
    finally:
        utils.trace_id_var.reset(token)
    assert admissions == []
    assert records[0]["event_data"].request_id == "server-request"


async def test_failure_retains_the_admitted_id(telemetry):
    model, records, admissions = telemetry

    @utils.wrapper_bisheng_model_limit_check_async
    @chat_credits.account_async
    async def invoke(model):
        raise RuntimeError("synthetic provider failure")

    with pytest.raises(RuntimeError):
        await invoke(model)
    assert records[0]["event_data"].request_id == admissions[0]


def test_unmetered_model_does_not_treat_parent_trace_as_a_call_id(telemetry):
    model, records, admissions = telemetry
    model.app_type = "workflow"

    @utils.wrapper_bisheng_model_limit_check
    @chat_credits.account_sync
    def invoke(model, **kwargs):
        assert kwargs == {}
        return response()

    token = utils.trace_id_var.set("parent-graph-trace")
    try:
        invoke(model)
    finally:
        utils.trace_id_var.reset(token)
    assert admissions == [] and records[0]["event_data"].request_id is None


@pytest.mark.parametrize("status", ["SUCCEEDED", "FAILED", "CANCELLED"])
def test_native_responses_records_same_metadata_once(telemetry, status):
    from bisheng.dsh.infrastructure.telemetry import record_native_model_invoke

    _, records, _ = telemetry
    event = SimpleNamespace(
        request_id="native-request",
        trace_id="native-request",
        tenant_id=6,
        user_id=42,
        model_id=8,
        started_at=datetime(2026, 11, 30, tzinfo=UTC),
    )
    execution = SimpleNamespace(
        model_telemetry={
            "model_name": "native-name-at-call",
            "model_type": "llm",
            "model_server_id": 3,
            "model_server_name": "provider",
            "start_time": int(datetime(2026, 11, 30, tzinfo=UTC).timestamp()),
            "clock": monotonic(),
        },
        request=SimpleNamespace(stream=True),
        usage=DshTokenUsage(input_tokens=100, output_tokens=20, total_tokens=120),
    )
    record_native_model_invoke(event, execution, status)
    record_native_model_invoke(event, execution, status)
    assert len(records) == 1
    assert records[0]["tenant_id"] == 6
    data = records[0]["event_data"]
    assert (data.request_id, data.model_name, data.total_token) == ("native-request", "native-name-at-call", 120)
