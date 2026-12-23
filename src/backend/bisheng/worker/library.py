"""Bounded independent history scans. Durable notifications survive a broker outage."""

from loguru import logger

from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.worker._asyncio_utils import run_async_task
from bisheng.worker.main import bisheng_celery


@bisheng_celery.task(bind=True, name="workstation.project_delivery", ignore_result=True)
def project_delivery(self, job_id):
    from bisheng.workstation.domain.services.library_history import sync_tenant

    tenant_id = (self.request.headers or {}).get("tenant_id")
    if not job_id or not isinstance(job_id, str):
        raise ValueError("A persisted delivery notification is required")

    async def execute():
        with tenant_execution_scope(tenant_id):
            await sync_tenant(tenant_id, job_id)

    run_async_task(execute)


async def _scan_once(tenant_id):
    """Beat ticks can backlog during startup. Coalesce concurrent passes per tenant."""
    from bisheng.workstation.domain.services.library_history import sync_tenant

    redis = await get_redis_client()
    lock = redis.async_connection.lock(
        f"workstation:library:scan:{tenant_id}", timeout=120, blocking=False, thread_local=False
    )
    if not await lock.acquire():
        return
    try:
        await sync_tenant(tenant_id)
    finally:
        # redis-py releases by owner token. If we outlive the lease, DB row
        # locks and revision checks remain authoritative for each projection.
        await lock.release()


@bisheng_celery.task(name="workstation.sync_library", ignore_result=True)
def sync_library():
    from bisheng.dsh.operations_runtime import active_tenant_ids

    async def execute():
        for tenant_id in await active_tenant_ids():
            try:
                with tenant_execution_scope(tenant_id):
                    await _scan_once(tenant_id)
            except Exception as exc:
                logger.warning("Library tenant reconciliation deferred ({})", type(exc).__name__)

    run_async_task(execute)
