"""Deterministic provider I/O; tests still execute the real LangGraph."""

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field


class ScriptedModel(BaseChatModel):
    replies: list = Field(default_factory=list)
    requests: list = Field(default_factory=list)
    options: list = Field(default_factory=list)

    @property
    def _llm_type(self):
        return "scripted-assistant-provider"

    def bind_tools(self, tools, **kwargs):
        return self.bind(tools=[convert_to_openai_tool(item) for item in tools], **kwargs)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.requests.append(messages)
        self.options.append(kwargs)
        result = self.replies.pop(0)
        if isinstance(result, BaseException):
            raise result
        return ChatResult(generations=[ChatGeneration(message=result)])

    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        result = self._generate(messages, stop=stop, **kwargs).generations[0].message
        yield ChatGenerationChunk(message=AIMessageChunk(content=result.content, tool_calls=result.tool_calls))

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        for chunk in self._stream(messages, stop=stop, **kwargs):
            yield chunk
