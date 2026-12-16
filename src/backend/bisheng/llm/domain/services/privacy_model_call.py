"""Redact structured model messages and restore complete tool arguments."""

import json
import re
from time import monotonic
from uuid import uuid4

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGenerationChunk

from bisheng.common.errcode.llm import (
    PrivacyRedactionBlockedError,
    PrivacyRedactionUnavailableError,
    PrivacyToolArgumentsError,
)
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.llm.domain.models.privacy_redaction_audit import PrivacyRedactionAudit
from bisheng.llm.domain.repositories.privacy_audit import latest_question, question_text
from bisheng.llm.domain.services.privacy_redaction import StreamingText

_MAX_ARGS_BYTES = 1024 * 1024
_TEXT_BLOCKS = {"text", "input_text", "output_text", "refusal"}


def _reasoning_fields(fields, transform):
    # Keep signed provider blocks opaque. Plain reasoning can be replayed as history.
    return {
        key: transform(key, fields[key])
        for key in ("reasoning_content", "reasoning")
        if isinstance(fields.get(key), str)
    }


def text_content(content, transform, *, arguments=None):
    if isinstance(content, str):
        return transform(content)
    if isinstance(content, list):
        return [text_content(block, transform, arguments=arguments) for block in content]
    if not isinstance(content, dict):
        return content
    kind = content.get("type") or ""
    if (
        kind in {"thinking", "redacted_thinking", "reasoning"}
        or content.get("thoughtSignature")
        or content.get("thought_signature")
    ):
        return content
    if kind in _TEXT_BLOCKS or (not kind and "text" in content):
        return {**content, **{k: transform(content[k]) for k in ("text", "refusal") if isinstance(content.get(k), str)}}
    if kind.endswith("tool_result") or kind.endswith("_call_output"):
        return {
            **content,
            **{
                k: text_content(content[k], transform, arguments=arguments)
                if isinstance(content[k], list)
                else json_strings(content[k], transform)
                for k in ("content", "output")
                if k in content
            },
        }
    for name in ("functionCall", "function_call", "functionResponse", "function_response"):
        if isinstance(content.get(name), dict):
            obj = content[name]
            return {
                **content,
                name: {
                    **obj,
                    **{k: json_strings(obj[k], arguments or transform) for k in ("args", "response") if k in obj},
                },
            }
    if kind.endswith(("tool_use", "_call")):
        result = dict(content)
        for key in ("input", "args", "arguments", "action", "operation"):
            if key not in content:
                continue
            value = content[key]
            if key == "arguments" and isinstance(value, str):
                try:
                    result[key] = json_arguments(value, arguments or transform)
                except ValueError:
                    raise PrivacyToolArgumentsError() from None
            else:
                result[key] = json_strings(value, arguments or transform)
        return result
    if kind == "json" and "json" in content:
        return {**content, "json": json_strings(content["json"], transform)}
    return content


def json_strings(value, transform, field=""):
    if isinstance(value, str):
        if value.startswith("data:") and re.fullmatch(r"data:[\w.+/-]+;base64,[A-Za-z0-9+/]+=*", value):
            return value
        return transform(value, field=field)
    if isinstance(value, dict):
        return {key: json_strings(item, transform, key) for key, item in value.items()}
    if isinstance(value, list):
        return [json_strings(item, transform, field) for item in value]
    return value


def json_arguments(arguments, transform):
    if isinstance(arguments, str):
        if len(arguments.encode()) > _MAX_ARGS_BYTES:
            raise ValueError("Tool arguments too large")
        parsed = json.loads(arguments)
    else:
        parsed = arguments
    if not isinstance(parsed, dict):
        raise ValueError("Tool arguments must be a JSON object")
    result = json_strings(parsed, transform)
    return json.dumps(result, ensure_ascii=False) if isinstance(arguments, str) else result


def tool_descriptions(value, transform):
    if isinstance(value, list):
        return [tool_descriptions(item, transform) for item in value]
    if isinstance(value, dict):
        return {
            key: transform(item)
            if key == "description" and isinstance(item, str)
            else tool_descriptions(item, transform)
            for key, item in value.items()
        }
    return value


