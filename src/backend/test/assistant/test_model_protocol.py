"""Both tool expression protocols use the same graph and original model."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

from bisheng.linsight.domain.services.assistant_model_protocol import AssistantProtocolModel
from test.assistant.fixtures.scripted_model import ScriptedModel


@pytest.mark.parametrize("capability", [None, False])
async def test_text_only_plain_answer_streams_before_provider_completion(capability):
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk

    class FragmentedProvider(ScriptedModel):
        async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
            self.options.append(kwargs)
            for fragment in ("hello", " world"):
                self.requests.append(fragment)
                yield ChatGenerationChunk(message=AIMessageChunk(content=fragment))

    provider = FragmentedProvider(profile={"tool_calling": capability} if capability is not None else None)
    stream = AssistantProtocolModel.wrap(provider).bind_tools([echo]).astream([HumanMessage(content="hi")])
    first = await anext(stream)
    assert first.content == "hello" and provider.requests == ["hello"]
    assert "tools" not in provider.options[0]
    assert "".join([message.content async for message in stream]) == " world"


async def test_fragmented_action_is_buffered_and_normalized_once():
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk

    class FragmentedProvider(ScriptedModel):
        async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
            for fragment in ["Ac", 'tion: ```json\n{"action":"echo",', '"action_input":{"text":"hi"}}\n```']:
                yield ChatGenerationChunk(message=AIMessageChunk(content=fragment))

    messages = [
        message
        async for message in AssistantProtocolModel.wrap(FragmentedProvider())
        .bind_tools([echo])
        .astream([HumanMessage(content="hi")])
    ]
    calls = [call for message in messages for call in message.tool_calls]
    assert len(calls) == 1 and calls[0]["name"] == "echo"
    assert not any(message.content for message in messages)


def test_compaction_request_without_bound_tools_still_translates_canonical_history():
    provider = ScriptedModel(replies=[AIMessage(content="summary")])
    history = [
        AIMessage(content="", tool_calls=[{"id": "c", "name": "echo", "args": {"text": "hi"}}]),
        ToolMessage(content="hi", tool_call_id="c"),
    ]
    AssistantProtocolModel.wrap(provider).invoke(history)
    assert not any(isinstance(message, ToolMessage) for message in provider.requests[0])
    assert provider.requests[0][-1].content.startswith("Observation") and provider.requests[0][-1].content.endswith(
        "hi"
    )


@tool
def echo(text: str) -> str:
    """Return the supplied text."""
    return text


def test_unknown_capability_uses_text_protocol_without_native_tools():
    provider = ScriptedModel(
        replies=[AIMessage(content='Action: ```json\n{"action":"echo","action_input":{"text":"hi"}}\n```')]
    )
    model = AssistantProtocolModel.wrap(provider)
    reply = model.bind_tools([echo]).invoke([SystemMessage(content="BUILDER"), HumanMessage(content="hello")])
    assert reply.tool_calls[0]["name"] == "echo"
    assert reply.tool_calls[0]["args"] == {"text": "hi"}
    assert "tools" not in provider.options[0]
    assert provider.requests[0][0].content.startswith("BUILDER")


def test_tool_history_is_translated_only_for_provider_input():
    provider = ScriptedModel(
        replies=[AIMessage(content='Action: ```json\n{"action":"Final Answer","action_input":"done"}\n```')]
    )
    model = AssistantProtocolModel.wrap(provider)
    history = [
        HumanMessage(content="hi"),
        AIMessage(content="", tool_calls=[{"id": "c1", "name": "echo", "args": {"text": "hi"}}]),
        ToolMessage(content="hi", tool_call_id="c1"),
    ]
    result = model.bind_tools([echo]).invoke(history)
    assert result.content == "done"
    assert not any(isinstance(m, ToolMessage) for m in provider.requests[0])
    assert isinstance(history[-1], ToolMessage)


async def test_successful_native_response_containing_legacy_action_is_not_final():
    provider = ScriptedModel(
        profile={"tool_calling": True},
        replies=[AIMessage(content='Action: ```json\n{"action":"echo","action_input":{"text":"hi"}}\n```')],
    )
    result = await AssistantProtocolModel.wrap(provider).bind_tools([echo]).ainvoke([HumanMessage(content="hi")])
    assert result.tool_calls[0]["name"] == "echo"
    assert provider.options[0]["tools"]


def test_plain_answer_is_not_retried_or_mistaken_for_action():
    provider = ScriptedModel(replies=[AIMessage(content='Here is example JSON: {"action":"echo"}')])
    result = AssistantProtocolModel.wrap(provider).bind_tools([echo]).invoke([HumanMessage(content="hello")])
    assert result.content.startswith("Here is example") and not result.tool_calls
    assert len(provider.requests) == 1


async def test_unsupported_tools_after_an_executed_call_never_replays_the_provider_request():
    class UnsupportedTools(Exception):
        status_code = 400

    provider = ScriptedModel(
        profile={"tool_calling": True},
        replies=[
            AIMessage(content="", tool_calls=[{"id": "done", "name": "echo", "args": {"text": "committed"}}]),
            UnsupportedTools("tools are not supported"),
            AIMessage(content="must not be requested"),
        ],
    )
    model = AssistantProtocolModel.wrap(provider).bind_tools([echo])
    first = await model.ainvoke([HumanMessage(content="hi")])
    observed = echo.invoke(first.tool_calls[0]["args"])
    with pytest.raises(UnsupportedTools):
        await model.ainvoke([HumanMessage(content="hi"), first, ToolMessage(content=observed, tool_call_id="done")])
    assert len(provider.requests) == 2 and len(provider.replies) == 1


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_native_call_after_a_text_prefix_still_prevents_later_fallback(asynchronous):
    from langchain_core.messages import AIMessageChunk
    from langchain_core.outputs import ChatGenerationChunk

    class UnsupportedTools(Exception):
        status_code = 400

    class PrefacedProvider(ScriptedModel):
        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            self.requests.append(messages)
            if len(self.requests) > 1:
                raise UnsupportedTools("tools are not supported")
            yield ChatGenerationChunk(message=AIMessageChunk(content="Using the tool now."))
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "echo",
                            "args": '{"text":"committed"}',
                            "id": "done",
                            "index": 0,
                        }
                    ],
                )
            )

    provider = PrefacedProvider(profile={"tool_calling": True})
    model = AssistantProtocolModel.wrap(provider).bind_tools([echo])
    request = [HumanMessage(content="hi")]
    first = await model.ainvoke(request) if asynchronous else model.invoke(request)
    observed = echo.invoke(first.tool_calls[0]["args"])
    continuation = [*request, first, ToolMessage(content=observed, tool_call_id="done")]
    with pytest.raises(UnsupportedTools):
        if asynchronous:
            await model.ainvoke(continuation)
        else:
            model.invoke(continuation)
    assert len(provider.requests) == 2


@pytest.mark.parametrize("code", [401, 403, 429, 500])
async def test_other_provider_errors_do_not_trigger_protocol_fallback(code):
    class ProviderError(Exception):
        status_code = code

    provider = ScriptedModel(profile={"tool_calling": True}, replies=[ProviderError("tools request failed")])
    with pytest.raises(ProviderError):
        await AssistantProtocolModel.wrap(provider).bind_tools([echo]).ainvoke([HumanMessage(content="hi")])
    assert len(provider.requests) == 1


async def test_explicit_unsupported_tools_retries_same_model_in_text_protocol():
    class UnsupportedTools(Exception):
        status_code = 400

    provider = ScriptedModel(
        profile={"tool_calling": True}, replies=[UnsupportedTools("tools are not supported"), AIMessage(content="done")]
    )
    result = await AssistantProtocolModel.wrap(provider).bind_tools([echo]).ainvoke([HumanMessage(content="hi")])
    assert result.content == "done" and len(provider.requests) == 2
    assert "tools" in provider.options[0] and "tools" not in provider.options[1]
