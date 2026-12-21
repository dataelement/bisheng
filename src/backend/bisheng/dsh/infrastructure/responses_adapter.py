"""Native Responses execution, using the configured SDK client without Chat conversion."""

import asyncio
import json

import httpx
from loguru import logger
from pydantic import TypeAdapter, ValidationError

from bisheng.common.errcode.dsh import DshInvalidRequestError, DshUnsupportedParameterError, DshUpstreamErrorError
from bisheng.common.errcode.llm import PrivacyToolArgumentsError
from bisheng.dsh.domain.schemas.contracts import DshTokenUsage
from bisheng.dsh.domain.schemas.responses import (
    MAX_EVENT_BYTES,
    MAX_RESPONSE_BYTES,
    FunctionCall,
    InputImage,
    InputItem,
    Message,
)
from bisheng.dsh.infrastructure.model_errors import provider_failure_code
from bisheng.dsh.infrastructure.model_network import invoke_model, stream_model
from bisheng.llm.domain.services.privacy_model_call import (
    PrivacyModelCall,
    json_arguments,
    text_content,
    tool_descriptions,
)
from bisheng.llm.domain.services.privacy_redaction import StreamingText

OUTPUT_ITEM = TypeAdapter(InputItem)
TERMINAL = {"response.completed", "response.failed", "response.incomplete"}
EVENTS = TERMINAL | {
    "response.created",
    "response.in_progress",
    "response.output_item.added",
    "response.output_item.done",
    "response.content_part.added",
    "response.content_part.done",
    "response.output_text.delta",
    "response.output_text.done",
    "response.output_text.annotation.added",
    "response.refusal.delta",
    "response.refusal.done",
    "response.reasoning_summary_part.added",
    "response.reasoning_summary_part.done",
    "response.reasoning_summary_text.delta",
    "response.reasoning_summary_text.done",
    "response.reasoning_text.delta",
    "response.reasoning_text.done",
    "response.function_call_arguments.delta",
    "response.function_call_arguments.done",
}


class BoundedSupplierStream(httpx.AsyncByteStream):
    """Bound raw bytes before the SDK's JSON/SSE decoder buffers them."""

    def __init__(self, source):
        self.source = source

    async def __aiter__(self):
        size = 0
        async for chunk in self.source:
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise DshUpstreamErrorError()
            yield chunk

    async def aclose(self):
        await self.source.aclose()


def normalize_responses_usage(raw) -> DshTokenUsage:
    if not isinstance(raw, dict):
        return DshTokenUsage()
    try:
        usage = DshTokenUsage.model_validate(
            {key: raw.get(key) for key in ("input_tokens", "output_tokens", "total_tokens")}
        )
    except ValidationError:
        return DshTokenUsage()
    details = raw.get("input_tokens_details") or {}
    for source, target in (("cached_tokens", "cache_read_tokens"), ("cache_creation_tokens", "cache_creation_tokens")):
        value = details.get(source) if isinstance(details, dict) else None
        if type(value) is int and 0 <= value <= 9223372036854775807:
            setattr(usage, target, value)
    return usage


