"""The shared, already-authorized usage-analysis composition seam."""

from datetime import date

from bisheng.common.services.config_service import settings
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.department.application.statistics_directory import statistics_directory
from bisheng.telemetry.domain.repositories.sync_results import get_sync_results
from bisheng.telemetry_search.domain.repositories.usage_analytics import UsageAnalyticsRepository
from bisheng.telemetry_search.domain.schemas.usage_analytics import UsageAnalyticsQuery
from bisheng.telemetry_search.domain.services.usage_analytics import UsageAnalyticsService


async def query_usage(scope: TelemetryReadScope, query: UsageAnalyticsQuery) -> dict:
    """Callers authorize a board or management read before creating this scope."""
    configured = settings.client_usage_telemetry.start_date
    support_from = configured if isinstance(configured, date) else None
    service = UsageAnalyticsService(
        UsageAnalyticsRepository(), statistics_directory, get_sync_results, support_from=support_from
    )
    return await service.query(scope, query)
