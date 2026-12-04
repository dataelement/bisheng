"""Hourly cleanup for terminal abnormal knowledge-space source files."""

from __future__ import annotations

import logging
from datetime import datetime

from bisheng.core.context.tenant import DEFAULT_TENANT_ID, set_current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.database.models.tenant import TenantDao
from bisheng.knowledge.domain.repositories.implementations.knowledge_file_repository_impl import (
    KnowledgeFileRepositoryImpl,
)
from bisheng.knowledge.domain.services.abnormal_auto_delete_service import AbnormalAutoDeleteService
from bisheng.worker._asyncio_utils import run_async_task
from bisheng.worker.main import bisheng_celery

logger = logging.getLogger(__name__)
DEFAULT_QUEUE = "celery"


@bisheng_celery.task(
    name="bisheng.worker.knowledge.abnormal_auto_delete.fanout_abnormal_auto_delete",
    acks_late=True,
)
def fanout_abnormal_auto_delete(_task=None):
    return run_async_task(_fanout_tenants)


async def _fanout_tenants() -> int:
    tenant_ids = [DEFAULT_TENANT_ID, *await TenantDao.aget_children_ids_active(DEFAULT_TENANT_ID)]
    ordered = sorted({int(value) for value in tenant_ids if int(value) > 0})
    for tenant_id in ordered:
        auto_delete_abnormal_files.apply_async(
            kwargs={"tenant_id": tenant_id},
            headers={"tenant_id": tenant_id},
            queue=DEFAULT_QUEUE,
        )
    logger.info("abnormal auto delete fanout tenants=%s", ordered)
    return len(ordered)


@bisheng_celery.task(
    name="bisheng.worker.knowledge.abnormal_auto_delete.auto_delete_abnormal_files",
    acks_late=True,
)
def auto_delete_abnormal_files(tenant_id: int, _task=None):
    return run_async_task(lambda: _run_tenant(int(tenant_id)))


async def _run_tenant(tenant_id: int) -> dict[str, int]:
    set_current_tenant_id(tenant_id)
    async with get_async_db_session() as session:
        service = AbnormalAutoDeleteService(
            tenant_id=tenant_id,
            file_repository=KnowledgeFileRepositoryImpl(session),
            now=datetime.now(),
        )
        return await service.run()
