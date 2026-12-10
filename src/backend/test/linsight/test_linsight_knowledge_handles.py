"""F069 T018: retrieval results show the model a short handle, not the registry key.

AC-07 (``<ref>S3</ref>`` / ``"ref": "S7"`` replace the ids), AC-17 (allocation
failure keeps the F047 shape), AC-18 (scope disabled keeps the F047 shape).
"""

from __future__ import annotations

import json

import pytest
from langchain_core.documents import Document
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from bisheng.citation.domain.services import citation_handle_service as handle_svc
from bisheng.citation.domain.services.citation_prompt_helper import (
    annotate_rag_documents_with_citations,
    collect_rag_citation_registry_items,
)
from bisheng.linsight.domain.services import agent_factory
from bisheng.linsight.domain.services.agent_factory import _LinsightWebCitationWrapper
from bisheng.workstation.domain.services import daily_citation


@pytest.fixture(autouse=True)
def _no_citation_db(monkeypatch):
    from test.fixtures.kb_tool_stub import stub_citation_registry_db

    stub_citation_registry_db(monkeypatch)


class _Scope:
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.session_id = "chat-1"
        self.svid = "sv-1"
        self.seen: list = []
        self.handles: dict = {}
        self.key_to_handle: dict = {}
        self.entries: list = []

    async def record_seen(self, items):
        self.seen.extend(items)

    def register_handle(self, handle, key, entry):
        self.handles[handle] = key
        self.key_to_handle[key] = handle
        self.entries.append(entry)


def _fake_assign(mapping_by_index):
    async def _assign(scope, items):
        out = {}
        for idx, item in enumerate(items):
            if idx in mapping_by_index:
                out[item.key] = mapping_by_index[idx]
        return out

    return _assign


def _hit(idx: int) -> Document:
    return Document(
        page_content=f"chunk {idx}",
        metadata={
            "document_id": 11,
            "file_name": "总结.pdf",
            "page": idx,
            "bbox": "{}",
            "chunk_index": idx,
            "pk": f"pk-{idx}",
        },
    )


async def _search(scope):
    """What the knowledge tool shows the model for two hits (F002: shared daily path)."""
    docs = annotate_rag_documents_with_citations([_hit(1), _hit(2)])
    items = collect_rag_citation_registry_items(docs)
    chunks = [
        f"<chunk_id>{d.metadata.get('citation_key') or ''}</chunk_id>\n<paragraph_content>{d.page_content}</paragraph_content>"
        for d in docs
    ]
    return await daily_citation.handles_for_chunks(scope, items, chunks)


async def test_kb_chunks_carry_ref_handles(monkeypatch):
    monkeypatch.setattr(daily_citation, "assign_handles", _fake_assign({0: "S1", 1: "S2"}))

    chunks = await _search(_Scope())

    assert "<ref>S1</ref>" in chunks[0]
    assert "<ref>S2</ref>" in chunks[1]
    assert "<chunk_id>" not in chunks[0]
    assert "chunk 1" in chunks[0]  # the rest of the template is untouched


async def test_kb_partial_allocation_keeps_raw_key_for_the_rest(monkeypatch):
    monkeypatch.setattr(daily_citation, "assign_handles", _fake_assign({0: "S1"}))

    chunks = await _search(_Scope())

    assert "<ref>S1</ref>" in chunks[0]
    assert "<chunk_id>knowledgesearch_" in chunks[1]


async def test_kb_allocation_failure_or_disabled_scope_keeps_f047_shape(monkeypatch):
    monkeypatch.setattr(daily_citation, "assign_handles", _fake_assign({}))
    assert "<chunk_id>knowledgesearch_" in (await _search(_Scope()))[0]

    called = {"n": 0}

    async def _never(scope, items):
        called["n"] += 1
        return {}

    monkeypatch.setattr(daily_citation, "assign_handles", _never)
    assert "<chunk_id>knowledgesearch_" in (await _search(_Scope(enabled=False)))[0]
    assert called["n"] == 0


