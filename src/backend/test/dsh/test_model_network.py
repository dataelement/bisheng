"""Network bounds must survive SDK defaults without losing the configured transport."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from loguru import logger
from openai import AsyncOpenAI

from bisheng.dsh.infrastructure import model_network as network
from bisheng.dsh.infrastructure.telemetry import request_trace


async def test_sdk_timeout_trace_ids_transport_and_cleanup():
    request_id = "11111111-1111-4111-8111-111111111111"
    records = []
    observed = []

    async def handle(request):
        observed.append(request)
        assert request.headers["x-request-id"] == request_id
        assert request.headers["x-client-request-id"] == request_id
        assert request.extensions["timeout"] == {"connect": 10, "read": 240, "write": 60, "pool": 10}
        trace = request.extensions["trace"]
        await trace("connection.connect_tcp.started", {"host": "private-host", "secret": "private-secret"})
        await trace("connection.connect_tcp.complete", {"return_value": "private-secret"})
        return httpx.Response(200, headers={"x-request-id": "supplier-request"}, json={"id": "ok", "choices": []})

    original_http = httpx.AsyncClient(transport=httpx.MockTransport(handle), timeout=None)
    original = AsyncOpenAI(api_key="private-secret", base_url="https://supplier.invalid/v1", http_client=original_http)
    execution = SimpleNamespace(client=original, parameters={})
    sink = logger.add(lambda message: records.append(str(message)))
    try:
        with request_trace(request_id):
            async with network.model_network(execution):
                assert execution.client.max_retries == 0
                await execution.client.chat.completions.create(model="synthetic", messages=[])
        assert execution.client is original
        assert not original_http.is_closed
        assert len(observed) == 1
        joined = "".join(records)
        assert request_id in joined and "supplier-request" in joined and "connect_tcp" in joined
        assert "private-secret" not in joined and "private-host" not in joined
    finally:
        logger.remove(sink)
        await original.close()


@pytest.mark.parametrize("after_first", [False, True])
async def test_stream_deadline_closes_upstream_and_never_replays(monkeypatch, after_first):
    monkeypatch.setattr(network, "FIRST_RESPONSE_SECONDS", 0.01)
    monkeypatch.setattr(network, "STREAM_IDLE_SECONDS", 0.01)
    calls, closed = [], []

    async def source():
        calls.append(1)
        try:
            if after_first:
                yield {"content": "first"}
            await asyncio.Event().wait()
        finally:
            closed.append(1)

    execution = SimpleNamespace(_stream=source)
    stream = network.stream_model(execution)
    if after_first:
        assert await anext(stream) == {"content": "first"}
    with pytest.raises(TimeoutError):
        await anext(stream)
    assert calls == [1] and closed == [1]


async def test_nonstream_deadline_and_caller_cancellation(monkeypatch):
    monkeypatch.setattr(network, "FIRST_RESPONSE_SECONDS", 0.01)
    closed = []

    async def invoke():
        try:
            await asyncio.Event().wait()
        finally:
            closed.append(1)

    execution = SimpleNamespace(_invoke=invoke)
    with pytest.raises(TimeoutError):
        await network.invoke_model(execution)
    task = asyncio.create_task(network.invoke_model(execution))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed == [1, 1]


async def test_chat_wrapper_uses_bounded_client_without_mutating_original():
    from langchain_openai import ChatOpenAI

    from bisheng.llm.domain.llm.llm import BishengLLM

    observed = []

    async def handle(request):
        observed.append(request)
        return httpx.Response(
            200,
            json={
                "id": "synthetic",
                "model": "synthetic",
                "object": "chat.completion",
                "created": 1,
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle), timeout=None) as http:
        inner = ChatOpenAI(api_key="synthetic", base_url="https://supplier.invalid/v1", http_async_client=http)
        wrapper = BishengLLM.model_construct(llm=inner)
        execution = SimpleNamespace(llm=wrapper)
        with request_trace("22222222-2222-4222-8222-222222222222"):
            async with network.model_network(execution):
                assert execution.llm is not wrapper
                response = await execution.llm.llm.ainvoke("synthetic")
                assert response.content == "ok"
        assert execution.llm is wrapper and inner.http_async_client is http and not http.is_closed
        assert observed[0].headers["x-client-request-id"] == "22222222-2222-4222-8222-222222222222"
        assert observed[0].extensions["timeout"]["read"] == 240


@pytest.mark.parametrize("streaming", [False, True])
async def test_responses_keeps_privacy_preparation_and_network_deadlines(monkeypatch, streaming):
    from bisheng.dsh.infrastructure import responses_adapter as adapter

    monkeypatch.setattr(network, "FIRST_RESPONSE_SECONDS", 0.01)
    monkeypatch.setattr(network, "STREAM_IDLE_SECONDS", 0.01)
    execution = adapter.ResponsesExecution(None, SimpleNamespace(model="synthetic"), {"input": []})
    calls = []

    async def prepare():
        calls.append("privacy")
        execution.parameters["instructions"] = "redacted"

    async def invoke():
        assert execution.parameters["instructions"] == "redacted"
        calls.append("sent")
        try:
            await asyncio.Event().wait()
        finally:
            calls.append("closed")

    async def stream():
        assert execution.parameters["instructions"] == "redacted"
        calls.append("sent")
        try:
            yield {"type": "response.created"}
            await asyncio.Event().wait()
        finally:
            calls.append("closed")

    real = network.stream_model if streaming else network.invoke_model

    def bounded(subject):
        calls.append("network")
        return real(subject)

    monkeypatch.setattr(execution, "_prepare_privacy", prepare)
    monkeypatch.setattr(execution, "_invoke", invoke)
    monkeypatch.setattr(execution, "_stream", stream)
    monkeypatch.setattr(adapter, "stream_model" if streaming else "invoke_model", bounded)

    async def run():
        if streaming:
            async for _ in execution.stream():
                pass
        else:
            await execution.invoke()

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(run(), timeout=1)
    assert calls.count("network") == 1
    assert calls.index("privacy") < calls.index("sent")
    assert calls[-1] == "closed"
