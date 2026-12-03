"""A reasoning model that spends the whole probe cap on reasoning is not broken.

Observed on 2026-12-02 (WeKnora 23:26:21): the debug call returned HTTP 200,
``ok: true``, ``content: ""``, ``finish_reason: "length"`` and all 32 tokens
billed as reasoning. BiSheng then rejected the model at
``_require(isinstance(answer, str) and answer.strip())`` and the creation page
said the model failed verification. These tests pin the retry that keeps the
receipt honest instead of blaming the model.
"""

from urllib.parse import parse_qs

import httpx
import pytest

from bisheng.knowledge.application import provider_provision_runtime as runtime

CHAT = {"id": "chat1", "tenant_id": 42, "type": "KnowledgeQA", "name": "deepseek-v4.1-flash-1017"}


def _envelope(raw, *, ok=True):
    return {
        "success": True,
        "data": {
            "ok": ok,
            "request": {"model_id": "chat1", "model_type": "KnowledgeQA"},
            "raw_response": raw,
            "observations": {"reasoning_characters": 132},
        },
    }


CAPPED = _envelope(
    {
        "content": "",
        "finish_reason": "length",
        "usage": {"prompt_tokens": 35, "completion_tokens": 32, "total_tokens": 67},
    }
)
ANSWERED = _envelope(
    {
        "content": "OK",
        "finish_reason": "stop",
        "usage": {"prompt_tokens": 35, "completion_tokens": 8, "total_tokens": 43},
    }
)


def _form(request: httpx.Request) -> dict:
    return {key: values[0] for key, values in parse_qs(request.content.decode()).items()}


async def _probe(responses):
    """Serve one canned body per debug call; returns the parsed requests."""
    seen = []

    def serve(request: httpx.Request):
        seen.append(_form(request))
        assert request.url.path.endswith("/models/chat1/debug")
        return httpx.Response(200, json=responses[min(len(seen), len(responses)) - 1])

    async with httpx.AsyncClient(base_url="https://up/api/v1/", transport=httpx.MockTransport(serve)) as client:
        proof = await runtime._probe_model(client, CHAT, "chat", 7, "42")
    return proof, seen


async def test_a_capped_probe_retries_with_a_real_allowance():
    proof, seen = await _probe([CAPPED, ANSWERED])
    assert proof.model_id == "chat1" and proof.kind == "chat"
    assert len(seen) == 2
    # The first call is the fast path; the second is the escalation.
    assert '"max_tokens": 32' in seen[0]["options"]
    assert f'"max_tokens": {runtime._PROBE_ESCALATED_MAX_TOKENS}' in seen[1]["options"]
    # `thinking` is kept: it is not what failed, the allowance was.
    assert '"thinking": false' in seen[1]["options"]


async def test_the_probe_prompt_does_not_invite_planning():
    _, seen = await _probe([ANSWERED])
    # "BiSheng health check" read as a task and produced 132 chars of reasoning
    # before the cap. A terse instruction leaves nothing to plan for.
    assert seen[0]["input"] == "Reply with OK only."
    assert "health check" not in seen[0]["input"]


async def test_an_empty_answer_without_a_length_cut_is_not_retried():
    """No finish_reason=length means the model really returned nothing."""
    seen = []

    def serve(request: httpx.Request):
        seen.append(_form(request))
        return httpx.Response(200, json=_envelope({"content": "  ", "finish_reason": "stop"}))

    async with httpx.AsyncClient(base_url="https://up/api/v1/", transport=httpx.MockTransport(serve)) as client:
        with pytest.raises(ValueError):
            await runtime._probe_model(client, CHAT, "chat", 7, "42")
    assert len(seen) == 1


async def test_a_still_capped_escalation_fails_without_looping():
    seen = []

    def serve(request: httpx.Request):
        seen.append(_form(request))
        return httpx.Response(200, json=CAPPED)

    async with httpx.AsyncClient(base_url="https://up/api/v1/", transport=httpx.MockTransport(serve)) as client:
        with pytest.raises(ValueError):
            await runtime._probe_model(client, CHAT, "chat", 7, "42")
    # One escalation, never a third call.
    assert len(seen) == 2


async def test_a_vendor_that_rejects_options_is_not_read_as_truncation():
    """`ok: false` keeps the existing "probe without options" path, not the escalation."""
    rejected = _envelope({"content": "", "finish_reason": "length"}, ok=False)
    seen = []

    def serve(request: httpx.Request):
        seen.append(_form(request))
        return httpx.Response(200, json=rejected if len(seen) == 1 else ANSWERED)

    async with httpx.AsyncClient(base_url="https://up/api/v1/", transport=httpx.MockTransport(serve)) as client:
        proof = await runtime._probe_model(client, CHAT, "chat", 7, "42")
    assert proof.kind == "chat"
    assert len(seen) == 2
    assert "options" not in seen[1]


async def test_the_log_names_the_cut_instead_of_the_model(monkeypatch):
    warnings = []
    monkeypatch.setattr(runtime.logger, "warning", lambda message, *a, **k: warnings.append(message.format(*a)))

    def serve(_request: httpx.Request):
        return httpx.Response(200, json=CAPPED)

    async with httpx.AsyncClient(base_url="https://up/api/v1/", transport=httpx.MockTransport(serve)) as client:
        with pytest.raises(ValueError):
            await runtime._probe_model(client, CHAT, "chat", 7, "42")

    logged = [message for message in warnings if "no visible answer" in message]
    assert logged, warnings
    # A dead model or a rejected key leaves no token bill behind; this did.
    assert "finish_reason='length'" in logged[0]
    assert "completion_tokens=32" in logged[0]


def test_only_an_explicit_length_cut_counts_as_truncation():
    assert runtime._capped_before_answering({"content": "", "finish_reason": "length"})
    assert not runtime._capped_before_answering({"content": "", "finish_reason": "stop"})
    assert not runtime._capped_before_answering({"content": "", "finish_reason": None})
    assert not runtime._capped_before_answering({"content": "OK", "finish_reason": "length"})
    assert not runtime._capped_before_answering("plain vision text")
    assert not runtime._capped_before_answering(None)
