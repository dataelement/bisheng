"""Narrow metadata export for the existing knowledge-created middle table."""

from datetime import datetime

from bisheng.knowledge.domain.models.knowledge import KnowledgeDao


def created_knowledge_sync(
    start_time: datetime, end_time: datetime, *, page: int = 1, page_size: int = 1000
) -> list[dict]:
    rows = KnowledgeDao.get_knowledge_by_time_range(start_time, end_time, page, page_size)
    fields = ("id", "tenant_id", "user_id", "name", "type", "create_time")
    return [{field: getattr(row, field) for field in fields} for row in rows]
