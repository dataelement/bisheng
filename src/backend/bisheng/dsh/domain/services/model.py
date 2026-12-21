"""DSH model calls: governed snapshots, actual-use admission and durable settlement."""

import asyncio
import json
from datetime import UTC, datetime
from inspect import isawaitable
from time import monotonic, time
from uuid import uuid4
from zoneinfo import ZoneInfo

from loguru import logger
from pydantic import ValidationError
from redis.exceptions import RedisError

from bisheng.common.errcode.dsh import (
    DshContextLengthExceededError,
    DshModelNotAllowedError,
    DshMonthlyTokenLimitExceededError,
    DshQuotaUnavailableError,
    DshUnsupportedParameterError,
    DshUpstreamErrorError,
    DshUpstreamTimeoutError,
    DshUsageUnavailableError,
)
from bisheng.dsh.domain.repositories.usage import persist_quota_receipt, project_usage_direct
from bisheng.dsh.domain.schemas.chat import ChatCapabilities, DshChatRequest
from bisheng.dsh.domain.schemas.contracts import DshTokenUsage
from bisheng.dsh.domain.schemas.pricing import CreditSettingState, PricingSnapshot
from bisheng.dsh.domain.schemas.responses import DshResponsesRequest
from bisheng.dsh.domain.schemas.unified_policy import UNLIMITED_TOKEN_LIMIT
from bisheng.dsh.domain.schemas.usage import INT64_MAX, UsageEvent
from bisheng.dsh.domain.services.access import DshPrincipal, principal_scope
from bisheng.dsh.domain.services.model_display import model_display_name
from bisheng.dsh.domain.services.model_metadata import model_metadata
from bisheng.dsh.domain.services.pricing import billing_snapshot, pricing_hint
from bisheng.dsh.infrastructure.chat_adapter import DshChatAdapter
from bisheng.dsh.infrastructure.model_errors import is_context_length_error, model_failure_code
from bisheng.dsh.infrastructure.quota_redis import QuotaRejected
from bisheng.dsh.infrastructure.responses_adapter import DshResponsesAdapter
from bisheng.dsh.infrastructure.telemetry import record_native_model_invoke, record_settlement, request_trace
from bisheng.dsh.infrastructure.usage_contract import enforce_inclusive
from bisheng.llm.domain.pricing.tenant_pricing import aread_effective_pricing


def error_response(error, request_id: str) -> dict:
    return {
        "error": {"message": error.Msg, "type": error.ErrorType, "code": error.ClientCode},
        "request_id": request_id,
    }


def usage_response(usage: DshTokenUsage) -> dict:
    return {
        "prompt_tokens": usage.input_tokens,
        "completion_tokens": usage.output_tokens,
        "total_tokens": usage.total_tokens,
        "prompt_tokens_details": {
            "cached_tokens": usage.cache_read_tokens,
            "cache_creation_tokens": usage.cache_creation_tokens,
        },
    }


def sse(data: dict) -> str:
    return "data: " + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n\n"


def _beyond_accounting_range(event: UsageEvent, usage: DshTokenUsage) -> bool:
    candidate = event.model_copy(update=usage.model_dump())
    return any(value is not None and value > INT64_MAX for value in (candidate.billed_tokens, candidate.cost_micro))


def build_terminal_usage_event(
    event: UsageEvent,
    usage: DshTokenUsage,
    status: str,
    error_code: str | None = None,
    *,
    now: datetime,
    provider_request_id: str | None = None,
) -> UsageEvent:
    """Build the immutable terminal UsageEvent shared by Redis and SQL settlement paths."""
    ts = now.replace(tzinfo=UTC) if now.tzinfo is None else now
    # F016: one token-usage contract for every source, applied to the call's totals.
    usage = enforce_inclusive(usage, model_id=event.model_id, request_id=event.request_id)
    if usage.total_tokens is not None and _beyond_accounting_range(event, usage):
        # F016: a measurement too large to bill is settled like a missing one: nothing charged, flagged.
        logger.error("DSH usage outside the accounting range for request {}", event.request_id)
        usage, error_code = DshTokenUsage(), "usage_out_of_range"
    return UsageEvent.model_validate(
        event.model_copy(
            update={
                **usage.model_dump(),
                "event_version": event.event_version + 1,
                "status": status if usage.total_tokens is not None else "USAGE_UNKNOWN",
                "usage_source": "PROVIDER" if usage.total_tokens is not None else None,
                "ended_at": ts,
                "settled_at": ts if usage.total_tokens is not None else None,
                "provider_request_id": provider_request_id,
                "error_code": error_code or ("usage_missing" if usage.total_tokens is None else None),
                "latency_ms": max(0, int((ts - event.started_at).total_seconds() * 1000)),
            }
        ).model_dump()
    )


