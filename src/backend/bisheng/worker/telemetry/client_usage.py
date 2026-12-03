"""Three independent daily jobs using trusted per-tenant message headers."""

from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
from bisheng.telemetry.domain.services.client_usage_sync import ClientUsageSyncService, iter_stat_days
from bisheng.tenant.application.telemetry import active_statistics_tenants
from bisheng.worker.main import bisheng_celery


def _sync(task, method_name, tenant_id, start_date, end_date):
    periods = list(iter_stat_days(start_date, end_date))
    start_date = periods[0][0].isoformat()
    # Freeze the dispatch date so a queued child crossing midnight does not
    # silently recalculate a different "yesterday".
    from datetime import timedelta

    end_date = (periods[-1][0] + timedelta(days=1)).isoformat()
    if tenant_id is None:
        messages = []
        for identifier in active_statistics_tenants():
            TelemetryReadScope(identifier)
            # The existing before_task_publish hook writes the ambient tenant
            # into headers; scope each publication rather than bypassing reads.
            with tenant_execution_scope(identifier):
                result = task.apply_async(
                    kwargs={"tenant_id": identifier, "start_date": start_date, "end_date": end_date},
                    headers={"tenant_id": identifier},
                )
            messages.append(str(result.id))
        return {"queued": len(messages), "task_ids": messages, "start_date": start_date, "end_date": end_date}
    TelemetryReadScope(tenant_id)
    header = (getattr(task.request, "headers", None) or {}).get("tenant_id")
    if isinstance(header, str) and header.isascii() and header.isdigit():
        header = int(header)
    if header is not None:
        TelemetryReadScope(header)
        if header != tenant_id:
            raise ValueError("Usage task header and payload tenant disagree")
    elif not getattr(task.request, "called_directly", False):
        raise ValueError("Usage task requires an explicit tenant header")
    with tenant_execution_scope(tenant_id), strict_tenant_filter():
        return getattr(ClientUsageSyncService(), method_name)(tenant_id, start_date, end_date)


@bisheng_celery.task(bind=True, name="bisheng.worker.telemetry.client_usage.sync_model_calls")
def sync_model_calls(self, tenant_id: int | None = None, start_date: str | None = None, end_date: str | None = None):
    return _sync(self, "sync_model_calls", tenant_id, start_date, end_date)


@bisheng_celery.task(bind=True, name="bisheng.worker.telemetry.client_usage.sync_client_activity")
def sync_client_activity(
    self, tenant_id: int | None = None, start_date: str | None = None, end_date: str | None = None
):
    return _sync(self, "sync_client_activity", tenant_id, start_date, end_date)


@bisheng_celery.task(bind=True, name="bisheng.worker.telemetry.client_usage.sync_active_intervals")
def sync_active_intervals(
    self, tenant_id: int | None = None, start_date: str | None = None, end_date: str | None = None
):
    return _sync(self, "sync_active_intervals", tenant_id, start_date, end_date)
