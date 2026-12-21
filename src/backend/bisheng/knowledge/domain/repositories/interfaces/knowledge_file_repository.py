from abc import ABC
from dataclasses import dataclass
from typing import Any

from bisheng.common.repositories.interfaces.base_repository import BaseRepository
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile


@dataclass(frozen=True)
class FolderDescendantStatusFlags:
    has_abnormal_files: bool
    has_processing_files: bool


class KnowledgeFileRepository(BaseRepository[KnowledgeFile, int], ABC):
    """Knowledge Base File Repository Interface Class"""

    async def find_by_ids_for_tenant(
        self,
        *,
        tenant_id: int,
        entity_ids: list[int],
    ) -> list[KnowledgeFile]:
        """Fetch files through an explicit tenant predicate for sensitive reads."""
        ...

    async def list_open_space_items(
        self, space_id: int, *, after_id: int, limit: int,
        prefix: str | None, file_ids: list[int] | None, file_status: list[int],
    ) -> list[KnowledgeFile]:
        """Keyset page of descendant folders or exact file IDs in one space."""
        ...

    async def get_user_metadata_by_knowledge_file_ids(
        self, knowledge_id: int, knowledge_file_ids: list[int]
    ) -> dict[int | None, list[dict[str, Any]] | None]:
        """according knowledge_idAndknowledge_file_ids Dapatkanuser_metadata Data field"""
        pass

    async def find_main_version_files_in_space(
        self,
        knowledge_id: int,
        exclude_file_id: int | None = None,
    ) -> list[KnowledgeFile]:
        """Parsed-SUCCESS files in a space that are the primary version of their logical document.

        Used by the SimHash scanner to know what to compare against.
        Optionally exclude one file (the one currently being scanned, to skip self-match).
        """
        ...

    async def find_folder_descendant_status_flags(
        self,
        knowledge_id: int,
        folder_prefixes: dict[int, str],
        excluded_file_ids: set[int] | None = None,
    ) -> dict[int, FolderDescendantStatusFlags]:
        """Return descendant flags for one non-overlapping folder-prefix group.

        `excluded_file_ids` are files the caller has already decided the current
        viewer must not see (F046 staged/pending-approval uploads). They are left
        out of the aggregate entirely, so a folder never lights up "存在异常" over
        a file that is absent from the listing underneath it.
        """

        ...