class _WebIn(BaseModel):
    query: str = Field(default="")


class _FakeWeb(BaseTool):
    name: str = "web_search"
    description: str = "search the web"
    args_schema: type[BaseModel] = _WebIn
    payload: str = json.dumps(
        [
            {"title": "A", "url": "https://a.com/1", "snippet": "x"},
            {"title": "B", "url": "https://b.com/2", "snippet": "y"},
        ]
    )

    def _run(self, query: str = "") -> str:
        return self.payload

    async def _arun(self, query: str = "") -> str:
        return self.payload


@pytest.fixture
def cache_web(monkeypatch: pytest.MonkeyPatch):
    async def fake_cache(items):
        return items

    monkeypatch.setattr(
        "bisheng.citation.domain.services.citation_prompt_helper.cache_citation_registry_items", fake_cache
    )


async def test_web_results_carry_ref_and_drop_key(cache_web, monkeypatch):
    monkeypatch.setattr(handle_svc, "assign_handles", _fake_assign({0: "S7", 1: "S8"}))
    wrapped = _LinsightWebCitationWrapper.wrap(_FakeWeb(), scope=_Scope())

    results = json.loads(await wrapped.ainvoke({"query": "q"}))

    assert [r["ref"] for r in results] == ["S7", "S8"]
    assert all("citation_key" not in r and "itemId" not in r for r in results)
    assert results[0]["title"] == "A"


async def test_web_allocation_failure_keeps_citation_key(cache_web, monkeypatch):
    monkeypatch.setattr(handle_svc, "assign_handles", _fake_assign({}))
    wrapped = _LinsightWebCitationWrapper.wrap(_FakeWeb(), scope=_Scope())

    results = json.loads(await wrapped.ainvoke({"query": "q"}))

    assert all("citation_key" in r and "ref" not in r for r in results)


async def test_web_disabled_scope_keeps_citation_key(cache_web, monkeypatch):
    async def _never(scope, items):
        raise AssertionError("must not allocate when the scope is disabled")

    monkeypatch.setattr(handle_svc, "assign_handles", _never)
    wrapped = _LinsightWebCitationWrapper.wrap(_FakeWeb(), scope=_Scope(enabled=False))

    results = json.loads(await wrapped.ainvoke({"query": "q"}))

    assert all("citation_key" in r for r in results)
    assert agent_factory is not None


async def test_web_handles_map_to_snippet_keys_not_grouped_records(monkeypatch):
    """The runtime cache groups items per page and its records carry no key.

    Handles must be allocated from the snippet-level items, otherwise the
    handle table stores a bare ``websearch_xxx`` that the marker parser
    rejects and every web citation in the report is lost.
    """
    from bisheng.citation.domain.services.citation_prompt_helper import extract_citation_ids_from_text
    from bisheng.citation.domain.services.citation_registry_service import CitationRegistryService

    async def grouping_cache(items):
        return CitationRegistryService._group_registry_items(items)

    monkeypatch.setattr(
        "bisheng.citation.domain.services.citation_prompt_helper.cache_citation_registry_items", grouping_cache
    )
    seen_keys: list = []

    async def _assign(scope, items):
        seen_keys.extend(item.key for item in items)
        return {item.key: f"S{idx + 1}" for idx, item in enumerate(items)}

    monkeypatch.setattr(handle_svc, "assign_handles", _assign)
    scope = _Scope()
    wrapped = _LinsightWebCitationWrapper.wrap(_FakeWeb(), scope=scope)

    results = json.loads(await wrapped.ainvoke({"query": "q"}))

    assert [r["ref"] for r in results] == ["S1", "S2"]
    assert len(seen_keys) == 2 and all(key and key.startswith("websearch_") and ":" in key for key in seen_keys)
    assert all(item.key for item in scope.seen)
    marker = f"{seen_keys[0]}"
    assert extract_citation_ids_from_text(marker) == {seen_keys[0].split(":", 1)[0]}
