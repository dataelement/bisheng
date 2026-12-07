"""Public composition seam for the authenticated client-usage endpoint."""

from bisheng.common.services.telemetry.telemetry_service import telemetry_service
from bisheng.telemetry.domain.services.client_usage_ingest import ClientUsageIngestService


def usage_ingest_service() -> ClientUsageIngestService:
    return ClientUsageIngestService(telemetry_service)
