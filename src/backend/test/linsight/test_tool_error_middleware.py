"""F006 T304: tool exceptions become error results; interrupts and ``task`` pass (AC-40, AC-41)."""

import json

import pytest
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import interrupt

from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.linsight.domain.services.tool_error_middleware import ToolErrorToMessageMiddleware
from bisheng_langchain.gpts.tools.image_generation.tool import ImageEditRejected


class _Fake(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def _call(name, call_id="c1", **args):
    return {"name": name, "args": args, "id": call_id}


@tool
def boom(x: str) -> str:
    """Always fails."""
    raise RuntimeError("backend exploded")


@tool
def refused(x: str) -> str:
    """Refused by the personal switch."""
    raise PermissionError("Tool is turned off for this account")


@tool
def ask(q: str) -> str:
    """Asks the user."""
    return str(interrupt(q))


@tool
def task(description: str) -> str:
    """Delegates."""
    raise ValueError("context overflow from the subagent")


def _agent(messages, tools, checkpointer=None):
    return create_agent(
        _Fake(messages=iter(messages)),
        tools=tools,
        middleware=[ToolErrorToMessageMiddleware()],
        checkpointer=checkpointer,
    )


@pytest.mark.asyncio
async def test_a_plain_exception_becomes_an_error_message_and_the_run_continues():
    agent = _agent([AIMessage(content="", tool_calls=[_call("boom", x="1")]), AIMessage(content="done")], [boom])
    out = await agent.ainvoke({"messages": [("user", "hi")]})
    result = next(m for m in out["messages"] if isinstance(m, ToolMessage))
    assert result.status == "error"
    assert "boom" in result.content
    assert "backend exploded" not in result.content  # internal detail stays in the log
    assert out["messages"][-1].content == "done"


@pytest.mark.asyncio
async def test_a_permission_refusal_reaches_the_agent_with_its_reason():
    agent = _agent([AIMessage(content="", tool_calls=[_call("refused", x="1")]), AIMessage(content="ok")], [refused])
    out = await agent.ainvoke({"messages": [("user", "hi")]})
    result = next(m for m in out["messages"] if isinstance(m, ToolMessage))
    assert result.status == "error"
    assert "Tool is turned off for this account" in result.content


async def test_image_edit_rejection_gives_safe_guidance_to_agent_and_history():
    @tool
    def image_generation(query: str) -> str:
        """Edit an image."""
        raise ImageEditRejected("private upstream detail")

    call = _call("image_generation", query="poster")
    agent = _agent([AIMessage(content="", tool_calls=[call]), AIMessage(content="ok")], [image_generation])
    out = await agent.ainvoke({"messages": [("user", "hi")]})
    result = next(m for m in out["messages"] if isinstance(m, ToolMessage))
    assert result.status == "error" and "private upstream detail" not in result.content
    payload = json.loads(result.content)
    assert "参考图" in payload["error"] and "/images/edits" in payload["error"]
    assert payload["reference_id"]
    assert FailureContextAdapter.public_tool_result(payload, failed=True) == payload


@pytest.mark.asyncio
async def test_a_hitl_interrupt_is_not_swallowed():
    agent = _agent(
        [AIMessage(content="", tool_calls=[_call("ask", q="which?")]), AIMessage(content="after")],
        [ask],
        checkpointer=InMemorySaver(),
    )
    out = await agent.ainvoke({"messages": [("user", "hi")]}, config={"configurable": {"thread_id": "t"}})
    assert "__interrupt__" in out
    assert not [m for m in out["messages"] if isinstance(m, ToolMessage)]


@pytest.mark.asyncio
async def test_task_errors_are_left_to_the_outer_overflow_handler():
    agent = _agent([AIMessage(content="", tool_calls=[_call("task", description="d")])], [task])
    with pytest.raises(ValueError, match="context overflow"):
        await agent.ainvoke({"messages": [("user", "hi")]})


def test_sync_path_converts_too():
    agent = _agent([AIMessage(content="", tool_calls=[_call("boom", x="1")]), AIMessage(content="done")], [boom])
    out = agent.invoke({"messages": [("user", "hi")]})
    assert next(m for m in out["messages"] if isinstance(m, ToolMessage)).status == "error"
