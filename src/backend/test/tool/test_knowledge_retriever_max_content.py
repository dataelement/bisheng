"""F028: ``max_content=None`` keeps every fused chunk; the default cap is unchanged."""

from __future__ import annotations

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

from bisheng.tool.domain.langchain.knowledge import KnowledgeRetrieverTool


class _Fixed(BaseRetriever):
    def _get_relevant_documents(self, query, *, run_manager=None):
        # Distinct contents: RRF fuses identical page_content into one document.
        return [Document(page_content=f"{i:03d}" + "字" * 997, metadata={"document_id": i}) for i in range(30)]


def _retrieve(**kwargs) -> list[Document]:
    return KnowledgeRetrieverTool(vector_retriever=_Fixed(), **kwargs).invoke("q")


def test_none_keeps_every_chunk():
    assert len(_retrieve(max_content=None)) == 30


def test_default_still_caps_at_15000_characters():
    # The loop admits chunks while the running total is <= 15000: 16 chunks of 1000.
    assert len(_retrieve()) == 16
