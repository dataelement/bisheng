from types import SimpleNamespace
from uuid import uuid4

import pytest

from bisheng.workflow.callback.llm_callback import LLMNodeCallbackHandler


@pytest.mark.parametrize("output", [False, True])
@pytest.mark.parametrize("failed", [False, True])
def test_sql_restores_configured_output_after_all_nested_calls(output, failed):
    emitted = []
    callback = LLMNodeCallbackHandler(
        SimpleNamespace(on_stream_msg=emitted.append), "run", "node", "Agent", output, "output"
    )
    outer, inner = uuid4(), uuid4()
    callback.on_tool_start({"name": "sql_agent"}, "", run_id=outer)
    callback.on_tool_start({"name": "sql_agent"}, "", run_id=inner)
    callback.on_tool_end("ok", name="sql_agent", run_id=inner)
    callback.on_llm_new_token("hidden inner output")
    assert emitted == []
    if failed:
        callback.on_tool_error(ValueError("query failed"), run_id=outer)
    else:
        callback.on_tool_end("ok", name="sql_agent", run_id=outer)
    callback.on_llm_new_token("answer")
    assert callback.output is output
    assert len(emitted) == int(output)
