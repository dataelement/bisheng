"""Assistant node artifacts must survive the existing workflow API projection."""

from bisheng.api.services.workflow import WorkFlowService
from bisheng.api.v1.schemas import ChatResponse


def test_stream_completion_keeps_authorized_assistant_file_descriptors():
    file = {
        "file_name": "report.txt",
        "file_url": "/api/v2/workflow/flow/files/file",
        "file_id": "file",
        "content_hash": "a" * 64,
        "size": 25,
        "warning": None,
    }
    response = ChatResponse(
        category="stream_msg",
        type="end",
        message={
            "node_id": "agent_1",
            "name": "Assistant",
            "unique_id": "run",
            "msg": "Completed",
            "output_key": "output",
        },
        files=[file],
    )

    event = WorkFlowService.convert_chat_response_to_workflow_event(response)

    assert event.output_schema.files == [file]
    assert event.output_schema.message == "Completed"
    assert event.output_schema.output_key == "output"
    assert event.node_id == "agent_1" and event.status == "end"


def test_text_stream_without_files_preserves_its_existing_null_file_field():
    response = ChatResponse(category="stream_msg", type="stream", message={"msg": "Text", "output_key": "output"})

    event = WorkFlowService.convert_chat_response_to_workflow_event(response)

    assert event.output_schema.files is None
    assert event.output_schema.message == "Text" and event.status == "stream"