class ResponsesExecution:
    def __init__(self, client, request, parameters):
        self.client, self.request, self.parameters = client, request, parameters
        self.usage = DshTokenUsage()
        self.provider_request_id = None
        self.status = "SUCCEEDED"
        self.source = None
        self.bytes = 0
        self.terminal = False
        self.sequence = -1
        self.capture = None
        self.audit_input = None
        self.privacy = None
        self.privacy_selection = None
        self.model_id = None
        self.user_id = None
        self._privacy_text = {}
        self._privacy_sequence = 0

    async def _prepare_privacy(self):
        selection = self.privacy_selection
        if not selection:
            return
        call = self.privacy = PrivacyModelCall(selection, self.model_id)
        call.row.user_id = self.user_id
        known = call.turn.known_count
        prepared = self._scan_parameters(call)
        if known != call.turn.known_count:
            call.row.hits.clear()
            prepared = self._scan_parameters(call)
        call.check_ready()
        self.parameters.update(prepared)

    def _scan_parameters(self, call):
        prepared = {"input": [self._privacy_item(item, inbound=True) for item in self.parameters["input"]]}
        if isinstance(self.parameters.get("instructions"), str):
            call.role = "system"
            prepared["instructions"] = call.scan(self.parameters["instructions"])
        for key in ("tools", "text"):
            if key in self.parameters:
                call.role = "tools"
                prepared[key] = tool_descriptions(self.parameters[key], call.scan)
        return prepared

    def _privacy_item(self, item, *, inbound=False):
        call = self.privacy
        if call is None:
            return item
        text = call.scan if inbound else call.turn.restore
        kind = item.get("type")
        if inbound:
            call.role = item.get("role") or kind
        if kind == "message":
            return {**item, "content": text_content(item["content"], text)}
        if kind == "function_call_output":
            return {
                **item,
                "output": call.scan_output(item["output"]) if inbound else text_content(item["output"], text),
            }
        if kind == "function_call" and item.get("arguments"):
            try:
                return {
                    **item,
                    "arguments": json_arguments(item["arguments"], call.scan if inbound else call.restore_argument),
                }
            except ValueError:
                raise PrivacyToolArgumentsError() from None
        return item

    def _pending_text(self, raw, kind):
        # A delta-only consumer must see the tail before the block's completion.
        if kind not in TERMINAL and kind not in {
            "response.output_text.done",
            "response.refusal.done",
            "response.content_part.done",
            "response.output_item.done",
        }:
            return
        for key in list(self._privacy_text):
            event, output, index, item_id = key
            if kind not in TERMINAL and (raw.get("output_index") != output or raw.get("content_index", index) != index):
                continue
            pending = self._privacy_text.pop(key).finish()
            if pending:
                self._privacy_sequence += 1
                yield {
                    "type": event,
                    "output_index": output,
                    "content_index": index,
                    "item_id": item_id,
                    "delta": pending,
                    "sequence_number": self._privacy_sequence,
                }

    def _privacy_event(self, raw, kind):
        if self.privacy is None:
            return raw
        if kind == "response.function_call_arguments.delta":
            return None
        if kind == "response.function_call_arguments.done":
            try:
                raw["arguments"] = json_arguments(raw["arguments"], self.privacy.restore_argument)
            except ValueError:
                raise PrivacyToolArgumentsError() from None
        if kind in {"response.output_item.added", "response.output_item.done"}:
            item = raw["item"]
            if kind.endswith(".added") and item.get("type") == "function_call":
                raw["item"] = {**item, "arguments": ""}
            else:
                raw["item"] = self._privacy_item(item)
        if kind in {"response.output_text.delta", "response.refusal.delta"}:
            key = (kind, raw.get("output_index"), raw.get("content_index"), raw.get("item_id"))
            reader = self._privacy_text.setdefault(key, StreamingText(self.privacy.turn))
            raw["delta"] = reader.push(raw["delta"])
            if not raw["delta"]:
                return None
        if kind in {"response.output_text.done", "response.refusal.done"}:
            field = "text" if kind == "response.output_text.done" else "refusal"
            raw[field] = self.privacy.turn.restore(raw[field])
        if kind in {"response.content_part.added", "response.content_part.done"}:
            part = raw["part"]
            for field in ("text", "refusal"):
                if field in part:
                    part[field] = self.privacy.turn.restore(part[field])
        return raw

    def audit(self, method, value):
        if self.capture is not None and self.privacy is None:
            try:
                getattr(self.capture, method)(value)
            except Exception as error:
                # Optional audit observation must never alter model execution.
                logger.warning("DSH audit observer failed ({})", type(error).__name__)

    def input_units(self):
        request = self.audit_input
        if request is None:
            return
        yield {
            "parameters": {
                key: value
                for key in type(request).model_fields
                if key not in {"input", "tools", "tool_choice"}
                if (value := getattr(request, key)) is not None
            },
            "tools": request.tools or [],
            "tool_choice": request.tool_choice,
        }
        yield from request.input

    def _bounded(self, value):
        size = len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())
        self.bytes += size
        if size > MAX_EVENT_BYTES or self.bytes > MAX_RESPONSE_BYTES:
            raise DshUpstreamErrorError()

    def _response(self, raw):
        self.provider_request_id = raw.get("id")
        self.usage = normalize_responses_usage(raw.get("usage"))
        if raw.get("status") not in {"completed", "failed", "incomplete"}:
            raise DshUpstreamErrorError()
        output = raw.get("output")
        if not isinstance(output, list) or len(output) > 4096:
            raise DshUpstreamErrorError()
        names = {tool.name for tool in self.request.tools or []}
        seen = set()
        for item in output:
            try:
                parsed = OUTPUT_ITEM.validate_python(item)
            except ValidationError as exc:
                raise DshUpstreamErrorError() from exc
            if parsed.type not in {"message", "reasoning", "function_call"}:
                raise DshUpstreamErrorError()
            if isinstance(parsed, Message) and parsed.role != "assistant":
                raise DshUpstreamErrorError()
            if isinstance(parsed, FunctionCall):
                if parsed.name not in names or parsed.call_id in seen:
                    raise DshUpstreamErrorError()
                seen.add(parsed.call_id)
        result = {**raw, "model": self.request.model, "output": [self._privacy_item(item) for item in output]}
        if raw.get("error") is not None:
            result["error"] = {"code": "upstream_error", "message": "The model request failed."}
        if raw["status"] == "failed":
            self.status = "FAILED"
            self.failure_code = provider_failure_code(raw.get("error"))
        return result

    async def invoke(self):
        try:
            await self._prepare_privacy()
            self.audit("entered", self.input_units())
            result = await invoke_model(self)
            self.audit("output", result)
            self.audit("terminal", self.status)
            return result
        except asyncio.CancelledError:
            self.audit("terminal", "CANCELLED")
            raise
        except Exception:
            self.audit("terminal", "FAILED")
            raise

        finally:
            if self.privacy:
                await self.privacy.arecord()

    async def _invoke(self):
        if self.privacy:
            self.privacy.row.sent = True
        async with self.client.responses.with_streaming_response.create(**self.parameters) as response:
            response.http_response.stream = BoundedSupplierStream(response.http_response.stream)
            parsed = await response.parse()
            raw = parsed.model_dump(mode="json", exclude_unset=True)
            self.usage = normalize_responses_usage(raw.get("usage"))
            self._bounded(raw)
            return self._response(raw)

    async def stream(self):
        source = stream_model(self)
        try:
            await self._prepare_privacy()
            self.audit("entered", self.input_units())
            async for event in source:
                self.audit("output", event)
                yield event
            self.audit("terminal", self.status)
        except (asyncio.CancelledError, GeneratorExit):
            self.audit("terminal", "CANCELLED")
            raise
        except Exception:
            self.audit("terminal", "FAILED")
            raise
        finally:
            await source.aclose()
            if self.privacy:
                await self.privacy.arecord()

    async def _stream(self):
        if self.privacy:
            self.privacy.row.sent = True
        async with self.client.responses.with_streaming_response.create(**self.parameters) as response:
            response.http_response.stream = BoundedSupplierStream(response.http_response.stream)
            self.source = await response.parse()
            events = self._events()
            try:
                async for event in events:
                    yield event
            finally:
                await events.aclose()

    async def _events(self):
        try:
            async for event in self.source:
                raw = event.model_dump(mode="json", exclude_unset=True)
                kind = raw.get("type", "")
                if kind in TERMINAL and isinstance(raw.get("response"), dict):
                    self.usage = normalize_responses_usage(raw["response"].get("usage"))
                self._bounded(raw)
                if self.terminal:
                    raise DshUpstreamErrorError()
                # Proxies may drop or rewrite sequence numbers; only enforce order when present.
                sequence = raw.get("sequence_number")
                if sequence is not None:
                    if type(sequence) is not int or sequence <= self.sequence:
                        raise DshUpstreamErrorError()
                    self.sequence = sequence
                # Suppliers add event types over time; skip unknown ones instead of failing a
                # billed stream. Unknown output item kinds are still rejected below.
                if kind not in EVENTS:
                    logger.debug("Skipping unnegotiated Responses event type={}", kind)
                    continue
                if kind in {"response.output_item.added", "response.output_item.done"}:
                    if (raw.get("item") or {}).get("type") not in {"message", "reasoning", "function_call"}:
                        raise DshUpstreamErrorError()
                if kind in TERMINAL:
                    if raw["response"].get("status") != kind.removeprefix("response."):
                        raise DshUpstreamErrorError()
                    raw["response"] = self._response(raw["response"])
                    self.terminal = True
                elif "response" in raw:
                    raw["response"]["model"] = self.request.model
                    if raw["response"].get("error"):
                        raise DshUpstreamErrorError()
                if self.privacy:
                    for tail in self._pending_text(raw, kind):
                        yield tail
                filtered = self._privacy_event(raw, kind)
                if filtered is not None:
                    if self.privacy and kind == "response.function_call_arguments.done":
                        self._privacy_sequence += 1
                        yield {
                            **{key: filtered[key] for key in ("item_id", "output_index") if key in filtered},
                            "type": "response.function_call_arguments.delta",
                            "sequence_number": self._privacy_sequence,
                            "delta": filtered["arguments"],
                        }
                    if self.privacy:
                        self._privacy_sequence += 1
                        filtered["sequence_number"] = self._privacy_sequence
                    yield filtered
            if not self.terminal:
                raise DshUpstreamErrorError()
        finally:
            await self.source.close()


