"""Knowledge management binds the caller, never the retriever's author identity."""

from contextlib import asynccontextmanager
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


async def test_real_rename_command_accepts_internal_request_without_fabricating_an_ip(monkeypatch):
    from starlette.requests import Request

    from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
        KnowledgeSpaceMutationRepository,
    )
    from bisheng.knowledge.domain.services import knowledge_space_service as module

    request = Request({"type": "http", "method": "POST", "path": "/internal/assistant/knowledge", "headers": []})
    owner = object.__new__(module.KnowledgeSpaceService)
    owner.request = request
    owner.login_user = SimpleNamespace(user_id=20, user_name="employee", tenant_id=2)

    @asynccontextmanager
    async def session():
        yield object()

    monkeypatch.setattr(module, "get_async_db_session", session)
    monkeypatch.setattr(module, "get_current_tenant_id", lambda: 2)
    monkeypatch.setattr(
        KnowledgeSpaceMutationRepository, "get_space", AsyncMock(return_value=SimpleNamespace(name="Space"))
    )
    monkeypatch.setattr(
        KnowledgeSpaceMutationRepository,
        "get_formal_file",
        AsyncMock(
            return_value=SimpleNamespace(
                id=11,
                file_name="old.txt",
                file_level_path="",
                level=0,
            )
        ),
    )
    monkeypatch.setattr(KnowledgeSpaceMutationRepository, "resolve_folder_display_path", AsyncMock(return_value="/"))
    command = await owner.build_file_change_command(
        action="rename",
        space_id=7,
        resource_id=11,
        resource_type="file",
        name="new.txt",
    )
    assert command.applicant_user_id == 20
    assert command.ip_address is None
    assert command.action_snapshot["new_name"] == "new.txt"


def test_network_request_audit_ip_behavior_is_unchanged():
    from starlette.requests import Request

    from bisheng.utils import get_request_ip

    request = Request({"type": "http", "headers": [], "client": ("198.51.100.23", 12345)})
    assert get_request_ip(request) == "198.51.100.23"
