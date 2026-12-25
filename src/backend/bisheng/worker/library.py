"""Bounded independent history scans. Durable notifications survive a broker outage."""

from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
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
        return await sync_tenant(tenant_id)
    finally:
        # redis-py releases by owner token. If we outlive the lease, DB row
        # locks and revision checks remain authoritative for each projection.
        await lock.release()


@bisheng_celery.task(name="workstation.sync_library", ignore_result=True)
def sync_library():
    from bisheng.workstation.domain.repositories.library_history import due_tenants
    from bisheng.workstation.domain.services.library_history import history_enabled

    after = 0
    while True:
        tenants = run_async_task(lambda cursor=after: due_tenants(cursor))
        if not tenants:
            return
        for tenant_id, pending in tenants:
            if not pending and not history_enabled(tenant_id):
                continue
            with tenant_execution_scope(tenant_id):
                scan_library_tenant.apply_async(args=(tenant_id,), headers={"tenant_id": tenant_id})
        after = tenants[-1][0]


@bisheng_celery.task(bind=True, name="workstation.scan_library_tenant", ignore_result=True)
def scan_library_tenant(self, tenant_id):
    from bisheng.dsh.domain.repositories.operations_identity import OperationsIdentityRecords

    header = (self.request.headers or {}).get("tenant_id")
    if type(header) is not int or header != tenant_id or get_current_tenant_id() != tenant_id:
        raise ValueError("Missing or conflicting library tenant")
    with tenant_execution_scope(tenant_id):
        if not run_async_task(lambda: OperationsIdentityRecords().active_tenant(tenant_id)):
            return
        if run_async_task(lambda: _scan_once(tenant_id)):
            # Yield to live traffic between pages. Beat recovers a lost continuation.
            scan_library_tenant.apply_async(args=(tenant_id,), headers={"tenant_id": tenant_id}, countdown=1)
