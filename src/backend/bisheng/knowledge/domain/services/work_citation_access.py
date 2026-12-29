"""Read current, tenant-scoped file metadata for Work search snapshots."""

from pathlib import Path

from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.core.database import get_async_db_session
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao, KnowledgeTypeEnum
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao, KnowledgeFileStatus, ParseType
from bisheng.knowledge.domain.repositories.implementations.knowledge_document_version_repository_impl import (
    KnowledgeDocumentVersionRepositoryImpl,
)
from bisheng.knowledge.domain.services.knowledge_file_visibility_service import KnowledgeFileVisibilityService
from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService

_ORIGINAL_PREVIEW_TYPES = {".pdf", ".txt", ".md", ".docx"}


async def primary_versions(ids: list[int]) -> dict[int, list[int]]:
    async with get_async_db_session() as session:
        rows = await KnowledgeDocumentVersionRepositoryImpl(session).find_primary_versions_by_file_ids(ids)
        return {v.knowledge_file_id: [v.document_id, v.version_no] for v in rows}


async def load_files(user, ids):
    if not ids:
        return {}
    files = await KnowledgeFileDao.aget_file_by_ids(list(ids))
    primary = await primary_versions(list(ids))
    return {
        f.id: (
            f,
            {
                "md5": f.md5,
                "updated": f.update_time.isoformat() if f.update_time else None,
                "version": primary.get(f.id),
            },
        )
        for f in files
        if f.tenant_id == user.tenant_id and f.id in ids
    }


async def visible_files(user, space_id, ids):
    """Only a caller with current space access can distinguish deletion from denial."""
    kb = await KnowledgeDao.aquery_by_id(space_id)
    if not kb or kb.tenant_id != user.tenant_id:
        return None
    visibility = KnowledgeFileVisibilityService(request=None, login_user=user)
    if kb.type == KnowledgeTypeEnum.SPACE.value:
        if not await visibility.is_space_visible(space_id):
            return None
    elif kb.type == KnowledgeTypeEnum.NORMAL.value:
        try:
            await KnowledgeService.permission_service.ensure_knowledge_use_async(
                login_user=user, owner_user_id=kb.user_id, knowledge_id=kb.id
            )
        except UnAuthorizedError:
            return None
    else:
        return None
    visible = await visibility.post_filter_visible_files(space_id, ids)
    return kb.type, visible


def file_state(file, current, snapshot, space_type):
    primary = space_type != KnowledgeTypeEnum.SPACE.value or bool(current["version"])
    if not snapshot.get("updated"):
        state = "unknown"
    elif current != snapshot:
        state = "changed"
    elif not primary or not current["md5"] or not current["updated"]:
        state = "unknown"
    else:
        state = "same"
    return state, primary and file.status == KnowledgeFileStatus.SUCCESS.value


async def preview_resource(file, *, sign: bool):
    """Match KnowledgeService.get_file_share_url, signing only the chosen object on redemption."""
    storage = await get_minio_storage()
    preview = file.preview_file_object_name
    if not preview:
        if file.parse_type in (ParseType.LOCAL.value, ParseType.UNS.value):
            preview = str(file.id)
        else:
            preview = KnowledgeService.get_knowledge_preview_file_object_name(file.id, file.file_name)
    original = None
    if Path(file.file_name).suffix.lower() in _ORIGINAL_PREVIEW_TYPES:
        original = file.object_name or KnowledgeService.get_knowledge_file_object_name(file.id, file.file_name)
    for name in (preview, original):
        if name and await storage.object_exists(object_name=name):
            return await storage.get_share_link(name) if sign else True
    return False
