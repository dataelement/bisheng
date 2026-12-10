"""F069 T003/T005: the retrieval tools report every hit to the run's citation scope.

Both the knowledge-base tool and the web-search wrapper call ``scope.record_seen``
right after registering hits, and the researcher sub-agent reuses the SAME tool
instances, so sources retrieved inside the sub-graph are counted too (AC-02).
A scope failure must never break the tool (AC-25); with no scope bound the tools
behave exactly as before.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.documents import Document
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from bisheng.citation.domain.services.citation_prompt_helper import (
    annotate_rag_documents_with_citations,
    collect_rag_citation_registry_items,
)
from bisheng.linsight.domain.services import agent_factory
from bisheng.linsight.domain.services.agent_factory import (
    _LinsightWebCitationWrapper,
    _subagent_tools,
    _wrap_linsight_web_citation_tools,
)
from bisheng.workstation.domain.services import daily_citation
from test.fixtures.kb_tool_stub import kb_tool_stub


@pytest.fixture(autouse=True)
def _no_citation_db(monkeypatch):
    from test.fixtures.kb_tool_stub import stub_citation_registry_db

    stub_citation_registry_db(monkeypatch)


class _RecordingScope:
    def __init__(self):
        self.calls: list = []
        self.enabled = True
        self.seen_keys: set = set()

    async def record_seen(self, items):
        self.calls.append(list(items))


class _BoomScope(_RecordingScope):
    async def record_seen(self, items):
        raise RuntimeError("scope exploded")


def _hit() -> Document:
    return Document(
        page_content="PM2.5 年均浓度 28.6 微克/立方米。",
        metadata={
            "document_id": 11,
            "file_name": "总结.pdf",
            "page": 3,
            "bbox": "{}",
            "chunk_index": 1,
            "pk": "pk-1",
        },
    )


async def _kb_search(scope):
    """The knowledge tool's citation step (F002: shared by daily chat and deep research)."""
    docs = annotate_rag_documents_with_citations([_hit()])
    items = collect_rag_citation_registry_items(docs)
    chunks = [f"<chunk_id>{d.metadata.get('citation_key') or ''}</chunk_id>" for d in docs]
    return items, await daily_citation.handles_for_chunks(scope, items, chunks)


async def test_kb_tool_reports_hits_to_scope(monkeypatch):
    monkeypatch.setattr(daily_citation, "assign_handles", AsyncMock(return_value={}))
    scope = _RecordingScope()

    items, _ = await _kb_search(scope)

    assert scope.calls == [items]
    assert scope.calls[0][0].citationId.startswith("knowledgesearch_")


async def test_kb_tool_without_scope_is_unchanged():
    _, chunks = await _kb_search(None)

    assert "<chunk_id>knowledgesearch_" in chunks[0]


async def test_kb_tool_scope_failure_keeps_the_result(monkeypatch):
    monkeypatch.setattr(daily_citation, "assign_handles", AsyncMock(return_value={}))

    _, chunks = await _kb_search(_BoomScope())

    # The task keeps going; the chunk keeps its raw key (F069 AC-17 shape).
    assert "<chunk_id>knowledgesearch_" in chunks[0]


class _WebIn(BaseModel):
    query: str = Field(default="")


class _FakeWeb(BaseTool):
    name: str = "web_search"
    description: str = "search the web"
    args_schema: type[BaseModel] = _WebIn
    payload: str = json.dumps([{"title": "PM2.5", "url": "https://example.com/pm25", "snippet": "x"}])

    def _run(self, query: str = "") -> str:
        return self.payload

    async def _arun(self, query: str = "") -> str:
        return self.payload


@pytest.fixture
def cache_web(monkeypatch: pytest.MonkeyPatch):
    cached = {}

    async def fake_cache(items):
        cached["items"] = items
        return items

    monkeypatch.setattr(
        "bisheng.citation.domain.services.citation_prompt_helper.cache_citation_registry_items", fake_cache
    )
    return cached


async def test_web_wrapper_reports_hits_to_scope(cache_web):
    scope = _RecordingScope()
    wrapped = _LinsightWebCitationWrapper.wrap(_FakeWeb(), scope=scope)

    out = await wrapped.ainvoke({"query": "pm25"})

    assert "citation_key" in out
    assert len(scope.calls) == 1
    assert scope.calls[0] == cache_web["items"]
    assert scope.calls[0][0].sourcePayload.url == "https://example.com/pm25"


async def test_web_wrapper_without_scope_is_unchanged(cache_web):
    wrapped = _LinsightWebCitationWrapper.wrap(_FakeWeb())

    out = await wrapped.ainvoke({"query": "pm25"})

    assert "citation_key" in out
    assert cache_web["items"]


async def test_web_wrapper_scope_failure_returns_bare(cache_web):
    wrapped = _LinsightWebCitationWrapper.wrap(_FakeWeb(), scope=_BoomScope())

    out = await wrapped.ainvoke({"query": "pm25"})

    assert json.loads(out) == json.loads(_FakeWeb().payload)


class _TimeoutWeb(_FakeWeb):
    async def _arun(self, query: str = "") -> str:
        raise TimeoutError("read timed out")


async def test_web_wrapper_turns_search_failure_into_tool_output():
    """ToolNode re-raises tool errors by default: one search timeout would abort the run."""
    scope = _RecordingScope()
    wrapped = _LinsightWebCitationWrapper.wrap(_TimeoutWeb(), scope=scope)

    out = await wrapped.ainvoke({"query": "pm25"})

    assert "联网搜索失败" in out
    assert "read timed out" in out
    assert scope.calls == []


def test_wrap_tools_threads_scope_to_web_only():
    scope = _RecordingScope()
    kb = kb_tool_stub()
    wrapped = _wrap_linsight_web_citation_tools([kb, _FakeWeb()], scope=scope)

    assert wrapped[0] is kb
    assert isinstance(wrapped[1], _LinsightWebCitationWrapper)
    assert wrapped[1].scope is scope


def test_subagent_reuses_the_same_tool_instances():
    kb = kb_tool_stub()
    web = _LinsightWebCitationWrapper.wrap(_FakeWeb(), scope=_RecordingScope())

    sub = _subagent_tools([kb, web])

    assert any(t is kb for t in sub)
    assert any(t is web for t in sub)


async def test_create_linsight_agent_binds_scope_to_tools(monkeypatch: pytest.MonkeyPatch):
    captured = {}

    def fake_create_deep_agent(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(name="agent")

    monkeypatch.setattr("deepagents.create_deep_agent", fake_create_deep_agent)
    monkeypatch.setattr(agent_factory, "_resolve_model", AsyncMock(return_value=(SimpleNamespace(), False)))
    # keep the factory off the DB-backed system config
    from bisheng.core.config.settings import LinsightConf

    monkeypatch.setattr(agent_factory, "settings", SimpleNamespace(get_linsight_conf=lambda: LinsightConf()))
    scope = _RecordingScope()
    kb = kb_tool_stub()
    session = SimpleNamespace(id="sv-1", session_id="chat-1", tenant_id=1, user_id=1, question="q")

    await agent_factory.create_linsight_agent(session, [kb, _FakeWeb()], citation_scope=scope)

    tools = captured["tools"]
    # The knowledge tool carries its scope in its closure (task_exec binds it).
    assert any(t is kb for t in tools)
    web_tools = [t for t in tools if isinstance(t, _LinsightWebCitationWrapper)]
    assert web_tools and web_tools[0].scope is scope
