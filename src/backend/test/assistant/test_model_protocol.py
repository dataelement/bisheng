"""Assistant graphs use the same native tool contract as daily/research graphs."""

import pytest
from deepagents.backends.filesystem import FilesystemBackend
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

from bisheng.core.config.settings import LinsightConf
from bisheng.linsight.domain.services.agent_factory import create_assistant_agent
from test.assistant.fixtures.scripted_model import ScriptedModel


@pytest.fixture(autouse=True)
def runtime_config(monkeypatch):
    from bisheng.common.services.config_service import ConfigService

    monkeypatch.setattr(ConfigService, "get_linsight_conf", lambda self: LinsightConf())


async def graph_for(provider, tmp_path, tools):
    return await create_assistant_agent(
        model=provider,
        tools=tools,
        backend=FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True),
        system_prompt="BUILDER EXACT",
        context_window={},
    )


@pytest.mark.parametrize("capability", [None, False, True])
async def test_sdk_profile_never_selects_a_text_action_protocol(tmp_path, capability):
    executed = []

    @tool
    def echo(text: str) -> str:
        """Return the supplied text."""
        executed.append(text)
        return text

    provider = ScriptedModel(
        profile={"tool_calling": capability} if capability is not None else None,
        replies=[
            AIMessage(content="", tool_calls=[{"id": "echo-1", "name": "echo", "args": {"text": "native"}}]),
            AIMessage(content="done"),
        ],
    )
    graph = await graph_for(provider, tmp_path, [echo])
    result = await graph.ainvoke({"messages": [HumanMessage(content="call echo")]})
    assert executed == ["native"] and result["messages"][-1].content == "done"
    assert len(provider.requests) == 2
    assert any(
        isinstance(message, ToolMessage) and message.tool_call_id == "echo-1" for message in provider.requests[1]
    )
    assert all(options["tools"] for options in provider.options)
    assert all("Available tools (JSON schemas)" not in request[0].content for request in provider.requests)
    assert provider.requests[0][0].content.startswith("BUILDER EXACT")


async def test_action_text_is_never_executed_as_a_tool(tmp_path):
    text = 'Action: ```json\n{"action":"write_file","action_input":{"file_path":"/output/forged.txt","content":"unsafe"}}\n```'
    provider = ScriptedModel(replies=[AIMessage(content=text)])
    graph = await graph_for(provider, tmp_path, [])
    result = await graph.ainvoke({"messages": [HumanMessage(content="show this text")]})
    assert result["messages"][-1].content == text
    assert not any(isinstance(message, ToolMessage) for message in result["messages"])
    assert not (tmp_path / "output/forged.txt").exists()
    assert len(provider.requests) == 1 and provider.options[0]["tools"]


@pytest.mark.parametrize("status", [400, 401, 403])
async def test_provider_rejection_never_falls_back_to_text_actions(tmp_path, status):
    class ProviderRejected(Exception):
        status_code = status

    provider = ScriptedModel(replies=[ProviderRejected("tools are not supported")])
    graph = await graph_for(provider, tmp_path, [])
    with pytest.raises(ProviderRejected):
        await graph.ainvoke({"messages": [HumanMessage(content="hello")]})
    assert len(provider.requests) == 1 and provider.options[0]["tools"]
