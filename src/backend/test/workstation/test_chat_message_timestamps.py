import json
from datetime import datetime

from bisheng.database.models.message import ChatMessage
from bisheng.workstation.domain.services.chat_helpers import _sse_resp, user_message


def _read_sse(frame: str) -> dict:
    return json.loads(frame.split("data: ", 1)[1])


def test_created_question_uses_its_saved_time():
    question = ChatMessage(
        id=41,
        chat_id="chat-1",
        is_bot=False,
        flow_id="",
        type="over",
        category="question",
        create_time=datetime(2026, 12, 12, 9, 0, 2),
        update_time=datetime(2026, 12, 12, 9, 1),
    )

    event = _read_sse(user_message(question, "User", "Question"))

    assert event["message"]["messageId"] == 41
    assert event["message"]["createdAt"] == "2026-12-12T09:00:02"


def test_answer_event_includes_the_saved_time_when_given():
    saved_at = datetime(2026, 12, 12, 9, 1, 4)
    end = _read_sse(_sse_resp("agent_answer", "end", {"msg": "answer"}, "chat-1", create_time=saved_at))
    delta = _read_sse(_sse_resp("agent_answer", "stream", {"msg": "ans"}, "chat-1"))

    assert end["create_time"] == "2026-12-12T09:01:04"
    assert "create_time" not in delta
