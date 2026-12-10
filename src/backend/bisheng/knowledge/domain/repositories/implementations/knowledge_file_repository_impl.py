from collections.abc import Sequence
from typing import Any

from sqlalchemy import case, func, or_
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.errcode.knowledge_space import SpaceFileChangeConflictError, SpaceFolderNotFoundError
from bisheng.common.repositories.implementations.base_repository_impl import BaseRepositoryImpl
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.knowledge.domain.models.folder_deletion import RESERVED_KEY, FolderStatus, public_metadata
from bisheng.knowledge.domain.models.knowledge_file import FileType, KnowledgeFile, KnowledgeFileStatus
from bisheng.knowledge.domain.repositories.interfaces.knowledge_file_repository import (
    FolderDescendantStatusFlags,
    KnowledgeFileRepository,
)

# DM8/Oracle reject an IN/NOT IN list longer than 1000 entries.
_EXCLUDED_ID_CHUNK_SIZE = 500


class KnowledgeFileRepositoryImpl(BaseRepositoryImpl[KnowledgeFile, int], KnowledgeFileRepository):
    """Knowledge Base Repository Implementation Class"""

    def __init__(self, session: AsyncSession):
        super().__init__(session, KnowledgeFile)

    async def update(self, entity: KnowledgeFile) -> KnowledgeFile:
        """Generic detached edits must not overwrite server-owned directory state."""
        if entity.file_type == FileType.DIR.value and entity.id is not None:
            tenant_id = get_current_tenant_id()
            if tenant_id is None or entity.tenant_id != tenant_id:
                raise SpaceFolderNotFoundError()
            # Read scalar columns without flushing the caller's stale identity first.
            with self.session.no_autoflush:
                statement = (
                    select(KnowledgeFile.status, KnowledgeFile.user_metadata)
                    .where(
                        KnowledgeFile.id == entity.id,
                        KnowledgeFile.tenant_id == tenant_id,
                        KnowledgeFile.knowledge_id == entity.knowledge_id,
                        KnowledgeFile.file_type == FileType.DIR.value,
                    )
                    .with_for_update()
                )
                current = (await self.session.execute(statement)).first()
            if current is None:
                raise SpaceFolderNotFoundError()
            if current.status == FolderStatus.DELETING:
                raise SpaceFileChangeConflictError()
            metadata = public_metadata(entity.user_metadata)
            if RESERVED_KEY in (current.user_metadata or {}):
                metadata[RESERVED_KEY] = current.user_metadata[RESERVED_KEY]
            entity.user_metadata = metadata
            entity.status = current.status
        return await super().update(entity)

    async def find_by_ids(self, entity_ids: list[int]) -> Sequence[KnowledgeFile]:
        """Fetch multiple KnowledgeFile rows by id list.

        Overrides the base class to use session.execute() so this impl works
        with both SQLModel AsyncSession and plain SQLAlchemy AsyncSession (tests).
        """
        if not entity_ids:
            return []
        query = select(KnowledgeFile).where(col(KnowledgeFile.id).in_(entity_ids))
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def find_by_ids_for_tenant(
        self,
        *,
        tenant_id: int,
        entity_ids: list[int],
    ) -> list[KnowledgeFile]:
        """Fetch multiple files with tenant isolation encoded in the SQL."""
        if not entity_ids:
            return []
        query = select(KnowledgeFile).where(
            KnowledgeFile.tenant_id == int(tenant_id),
            col(KnowledgeFile.id).in_(entity_ids),
        )
        result = await self.session.execute(query)
        return list(result.scalars().all())

    async def find_by_id(self, entity_id: int):
        """Fetch a single KnowledgeFile by id.

        Override: bypass SQLAlchemy identity map so reads after bulk UPDATE
        statements return fresh data (matches KnowledgeDocumentRepositoryImpl pattern).
        """
        stmt = select(KnowledgeFile).where(KnowledgeFile.id == entity_id)
        result = await self.session.execute(stmt.execution_options(populate_existing=True))
        return result.scalars().first()

    async def list_open_space_items(
        self, space_id: int, *, after_id: int, limit: int,
        prefix: str | None, file_ids: list[int] | None, file_status: list[int],
    ) -> list[KnowledgeFile]:
        query = select(KnowledgeFile).where(
            KnowledgeFile.knowledge_id == space_id,
            col(KnowledgeFile.id) > after_id,
        )
        if file_ids is not None:
            query = query.where(
                col(KnowledgeFile.id).in_(file_ids), KnowledgeFile.file_type == FileType.FILE.value,
            )
        else:
            query = query.where(KnowledgeFile.file_type == FileType.DIR.value)
        if file_status:
            query = query.where(col(KnowledgeFile.status).in_(file_status))
        if prefix is not None:
            query = query.where(or_(
                KnowledgeFile.file_level_path == prefix,
                col(KnowledgeFile.file_level_path).startswith(f"{prefix}/"),
            ))
        result = await self.session.execute(query.order_by(col(KnowledgeFile.id)).limit(limit))
        return list(result.scalars().all())

    async def find_main_version_files_in_space(
        self,
        knowledge_id: int,
        exclude_file_id: int | None = None,
    ) -> list[KnowledgeFile]:
        """Parsed-SUCCESS files in a space that are the primary version of their logical document.

        Joins KnowledgeDocumentVersion to filter only rows where is_primary=True,
        then applies the SUCCESS status filter. Optionally excludes a single file
        (used to skip the file currently being scanned from its own results).
        """
        from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
        from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileStatus

        stmt = (
            select(KnowledgeFile)
            .join(KnowledgeDocumentVersion, KnowledgeDocumentVersion.knowledge_file_id == KnowledgeFile.id)
            .where(
                KnowledgeFile.knowledge_id == knowledge_id,
                KnowledgeFile.status == KnowledgeFileStatus.SUCCESS.value,
                KnowledgeFile.file_type == 1,  # FILE
                KnowledgeDocumentVersion.is_primary == True,  # noqa: E712
            )
        )
        if exclude_file_id is not None:
            stmt = stmt.where(KnowledgeFile.id != exclude_file_id)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def find_folder_descendant_status_flags(
        self,
        knowledge_id: int,
        folder_prefixes: dict[int, str],
        excluded_file_ids: set[int] | None = None,
    ) -> dict[int, FolderDescendantStatusFlags]:
        if not folder_prefixes:
            return {}

        abnormal_statuses = KnowledgeFileStatus.abnormal_values()
        processing_statuses = {
            KnowledgeFileStatus.PROCESSING.value,
            KnowledgeFileStatus.WAITING.value,
            KnowledgeFileStatus.REBUILDING.value,
        }
        tracked_statuses = abnormal_statuses | processing_statuses
        prefix_conditions = {
            folder_id: or_(
                KnowledgeFile.file_level_path == prefix,
                KnowledgeFile.file_level_path.like(f"{prefix}/%"),
            )
            for folder_id, prefix in folder_prefixes.items()
        }
        folder_id_expression = case(
            *((prefix_condition, folder_id) for folder_id, prefix_condition in prefix_conditions.items()),
            else_=None,
        )
        conditions = [
            KnowledgeFile.knowledge_id == knowledge_id,
            KnowledgeFile.file_type == FileType.FILE.value,
            col(KnowledgeFile.status).in_(sorted(tracked_statuses)),
            or_(*prefix_conditions.values()),
        ]
        # Chunked rather than one NOT IN: DM8/Oracle cap an expression list at
        # 1000 elements, and a space under heavy review can exceed that.
        hidden_ids = sorted(excluded_file_ids or ())
        for offset in range(0, len(hidden_ids), _EXCLUDED_ID_CHUNK_SIZE):
            conditions.append(col(KnowledgeFile.id).notin_(hidden_ids[offset : offset + _EXCLUDED_ID_CHUNK_SIZE]))
        statement = (
            select(
                folder_id_expression.label("folder_id"),
                func.max(case((col(KnowledgeFile.status).in_(sorted(abnormal_statuses)), 1), else_=0)),
                func.max(case((col(KnowledgeFile.status).in_(sorted(processing_statuses)), 1), else_=0)),
            )
            .where(*conditions)
            .group_by(folder_id_expression)
        )
        rows = (await self.session.execute(statement)).all()
        return {
            int(folder_id): FolderDescendantStatusFlags(
                has_abnormal_files=bool(has_abnormal),
                has_processing_files=bool(has_processing),
            )
            for folder_id, has_abnormal, has_processing in rows
        }

    # according knowledge_idAndknowledge_file_ids Dapatkanuser_metadata Data field
    async def get_user_metadata_by_knowledge_file_ids(
        self, knowledge_id: int, knowledge_file_ids: list[int]
    ) -> dict[int | None, list[dict[str, Any]] | None]:
        query = select(KnowledgeFile).where(
            KnowledgeFile.knowledge_id == knowledge_id, col(KnowledgeFile.id).in_(knowledge_file_ids)
        )

        result = await self.session.exec(query)

        knowledge_files = result.all()

        user_metadata_dict = {}

        for knowledge_file in knowledge_files:
            if knowledge_file.user_metadata:
                # Sort by newness
                sorted_user_metadata = dict(
                    sorted(
                        public_metadata(knowledge_file.user_metadata).items(),
                        key=lambda item: item[1].get("updated_at", 0),
                        reverse=False,
                    )
                )
                user_metadata_dict[knowledge_file.id] = sorted_user_metadata
            else:
                user_metadata_dict[knowledge_file.id] = {}

        return user_metadata_dict
