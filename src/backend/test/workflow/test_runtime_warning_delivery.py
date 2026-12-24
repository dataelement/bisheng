import json

import pytest

from bisheng.api.services.workflow import WorkFlowService
from bisheng.api.v1.schemas import ChatResponse
from bisheng.common.chat.utils import SourceType
from bisheng.worker.workflow.redis_callback import RedisCallback
from bisheng.workflow.callback.event import OutputMsgData


@pytest.mark.parametrize("category", ["output_msg", "stream_msg"])
def test_open_workflow_keeps_json_answer_and_source_with_separate_warnings(category):
    response = ChatResponse(
        category=category,
        type="end",
        source=SourceType.LINK.value,
        extra=json.dumps({"source": "original"}),
        message={"node_id": "agent", "name": "Agent", "msg": '{"ok":true}', "runtime_warnings": ["notice"]},
    )
    event = WorkFlowService.convert_chat_response_to_workflow_event(response)
    assert json.loads(event.output_schema.message) == {"ok": True}
    assert json.loads(event.output_schema.extra) == {"source": "original", "runtime_warnings": ["notice"]}


@pytest.mark.parametrize("warnings", [[], ["notice"]])
def test_workflow_wire_shape_only_adds_notices_when_present(warnings):
    emitted = []
    callback = RedisCallback.__new__(RedisCallback)
    callback.workflow_id, callback.chat_id = "app", "chat"
    callback.save_chat_message = lambda *args, **kwargs: None
    callback.send_chat_response = emitted.append
    callback.on_output_msg(
        OutputMsgData(unique_id="run", node_id="agent", name="Agent", msg='{"ok":true}', runtime_warnings=warnings)
    )
    assert emitted[0].message["msg"] == '{"ok":true}'
    assert ("runtime_warnings" in emitted[0].message) is bool(warnings)
