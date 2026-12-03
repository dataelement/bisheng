"""Invalid publish cards of a living document use a distinct list reason."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from bisheng.knowledge.domain.models.knowledge import KnowledgeState
from bisheng.knowledge.domain.models.knowledge_file import FileType
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService


def _service() -> KnowledgeSpaceService:
    service = KnowledgeSpaceService.__new__(KnowledgeSpaceService)
    service._load_folder_stat_counts = AsyncMock(return_value={})
    service._load_file_tags_batch = AsyncMock(return_value={})
    service.doc_repo = None
    service.version_repo = None
    service._entry_permission_ids_by_file = {9001: {"delete_file"}}
    service.get_logo_share_link = Mock(return_value="thumb")
    return service


def _publish_card():
    file = Mock()
    file.file_type = FileType.FILE
    file.id = 9001
    file.thumbnails = ""
    file.abstract = ""
    file.similar_status = 0
    file.reference_document_id = 501
    file.entry_type = "publish"
    file.entry_status = "invalid"
    file.original_uploader_id = None
    file.original_knowledge_id = None
    file.allow_download = False
    file.knowledge_id = 10
    file.desired_content_generation = 1
    file.applied_content_generation = 1
    file.desired_entry_generation = 1
    file.applied_entry_generation = 1
    file.projection_status = "ready"
    file.model_dump.return_value = {"id": 9001, "file_name": "old.doc", "file_type": FileType.FILE.value}
    return file


@pytest.mark.asyncio
async def test_invalid_publish_of_active_document_is_superseded():
    service = _service()
    service.doc_repo = SimpleNamespace(
        find_by_ids=AsyncMock(
            return_value=[
                SimpleNamespace(
                    id=501,
                    knowledge_id=10,
                    primary_version_id=None,
                    lifecycle_status="active",
                )
            ]
        )
    )

    with patch(
        "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.async_get_spaces_by_ids",
        new_callable=AsyncMock,
        return_value=[SimpleNamespace(id=10, name="target", state=KnowledgeState.PUBLISHED.value)],
    ):
        result = await service._load_document_distribution_info([_publish_card()])

    assert result[9001]["distribution_invalid_reason"] == "superseded_by_newer_publish"
