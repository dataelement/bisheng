"""Narrow read-only export contract; never admits, replays or settles a call."""

from datetime import UTC, datetime

from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
from bisheng.dsh.domain.repositories.usage_export import UsageExportRepository


def _range(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise ValueError("Usage export requires an ordered aware time range")
    return start.astimezone(UTC).replace(tzinfo=None), end.astimezone(UTC).replace(tzinfo=None)


def iter_usage_calls(tenant_id: int, start: datetime, end: datetime, *, page_size: int = 1000):
    TelemetryReadScope(tenant_id)
    if type(page_size) is not int or not 1 <= page_size <= 1000:
        raise ValueError("Usage export page size must be between 1 and 1000")
    start, end = _range(start, end)
    after = None
    while True:
        with tenant_execution_scope(tenant_id), strict_tenant_filter():
            rows = UsageExportRepository.page(start, end, after=after, page_size=page_size)
        if not rows:
            return
        yield from rows
        last = rows[-1]
        after = (last["started_at"].astimezone(UTC).replace(tzinfo=None), last["request_id"])
        if len(rows) < page_size:
            return


def count_missing_started_calls(tenant_id: int, start: datetime, end: datetime) -> int:
    TelemetryReadScope(tenant_id)
    start, end = _range(start, end)
    with tenant_execution_scope(tenant_id), strict_tenant_filter():
        return UsageExportRepository.count_missing_started(start, end)