class DshModelService:
    def __init__(
        self,
        *,
        policy_reader,
        model_loader,
        llm_builder,
        capabilities_for,
        usage,
        now,
        billing_timezone: str = "Asia/Shanghai",
        audit_factory=None,
        display_names_reader=None,
        credit_setting_reader=None,
        hint_context_reader=None,
        visible_models_reader=None,
        catalog_loader=None,
        billing_enabled: bool | None = None,
    ):
        self.policy_reader, self.model_loader, self.llm_builder = policy_reader, model_loader, llm_builder
        self.capabilities_for, self.usage, self.now = capabilities_for, usage, now
        self.billing_timezone = billing_timezone
        self.timezone = ZoneInfo(billing_timezone)
        self.adapter = DshChatAdapter()
        self.responses_adapter = DshResponsesAdapter()
        self.audit_factory = audit_factory
        self.display_names_reader = display_names_reader
        self.credit_setting_reader = credit_setting_reader
        self.hint_context_reader = hint_context_reader
        self.visible_models_reader = visible_models_reader
        self.catalog_loader = catalog_loader
        self.billing_enabled = billing_enabled

    def _is_billing_enabled(self) -> bool:
        if self.billing_enabled is not None:
            return self.billing_enabled
        from bisheng.common.services.config_service import settings

        return bool(settings.credit_billing.enabled)

    async def list_models(self, principal: DshPrincipal) -> dict:
        with principal_scope(principal):
            billed = self._is_billing_enabled()
            names = await self.display_names_reader() if self.display_names_reader else {}
            if not billed and self.visible_models_reader is not None:
                model_ids = await self.visible_models_reader(int(principal.user_id))
                hint_context = None
            else:
                policy = await self.policy_reader(int(principal.user_id))
                model_ids = policy.allowed_model_ids if policy else []
                hint_context = await self.hint_context_reader() if (billed and self.hint_context_reader) else None
            result = []
            # Ascending id, as the admin table and the web list: the first entry is what a new
            # conversation falls back to, whichever policy rows happen to exist.
            ordered = sorted(set(model_ids))
            if not ordered:
                return {"object": "list", "data": []}
            catalog = await self.catalog_loader(ordered) if self.catalog_loader else None
            for model_id in ordered:
                if catalog is None:
                    try:
                        model, server = await self.model_loader(model_id)
                    except DshModelNotAllowedError:
                        continue
                elif model_id in catalog:
                    model, server = catalog[model_id]
                else:
                    continue
                try:
                    capabilities = self.capabilities_for(model, server)
                    if isawaitable(capabilities):
                        capabilities = await capabilities
                except (ValueError, ValidationError):
                    logger.warning("DSH model {} has invalid protocol configuration", model.id)
                    continue
                if capabilities is None:
                    continue
                price = await aread_effective_pricing(model) if hint_context else None
                created = model.create_time
                if isinstance(created, datetime):
                    created = created.replace(tzinfo=UTC) if created.tzinfo is None else created
                    created = int(created.timestamp())
                else:
                    created = 0
                result.append(
                    {
                        "id": f"bisheng:{model.id}",
                        "object": "model",
                        "created": created,
                        "owned_by": "bisheng",
                        "display_name": model_display_name(model, server, names.get(str(model.id))),
                        "capabilities": capabilities.client_fields(),
                        **model_metadata(model, capabilities),
                        # F016: optional field; older desktop clients ignore unknown keys.
                        **({"pricing_hint": pricing_hint(model.id, price, hint_context)} if hint_context else {}),
                        **(
                            {"reasoning": capabilities.reasoning.model_dump(exclude_none=True)}
                            if capabilities.reasoning
                            else {}
                        ),
                    }
                )
            return {"object": "list", "data": result}

    async def complete(
        self,
        principal: DshPrincipal,
        request: DshChatRequest | DshResponsesRequest,
        *,
        request_id: str | None = None,
        audit_context=None,
        audit_callback=None,
        conversation=None,
    ):
        request_id = request_id or str(uuid4())
        with principal_scope(principal), request_trace(request_id):
            billed = self._is_billing_enabled()
            if not billed and self.visible_models_reader is not None:
                visible_ids = await self.visible_models_reader(int(principal.user_id))
                if request.model_id not in visible_ids:
                    raise DshModelNotAllowedError()
                policy = None
                selected_policy = None
            else:
                policy = await self.policy_reader(int(principal.user_id))
                if policy is None or request.model_id not in policy.allowed_model_ids:
                    raise DshModelNotAllowedError()
                selected_policy = next(row for row in policy.rows if row.model_id == request.model_id)
                unlimited = policy.monthly_token_limit == UNLIMITED_TOKEN_LIMIT
                if billed and not unlimited and selected_policy.quota_sync_state != "READY":
                    raise DshQuotaUnavailableError()
            model, server = await self.model_loader(request.model_id)
            if model.id != request.model_id:
                raise DshModelNotAllowedError()
            # F016: the loaded model is read uncached, so its prices are current; freeze them now.
            if billed:
                setting = await self.credit_setting_reader() if self.credit_setting_reader else CreditSettingState()
                pricing = billing_snapshot(await aread_effective_pricing(model), setting, model_id=model.id)
            else:
                pricing = PricingSnapshot(
                    currency="CNY",
                    credit_value_micro=CreditSettingState().credit_value_micro,
                    input_micro=0,
                    cache_read_micro=0,
                    cache_write_micro=0,
                    output_micro=0,
                )
            try:
                capabilities: ChatCapabilities | None = self.capabilities_for(model, server)
                if isawaitable(capabilities):
                    capabilities = await capabilities
            except (ValueError, ValidationError) as exc:
                raise DshUnsupportedParameterError() from exc
            if capabilities is None:
                raise DshUnsupportedParameterError()
            llm = self.llm_builder(model, server, principal, request)
            native = isinstance(request, DshResponsesRequest)
            adapter = self.responses_adapter if native else self.adapter
            execution = adapter.prepare(
                request, llm, capabilities, max_output_tokens=(model.config or {}).get("max_tokens")
            )
            from bisheng.llm.domain.services.privacy_settings import amodel_privacy

            privacy_selection = await amodel_privacy(server) if native or self.audit_factory is not None else None
            if native and hasattr(execution, "user_id"):
                execution.user_id = int(principal.user_id)
                execution.privacy_selection = privacy_selection
            if conversation is not None:
                headers = conversation.upstream_headers(principal, model.id)
                execution.parameters["extra_headers"] = headers
                if native or capabilities.prompt_cache_key:
                    execution.parameters["prompt_cache_key"] = headers["session_id"]
            started = self.now()
            started = started.replace(tzinfo=UTC) if started.tzinfo is None else started
            exempt = pricing.free or (policy is not None and policy.monthly_token_limit == UNLIMITED_TOKEN_LIMIT)
            event = UsageEvent(
                request_id=request_id,
                trace_id=request_id,
                tenant_id=int(principal.tenant_id),
                user_id=int(principal.user_id),
                session_id=principal.session_id,
                model_id=request.model_id,
                pricing=pricing,
                counts_toward_allowance=not exempt,
                usage_month=started.astimezone(self.timezone).strftime("%Y-%m"),
                billing_timezone=self.billing_timezone,
                policy_version=selected_policy.version if selected_policy is not None else 1,
                quota_epoch=policy.quota_epoch if policy is not None else 1,
                event_version=1,
                status="RUNNING",
                started_at=started,
            )
            if billed:
                execution._dsh_unlimited = exempt
                execution._dsh_admitted_in_redis = True
                try:
                    # Free models and unlimited users are recorded without comparing against the allowance.
                    admission = {"mode": "unmetered"} if exempt else {}
                    if (head := getattr(policy, "quota_receipt_head", None)) is not None:
                        admission["receipt_head"] = 0 if exempt else head
                    event = await self.usage.check_and_start(
                        event, monthly_token_limit=policy.monthly_token_limit, **admission
                    )
                except QuotaRejected as error:
                    if not exempt:
                        if error.reason == "quota_exceeded":
                            raise DshMonthlyTokenLimitExceededError() from error
                        if error.reason == "model_not_allowed":
                            raise DshModelNotAllowedError() from error
                        raise DshQuotaUnavailableError() from error
                    execution._dsh_admitted_in_redis = False
                    logger.warning(
                        "DSH quota admission bypassed for quota-exempt user {} ({})", principal.user_id, error.reason
                    )
                except (RedisError, DshQuotaUnavailableError) as error:
                    if not exempt:
                        raise
                    execution._dsh_admitted_in_redis = False
                    logger.warning(
                        "DSH quota redis bypassed for quota-exempt user {} ({})",
                        principal.user_id,
                        type(error).__name__,
                    )
            if native:
                try:
                    execution.model_telemetry = {
                        "model_name": model.model_name or model.name,
                        "model_type": model.model_type,
                        "model_server_id": server.id,
                        "model_server_name": server.name,
                        "start_time": int(time()),
                        "clock": monotonic(),
                    }
                except (AttributeError, TypeError):
                    # Optional naming metadata never changes admission or execution.
                    logger.warning("Native model telemetry metadata unavailable")
            if self.audit_factory is not None and privacy_selection is None:
                try:
                    execution.capture = await self.audit_factory(
                        principal, request, request_id, started, model, server, audit_context
                    )
                    execution.audit_input = request
                    if audit_callback is not None:
                        audit_callback(execution.capture)
                except Exception as error:
                    # Optional audit composition never invalidates an admitted model call.
                    logger.warning("DSH audit capture unavailable ({})", type(error).__name__)
            if request.stream:
                return PreparedStream(self, principal, request, execution, event)
            try:
                result = await execution.invoke()
            except asyncio.CancelledError:
                await asyncio.shield(self._settle(event, execution, "CANCELLED", "cancelled"))
                raise
            except Exception as error:
                await self._settle(event, execution, "FAILED", model_failure_code(error))
                raise self._public_error(error) from error
            await self._settle(event, execution, getattr(execution, "status", "SUCCEEDED"))
            if native:
                return result
            return {
                "id": "chatcmpl-" + event.request_id,
                "object": "chat.completion",
                "created": int(started.timestamp()),
                "model": request.model,
                "choices": [{"index": 0, **result}],
                "usage": usage_response(execution.usage),
            }

    @staticmethod
    def _public_error(error):
        if isinstance(
            error,
            (
                DshUsageUnavailableError,
                DshContextLengthExceededError,
                DshUnsupportedParameterError,
                DshUpstreamErrorError,
            ),
        ):
            return error
        if isinstance(error, TimeoutError):
            return DshUpstreamTimeoutError()
        if is_context_length_error(error):
            return DshContextLengthExceededError()
        return DshUpstreamErrorError()

    async def _settle(self, event, execution, status, error_code=None):
        if not self._is_billing_enabled():
            record_native_model_invoke(event, execution, status)
            return
        extra = (
            {"unlimited": True, "admitted_in_redis": getattr(execution, "_dsh_admitted_in_redis", True)}
            if getattr(execution, "_dsh_unlimited", False)
            else {}
        )
        try:
            terminal = await self.settle_usage(
                event,
                execution.usage,
                status,
                error_code or getattr(execution, "failure_code", None),
                provider_request_id=execution.provider_request_id,
                **extra,
            )
        except DshUsageUnavailableError:
            execution.audit("usage", "UNCERTAIN")
            raise
        finally:
            record_native_model_invoke(event, execution, status)
        execution.audit("usage", "SETTLED" if terminal.total_tokens is not None else "USAGE_UNKNOWN")

    async def settle_usage(
        self,
        event,
        usage,
        status,
        error_code=None,
        *,
        provider_request_id=None,
        unlimited: bool = False,
        admitted_in_redis: bool = True,
    ):
        """Settle the shared ledger for platform Chat and desktop model calls."""
        terminal = build_terminal_usage_event(
            event,
            usage,
            status,
            error_code,
            now=self.now(),
            provider_request_id=provider_request_id,
        )
        if not admitted_in_redis and unlimited:
            await project_usage_direct(terminal)
            record_settlement(terminal)
            return terminal
        try:
            await self.usage.record_usage(terminal, event.event_version)
        except Exception as error:
            logger.exception("DSH settlement uncertain for request {}", event.request_id)
            if unlimited:
                logger.warning("DSH settlement falling back to SQL for unlimited request {}", event.request_id)
                await project_usage_direct(terminal)
                record_settlement(terminal)
                return terminal
            recoverable = isinstance(error, (RedisError, DshQuotaUnavailableError)) or (
                isinstance(error, QuotaRejected)
                and error.reason
                in {
                    "recovery_in_progress",
                    "recovery_required",
                    "quota_unavailable",
                    "ledger_write_incomplete",
                    "quota_receipts_pending",
                    "quota_receipts_unavailable",
                    "missing_user_ledger",
                    "missing_or_bad_ledger",
                    "reconciliation_required",
                }
            )
            if recoverable:
                await persist_quota_receipt(terminal)
                record_settlement(terminal)
                return terminal
            try:
                current = await self.usage.get_request(event)
            except Exception:
                logger.exception("DSH settlement could not be confirmed for request {}", event.request_id)
                raise DshUsageUnavailableError() from error
            if current is None or current.model_dump() != terminal.model_dump():
                raise DshUsageUnavailableError() from error
        record_settlement(terminal)
        return terminal

    async def _stream(self, principal, request, execution, event):
        if isinstance(request, DshResponsesRequest):
            source = self._stream_responses(execution, event)
            try:
                async for frame in source:
                    yield frame
            finally:
                # Closing this generator does not close the inner one; do it explicitly.
                await source.aclose()
            return
        source = execution.stream()
        common = {
            "id": "chatcmpl-" + event.request_id,
            "object": "chat.completion.chunk",
            "created": int(event.started_at.timestamp()),
            "model": request.model,
        }
        first = True
        try:
            async for delta in source:
                if first:
                    delta = {"role": "assistant", **delta}
                    first = False
                yield sse({**common, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]})
        except (asyncio.CancelledError, GeneratorExit):
            await source.aclose()
            await asyncio.shield(self._settle(event, execution, "CANCELLED", "cancelled"))
            raise
        except Exception as error:
            try:
                await self._settle(event, execution, "FAILED", model_failure_code(error))
                public = self._public_error(error)
            except DshUsageUnavailableError as settlement_error:
                public = settlement_error
            yield "event: error\n" + sse(error_response(public, event.request_id))
            return
        finally:
            await source.aclose()
        try:
            await self._settle(event, execution, "SUCCEEDED")
        except DshUsageUnavailableError as error:
            yield "event: error\n" + sse(error_response(error, event.request_id))
            return
        yield sse({**common, "choices": [{"index": 0, "delta": {}, "finish_reason": execution.finish_reason}]})
        if request.stream_options is not None:
            yield sse({**common, "choices": [], "usage": usage_response(execution.usage)})
        yield "data: [DONE]\n\n"

    async def _stream_responses(self, execution, event):
        source = execution.stream()
        try:
            async for item in source:
                if item["type"] in {"response.completed", "response.failed", "response.incomplete"}:
                    terminal = item
                else:
                    yield "event: " + item["type"] + "\n" + sse(item)
        except (asyncio.CancelledError, GeneratorExit):
            await source.aclose()
            await asyncio.shield(self._settle(event, execution, "CANCELLED", "cancelled"))
            raise
        except Exception as error:
            try:
                await self._settle(event, execution, "FAILED", model_failure_code(error))
                public = self._public_error(error)
            except DshUsageUnavailableError as settlement_error:
                public = settlement_error
            yield "event: error\n" + sse({"type": "error", **error_response(public, event.request_id)})
            return
        finally:
            await source.aclose()
        try:
            await self._settle(event, execution, execution.status)
        except DshUsageUnavailableError as error:
            yield "event: error\n" + sse({"type": "error", **error_response(error, event.request_id)})
            return
        yield "event: " + terminal["type"] + "\n" + sse(terminal)


class PreparedStream:
    """API must close this stream even if the HTTP peer leaves before first read."""

    def __init__(self, service, principal, request, execution, event):
        self.service, self.principal, self.execution, self.event = service, principal, execution, event
        self.source = service._stream(principal, request, execution, event)
        self.started = False
        self.closed = False

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.closed:
            raise StopAsyncIteration
        self.started = True
        with principal_scope(self.principal), request_trace(self.event.request_id):
            return await anext(self.source)

    async def aclose(self):
        if self.closed:
            return
        self.closed = True
        with principal_scope(self.principal), request_trace(self.event.request_id):
            if not self.started:
                self.execution.usage = DshTokenUsage(input_tokens=0, output_tokens=0, total_tokens=0)
                await self.service._settle(self.event, self.execution, "CANCELLED", "cancelled_before_upstream")
            await self.source.aclose()
