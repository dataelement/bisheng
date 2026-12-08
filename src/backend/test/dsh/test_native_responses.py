"""Native protocol retains typed output through actual SDK HTTP construction and governance."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from openai import AsyncOpenAI
from pydantic import ValidationError

from bisheng.common.errcode.dsh import DshUnsupportedParameterError
from bisheng.dsh.domain.schemas.chat import ChatCapabilities
from bisheng.dsh.domain.schemas.conversation import ConversationHint
from bisheng.dsh.domain.schemas.reasoning import reasoning_declaration
from bisheng.dsh.domain.schemas.responses import DshResponsesRequest
from test.dsh.test_enterprise_protocol import DECLARATION
from test.dsh.test_model_service import principal, service_setup  # noqa: F401
from test.dsh.test_models_api import app_setup  # noqa: F401


def body(**changes):
    return {"model": "bisheng:42", "input": [{"role": "user", "content": "hi"}], **changes}


def result(status="completed", usage=True):
    return {
        "id": "resp_test",
        "object": "response",
        "created_at": 1,
        "status": status,
        "model": "supplier-model",
        "output": [
            {"id": "rs_test", "type": "reasoning", "summary": [], "encrypted_content": "opaque-encrypted-content"},
            {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "ok", "annotations": []}],
            },
        ],
        "usage": {
            "input_tokens": 10,
            "output_tokens": 2,
            "total_tokens": 12,
            "input_tokens_details": {"cached_tokens": 8},
            "output_tokens_details": {"reasoning_tokens": 1},
        }
        if usage
        else None,
    }


@pytest.mark.parametrize(
    "extra",
    [
        {"store": True},
        {"previous_response_id": "resp_other"},
        {"conversation": "foreign"},
        {"background": True},
        {"tools": [{"type": "web_search"}]},
        {"input": [{"type": "item_reference", "id": "remote"}]},
    ],
)
def test_reject_ungoverned_fields(extra):
    with pytest.raises(ValidationError):
        DshResponsesRequest(**body(**extra))


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("status", ["completed", "incomplete", "failed"])
@pytest.mark.parametrize("known_usage", [False, True])
@pytest.mark.parametrize("billing_enabled", [False, True])
async def test_sdk_wire_and_shared_settlement(app_setup, stream, status, known_usage, billing_enabled, monkeypatch):  # noqa: F811
    app, _, runtime, _, ledger = app_setup
    service = runtime.model
    service.billing_enabled = billing_enabled
    captured = []
    model_events, loaded_models = [], []
    from bisheng.common.services import telemetry_service

    monkeypatch.setattr(telemetry_service, "log_event_sync", lambda **kwargs: model_events.append(kwargs))
    original_loader = service.model_loader

    async def load_model(identifier):
        model, server = await original_loader(identifier)
        model.model_type, server.id = "llm", 3
        loaded_models.append(model)
        return model, server

    service.model_loader = load_model
    final = result(status, known_usage)
    if status == "failed":
        final["error"] = {"code": "rate_limit_exceeded", "message": "private-provider-body"}
    audit = Mock()
    audit.entered.side_effect = lambda units: list(units)
    audit_contexts = []

    async def capture_factory(principal, request, request_id, started, model, server, context):
        audit_contexts.append((request_id, context))
        return audit

    service.audit_factory = capture_factory

    async def supplier(request):
        captured.append((dict(request.headers), json.loads(request.content), request.url.path))
        loaded_models[0].model_name = "changed-after-invocation-start"
        if not stream:
            return httpx.Response(200, json=final)
        events = [
            {
                "type": "response.created",
                "sequence_number": 0,
                "response": {**final, "status": "in_progress", "output": [], "usage": None, "error": None},
            },
            {"type": f"response.{status}", "sequence_number": 1, "response": final},
        ]
        text = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=text)

    async with httpx.AsyncClient(transport=httpx.MockTransport(supplier)) as http:
        sdk = AsyncOpenAI(api_key="test-only", base_url="https://supplier.invalid/v1", http_client=http, max_retries=0)
        service.llm_builder = lambda *args: SimpleNamespace(
            model_name="supplier-model", llm=SimpleNamespace(root_async_client=sdk)
        )
        service.capabilities_for = lambda *args: ChatCapabilities(
            responses=True, reasoning=reasoning_declaration(DECLARATION)
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://bisheng.invalid"
        ) as client:
            response = await client.post(
                "/api/v1/dsh/responses",
                json={
                    **body(stream=stream, reasoning={"effort": "high"}),
                    "audit_context": {"conversation_id": "conv-1", "request_kind": "chat"},
                },
                headers={"Authorization": "Bearer dedicated"},
            )
    assert response.status_code == 200
    audit.entered.assert_called_once()
    audit.terminal.assert_called_once_with("FAILED" if status == "failed" else "SUCCEEDED")
    if billing_enabled:
        audit.usage.assert_called_once_with("SETTLED" if known_usage else "USAGE_UNKNOWN")
    else:
        audit.usage.assert_not_called()
    audit.response.assert_called_once_with("COMPLETED")
    assert audit.output.called
    request_id, context = audit_contexts[0]
    assert request_id == response.headers["X-Request-ID"]
    if billing_enabled:
        assert request_id == ledger.events[-1].request_id
    else:
        assert not ledger.events
    assert context.conversation_id == "conv-1" and context.request_kind == "chat"
    headers, payload, path = captured[0]
    assert "audit_context" not in payload
    assert path == "/v1/responses" and payload["model"] == "supplier-model"
    assert payload["store"] is False and payload["reasoning"]["effort"] == "high"
    assert payload["include"] == ["reasoning.encrypted_content"]
    assert (
        payload["prompt_cache_key"]
        == headers["session_id"]
        == ConversationHint(conversation_id="conv-1").upstream_headers(principal(), 42)["session_id"]
    )
    if stream:
        assert f"event: response.{status}" in response.text and "[DONE]" not in response.text
        assert "opaque-encrypted-content" in response.text
    else:
        assert response.json()["output"] == final["output"]
        assert response.json()["model"] == "bisheng:42"
    if billing_enabled:
        assert ledger.events[-1].status == (
            "USAGE_UNKNOWN" if not known_usage else "FAILED" if status == "failed" else "SUCCEEDED"
        )
        assert ledger.events[-1].total_tokens == (12 if known_usage else None)
        assert ledger.events[-1].cache_read_tokens == (8 if known_usage else None)
    if status == "failed":
        if billing_enabled:
            assert ledger.events[-1].error_code == "upstream_rate_limited"
        assert "private-provider-body" not in response.text
    assert len(model_events) == 1
    metadata = model_events[0]["event_data"]
    assert metadata.request_id == request_id
    assert metadata.model_name == "provider"  # Name captured before the later edit.
    assert metadata.total_token == (12 if known_usage else 0)
    assert metadata.first_token_cost_time is None  # Unobserved timing must not reduce the old AVG with zero.


async def test_unnegotiated_protocol_does_not_admit(service_setup):  # noqa: F811
    service, llm, ledger, *_ = service_setup
    with pytest.raises(DshUnsupportedParameterError):
        await service.complete(principal(), DshResponsesRequest(**body()))
    assert llm.calls == 0 and not ledger.events


def test_full_tool_reasoning_history_roundtrip():
    history = [
        {"type": "reasoning", "id": "rs_test", "summary": [], "encrypted_content": "opaque"},
        {"type": "function_call", "id": "fc_test", "call_id": "call_test", "name": "lookup", "arguments": "{}"},
        {"type": "function_call_output", "call_id": "call_test", "output": "done"},
    ]
    request = DshResponsesRequest(**body(input=history))
    assert request.model_dump(exclude_none=True)["input"] == history


@pytest.mark.parametrize("fault", ["eof", "type", "sequence", "oversize", "close", "before_start"])
async def test_native_faults_close_supplier_and_settle_once(service_setup, fault, monkeypatch):  # noqa: F811
    from bisheng.dsh.infrastructure import responses_adapter

    service, _, ledger, *_ = service_setup
    closed = []
    calls = []

    class Source:
        async def __aiter__(self):
            yield SimpleNamespace(
                model_dump=lambda **_: {
                    "type": "response.created",
                    "sequence_number": 0,
                    "response": {"model": "supplier-model"},
                }
            )
            if fault in {"eof", "close", "before_start"}:
                return
            yield SimpleNamespace(
                model_dump=lambda **_: {
                    "type": "response.web_search_call.completed" if fault == "type" else "response.output_text.delta",
                    "sequence_number": 0 if fault == "sequence" else 1,
                    "delta": "x" * 200,
                }
            )

        async def close(self):
            closed.append(True)

    @asynccontextmanager
    async def create(**_):
        calls.append(True)

        async def parse():
            return Source()

        yield SimpleNamespace(http_response=SimpleNamespace(stream=None), parse=parse)

    monkeypatch.setattr(responses_adapter, "MAX_EVENT_BYTES", 128 if fault == "oversize" else 1024)
    sdk = SimpleNamespace(responses=SimpleNamespace(with_streaming_response=SimpleNamespace(create=create)))
    service.llm_builder = lambda *args: SimpleNamespace(
        model_name="supplier-model", llm=SimpleNamespace(root_async_client=sdk)
    )
    service.capabilities_for = lambda *args: ChatCapabilities(responses=True)
    stream = await service.complete(principal(), DshResponsesRequest(**body(stream=True)))
    if fault == "before_start":
        await stream.aclose()
        assert not calls and not closed
        assert ledger.events[-1].status == "CANCELLED" and ledger.events[-1].total_tokens == 0
    elif fault == "close":
        assert "response.created" in await anext(stream)
        await stream.aclose()
        assert closed == [True] and ledger.events[-1].status == "USAGE_UNKNOWN"
    else:
        frames = [frame async for frame in stream]
        assert "event: error" in frames[-1] and "response.completed" not in "".join(frames)
        assert closed == [True] and ledger.events[-1].status == "USAGE_UNKNOWN"
    await stream.aclose()
    assert len(ledger.events) == 2  # Admission plus exactly one settlement.


async def test_raw_supplier_limit_precedes_sdk_json_decode(service_setup, monkeypatch):  # noqa: F811
    from bisheng.dsh.infrastructure import responses_adapter

    service, _, ledger, *_ = service_setup
    closed = []

    class Bytes(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"data: " + b"x" * 256  # No complete SSE event or valid JSON.

        async def aclose(self):
            closed.append(True)

    monkeypatch.setattr(responses_adapter, "MAX_RESPONSE_BYTES", 128)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                stream=Bytes(),
            )
        )
    ) as http:
        sdk = AsyncOpenAI(api_key="test-only", base_url="https://supplier.invalid/v1", http_client=http, max_retries=0)
        service.llm_builder = lambda *args: SimpleNamespace(
            model_name="supplier-model", llm=SimpleNamespace(root_async_client=sdk)
        )
        service.capabilities_for = lambda *args: ChatCapabilities(responses=True)
        stream = await service.complete(principal(), DshResponsesRequest(**body(stream=True)))
        frames = [frame async for frame in stream]
        await stream.aclose()
    assert len(frames) == 1 and "event: error" in frames[0]
    assert closed == [True] and ledger.events[-1].status == "USAGE_UNKNOWN"


async def test_unknown_events_and_missing_sequence_do_not_fail_stream():
    """Suppliers add event types and proxies may drop sequence_number."""
    from bisheng.dsh.infrastructure.responses_adapter import ResponsesExecution

    terminal = {
        "status": "completed",
        "output": [],
        "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
    }
    events = [
        {"type": "response.created", "response": {"model": "supplier-model"}},
        {"type": "response.some_future_event", "delta": "x"},
        {"type": "response.output_text.delta", "delta": "ok"},
        {"type": "response.completed", "response": terminal},
    ]

    class Source:
        async def __aiter__(self):
            for raw in events:
                yield SimpleNamespace(model_dump=lambda raw=raw, **_: json.loads(json.dumps(raw)))

        async def close(self):
            pass

    execution = ResponsesExecution(None, DshResponsesRequest(**body()), {})
    execution.source = Source()
    kinds = [event["type"] async for event in execution._events()]
    assert kinds == ["response.created", "response.output_text.delta", "response.completed"]
    assert execution.usage.input_tokens == 1
