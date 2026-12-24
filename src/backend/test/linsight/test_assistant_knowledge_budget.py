# ruff: noqa: F811
"""Real graph offloads full results before presenting a bounded preview (AC-10..12)."""

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

from bisheng.common.services.config_service import ConfigService
from bisheng.core.config.settings import LinsightConf
from bisheng.linsight.domain.services.agent_factory import create_assistant_agent
from test.assistant.fixtures.scripted_model import ScriptedModel
from test.assistant.test_executor_bridge import backend  # noqa: F401


async def test_full_tail_is_available_in_workspace_after_budget_offload(backend, monkeypatch):
    monkeypatch.setattr(ConfigService, "get_linsight_conf", lambda self: LinsightConf())
    payload = "证据\n" * 10000 + "TAIL_SENTINEL"

    @tool
    def search_knowledge_base(query: str) -> str:
        """Return authorized evidence."""
        return payload

    model = ScriptedModel(
        profile={"tool_calling": True},
        replies=[
            AIMessage(
                content="", tool_calls=[{"id": "search1", "name": "search_knowledge_base", "args": {"query": "q"}}]
            ),
            AIMessage(content="done"),
        ],
    )
    graph = await create_assistant_agent(
        model=model,
        tools=[search_knowledge_base],
        backend=backend,
        system_prompt="BUILDER",
        context_window={"usable_input": 32000},
    )
    result = await graph.ainvoke({"messages": [HumanMessage(content="search")]})
    output = next(message for message in result["messages"] if isinstance(message, ToolMessage))
    assert "large_tool_results" in output.content
    assert backend._materialize("large_tool_results/search1").decode() == payload
    assert backend.writes["large_tool_results/search1"].role == "tool_result"
