"""Real locked-version graphs enforce the assistant's capability boundary."""

import pytest
from deepagents.backends.filesystem import FilesystemBackend
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from bisheng.core.config.settings import LinsightConf
from bisheng.linsight.domain.services.agent_factory import create_assistant_agent
from test.assistant.fixtures.scripted_model import ScriptedModel


@pytest.fixture(autouse=True)
def runtime_config(monkeypatch):
    from bisheng.common.services.config_service import ConfigService

    monkeypatch.setattr(ConfigService, "get_linsight_conf", lambda self: LinsightConf())


async def test_real_graph_calls_file_tool_and_preserves_builder_prefix(tmp_path):
    provider = ScriptedModel(
        replies=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "write-1",
                        "name": "write_file",
                        "args": {"file_path": "/output/result.txt", "content": "hello"},
                    }
                ],
            ),
            AIMessage(content="done"),
        ]
    )
    graph = await create_assistant_agent(
        model=provider,
        tools=[],
        backend=FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True),
        system_prompt="BUILDER EXACT",
        context_window={"usable_input": 32000},
    )
    result = await graph.ainvoke({"messages": [HumanMessage(content="write the file")]})
    assert (tmp_path / "output/result.txt").read_text() == "hello"
    assert result["messages"][-1].content == "done"
    assert any(isinstance(m, ToolMessage) for m in result["messages"])
    assert provider.requests[0][0].content.startswith("BUILDER EXACT")
    prompt = provider.requests[0][0].content
    assert "深度研究模式" not in prompt and "日常模式" not in prompt
    assert len(provider.requests) == 2


async def test_real_graph_binds_exactly_six_file_tools(tmp_path):
    provider = ScriptedModel(profile={"tool_calling": True}, replies=[AIMessage(content="done")])
    graph = await create_assistant_agent(
        model=provider,
        tools=[],
        backend=FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True),
        system_prompt="BUILDER",
        context_window={"usable_input": 32000},
    )
    await graph.ainvoke({"messages": [HumanMessage(content="hi")]})
    names = {item["function"]["name"] for item in provider.options[0]["tools"]}
    assert names == {"ls", "read_file", "write_file", "edit_file", "glob", "grep"}


async def test_unknown_context_keeps_shared_protections_without_modifying_provider_profile(tmp_path, monkeypatch):
    from bisheng.linsight.domain.services.context_budget import BishengSummarizationMiddleware

    original_init = BishengSummarizationMiddleware.__init__
    budgets = []

    def record_init(self, model, backend, usable_input):
        budgets.append(usable_input)
        original_init(self, model, backend, usable_input)

    monkeypatch.setattr(BishengSummarizationMiddleware, "__init__", record_init)
    provider = ScriptedModel(replies=[AIMessage(content="done")])
    graph = await create_assistant_agent(
        model=provider,
        tools=[],
        backend=FilesystemBackend(root_dir=str(tmp_path), virtual_mode=True),
        system_prompt="BUILDER",
        context_window={},
    )
    result = await graph.ainvoke({"messages": [HumanMessage(content="hi")]})
    assert result["messages"][-1].content == "done" and provider.profile is None
    assert budgets == [None]
