"""Full assistant retrieval preserves tail chunks and existing permissions (AC-09..11)."""

from types import SimpleNamespace

from langchain_core.documents import Document

from bisheng.tool.domain.langchain.knowledge import KnowledgeRetrieverTool


def test_full_retrieval_keeps_tail_while_shared_legacy_default_remains_explicit(monkeypatch):
    docs = [
        Document(page_content="first" * 4000),
        Document(page_content="middle" * 4000),
        Document(page_content="TAIL_SENTINEL"),
    ]
    monkeypatch.setattr(
        "bisheng.tool.domain.langchain.knowledge.RRFRerank",
        lambda **kw: SimpleNamespace(compress_documents=lambda **kw: docs),
    )
    assert KnowledgeRetrieverTool(max_content=None)._rrf_rerank(docs, [], "query")[-1].page_content == "TAIL_SENTINEL"
    assert len(KnowledgeRetrieverTool()._rrf_rerank(docs, [], "query")) < len(docs)
