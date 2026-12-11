"""Normalize native and legacy text actions at the model boundary.

The graph always receives canonical AIMessage/ToolMessage pairs. Only the view
sent to a provider without an explicit tool capability uses Action/Observation.
Delegating the original model's stream preserves its accounting and identity.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.chat_models import agenerate_from_stream, generate_from_stream
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.utils.function_calling import convert_to_openai_tool
from loguru import logger
from pydantic import Field, PrivateAttr

from bisheng.common.services.llm_error_classifier import unwrap

_ACTION = re.compile(r"^(?:Thought:.*?\n)?Action:\s*(?:```(?:json)?\s*)?(\{.*\})\s*(?:```)?\s*$", re.S)


def _unsupported_tools(exc: Exception) -> bool:
    """A failed request is not evidence that an endpoint lacks tool support."""
    exc = unwrap(exc)
    status = getattr(exc, "status_code", None)
    text = str(exc).lower()
    return (
        status in (400, 422)
        and any(word in text for word in ("tools", "tool_choice", "function_call"))
        and any(word in text for word in ("not supported", "unsupported", "unrecognized", "unknown parameter"))
    )


class AssistantProtocolModel(BaseChatModel):
    inner: Any = Field(exclude=True, repr=False)
    _native: bool = PrivateAttr(default=False)
    _has_tool_calls: bool = PrivateAttr(default=False)

    @classmethod
    def wrap(cls, model: BaseChatModel):
        provider = getattr(model, "llm", model)
        profile = {**(getattr(provider, "profile", None) or {}), **(model.profile or {})}
        wrapped = cls(inner=model, profile=profile)
        wrapped._native = (getattr(provider, "profile", None) or {}).get("tool_calling") is True
        logger.info(
            "assistant model protocol model_id={} capability_source=sdk_instance tool_calling={} protocol={}",
            getattr(model, "model_id", None),
            (getattr(provider, "profile", None) or {}).get("tool_calling"),
            "native" if wrapped._native else "text",
        )
        return wrapped

    @property
    def _llm_type(self):
        return "assistant-protocol"

    def bind_tools(self, tools, **kwargs):
        return self.bind(tools=[convert_to_openai_tool(item) for item in tools], **kwargs)

    def _provider_request(self, messages, options):
        options = dict(options)
        tools = options.pop("tools", [])
        if self._native:
            if tools:
                options["tools"] = tools
            return messages, options
        options.pop("tool_choice", None)
        schemas = json.dumps(tools, ensure_ascii=False)
        instructions = (
            "\n\nAvailable tools (JSON schemas):\n"
            + schemas
            + '\nTo call a tool, output only Action: ```json\n{"action":"TOOL_NAME","action_input":{...}}\n```.'
            + "\nUse the exact tool name and arguments. After Observation, continue the task. "
            + 'For the final answer, reply normally or use {"action":"Final Answer","action_input":"answer"}. '
            + "Do not claim to have used a tool without calling it."
        )
        if not tools:
            instructions = ""
        view = []
        for message in messages:
            if isinstance(message, ToolMessage):
                view.append(HumanMessage(content=f"Observation ({message.tool_call_id}): {message.content}"))
            elif isinstance(message, AIMessage) and message.tool_calls:
                actions = [
                    "Action: ```json\n"
                    + json.dumps({"action": item["name"], "action_input": item["args"]}, ensure_ascii=False)
                    + "\n```"
                    for item in message.tool_calls
                ]
                view.append(AIMessage(content="\n".join(actions)))
            else:
                view.append(message)
        if view and isinstance(view[0], SystemMessage):
            content = view[0].content
            content = (
                content + instructions
                if isinstance(content, str)
                else [*content, {"type": "text", "text": instructions}]
            )
            view[0] = view[0].model_copy(update={"content": content})
        elif instructions:
            view.insert(0, SystemMessage(content=instructions))
        return view, options

    def _normalize(self, chunk: AIMessageChunk) -> AIMessageChunk:
        if chunk.tool_calls:
            self._has_tool_calls = True
            if isinstance(chunk.content, str) and _ACTION.fullmatch(chunk.content.strip()):
                return chunk.model_copy(update={"content": ""})
            return chunk
        if not isinstance(chunk.content, str):
            return chunk
        match = _ACTION.fullmatch(chunk.content.strip())
        if not match:
            # A protocol-looking malformed action must reach ToolNode's normal
            # error/repair loop instead of being returned as a successful answer.
            if chunk.content.lstrip().startswith("Action:") or (
                chunk.content.lstrip().startswith("Thought:") and "\nAction:" in chunk.content
            ):
                return AIMessageChunk(
                    content="",
                    tool_calls=[{"id": uuid.uuid4().hex, "name": "__assistant_invalid_action__", "args": {}}],
                )
            return chunk
        self._native = False
        try:
            value = json.loads(match.group(1))
            name, args = value["action"], value.get("action_input", {})
            if name == "Final Answer":
                return chunk.model_copy(
                    update={"content": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)}
                )
            if not isinstance(name, str) or not isinstance(args, dict):
                raise ValueError("Invalid action schema")
        except (ValueError, KeyError, TypeError):
            name, args = "__assistant_invalid_action__", {}
        self._has_tool_calls = True
        return AIMessageChunk(
            content="",
            tool_calls=[{"id": uuid.uuid4().hex, "name": name, "args": args}],
            usage_metadata=chunk.usage_metadata,
        )

    @staticmethod
    def _hold_protocol(content: str) -> bool:
        stripped = content.lstrip()
        return not stripped or any(
            prefix.startswith(stripped) or stripped.startswith(prefix) for prefix in ("Action:", "Thought:")
        )

    def _stream(self, messages, stop=None, run_manager=None, **kwargs) -> Iterator[ChatGenerationChunk]:
        for attempt in range(2):
            view, options = self._provider_request(messages, kwargs)
            pending = None
            emitted = False
            try:
                for chunk in self._provider_stream(view, stop, options):
                    self._has_tool_calls |= bool(chunk.message.tool_call_chunks)
                    if emitted:
                        yield chunk
                        continue
                    pending = chunk if pending is None else pending + chunk
                    if not pending.message.tool_call_chunks and (
                        not isinstance(pending.message.content, str) or not self._hold_protocol(pending.message.content)
                    ):
                        emitted = True
                        yield pending
                        pending = None
                if pending is not None:
                    yield ChatGenerationChunk(message=self._normalize(pending.message))
                return
            except Exception as exc:
                if attempt or emitted or self._has_tool_calls or not self._native or not _unsupported_tools(exc):
                    raise
                self._native = False

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs) -> AsyncIterator[ChatGenerationChunk]:
        for attempt in range(2):
            view, options = self._provider_request(messages, kwargs)
            pending = None
            emitted = False
            try:
                async for chunk in self._provider_astream(view, stop, options):
                    self._has_tool_calls |= bool(chunk.message.tool_call_chunks)
                    if emitted:
                        yield chunk
                        continue
                    pending = chunk if pending is None else pending + chunk
                    if not pending.message.tool_call_chunks and (
                        not isinstance(pending.message.content, str) or not self._hold_protocol(pending.message.content)
                    ):
                        emitted = True
                        yield pending
                        pending = None
                if pending is not None:
                    yield ChatGenerationChunk(message=self._normalize(pending.message))
                return
            except Exception as exc:
                if attempt or emitted or self._has_tool_calls or not self._native or not _unsupported_tools(exc):
                    raise
                self._native = False

    def _provider_stream(self, messages, stop, options):
        provider = getattr(self.inner, "llm", self.inner)
        if type(provider)._stream is BaseChatModel._stream:
            result = self.inner._generate(messages, stop=stop, run_manager=None, **options)
            message = result.generations[0].message
            yield ChatGenerationChunk(message=AIMessageChunk(**message.model_dump(exclude={"type"})))
        else:
            yield from self.inner._stream(messages, stop=stop, run_manager=None, **options)

    async def _provider_astream(self, messages, stop, options):
        provider = getattr(self.inner, "llm", self.inner)
        if type(provider)._stream is BaseChatModel._stream and type(provider)._astream is BaseChatModel._astream:
            result = await self.inner._agenerate(messages, stop=stop, run_manager=None, **options)
            message = result.generations[0].message
            yield ChatGenerationChunk(message=AIMessageChunk(**message.model_dump(exclude={"type"})))
        else:
            async for chunk in self.inner._astream(messages, stop=stop, run_manager=None, **options):
                yield chunk

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return generate_from_stream(self._stream(messages, stop=stop, **kwargs))

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return await agenerate_from_stream(self._astream(messages, stop=stop, **kwargs))
