"""Authenticated, metadata-only ordinary telemetry; no model/billing admission."""

from fastapi import APIRouter, Depends, Request
from pydantic import ValidationError

from bisheng.common.errcode.telemetry import (
    UsageDependencyUnavailableError,
    UsageInvalidEventsError,
    UsagePayloadTooLargeError,
)
from bisheng.common.request_scope import RequestScope, request_scope
from bisheng.common.schemas.api import resp_200
from bisheng.common.schemas.telemetry.client_usage import UsageEventBatch
from bisheng.common.services.config_service import settings
from bisheng.dsh.api.dependencies import desktop_principal
from bisheng.dsh.api.responses import DshRoute
from bisheng.dsh.api.usage_body import read_usage_json
from bisheng.dsh.domain.services.access import principal_scope
from bisheng.telemetry.application.ingest_client_usage import usage_ingest_service

router = APIRouter(route_class=DshRoute)


@router.post("/dsh/telemetry/events")
@request_scope(RequestScope.CREDENTIAL)
async def ingest_events(request: Request, principal=Depends(desktop_principal), service=Depends(usage_ingest_service)):
    if settings.client_usage_telemetry.enabled is not True:
        raise UsageDependencyUnavailableError(msg="Client usage telemetry is disabled.")
    value = await read_usage_json(request, UsageInvalidEventsError)
    if isinstance(value.get("events"), list) and len(value["events"]) > 32:
        raise UsagePayloadTooLargeError()
    try:
        batch = UsageEventBatch.model_validate(value)
    except (ValidationError, ValueError, RecursionError):
        raise UsageInvalidEventsError() from None
    with principal_scope(principal):
        return resp_200(data=await service.ingest(int(principal.tenant_id), int(principal.user_id), batch))
