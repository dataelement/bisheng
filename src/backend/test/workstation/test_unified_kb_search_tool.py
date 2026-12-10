"""F002 T006: the one knowledge search tool — count, whitelist, tags, rerank, summary.

覆盖 AC: AC-03, AC-08, AC-09, AC-10, AC-11, AC-12, AC-13, AC-17, AC-19, AC-20, AC-21, AC-22, AC-26
"""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.documents import Document

from bisheng.citation.domain.services.citation_prompt_helper import CitationRegistryCollector
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.core.config.settings import AgentKnowledgeSearchConf
from bisheng.knowledge.domain.services.knowledge_space_tag_filter_service import KnowledgeSpaceTagFilterService
from bisheng.workstation.domain.services import chat_service as module


@pytest.fixture(autouse=True)
def _no_citation_db(monkeypatch):
    from test.fixtures.kb_tool_stub import stub_citation_registry_db

    stub_citation_registry_db(monkeypatch)


KBS = [
    {"id": 7, "name": "制度库", "source": "space"},
    {"id": 8, "name": "财务库", "source": "space", "selected_tag_id": 99},
]


def _doc(kb, i):
    return Document(
        page_content=f"chunk-{kb}-{i}",
        metadata={"knowledge_id": kb, "document_id": i, "document_name": f"file-{i}.pdf"},
    )


@pytest.fixture
def env(monkeypatch):
    docs = [_doc(7, i) for i in range(1, 31)]
    state = SimpleNamespace(
        query=AsyncMock(return_value=([], docs, [])),
        resolve=AsyncMock(return_value=None),
        rerank_model_id=None,
        rerank=None,
        docs=docs,
    )
    monkeypatch.setattr(module.WorkStationService, "queryChunksFromDB", state.query)
    monkeypatch.setattr(KnowledgeSpaceTagFilterService, "resolve_candidate_file_ids", state.resolve)
    monkeypatch.setattr(module, "cache_citation_registry_items", AsyncMock())

    def fake_format(doc, kb_name=""):
        return (
            f"{{<knowledge_base_id>{doc.metadata.get('knowledge_id')}</knowledge_base_id>"
            f"<file_title>{doc.metadata.get('document_name', '')}</file_title>\n"
            f"<paragraph_content>{doc.page_content}</paragraph_content>}}"
        )

    # The unit harness replaces knowledge_imp with a placeholder module.
    monkeypatch.setattr(
        module.knowledge_imp.KnowledgeUtils, "format_retrieved_chunk", staticmethod(fake_format), raising=False
    )

    async def knowledge_llm(*args, **kwargs):
        return SimpleNamespace(rerank_model_id=state.rerank_model_id)

    async def get_rerank(**kwargs):
        state.rerank_kwargs = kwargs
        return state.rerank

    monkeypatch.setattr(module.LLMService, "aget_knowledge_llm", knowledge_llm)
    monkeypatch.setattr(module.LLMService, "get_bisheng_rerank", get_rerank)
    return state


async def _call(args, app_type=ApplicationTypeEnum.DAILY_CHAT):
    tool = await module._build_knowledge_search_tool(
        KBS, SimpleNamespace(user_id=42), CitationRegistryCollector(), app_type=app_type
    )
    # Plain-args invocation of a content_and_artifact tool returns the content only.
    return json.loads(await tool.ainvoke(args))


def _chunks(items):
    return [item for item in items if isinstance(item, str) and "<paragraph_content>" in item]


async def test_default_top_k_from_settings(env):
    items = await _call({"query": "q"})
    summary = items[0]["retrieval_summary"]
    assert summary["matched"] == 30 and summary["returned"] == 10
    assert len(_chunks(items)) == 10


async def test_top_k_capped(env, monkeypatch):
    async def small():
        return AgentKnowledgeSearchConf(default_top_k=3, max_top_k=5)

    monkeypatch.setattr(module, "_agent_search_conf", small)
    assert len(_chunks(await _call({"query": "q", "top_k": 40}))) == 5
    assert len(_chunks(await _call({"query": "q", "top_k": "2"}))) == 2
    # A malformed count falls back to the default instead of failing the call.
    assert len(_chunks(await _call({"query": "q", "top_k": "lots"}))) == 3


async def test_summary_line_first(env):
    items = await _call({"query": "q"})
    assert set(items[0]) == {"retrieval_summary"}
    assert items[0]["retrieval_summary"]["reranked"] is False


async def test_out_of_whitelist_rejected(env):
    items = await _call({"query": "q", "knowledge_base_ids": ["7", "666"]})
    params = env.query.await_args.kwargs["use_knowledge_param"]
    assert params.knowledge_space_ids == [7]
    assert "666" in items[0]["retrieval_summary"]["notes"][0]

    env.query.reset_mock()
    items = await _call({"query": "q", "knowledge_base_ids": ["666"]})
    env.query.assert_not_awaited()
    assert items[0]["retrieval_summary"]["returned"] == 0


async def test_tags_passed_as_candidates(env):
    env.resolve.side_effect = [[1, 2], [3]]
    await _call(
        {
            "query": "q",
            "filters": {
                "knowledge_base_filters": [{"knowledge_base_id": "7", "tags": ["制度"], "tag_match_mode": "all"}]
            },
        }
    )
    # KB 7: the model's tags; KB 8: only its pinned tag (agent gave none for it).
    assert env.resolve.await_args_list[0].args == (7, ["制度"], "ALL", None)
    assert env.resolve.await_args_list[1].args == (8, None, "ANY", 99)
    assert env.query.await_args.kwargs["candidate_file_ids"] == {7: [1, 2], 8: [3]}


