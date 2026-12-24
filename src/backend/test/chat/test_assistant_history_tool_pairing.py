"""Assistant history must never send a tool result without its tool_calls message (DeepSeek answers 400)."""

from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from bisheng.api.services.assistant_agent import AssistantAgent
from bisheng.chat_session.application.chat.client import ChatClient

drop_unpaired_tool_messages = ChatClient.drop_unpaired_tool_messages
turn_messages = ChatClient.turn_messages


def _call(call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": "sql", "args": {}, "id": call_id}])


def _result(call_id: str) -> ToolMessage:
    return ToolMessage(content="x" * 50, tool_call_id=call_id)


def _round(question: str, *call_ids: str) -> list:
    messages = [HumanMessage(content=question)]
    for call_id in call_ids:
        messages += [_call(call_id), _result(call_id)]
    return [*messages, AIMessage(content="answer")]


async def _trim(messages: list, max_token: int) -> list:
    agent = SimpleNamespace(
        cl100k_base=lambda: SimpleNamespace(encode=list),  # one token per character
        assistant=SimpleNamespace(max_token=max_token),
    )
    return await AssistantAgent.trim_messages(agent, messages)


async def test_trim_drops_whole_rounds():
    messages = _round("q1", "a", "b") + _round("q2", "c") + [HumanMessage(content="q3")]
    # Room for the second round and the question only; the old code cut inside round one and left a tool first.
    trimmed = await _trim(messages, 150)
    assert trimmed == messages[6:]
    assert isinstance(trimmed[0], HumanMessage)


async def test_trim_keeps_the_question_when_nothing_fits():
    messages = [*_round("q1", "a"), HumanMessage(content="q2")]
    assert await _trim(messages, 1) == messages[-1:]


async def test_current_question_does_not_consume_the_history_budget():
    messages = [HumanMessage(content="q" * 40), AIMessage(content="a" * 40), HumanMessage(content="x" * 60)]
    assert await _trim(messages, 100) == messages


def test_reused_call_ids_cannot_pair_results_across_history_rounds():
    messages = [_result("a"), HumanMessage(content="q"), _call("a"), AIMessage(content="answer")]
    assert drop_unpaired_tool_messages(messages) == [messages[1], messages[-1]]


def test_turn_messages_after_trimmed_inputs():
    # run() returns the trimmed inputs plus this turn; the caller's history is longer than the trimmed inputs.
    trimmed_inputs = [HumanMessage(content="q")]
    turn = [_call("a"), _result("a")]
    assert turn_messages(trimmed_inputs + turn + [AIMessage(content="answer")]) == turn


def test_drop_unpaired_tool_messages():
    messages = [
        _result("orphan"),  # its tool_calls message was never stored
        HumanMessage(content="q"),
        _call("open"),  # no result stored
        _call("a"),
        _result("a"),
        AIMessage(content="answer"),
    ]
    assert drop_unpaired_tool_messages(messages) == messages[1:2] + messages[3:]
