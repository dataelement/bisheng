"""Read-authorized, target-scoped capability discovery shared by open adapters."""

from fastapi import HTTPException

from bisheng.common.errcode.http_error import NotFoundError
from bisheng.common.errcode.knowledge import KnowledgeTypeNotSupportedError
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
from bisheng.knowledge.domain.services.upload_type_policy import upload_capabilities


async def get_target_upload_capabilities(*, login_user, knowledge_id, parent_id, space_service_factory):
    tenant_id = get_current_tenant_id()
    if tenant_id is None or login_user.tenant_id != tenant_id:
        raise NotFoundError.http_exception()
    row = await KnowledgeDao.aquery_by_id(knowledge_id)
    if row is None or row.tenant_id != tenant_id:
        raise NotFoundError.http_exception()
    if row.type == 3:
        service = space_service_factory()
        await service._require_read_permission(knowledge_id)
        if parent_id is not None:
            await service._get_folder_for_action(knowledge_id, parent_id)
            await service._require_action("folder", parent_id, "visible")
    elif row.type in (0, 1):
        await KnowledgeService.permission_service.ensure_knowledge_read_async(
            login_user=login_user,
            owner_user_id=row.user_id,
            knowledge_id=row.id,
        )
        if parent_id is not None:
            raise HTTPException(400, "Document libraries do not accept a target folder")
    else:
        raise KnowledgeTypeNotSupportedError.http_exception()
    return upload_capabilities(knowledge_id=knowledge_id, parent_id=parent_id, resource_type=row.type)