_REJECTED_TOOL = "bisheng_privacy_invalid_arguments"


def privacy_tool_error(call):
    if call.get("name") == _REJECTED_TOOL:
        return ToolMessage(
            tool_call_id=call["id"],
            name=_REJECTED_TOOL,
            status="error",
            content="Tool arguments could not be safely restored. The tool was not executed. Ask for corrected input.",
        )
    return None


class PrivacyModelCall:
    def __init__(self, selection, model_id, run_manager=None, *, user_id=None, app_id=None):
        self.turn, tenant_id, scene, *question = selection
        chat_id, question_id, self.question_text = question[:3] or (None, None, None)
        metadata = getattr(run_manager, "metadata", {}) or {}
        user = user_id if user_id is not None else metadata.get("user_id")
        self.row = PrivacyRedactionAudit(
            request_id=uuid4().hex,
            tenant_id=tenant_id,
            model_id=model_id,
            scene=scene,
            app_id=app_id or None,
            chat_id=chat_id,
            question_id=question_id,
            user_id=user if type(user) is int else None,
            sent=False,
            hits=[],
        )
        self.deadline = question[3] if len(question) > 3 else monotonic() + 2
        self.role = "input"
        self.human_texts = []
        self.field_index = 0
        self.blocked = False
        self.scan_complete = False

    def scan(self, text, *, field=""):
        try:
            result = self.turn.redact(text, field=field, timeout=self.deadline - monotonic())
        except (TimeoutError, ValueError):
            raise PrivacyRedactionUnavailableError() from None
        if self.role == "human" and not self.row.question_id:
            self.human_texts.append(text)
        self.field_index += 1
        offset = 0
        context = result.audit_context(text)
        for index, hit in enumerate(result.hits):
            value = text[hit.start : hit.end]
            # Never expose the complete value, including short custom matches.
            preview = (
                context[hit.start : hit.start + min(4, len(value) - 1)] + "***"
                if hit.kind in {"EMAIL", "PHONE", "BANK_CARD", "ID_CARD"}
                else "***"
            )
            # Audit only the affected fields. Each unmodified span is written once.
            before = context[offset : hit.start]
            after = context[hit.end :] if index == len(result.hits) - 1 else ""
            offset = hit.end
            self.row.hits.append(
                {
                    "field": self.field_index,
                    "before": before,
                    "after": after,
                    "kind": hit.kind,
                    "action": hit.action.value,
                    "length": len(value),
                    "preview": preview,
                    "role": self.role,
                    "position": hit.start,
                    "token": self.turn.token(hit.kind, value) if hit.action.value == "mask" else None,
                }
            )
        self.blocked |= result.blocked
        return result.text

    def scan_output(self, content):
        if isinstance(content, str) and content.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(content)
            except ValueError:
                pass
            else:
                masked = json_strings(parsed, self.scan)
                return json.dumps(masked, ensure_ascii=False) if masked != parsed else content
        return text_content(content, self.scan)

    def prepare(self, messages, kwargs):
        # A later tool argument may identify a password echoed earlier without its field name.
        known = self.turn.known_count
        result = self._prepare(messages, kwargs)
        if known != self.turn.known_count:
            self.row.hits.clear()
            self.human_texts.clear()
            self.field_index = 0
            self.row.question_hits = 0
            result = self._prepare(messages, kwargs)
        self.check_ready()
        return result

    def _prepare(self, messages, kwargs):
        prepared = []
        for message in messages:
            self.role = message.type
            if message.type == "human" and self.question_text and self.row.question_hits == 0:

                def mark_question(value, **_):
                    if self.question_text in value:
                        try:
                            question = self.turn.redact(self.question_text, timeout=self.deadline - monotonic())
                        except (ValueError, TimeoutError):
                            raise PrivacyRedactionUnavailableError() from None
                        self.row.question_hits = len(question.hits)
                    return value

                text_content(message.content, mark_question)
            updates = {
                "content": self.scan_output(message.content)
                if message.type == "tool"
                else text_content(message.content, self.scan)
            }
            if isinstance(message, AIMessage):
                updates["tool_calls"] = [
                    {**call, "args": json_strings(call["args"], self.scan)} for call in message.tool_calls
                ]
                extras = dict(message.additional_kwargs)
                extras.update(_reasoning_fields(extras, lambda _, text: self.scan(text)))
                if metadata := _reasoning_fields(message.response_metadata, lambda _, text: self.scan(text)):
                    updates["response_metadata"] = {**message.response_metadata, **metadata}
                if "tool_calls" in extras:
                    raw = []
                    by_id = {c.get("id"): c for c in message.tool_calls if c.get("id")}
                    for call in extras["tool_calls"]:
                        function = call.get("function")
                        if function and "arguments" in function:
                            try:
                                original = function["arguments"]
                                mirror = by_id.get(call.get("id"))
                                count = len(self.row.hits)
                                masked = json_arguments(original, self.scan)
                                if mirror and mirror["args"] == (
                                    json.loads(original) if isinstance(original, str) else original
                                ):
                                    del self.row.hits[count:]
                                function = {**function, "arguments": masked}
                            except ValueError:
                                raise PrivacyRedactionUnavailableError() from None
                            call = {**call, "function": function}
                        raw.append(call)
                    extras["tool_calls"] = raw
                if "function_call" in extras:
                    try:
                        function = extras["function_call"]
                        extras["function_call"] = {
                            **function,
                            "arguments": json_arguments(function["arguments"], self.scan),
                        }
                    except (KeyError, ValueError, TypeError):
                        raise PrivacyRedactionUnavailableError() from None
                updates["additional_kwargs"] = extras
            prepared.append(message.model_copy(update=updates))
        self.role = "tools"
        kwargs = {
            key: tool_descriptions(value, self.scan)
            if key in {"tools", "functions", "response_format", "output_config"}
            else value
            for key, value in kwargs.items()
        }
        return prepared, kwargs

    def check_ready(self):
        self.scan_complete = True
        if self.blocked:
            kinds = sorted({h["kind"] for h in self.row.hits if h["action"] == "block"})
            raise PrivacyRedactionBlockedError(kinds=", ".join(kinds))
        if monotonic() >= self.deadline:
            raise PrivacyRedactionUnavailableError()

    def _associate_question(self, latest):
        if not latest:
            return
        value = question_text(latest[1])
        if not isinstance(value, str) or not value or (self.question_text and value != self.question_text):
            return
        if any(value in human for human in self.human_texts):
            self.row.question_id = latest[0]
            self.row.question_hits = len(self.turn.redact(value, timeout=2).hits)

    def _audit_ready(self):
        if not self.scan_complete:
            for hit in self.row.hits:
                hit.pop("before", None)
                hit.pop("after", None)
        return bool(self.row.hits)

    def record(self):
        if self._audit_ready():
            with get_sync_db_session() as session:
                if self.row.chat_id and not self.row.question_id and self.human_texts:
                    self._associate_question(session.exec(latest_question(self.row)).first())
                session.add(self.row)
                session.commit()

    async def arecord(self):
        if self._audit_ready():
            async with get_async_db_session() as session:
                if self.row.chat_id and not self.row.question_id and self.human_texts:
                    self._associate_question((await session.exec(latest_question(self.row))).first())
                session.add(self.row)
                await session.commit()

    def restore_argument(self, value, **_):
        try:
            return self.turn.restore(value, strict=True)
        except ValueError:
            raise PrivacyToolArgumentsError() from None

    def restore_tool(self, name, call_id, args):
        try:
            if isinstance(args, str):
                if len(args.encode()) > _MAX_ARGS_BYTES:
                    raise ValueError
                args = json.loads(args)
            if not isinstance(args, dict):
                raise ValueError
            return name, json_strings(args, self.restore_argument)
        except (ValueError, TypeError, PrivacyToolArgumentsError):
            # Only internal ToolNode paths can return a per-call error. Never forward a fake tool to external clients.
            if not call_id or self.row.scene not in {"assistant", "workbench", "deep_research"}:
                raise PrivacyToolArgumentsError() from None
            return _REJECTED_TOOL, {}

    def restore_message(self, message):
        if not isinstance(message, AIMessage):
            return message
        try:
            calls = []
            extras = dict(message.additional_kwargs)
            extras.update(_reasoning_fields(extras, lambda _, text: self.turn.restore(text)))
            raw = extras.get("tool_calls")
            if raw:
                sources = [(item["function"]["name"], item.get("id"), item["function"]["arguments"]) for item in raw]
            else:
                sources = [(item["name"], item.get("id"), item["args"]) for item in message.tool_calls]
                sources.extend((item["name"], item.get("id"), None) for item in message.invalid_tool_calls)
            for name, call_id, args in sources:
                name, args = self.restore_tool(name, call_id, args)
                calls.append({"name": name, "id": call_id, "args": args, "type": "tool_call"})
            if raw:
                extras["tool_calls"] = [
                    {
                        **item,
                        "function": {
                            **item["function"],
                            "name": call["name"],
                            "arguments": json.dumps(call["args"], ensure_ascii=False),
                        },
                    }
                    for item, call in zip(raw, calls, strict=True)
                ]
            if "function_call" in extras:
                f = extras["function_call"]
                extras["function_call"] = {**f, "arguments": json_arguments(f["arguments"], self.restore_argument)}
            failed = {call["id"] for call in calls if call["name"] == _REJECTED_TOOL}
            content = message.content
            if failed and isinstance(content, list):
                content = [
                    {**block, "name": _REJECTED_TOOL, "input": {}}
                    if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("id") in failed
                    else block
                    for block in content
                ]
            updates = {
                "content": text_content(content, self.turn.restore, arguments=self.restore_argument),
                "response_metadata": {
                    **message.response_metadata,
                    **_reasoning_fields(message.response_metadata, lambda _, text: self.turn.restore(text)),
                },
                "tool_calls": calls,
                "invalid_tool_calls": [],
                "additional_kwargs": extras,
            }
        except (KeyError, ValueError, TypeError):
            raise PrivacyToolArgumentsError() from None
        return message.model_copy(update=updates)

    def restore_result(self, result):
        for generation in result.generations:
            generation.message = self.restore_message(generation.message)
            generation.text = generation.message.text
        return result


