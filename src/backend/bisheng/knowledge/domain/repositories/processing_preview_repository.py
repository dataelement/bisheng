"""Freeze only edits to the server-generated result of this single-file plan."""

from uuid import uuid4

from bisheng.common.errcode.knowledge import KnowledgeOperationPlanChangedError
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.knowledge.domain.repositories.upload_preview_repository import FROZEN_PREFIX, queue_frozen_preview
from bisheng.knowledge.domain.schemas.processing_job import FilePreviewChanges


async def freeze_file_preview(preview: FilePreviewChanges, *, scope: list) -> dict:
    redis = await get_redis_client()
    result = await redis.aget(f"preview_file:{preview.preview_id}")
    if not result or result.get("status") != "completed" or result.get("processing_scope") != scope:
        raise KnowledgeOperationPlanChangedError()
    changes = {change.chunk_index: change.text for change in preview.changes}
    if len(changes) != len(preview.changes):
        raise KnowledgeOperationPlanChangedError()
    chunks = []
    seen = set()
    for chunk in result["data"]["chunks"]:
        index = chunk["metadata"].get("chunk_index")
        if type(index) is not int or index < 0 or index in seen:
            raise KnowledgeOperationPlanChangedError()
        seen.add(index)
        text = changes.pop(index, chunk["text"])
        if text is not None:
            chunks.append({"text": text, "metadata": chunk["metadata"]})
    if changes or not chunks:
        raise KnowledgeOperationPlanChangedError()
    preview_id = uuid4().hex
    async with redis.async_connection.pipeline(transaction=True) as pipe:
        queue_frozen_preview(pipe, FROZEN_PREFIX + preview_id, chunks)
        await pipe.execute()
    return {"schema_version": 2, "frozen_preview_id": preview_id, "chunk_count": len(chunks)}
