"""Contract checks for the deliberately limited batch-only model fixture."""

import json

import pytest

from test.e2e.helpers.assistant_batch_model_stub import CALL_PREFIX, MODEL, TOOL, completion, stream_chunks


@pytest.mark.parametrize("sentinel", ["BATCH_FIRST_109", "BATCH_SECOND_109"])
def test_batch_stub_uses_a_native_tool_call_for_the_selected_fixture(sentinel):
    body = {
        "model": MODEL,
        "messages": [
            {"role": "user", "content": f"Write output/e2e-assistant-worker-1234abcd.txt containing exactly {sentinel}"}
        ],
        "tools": [{"type": "function", "function": {"name": TOOL}}],
    }
    message, reason, observed = completion(body)
    assert reason == "tool_calls" and observed == sentinel
    call = message["tool_calls"][0]
    assert call["function"]["name"] == TOOL and call["id"].startswith(CALL_PREFIX)
    arguments = json.loads(call["function"]["arguments"])
    assert sentinel in arguments["python_code"]
    chunks = list(stream_chunks("test", message, reason))
    assert chunks[0]["choices"][0]["delta"]["tool_calls"][0]["index"] == 0
    assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"
    body["messages"].append({"role": "tool", "tool_call_id": call["id"], "content": "executor completed"})
    assert completion(body)[1:] == ("stop", None)


@pytest.mark.parametrize(
    "content",
    [
        "Write another file",
        "Write output/../private.txt BATCH_FIRST_109",
        "Write output/e2e-assistant-worker-1234abcd.txt BATCH_FIRST_109 BATCH_SECOND_109",
    ],
)
def test_batch_stub_rejects_unrelated_or_ambiguous_requests(content):
    with pytest.raises(ValueError):
        completion(
            {
                "model": MODEL,
                "messages": [{"role": "user", "content": content}],
                "tools": [{"function": {"name": TOOL}}],
            }
        )


def test_batch_stub_does_not_answer_for_a_real_model_id():
    with pytest.raises(ValueError, match="unsupported test model"):
        completion({"model": "real-model", "messages": [{"role": "user", "content": "BATCH_FIRST_109"}]})
