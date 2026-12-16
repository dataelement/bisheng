import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk

from bisheng.assistant.domain.services import published_assistant_service as published


@pytest.mark.parametrize("stream,supports_streaming", [(False, True), (True, False), (True, True)])
async def test_published_api_keeps_warnings_outside_answer_content(monkeypatch, stream, supports_streaming):
    class Agent:
        def __init__(self, *args, **kwargs):
            self.llm = SimpleNamespace(streaming=supports_streaming)
            self.runtime_warnings = []

        def configure_runtime(self, **kwargs):
            return None

        async def init_assistant(self):
            return None

        async def run(self, *args):
            self.runtime_warnings = ["notice"]
            return [AIMessage(content='{"ok":true}')]

        async def astream(self, *args):
            yield AIMessageChunk(content='{"ok":true}')
            self.runtime_warnings = ["notice"]

    monkeypatch.setattr(published, "AssistantAgent", Agent)
    monkeypatch.setattr(published.PublishedAssistantService, "get_info", AsyncMock(return_value=object()))
    completion, _ = await published.PublishedAssistantService.complete(
        assistant_id="a",
        model="m",
        messages=[{"role": "user", "content": "q"}],
        stream=stream,
        temperature=0,
        operator=SimpleNamespace(user_id=7),
    )
    if not stream:
        assert completion.payload["runtime_warnings"] == ["notice"]
        assert json.loads(completion.payload["choices"][0]["message"]["content"]) == {"ok": True}
    else:
        events = [event async for event in completion.stream]
        chunks = [json.loads(event.removeprefix("data: ").strip()) for event in events if "[DONE]" not in event]
        assert chunks[-1]["runtime_warnings"] == ["notice"]
        answer = "".join(chunk["choices"][0]["delta"].get("content", "") for chunk in chunks)
        assert json.loads(answer) == {"ok": True}
