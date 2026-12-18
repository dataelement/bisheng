"""Periodic recovery of pending DSH subject grants in their own tenant scope."""

from bisheng.dsh.domain.services.profile import profile_scope


def register_operation_tasks(app, tenant_ids):
    @app.task(name="dsh.scan_operations")
    def scan_operations():
        async def execute():
            from bisheng.dsh.admin_runtime import recover_subject_grants

            for tenant_id in await tenant_ids():
                with profile_scope(tenant_id):
                    await recover_subject_grants(tenant_id)

        from bisheng.worker._asyncio_utils import run_async_task

        return run_async_task(execute)

    return scan_operations