class DshResponsesAdapter:
    def prepare(self, request, llm, capabilities, *, max_output_tokens=None):
        if (
            not capabilities.responses
            or (request.stream and not capabilities.streaming)
            or (request.tools and not capabilities.tools)
        ):
            raise DshUnsupportedParameterError()
        if (
            max_output_tokens is not None
            and request.max_output_tokens is not None
            and request.max_output_tokens > max_output_tokens
        ):
            raise DshInvalidRequestError()
        if not capabilities.vision:
            for item in request.input:
                blocks = getattr(item, "content", getattr(item, "output", []))
                if isinstance(blocks, list) and any(isinstance(part, InputImage) for part in blocks):
                    raise DshUnsupportedParameterError()
        parameters = request.model_dump(exclude_none=True, exclude={"model"})
        # Azure addresses the deployment, not the model name.
        model_name = getattr(llm.llm, "deployment_name", None) or llm.model_name
        parameters.update(model=model_name, store=False, include=["reasoning.encrypted_content"])
        if max_output_tokens is not None and request.max_output_tokens is None:
            parameters["max_output_tokens"] = max_output_tokens
        effort = request.reasoning.effort if request.reasoning else None
        if request.reasoning is not None and capabilities.reasoning is None:
            raise DshUnsupportedParameterError()
        if effort is None and capabilities.reasoning:
            effort = capabilities.reasoning.defaultEffort
        if effort is not None:
            if capabilities.reasoning is None or effort not in {item.id for item in capabilities.reasoning.efforts}:
                raise DshUnsupportedParameterError()
            parameters["reasoning"] = {**parameters.get("reasoning", {}), "effort": effort}
        client = llm.llm.root_async_client
        execution = ResponsesExecution(client, request, parameters)
        execution.model_id = getattr(llm, "model_id", None)
        return execution
