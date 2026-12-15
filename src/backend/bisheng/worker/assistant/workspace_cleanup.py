"""Minute-based recovery; each business sweep has one explicit tenant proof."""

from bisheng.assistant.application.runtime import AssistantRuntimeApplication
from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
from bisheng.worker._asyncio_utils import run_async_task
from bisheng.worker.main import bisheng_celery


def require_cleanup_tenant(tenant_id, header):
    if (
        type(tenant_id) is not int
        or tenant_id <= 0
        or isinstance(header, bool)
        or str(header) != str(tenant_id)
        or get_current_tenant_id() != tenant_id
    ):
        raise ValueError("Assistant cleanup tenant proof missing or conflicting")


@bisheng_celery.task(name="assistant.workspace.dispatch_cleanup")
def dispatch_workspace_cleanup():
    application = AssistantRuntimeApplication()
    after, dispatched = 0, 0
    while True:
        tenants = run_async_task(lambda cursor=after: application.maintenance_tenants(after=cursor))
        if not tenants:
            break
        for tenant_id in tenants:
            # before_task_publish deliberately overwrites tenant_id from the
            # current context. Scope the enqueue too, not only the child body.
            with tenant_execution_scope(tenant_id):
                cleanup_workspace_tenant.apply_async(
                    kwargs={"tenant_id": tenant_id}, headers={"tenant_id": tenant_id}, queue="celery"
                )
            dispatched += 1
        after = tenants[-1]
    return {"dispatched": dispatched}


@bisheng_celery.task(bind=True, name="assistant.workspace.cleanup_tenant", acks_late=True)
def cleanup_workspace_tenant(self, *, tenant_id):
    require_cleanup_tenant(tenant_id, (self.request.headers or {}).get("tenant_id"))
    # Periodic redispatch retries every failure, including object-storage
    # outages; persistent cleanup_pending/error/tombstones are the authority.
    return run_async_task(lambda: AssistantRuntimeApplication().maintain_tenant(tenant_id))
