"""Apply recycle filtering before ES and Milvus retrieve candidates."""

from sqlmodel import col, select

from bisheng.core.database import get_async_db_session
from bisheng.knowledge.domain.models.knowledge_space_recycle import (
    KnowledgeSpaceRecycleIndexState as IndexState,
    KnowledgeSpaceRecycleMember as Member,
    RecycleState,
)
from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as repo
from bisheng.knowledge.domain.services.knowledge_space_recycle_index import recycle_index_conditions


async def recall_recycle_filter(
    tenant_id: int, space_id: int, file_ids: list[int] | tuple[int, ...] | None = None,
) -> tuple[str | None, list[dict]] | None:
    """None denies this recall; empty constraints preserve spaces with no recycle activity."""
    async with get_async_db_session() as session:
        if await repo.space_is_deleting(session, tenant_id, space_id):
            return None
        seen = await session.exec(select(IndexState.resource_id).where(
            IndexState.tenant_id == tenant_id, IndexState.space_id == space_id,
        ).limit(1))
        if seen.first() is None:
            return None, []
    pending = await repo.pending_ids(tenant_id, space_id)
    milvus, es = recycle_index_conditions()
    if len(pending) > repo.MAX_PENDING_IDS:
        if file_ids is None or len(file_ids) > repo.MAX_PENDING_IDS:
            return None
        async with get_async_db_session() as session:
            hidden = set((await session.exec(repo.member_query(tenant_id, space_id, RecycleState.HIDDEN).where(
                col(Member.resource_id).in_(file_ids),
            ))).all())
        allowed = sorted(set(file_ids) - hidden)
        if not allowed:
            return None
        return f"({milvus}) and document_id in {allowed}", [*es, {"terms": {"metadata.document_id": allowed}}]
    if pending:
        milvus = f"({milvus}) and document_id not in {pending}"
        es = [*es, {"bool": {"must_not": [{"terms": {"metadata.document_id": pending}}]}}]
    return milvus, es
