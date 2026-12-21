from sqlalchemy import and_, or_
from sqlmodel import col, select

from bisheng.core.database import get_async_db_session
from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFile


async def scan_download_candidates(
    space_id: int,
    selected_ids: set[int],
    prefixes: list[str],
    *,
    after_id: int,
    limit: int,
) -> list[KnowledgeFile]:
    if not selected_ids:
        return []
    scope = [col(KnowledgeFile.id).in_(selected_ids)]
    if prefixes:
        path = col(KnowledgeFile.file_level_path)
        descendants = or_(*(or_(path == prefix, path.like(f"{prefix}/%")) for prefix in prefixes))
        non_primary = (
            select(KnowledgeDocumentVersion.knowledge_file_id)
            .join(KnowledgeDocument, KnowledgeDocumentVersion.document_id == KnowledgeDocument.id)
            .where(
                KnowledgeDocumentVersion.knowledge_file_id == KnowledgeFile.id,
                KnowledgeDocumentVersion.is_primary == False,  # noqa: E712
                KnowledgeDocument.knowledge_id == KnowledgeFile.knowledge_id,
            )
            .correlate(KnowledgeFile)
            .exists()
        )
        # Expanded folders match the current space listing; explicit IDs keep their own version.
        scope.append(and_(descendants, ~non_primary))
    statement = (
        select(KnowledgeFile)
        .where(KnowledgeFile.knowledge_id == space_id, col(KnowledgeFile.id) > after_id, or_(*scope))
        .order_by(col(KnowledgeFile.id))
        .limit(limit)
    )
    async with get_async_db_session() as session:
        return list((await session.exec(statement)).all())
