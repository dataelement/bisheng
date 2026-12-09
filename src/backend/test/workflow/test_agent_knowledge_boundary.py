"""Agent-node KB tools require the same checked author/runtime policy as RAG."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest


@pytest.mark.parametrize(
    "toggle,identity",
    [(False, 22), (True, 7)],
)
def test_agent_only_initializes_authorized_ordinary_kbs(monkeypatch, toggle, identity):
    from bisheng.knowledge.domain.services import workflow_knowledge_authorization as auth
    from bisheng.tool.domain.langchain.knowledge import KnowledgeRetrieverTool
    from bisheng.workflow.nodes.agent.agent import AgentNode

    node = object.__new__(AgentNode)
    node.user_id = 7
    node.flow_user_id = 22
    node.tenant_id = 1
    node._knowledge_type = "knowledge"
    node._knowledge_ids = [11, 99]
    node._knowledge_auth = toggle
    node._llm = object()
    authorizer = Mock(return_value=[11])
    build = Mock(return_value=SimpleNamespace(name="kb11", knowledge_retriever_tool=KnowledgeRetrieverTool()))
    monkeypatch.setattr(auth, "authorized_knowledge_ids", authorizer)
    monkeypatch.setattr("bisheng.workflow.nodes.agent.agent.ToolExecutor.init_knowledge_tool_sync", build)
    result = node._init_knowledge_tools({})
    authorizer.assert_called_once_with(
        identity_user_id=identity,
        tenant_id=1,
        knowledge_ids=[11, 99],
        access_scope="per_user" if toggle else "shared",
    )
    assert len(result) == 1
    assert build.call_args.args[1] == 11
    authorizer.return_value = []
    build.reset_mock()
    assert node._init_knowledge_tools({}) == []
    build.assert_not_called()


@pytest.mark.parametrize("native", [False, True])
async def test_cached_tool_rechecks_creator_before_every_retrieval(monkeypatch, native):
    from bisheng.knowledge.domain.services import workflow_knowledge_authorization as auth
    from bisheng.tool.domain.langchain.knowledge import KnowledgeRetrieverTool

    authority = AsyncMock(side_effect=[[11], [], RuntimeError("permission service unavailable")])
    monkeypatch.setattr(auth, "aauthorized_knowledge_ids", authority)
    monkeypatch.setattr(auth.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=SimpleNamespace(type=0)))
    retrieve = AsyncMock(return_value=["authorized result"])
    monkeypatch.setattr(KnowledgeRetrieverTool, "_arun", retrieve)
    tool = auth.AuthorizedKnowledgeRetrieverTool(
        retriever=KnowledgeRetrieverTool(),
        knowledge_id=11,
        identity_user_id=22,
        tenant_id=1,
        invoke_user_id=7,
        access_scope="shared",
    )
    if native:
        import asyncio

        assert await asyncio.to_thread(tool._run, "q") == ["authorized result"]
    else:
        assert await tool._arun("q") == ["authorized result"]
    assert await tool._arun("q") == []
    with pytest.raises(RuntimeError, match="permission service unavailable"):
        await tool._arun("q")
    assert retrieve.await_count == 1
    assert all(call.kwargs["identity_user_id"] == 22 for call in authority.await_args_list)


async def test_migrated_space_tool_cannot_use_the_ordinary_unfiltered_retriever(monkeypatch):
    from bisheng.knowledge.domain.services import space_flow_retrieval as spaces
    from bisheng.knowledge.domain.services import workflow_knowledge_authorization as auth
    from bisheng.tool.domain.langchain.knowledge import KnowledgeRetrieverTool

    monkeypatch.setattr(auth, "aauthorized_knowledge_ids", AsyncMock(return_value=[11]))
    monkeypatch.setattr(auth.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=SimpleNamespace(type=3)))
    scoped = AsyncMock(return_value=[])
    monkeypatch.setattr(spaces, "_aretrieve_space_with_session", scoped)
    native = AsyncMock(side_effect=AssertionError("unfiltered collection read"))
    monkeypatch.setattr(KnowledgeRetrieverTool, "_arun", native)
    tool = auth.AuthorizedKnowledgeRetrieverTool(
        retriever=KnowledgeRetrieverTool(),
        knowledge_id=11,
        identity_user_id=22,
        tenant_id=1,
        invoke_user_id=7,
        access_scope="shared",
    )
    assert await tool._arun("q") == []
    assert scoped.await_args.kwargs["identity_user_id"] == 22
    assert scoped.await_args.kwargs["invoke_user_id"] == 7
    native.assert_not_awaited()
