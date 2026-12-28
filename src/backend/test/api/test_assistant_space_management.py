"""Knowledge management binds the caller, never the retriever's author identity."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from bisheng.api.services.assistant_agent import AssistantAgent


@pytest.mark.parametrize("knowledge_auth", [True, False])
@pytest.mark.parametrize("allow_management", [True, False])
async def test_space_management_is_bound_to_runtime_user_even_with_shared_retrieval(knowledge_auth, allow_management):
    agent = object.__new__(AssistantAgent)
    agent.assistant = SimpleNamespace(
        id="assistant-test",
        name="assistant",
        tenant_id=1,
        user_id=10,
        knowledge_auth=knowledge_auth,
    )
    agent.invoke_user_id = 20
    agent.allow_knowledge_management = allow_management
    agent.llm = object()
    agent.knowledge_retriever = {"max_content": 1000}
    agent.citation_registry_collector = SimpleNamespace(clear=lambda: None, list_items=list)
    management = SimpleNamespace(name="bisheng_knowledge_file_rename")
    builder = AsyncMock(return_value=[management])
    with (
        patch(
            "bisheng.api.services.assistant_agent.AssistantLinkDao.get_assistant_link",
            AsyncMock(
                return_value=[SimpleNamespace(tool_id=None, knowledge_id=7)],
            ),
        ),
        patch(
            "bisheng.knowledge.domain.models.knowledge.KnowledgeDao.get_list_by_ids",
            return_value=[
                SimpleNamespace(id=7, type=3, name="selected"),
            ],
        ),
        patch(
            "bisheng.knowledge.domain.services.space_flow_retrieval.abuild_scoped_login_user",
            AsyncMock(
                return_value=SimpleNamespace(user_id=20),
            ),
        ),
        patch(
            "bisheng.knowledge.domain.knowledge_rag.KnowledgeRag.afilter_usable_knowledge_ids",
            AsyncMock(return_value=set()),
        ),
        patch(
            "bisheng.knowledge.domain.services.space_flow_retrieval.build_space_knowledge_tool",
            return_value=SimpleNamespace(name="search"),
        ),
        patch("bisheng.api.services.assistant_agent.build_assistant_space_tools", builder, create=True),
        patch.object(AssistantAgent, "wrap_citation_tool", lambda self, tool: tool),
        patch.object(AssistantAgent, "_resolve_kb_name_by_id", staticmethod(lambda ids: {})),
    ):
        await agent.init_tools()
    if allow_management:
        assert management in agent.tools, "The native assistant has no knowledge management entry"
        builder.assert_awaited_once_with(user_id=20, tenant_id=1, space_ids=[7])
    else:
        assert management not in agent.tools, "Untrusted/public assistant entry acquired management tools"
        builder.assert_not_awaited()
