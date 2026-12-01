"""Accept client statistics independently from prompt execution and durable storage."""

from bisheng.common.errcode.telemetry import UsageDependencyUnavailableError, UsageScopeDeniedError
from bisheng.common.schemas.telemetry.client_usage import UsageEventBatch
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope


class ClientUsageIngestService:
    def __init__(self, writer):
        self.writer = writer

    async def ingest(self, tenant_id: int, user_id: int, batch: UsageEventBatch) -> dict:
        scope = TelemetryReadScope(tenant_id)
        if type(user_id) is not int or user_id <= 0:
            raise UsageScopeDeniedError()
        for event in batch.events:
            queued = await self.writer.log_event(
                user_id,
                event.event_name,
                None,
                event,
                tenant_id=scope.tenant_id,
                event_id=event.storage_id(scope.tenant_id, user_id),
                occurred_at_ms=event.occurred_at_ms,
            )
            if queued is not True:
                raise UsageDependencyUnavailableError()
        # This acknowledges ordinary scheduling, never ES persistence or prompt durability.
        return {"accepted_count": len(batch.events), "ingest_status": "queued"}