class PrivacyChatStream:
    def __init__(self, call: PrivacyModelCall):
        self.call = call
        self.readers = {}
        self.tools = {}
        self.tool_ids = {}
        self.legacy_name = None
        self.legacy_args = []
        self.tool_bytes = 0
        self.sizes = {}
        self.last = None
        self.terminal = []

    def _text(self, key, value):
        reader = self.readers.setdefault(key, StreamingText(self.call.turn))
        return reader.push(value)

    def consume(self, chunk):
        # Keep the provider's completion marker behind buffered text and tool arguments.
        out = self.feed(chunk)
        metadata = out.message.response_metadata
        info = out.generation_info or {}
        if (self.tools or self.legacy_args or any(reader.pending for reader in self.readers.values())) and (
            metadata.get("finish_reason")
            or metadata.get("stop_reason")
            or info.get("finish_reason")
            or info.get("stop_reason")
            or getattr(out.message, "chunk_position", None) == "last"
        ):
            self.terminal.append(
                out.model_copy(
                    update={
                        "message": out.message.model_copy(update={"content": "", "additional_kwargs": {}}),
                        "text": "",
                    }
                )
            )
            if out.message.content or out.message.additional_kwargs:
                yield ChatGenerationChunk(
                    message=out.message.model_copy(
                        update={"response_metadata": {}, "usage_metadata": None, "chunk_position": None}
                    )
                )
            return
        yield out

    def feed(self, chunk):
        self.last = chunk
        message = chunk.message
        content = message.content
        choice = (chunk.generation_info or {}).get("index", message.response_metadata.get("index", 0))
        if isinstance(content, str):
            content = self._text((choice, None), content)
        elif isinstance(content, list):
            content = [
                self._text((choice, "plain", index), block)
                if isinstance(block, str)
                else {**block, "text": self._text((choice, "block", block.get("index", index)), block["text"])}
                if isinstance(block, dict) and block.get("type") in _TEXT_BLOCKS and isinstance(block.get("text"), str)
                else block
                for index, block in enumerate(content)
            ]
        for index, part in enumerate(getattr(message, "tool_call_chunks", [])):
            key = part.get("index")
            call_id = part.get("id")
            if key is None:
                key = self.tool_ids.get(call_id) if call_id else None
                if key is None and call_id:
                    key = max(self.tools, default=-1) + 1
                if key is None:
                    if len(self.tools) > 1:
                        raise PrivacyToolArgumentsError()
                    key = next(iter(self.tools), index)
            if call_id and self.tool_ids.setdefault(call_id, key) != key:
                raise PrivacyToolArgumentsError()
            entry = self.tools.setdefault(key, {"name": None, "id": None, "args": [], "index": key})
            if call_id:
                if entry["id"] and entry["id"] != call_id:
                    raise PrivacyToolArgumentsError()
                entry["id"] = call_id
            if part.get("name") and entry["name"] != part["name"]:
                entry["name"] = (entry["name"] or "") + part["name"]
            args = part.get("args") or ""
            self.sizes[key] = self.sizes.get(key, 0) + len(args.encode())
            if self.sizes[key] > _MAX_ARGS_BYTES:
                # Empty input becomes a single per-call error in restore_tool.
                entry["args"].clear()
            elif args:
                entry["args"].append(args)
        extras = {
            key: value for key, value in message.additional_kwargs.items() if key not in {"tool_calls", "function_call"}
        }
        # Thinking and answer deltas may interleave, even for the same choice.
        metadata = dict(message.response_metadata)
        for channel, fields in (("additional_kwargs", extras), ("response_metadata", metadata)):
            fields.update(_reasoning_fields(fields, lambda name, text: self._text((choice, channel, name), text)))
        if legacy := message.additional_kwargs.get("function_call"):
            if name := legacy.get("name"):
                self.legacy_name = name
            if fragment := legacy.get("arguments"):
                self.tool_bytes += len(fragment.encode())
                if self.tool_bytes > _MAX_ARGS_BYTES:
                    raise PrivacyToolArgumentsError()
                self.legacy_args.append(fragment)
        if isinstance(content, list):
            content = [
                item
                for item in content
                if not isinstance(item, dict)
                or item.get("type") not in {"tool_use", "tool_call", "tool_call_chunk", "input_json_delta"}
            ]
        updates = {"content": content, "additional_kwargs": extras, "response_metadata": metadata}
        if isinstance(message, AIMessageChunk):
            updates.update(tool_call_chunks=[], tool_calls=[], invalid_tool_calls=[])
        return ChatGenerationChunk(message=message.model_copy(update=updates), generation_info=chunk.generation_info)

    def finish(self):
        if self.last is None:
            return
        message_id = self.last.message.id
        for key, reader in self.readers.items():
            pending = reader.finish()
            if pending:
                if key[1] in {"additional_kwargs", "response_metadata"}:
                    message = AIMessageChunk(content="", id=message_id, **{key[1]: {key[2]: pending}})
                elif key[1] == "block":
                    message = AIMessageChunk(content=[{"type": "text", "index": key[2], "text": pending}], id=message_id)
                else:
                    message = AIMessageChunk(content=pending, id=message_id)
                yield ChatGenerationChunk(
                    message=message,
                    generation_info={"index": key[0]} if key[0] else None,
                )
        if self.legacy_name is not None or self.legacy_args:
            try:
                arguments = json_arguments("".join(self.legacy_args), self.call.restore_argument)
            except ValueError:
                raise PrivacyToolArgumentsError() from None
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    id=message_id,
                    additional_kwargs={"function_call": {"name": self.legacy_name, "arguments": arguments}},
                )
            )
        if self.tools:
            args = []
            for key in sorted(self.tools):
                entry = self.tools[key]
                name, value = self.call.restore_tool(entry["name"], entry["id"], "".join(entry["args"]))
                args.append({**entry, "name": name, "args": json.dumps(value, ensure_ascii=False)})
            yield ChatGenerationChunk(message=AIMessageChunk(content="", id=message_id, tool_call_chunks=args))
        yield from self.terminal
