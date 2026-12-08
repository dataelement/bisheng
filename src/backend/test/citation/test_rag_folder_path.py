"""RAG citations record the folders a file sits in, so the reference panel can
tell apart same-named files in different folders of one knowledge base."""

from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.documents import Document

from bisheng.citation.domain.services.citation_registry_service import CitationRegistryService


def _doc(document_id: int, knowledge_id: int = 3810) -> Document:
    return Document(
        page_content="正文",
        metadata={"document_id": document_id, "knowledge_id": knowledge_id, "document_name": "冰箱说明书.pdf"},
    )


def _row(row_id: int, name: str, path: str = "", knowledge_id: int = 3810):
    return SimpleNamespace(id=row_id, file_name=name, file_level_path=path, knowledge_id=knowledge_id)


ROWS = {
    1: _row(1, "冰箱说明书.pdf", "/10/11"),  # nested two folders down
    2: _row(2, "冰箱说明书.pdf", ""),  # knowledge root
    3: _row(3, "别的库的文件.pdf", "/10", knowledge_id=999),  # id collision from another source
    10: _row(10, "产品资料"),
    11: _row(11, "家电"),
}


def _get_file_by_ids(ids):
    return [ROWS[i] for i in ids if i in ROWS]


def test_folder_paths_root_first_and_only_from_the_same_knowledge():
    with patch(
        "bisheng.citation.domain.services.citation_registry_service.KnowledgeFileDao.get_file_by_ids",
        side_effect=_get_file_by_ids,
    ):
        paths = CitationRegistryService._load_folder_paths([_doc(1), _doc(2), _doc(3)])

    assert paths == {1: ["产品资料", "家电"], 2: []}


def test_registry_payload_carries_folder_path_per_file():
    with (
        patch(
            "bisheng.citation.domain.services.citation_registry_service.KnowledgeFileDao.get_file_by_ids",
            side_effect=_get_file_by_ids,
        ),
        patch.object(CitationRegistryService, "_load_knowledge_names", return_value={3810: "一级的知识空间"}),
    ):
        items = CitationRegistryService.build_rag_registry([_doc(1), _doc(2)])

    by_document = {item.sourcePayload.documentId: item.sourcePayload for item in items}
    assert by_document[1].folderPath == ["产品资料", "家电"]
    assert by_document[2].folderPath == []
    assert by_document[1].knowledgeName == "一级的知识空间"
