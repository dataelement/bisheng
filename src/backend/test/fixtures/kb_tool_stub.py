"""A stand-in for the workstation knowledge search tool, for agent-assembly tests (F002)."""

from langchain_core.tools import StructuredTool


def kb_tool_stub() -> StructuredTool:
    async def _search(query: str) -> str:
        return "[]"

    return StructuredTool.from_function(
        coroutine=_search, name="search_knowledge_bases", description="Search the selected knowledge bases."
    )


def stub_citation_registry_db(monkeypatch) -> None:
    """Keep citation annotation off the database: no knowledge names, no folder paths."""
    from bisheng.citation.domain.services.citation_registry_service import CitationRegistryService

    monkeypatch.setattr(CitationRegistryService, "_load_knowledge_names", classmethod(lambda cls, docs: {}))
    monkeypatch.setattr(CitationRegistryService, "_load_folder_paths", classmethod(lambda cls, docs: {}))
