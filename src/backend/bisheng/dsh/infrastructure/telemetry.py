"""DSH observability is best-effort and never participates in quota decisions."""

from contextlib import contextmanager
from time import monotonic

from loguru import logger

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum, StatusEnum
from bisheng.common.schemas.telemetry.event_data_schema import ModelInvokeEventData
from bisheng.common.services import telemetry_service
from bisheng.common.services.metric_log import emit_metric
from bisheng.core.logger import trace_id_var


@contextmanager
def request_trace(request_id: str):
    token = trace_id_var.set(request_id)
    try:
        yield
    finally:
        trace_id_var.reset(token)


def record_settlement(event):
    try:
        # Only allowlisted accounting fields, never messages, tokens or upstream errors.
        emit_metric(
            "dsh_settlement",
            app_type="dsh_desktop",
            request_id=event.request_id,
            tenant_id=event.tenant_id,
            user_id=event.user_id,
            model_id=event.model_id,
            status=event.status,
            used_tokens=event.total_tokens,
        )
    except Exception:
        logger.warning("DSH settlement telemetry unavailable for request {}", event.request_id)


def record_native_model_invoke(event, execution, status):
    """Native Responses bypasses the LangChain model-invoke decorators."""
    metadata = getattr(execution, "model_telemetry", None)
    if metadata is None:
        return
    execution.model_telemetry = None  # One optional event per execution, including interrupted streams.
    try:
        fields = dict(metadata)
        elapsed = max(0, int(monotonic() - fields.pop("clock")))
        usage = execution.usage
        start = fields.pop("start_time")
        telemetry_service.log_event_sync(
            user_id=event.user_id,
            tenant_id=event.tenant_id,
            event_type=BaseTelemetryTypeEnum.MODEL_INVOKE,
            trace_id=event.trace_id,
            event_data=ModelInvokeEventData(
                **fields,
                request_id=event.request_id,
                model_id=event.model_id,
                app_id="dsh-desktop",
                app_name="DSH Desktop",
                app_type=ApplicationTypeEnum.DSH_DESKTOP,
                start_time=start,
                end_time=start + elapsed,
                first_token_cost_time=None,
                status=StatusEnum.SUCCESS if status == "SUCCEEDED" else StatusEnum.FAILED,
                is_stream=execution.request.stream,
                input_token=usage.input_tokens or 0,
                output_token=usage.output_tokens or 0,
                cache_token=usage.cache_read_tokens or 0,
                total_token=usage.total_tokens or 0,
            ),
        )
    except (KeyError, ValueError, TypeError, AttributeError):
        # Optional display metadata cannot invalidate a completed model call.
        logger.exception("Native model-invoke telemetry unavailable")