async def test_no_tags_no_scope(env):
    await _call({"query": "q", "knowledge_base_ids": ["7"]})
    env.resolve.assert_not_awaited()
    assert env.query.await_args.kwargs["candidate_file_ids"] is None


async def test_no_rerank_when_unconfigured(env):
    items = await _call({"query": "q"})
    assert items[0]["retrieval_summary"]["reranked"] is False
    assert "chunk-7-1" in _chunks(items)[0]


async def test_rerank_orders_across_kbs(env):
    env.rerank_model_id = 5
    env.rerank = SimpleNamespace(acompress_documents=AsyncMock(side_effect=lambda docs, query: list(reversed(docs))))
    items = await _call({"query": "q", "top_k": 3}, app_type=ApplicationTypeEnum.LINSIGHT)
    head = env.rerank.acompress_documents.await_args.args[0]
    assert len(head) == 30  # candidate pool: everything up to rerank_candidate_size
    assert items[0]["retrieval_summary"]["reranked"] is True
    assert "chunk-7-30" in _chunks(items)[0]
    assert env.rerank_kwargs["model_id"] == 5
    assert env.rerank_kwargs["app_type"] == ApplicationTypeEnum.LINSIGHT
    assert env.rerank_kwargs["user_id"] == 42


async def test_rerank_failure_falls_back_with_note(env):
    env.rerank_model_id = 5
    env.rerank = SimpleNamespace(acompress_documents=AsyncMock(side_effect=RuntimeError("provider down")))
    items = await _call({"query": "q", "top_k": 2})
    summary = items[0]["retrieval_summary"]
    assert summary["reranked"] is False
    assert module.RERANK_SKIPPED_NOTE in summary["notes"]
    assert "chunk-7-1" in _chunks(items)[0]


async def test_rerank_reads_current_tenant_only(env, monkeypatch):
    # The tool asks for the current tenant's own setting; F005 never falls back to Root,
    # so an unset child setting means no rerank call at all.
    seen = {}

    async def knowledge_llm(*args, **kwargs):
        seen.update(kwargs, args=args)
        return SimpleNamespace(rerank_model_id=None)

    monkeypatch.setattr(module.LLMService, "aget_knowledge_llm", knowledge_llm)
    env.rerank = SimpleNamespace(acompress_documents=AsyncMock())
    await _call({"query": "q"})
    assert seen == {"slots": ("rerank_model_id",), "args": ()}
    env.rerank.acompress_documents.assert_not_awaited()


async def test_truncation_after_rerank_and_permission(env):
    # queryChunksFromDB already applied the permission post-filter; rerank sees the
    # whole merged pool and only then is the list cut to top_k.
    env.rerank_model_id = 5
    env.rerank = SimpleNamespace(acompress_documents=AsyncMock(side_effect=lambda docs, query: docs[::-1]))
    items = await _call({"query": "q", "top_k": 1})
    assert len(_chunks(items)) == 1 and "chunk-7-30" in _chunks(items)[0]


async def test_failures_listed_after_summary(env):
    env.query.return_value = ([], [], [{"id": 8, "name": "", "error": "No searchable files"}])
    items = await _call({"query": "q"})
    assert "<retrieval_error>No searchable files</retrieval_error>" in items[1]
    assert "<knowledge_base_name>财务库</knowledge_base_name>" in items[1]


async def test_tag_resolution_error_fails_only_that_kb(env):
    # Spec §3: one base failing must not stop the others, and never widens to the whole base.
    env.resolve.side_effect = [RuntimeError("Too many connections"), [3]]
    items = await _call(
        {"query": "q", "filters": {"knowledge_base_filters": [{"knowledge_base_id": "7", "tags": ["制度"]}]}}
    )
    kwargs = env.query.await_args.kwargs
    assert kwargs["use_knowledge_param"].knowledge_space_ids == [8]
    assert kwargs["candidate_file_ids"] == {8: [3]}
    assert "<knowledge_base_id>7</knowledge_base_id>" in items[1]
    assert "<retrieval_error>" in items[1]


async def test_tag_resolution_error_with_no_other_kb(env):
    env.resolve.side_effect = RuntimeError("Too many connections")
    items = await _call({"query": "q", "knowledge_base_ids": ["8"]})
    env.query.assert_not_awaited()
    assert "<retrieval_error>" in items[1]


async def test_no_scoped_files_is_a_note_not_a_failure(env):
    # AC-16: an empty tag scope is a normal "no result", told to the agent in the summary.
    env.query.return_value = ([], [], [{"id": 8, "name": "", "error": module.NO_SCOPED_FILES_ERROR}])
    items = await _call({"query": "q"})
    assert not any("<retrieval_error>" in str(i) for i in items)
    assert any("财务库" in n and "tag" in n for n in items[0]["retrieval_summary"]["notes"])


async def test_tag_list_in_description(env, monkeypatch):
    async def tags(knowledge_bases_info, limit):
        return {"7": (["制度", "合同"], 3)}

    monkeypatch.setattr(module, "_knowledge_tags", tags)
    tool = await module._build_knowledge_search_tool(KBS, SimpleNamespace(user_id=42), CitationRegistryCollector())
    assert "tags=['制度', '合同'] (+3 more tags not listed)" in tool.description


async def test_oversized_result_still_offloaded(env):
    # The tool never cuts by characters; ToolResultBudgetMiddleware offloads (F028).
    env.query.return_value = ([], [Document(page_content="x" * 50000, metadata={"knowledge_id": 7})], [])
    items = await _call({"query": "q"})
    assert len(_chunks(items)[0]) > 50000
    tool = await module._build_knowledge_search_tool(KBS, SimpleNamespace(user_id=42), CitationRegistryCollector())
    assert tool.response_format == "content_and_artifact"
