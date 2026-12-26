"""F021 T004: the workbench lists and searches any knowledge base the user can view.

覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-08, AC-18, AC-19
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.documents import Document

from bisheng.citation.domain.services.citation_prompt_helper import CitationRegistryCollector
from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError
from bisheng.core.config.settings import AgentKnowledgeSearchConf
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
from bisheng.knowledge.domain.services import knowledge_space_service
from bisheng.linsight.domain.services.tool_assembly import ToolAssemblyRequest, assemble_tools
from bisheng.workstation.domain.services import chat_service as module

USER = SimpleNamespace(user_id=42)
ROWS = {
    7: SimpleNamespace(id=7, name="制度库", description="", type=3),
    8: SimpleNamespace(id=8, name="保密库", description="", type=3),
    9: SimpleNamespace(id=9, name="旧个人库", description="", type=2),
    10: SimpleNamespace(id=10, name="问答库", description="", type=1),
}


@pytest.fixture
def env(monkeypatch):
    from test.fixtures.kb_tool_stub import stub_citation_registry_db

    stub_citation_registry_db(monkeypatch)
    doc = Document(page_content="7.3%", metadata={"knowledge_id": 7, "document_id": 1, "document_name": "a.pdf"})
    state = SimpleNamespace(query=AsyncMock(return_value=([], [doc], [])), pages=AsyncMock(), init={})
    monkeypatch.setattr(module.WorkStationService, "queryChunksFromDB", state.query)
    monkeypatch.setattr(module, "cache_citation_registry_items", AsyncMock())
    monkeypatch.setattr(module, "_agent_search_conf", AsyncMock(return_value=AgentKnowledgeSearchConf()))
    monkeypatch.setattr(module, "_rerank_documents", AsyncMock(side_effect=lambda docs, *a, **k: (docs, False, None)))
    monkeypatch.setattr(
        module.knowledge_imp.KnowledgeUtils,
        "format_retrieved_chunk",
        staticmethod(lambda doc, kb_name="": f"[{kb_name}] {doc.page_content}"),
        raising=False,
    )
    monkeypatch.setattr(
        KnowledgeDao, "aget_list_by_ids", AsyncMock(side_effect=lambda ids: [ROWS[i] for i in ids if i in ROWS])
    )
    monkeypatch.setattr(
        KnowledgeRag, "afilter_usable_knowledge_ids", AsyncMock(side_effect=lambda user, ids: set(ids) - {8})
    )

    class Spaces:
        def __init__(self, request, login_user):
            state.init = {"request": request, "login_user": login_user}
            self.list_visible_spaces = state.pages

    monkeypatch.setattr(knowledge_space_service, "KnowledgeSpaceService", Spaces)
    return state


async def _tools(**kwargs):
    request = ToolAssemblyRequest(user_id=42, login_user=USER, citation_collector=CitationRegistryCollector(), **kwargs)
    return {tool.name: tool for tool in (await assemble_tools(request)).tools}


async def _search(args):
    items = json.loads(await (await _tools(knowledge_discovery=True))["search_knowledge_bases"].ainvoke(args))
    return items[0]["retrieval_summary"], items[1:]


async def test_same_two_tools_whatever_the_user_picked(env):
    plain = await _tools(knowledge_discovery=True)
    picked = await _tools(knowledge_discovery=True, knowledge_bases_info=[{"id": 7, "name": "制度库"}])
    assert list(plain) == ["list_knowledge_bases", "search_knowledge_bases"]
    for name, tool in plain.items():
        assert tool.description == picked[name].description
        assert tool.args_schema.model_json_schema() == picked[name].args_schema.model_json_schema()
        assert "制度库" not in picked[name].description


async def test_open_api_has_no_list_tool(env):
    assert await _tools(channel="open_api") == {}
    info = [{"id": 7, "name": "制度库", "source": "space"}]
    tools = await _tools(channel="open_api", knowledge_bases_info=info)
    assert list(tools) == ["search_knowledge_bases"]
    items = json.loads(await tools["search_knowledge_bases"].ainvoke({"knowledge_base_ids": ["10"], "query": "q"}))
    assert "available ids: ['7']" in items[0]["retrieval_summary"]["notes"][0]
    env.query.assert_not_awaited()


async def test_search_any_viewable_base_and_name_it(env):
    summary, chunks = await _search({"knowledge_base_ids": ["7", "10"], "query": "占比"})
    param = env.query.await_args.kwargs["use_knowledge_param"]
    assert (param.knowledge_space_ids, param.organization_knowledge_ids) == ([7], [10])
    assert summary["matched"] == 1 and summary["notes"] == []
    assert "[制度库] 7.3%" in str(chunks)


async def test_refusals_read_the_same_and_other_bases_are_searched(env):
    notes = []
    for refused in ("8", "9", "999", "9" * 40, "abc"):
        summary, _ = await _search({"knowledge_base_ids": ["7", refused], "query": "q"})
        assert env.query.await_args.kwargs["use_knowledge_param"].knowledge_space_ids == [7]
        notes.append(summary["notes"][0].replace(refused, "X"))
    assert len(set(notes)) == 1
    env.query.reset_mock()
    await _search({"knowledge_base_ids": ["8"], "query": "q"})
    env.query.assert_not_awaited()


@pytest.mark.parametrize("args", [{}, {"knowledge_base_ids": []}, {"knowledge_base_ids": None}])
async def test_search_without_ids_is_refused(env, args):
    summary, chunks = await _search({"query": "q", **args})
    assert "knowledge_base_ids is required" in summary["notes"][0] and chunks == []
    env.query.assert_not_awaited()


async def test_a_failed_permission_check_searches_nothing(env, monkeypatch):
    monkeypatch.setattr(KnowledgeRag, "afilter_usable_knowledge_ids", AsyncMock(side_effect=RuntimeError("fga down")))
    tool = (await _tools(knowledge_discovery=True))["search_knowledge_bases"]
    assert "error" in json.loads(await tool.ainvoke({"knowledge_base_ids": ["7"], "query": "q"}))
    env.query.assert_not_awaited()


async def _list(args):
    return json.loads(await (await _tools(knowledge_discovery=True))["list_knowledge_bases"].ainvoke(args))


async def test_list_pages_through_the_picker_query(env):
    space = SimpleNamespace(id=7, name="制度库", description="说" * 500)
    env.pages.return_value = SimpleNamespace(data=[space], has_more=True, next_cursor="c2")
    result = await _list({"keyword": " 制度 ", "cursor": ""})
    assert env.init == {"request": None, "login_user": USER}
    assert env.pages.await_args.kwargs == {"keyword": "制度", "cursor": None, "page_size": 20, "name_only": True}
    assert result["knowledge_bases"] == [{"id": "7", "name": "制度库", "description": "说" * 200}]
    assert (result["has_more"], result["next_cursor"]) == (True, "c2") and "note" not in result


async def test_list_says_when_an_empty_page_is_not_the_end(env):
    env.pages.return_value = SimpleNamespace(data=[], has_more=True, next_cursor="c2")
    assert "next_cursor" in (await _list({}))["note"]
    env.pages.return_value = SimpleNamespace(data=[], has_more=False, next_cursor=None)
    assert "note" not in await _list({})


@pytest.mark.parametrize("error", [KnowledgeSpaceInvalidCursorError(), RuntimeError("db down")])
async def test_list_failure_is_not_an_empty_list(env, error):
    env.pages.side_effect = error
    result = await _list({"cursor": "x"})
    assert result["error"] and "knowledge_bases" not in result
