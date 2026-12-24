import json
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.assistant import AssistantOtherError
from bisheng.core.logger import trace_id_var


@pytest.mark.parametrize("exception_type", [TimeoutError, ConnectionError, TypeError, FileNotFoundError])
async def test_assistant_error_shows_redacted_reason_and_a_stable_support_reference(exception_type):
    original = exception_type(
        "Request rejected password=private-password api_key=sk-privatecredential123 "
        "https://private.invalid/service /app/private/config.yaml 192.168.1.2:3306"
    )
    error = AssistantOtherError(exception=original)
    websocket = AsyncMock()
    await error.websocket_close_message(websocket, close_ws=False)
    payload = websocket.send_json.await_args.args[0]["message"]
    assert payload["status_code"] == 10499
    assert exception_type.__name__ in payload["data"]["reason"]
    assert payload["data"]["reference_id"] == error.kwargs["reference_id"]
    assert error.exception is original
    encoded = json.dumps(payload)
    for private in ("private-password", "sk-privatecredential123", "private.invalid", "/app/private", "192.168.1.2"):
        assert private not in encoded
        assert private not in error.to_json_str()
        assert private not in error.return_resp_instance().model_dump_json()
    websocket.close.assert_not_awaited()


def test_internal_failure_reference_matches_the_existing_trace_and_preserves_root_cause():
    token = trace_id_var.set("assistant-test-trace")
    try:
        root = TypeError("Unsupported model parameter")
        outer = RuntimeError("Assistant initialization failed")
        outer.__cause__ = root
        error = AssistantOtherError(exception=outer)
        assert error.kwargs["reference_id"] == "assistant-test-trace"
        assert "TypeError: Unsupported model parameter" in error.kwargs["reason"]
        assert len(error.kwargs["reason"]) <= 500
    finally:
        trace_id_var.reset(token)
