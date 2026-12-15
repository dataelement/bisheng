import pytest
from deepagents.backends.filesystem import FilesystemBackend
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

from bisheng.common.errcode.chat import LLMExecutionError
from bisheng.core.config.settings import LinsightConf
from bisheng.linsight.domain.services.agent_factory import create_assistant_agent
from bisheng_langchain.gpts.tools.calculator.tool import calculator


class Model(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture(autouse=True)
def runtime_config(monkeypatch):
    from bisheng.common.services.config_service import ConfigService

    monkeypatch.setattr(ConfigService, "get_linsight_conf", lambda self: LinsightConf())


async def run_calls(bound, *args):
    calls = [
        AIMessage(content="", tool_calls=[{"name": bound.name, "id": str(i), "args": a}]) for i, a in enumerate(args)
    ]
    agent = await create_assistant_agent(
        model=Model(responses=[*calls, AIMessage(content="done")]),
        tools=[bound],
        backend=FilesystemBackend(),
        system_prompt="test",
        context_window={},
    )
    result = await agent.ainvoke({"messages": [HumanMessage(content="test")]})
    return [m for m in result["messages"] if isinstance(m, ToolMessage)]


@pytest.mark.parametrize("depth", [0, 1, 2, 17])
async def test_only_redundant_envelopes_are_removed(depth):
    args = {"expression": "40+2"}
    for _ in range(depth):
        args = {"arguments": args}
    (reply,) = await run_calls(calculator, args)
    assert (reply.content, reply.tool_call_id, reply.status) == ("42", "0", "success")


async def test_optional_parameters_do_not_silently_fall_back_to_defaults():
    @tool
    def lookup(city: str = "default") -> str:
        """Look up a city."""
        return city

    first, second = await run_calls(lookup, {"arguments": {"city": "Shanghai"}}, {"arguments": {"other": "value"}})
    assert first.content == "Shanghai"
    assert second.status == "error"


async def test_open_schema_keeps_undeclared_arguments():
    from pydantic import BaseModel, ConfigDict

    class OpenInput(BaseModel):
        model_config = ConfigDict(extra="allow")
        text: str = "default"

    @tool(args_schema=OpenInput)
    def read_form(**values) -> str:
        """Read fields including custom keys."""
        return f"{values['text']}:{values['arguments']['text']}"

    (reply,) = await run_calls(read_form, {"arguments": {"text": "payload"}})
    assert reply.content == "default:payload"


async def test_declared_arguments_is_a_business_field():
    @tool
    def echo(arguments: dict, text: str = "default") -> str:
        """Read arguments without promoting nested fields."""
        return f"{text}:{arguments['text']}"

    (reply,) = await run_calls(echo, {"arguments": {"text": "payload"}})
    assert reply.content == "default:payload"


@pytest.mark.parametrize(
    "invalid",
    [
        {"arguments": {"expression": "40+2"}, "user_id": "private"},
        {"arguments": {"expression": "40+2", "user_id": "private"}},
        {"arguments": "private"},
        {"arguments": {"expression": ["private"]}},
    ],
)
async def test_ambiguous_or_invalid_arguments_do_not_execute_or_echo_values(invalid):
    failure, success = await run_calls(calculator, invalid, {"expression": "1+1"})
    assert failure.status == "error" and "private" not in failure.content
    assert success.content == "2"


async def test_repeated_invalid_arguments_stop_before_another_model_reply():
    with pytest.raises(LLMExecutionError) as error:
        await run_calls(calculator, {"arguments": "private"}, {"arguments": {"unknown": "private"}})
    assert "private" not in str(error.value)


async def test_tool_execution_errors_still_propagate():
    @tool
    def broken(value: str) -> str:
        """Fail after validating the input."""
        raise RuntimeError("unavailable")

    with pytest.raises(RuntimeError, match="unavailable"):
        await run_calls(broken, {"arguments": {"value": "test"}})


async def test_public_argument_validation_preserves_trusted_state_injection():
    from typing import Annotated

    from langgraph.prebuilt import InjectedState

    @tool
    def read_turn(text: str, messages: Annotated[list, InjectedState("messages")]) -> str:
        """Read a public argument and trusted history."""
        return f"{text}:{messages[0].content}"

    (reply,) = await run_calls(read_turn, {"arguments": {"text": "value"}})
    assert reply.content == "value:test"
