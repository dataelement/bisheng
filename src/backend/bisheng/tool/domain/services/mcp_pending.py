"""Personal MCP operations. Only encrypted server state can supply the business request."""

import asyncio
import hashlib
import json
import time
from uuid import UUID

from fastapi import HTTPException
from jsonschema import Draft202012Validator
from loguru import logger
from referencing import Registry

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.core.cache.redis_manager import get_redis_client
from bisheng.core.config.secret_crypto import decrypt_token, encrypt_token
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.dsh.domain.services.tool_billing import prepare_tool_billing, settle_tool_billing
from bisheng.permission.application.business_authorization import require_business_action
from bisheng.tool.domain.const import ToolPresetType
from bisheng.tool.domain.models.gpts_tools import GptsToolsDao, assert_tool_ready
from bisheng.tool.domain.services.mcp_oauth import McpOAuthError, McpOAuthService, oauth_version, session_id_of
from bisheng.tool.domain.services.mcp_turn import McpPause, current_turn
from bisheng.tool.domain.services.user_availability import UserToolAvailabilityService, uses_account_availability
from bisheng.user.application.runtime_identity import resolve_web_runtime_identity

_TTL = 900
_FINISHED = {"completed", "failed", "unknown", "cancelled", "expired"}
_CAS = """
if redis.call('get',KEYS[1]) ~= ARGV[1] then return 0 end
return redis.call('set', KEYS[1], ARGV[2], 'KEEPTTL')
"""


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _extra(tool):
    return json.loads(tool.extra) if isinstance(tool.extra, str) else tool.extra


async def _check_access(user, op):
    from bisheng.chat_session.domain.chat import ChatSessionService
    from bisheng.chat_session.domain.session_subject import SessionSubject
    from bisheng.database.models.flow import FlowDao, FlowStatus

    if user.user_id != op["user"] or user.tenant_id != op["tenant"] or get_current_tenant_id() != op["tenant"]:
        raise McpOAuthError("identity")
    kind = op["app_type"]
    desktop = kind == ApplicationTypeEnum.DSH_DESKTOP.value
    if desktop:
        from bisheng.dsh.domain.services.work_capabilities import WorkCapabilitiesService

        if op["app_id"] != "desktop-work" or not op["chat_id"].startswith("work:") or op["debug"]:
            raise McpOAuthError("identity")
        work = WorkCapabilitiesService(user)
        allowed, _ = await work._tool_access()
        if op["tool"] not in allowed or work._named_tools(allowed).get(work._tool_name(allowed[op["tool"]])) != [
            op["tool"]
        ]:
            raise McpOAuthError("stale")
    elif not op["debug"]:
        subject = SessionSubject.natural_person(tenant_id=user.tenant_id, user_id=user.user_id)
        session = await ChatSessionService.get_subject_session(op["chat_id"], subject)
        if session.is_delete or (kind in ("workflow", "assistant") and str(session.flow_id) != op["app_id"]):
            raise McpOAuthError("stale")
    if kind in ("workflow", "assistant"):
        await require_business_action(
            user, resource_type=kind, resource_id=op["app_id"], action="edit" if op["debug"] else "visible"
        )
        if kind == "assistant":
            from bisheng.database.models.assistant import AssistantLinkDao

            links = await AssistantLinkDao.get_assistant_link(op["app_id"])
            if not any(link.tenant_id == op["tenant"] and link.tool_id == op["tool"] for link in links):
                raise McpOAuthError("stale")
        if not op["debug"]:
            if kind == "workflow":
                flow = await FlowDao.aget_flow_by_id(op["app_id"])
                if flow is None or flow.status != FlowStatus.ONLINE.value:
                    raise McpOAuthError("stale")
            else:
                from bisheng.assistant.domain.services.assistant_boundary_service import AssistantBoundaryService

                await AssistantBoundaryService.authorize_chat_target(
                    user, op["app_id"], op["chat_id"], subject, original_assistant_id=op["app_id"]
                )
    elif not desktop and (kind not in ("daily_chat", "linsight") or op["debug"]):
        raise McpOAuthError("identity")
    tool = await GptsToolsDao.aget_one_tool(tool_id=op["tool"])
    group = await GptsToolsDao.aget_one_tool_type(tool_type_id=op["group"])
    if (
        not tool
        or not group
        or tool.is_delete
        or group.is_delete
        or tool.type != group.id
        or tool.tenant_id != op["tenant"]
        or group.tenant_id != op["tenant"]
        or tool.is_preset != ToolPresetType.MCP.value
        or group.is_preset != ToolPresetType.MCP.value
        or oauth_version(group.openapi_schema) != op["version"]
        or tool.tool_key != op["key"]
        or _digest(_extra(tool)) != op["schema"]
    ):
        raise McpOAuthError("stale")
    assert_tool_ready(group)
    await require_business_action(user, resource_type="tool", resource_id=group.id, action="visible")
    if op["switch"]:
        await UserToolAvailabilityService(user.user_id).ensure_opened(tool.id, group)


def _display(result):
    try:
        payload = json.loads(result)
    except (TypeError, ValueError):
        return result
    if isinstance(payload, dict) and isinstance(payload.get("content"), list):
        text = "\n".join(
            part["text"] for part in payload["content"] if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
        if text:
            return text
    return result


class PendingService:
    def __init__(self, user):
        self.user = user
        self.sid = session_id_of(user)
        self.owner = _digest([user.tenant_id, user.user_id, self.sid])
        self.oauth = McpOAuthService(user.user_id)

    def _key(self, ident):
        return f"mcp:pending:{self.owner}:{ident}"

    def _index(self, chat):
        return self._key("chat:" + _digest(chat))

    async def _load(self, ident):
        db = (await get_redis_client()).async_connection
        raw = await db.get(self._key(ident))
        if not raw:
            raise McpOAuthError("stale")
        op = json.loads(decrypt_token(raw))
        if op["owner"] != self.owner or op["id"] != ident:
            raise McpOAuthError("identity")
        return op, raw

    async def _replace(self, op, raw, **changes):
        db = (await get_redis_client()).async_connection
        new = encrypt_token(json.dumps(op | changes, ensure_ascii=False, allow_nan=False))
        if not await db.eval(_CAS, 1, self._key(op["id"]), raw, new):
            raise McpOAuthError("stale")
        op.update(changes)
        return new

    async def _index_card(self, op):
        db = (await get_redis_client()).async_connection
        index = self._index(op["chat_id"])
        await db.zadd(index, {op["id"]: op["created"]})
        await db.zremrangebyscore(index, "-inf", time.time() - _TTL - 60)
        await db.expire(index, _TTL + 60)

    async def _active(self, op, raw):
        if op["status"] in _FINISHED or op["status"] == "running" or op["created"] + _TTL <= time.time():
            raise McpOAuthError("stale")
        try:
            await _check_access(self.user, op)
            status = await self.oauth.status(op["group"], op["version"])
            if status["generation"] != op["generation"]:
                raise McpOAuthError("stale")
        except (BaseErrorCode, PermissionError, HTTPException) as error:
            if (
                isinstance(error, PermissionError)
                or getattr(error, "code", None) in (403, 404)
                or getattr(error, "status_code", None) in (403, 404)
                or getattr(error, "reason", None) in {"identity", "stale", "denied"}
            ):
                await self._replace(op, raw, status="failed", reason="stale")
                await self.oauth.cancel(op["id"])
                if op["workflow"]:
                    try:
                        await self._wake_workflow(op)
                    except McpOAuthError:
                        logger.info("MCP checkpoint no longer active operation={}", op["id"])
            raise
        if op["status"] == "confirm" and not status["connected"]:
            raw = await self._replace(op, raw, status="connect")
        return status, raw

    @staticmethod
    def _connected(op, status):
        return status["connected"] and (
            not op.get("needs_authorization")
            or (status.get("authorization_id") == op["id"] and set(op["scopes"]) <= set(status["scopes"]))
        )

    @staticmethod
    def _card(op, status=None):
        card = {key: op[key] for key in ("id", "chat_id", "service_name", "tool_name", "purpose", "scopes", "status")}
        if status and PendingService._connected(op, status):
            card.update(company=status["enterprise"], account=status["account"])
            if card["status"] == "connect":
                card["status"] = "connected"
        if card["status"] == "confirm":
            card["arguments"] = op["arguments"]
        if card["status"] == "connect" and op.get("additional_scopes"):
            card["additional_scopes"] = op["additional_scopes"]
        if "result" in op:
            card["result"] = _display(op["result"])
        if op.get("message"):
            card["message"] = op["message"]
        return card

    async def list_cards(self, chat):
        db = (await get_redis_client()).async_connection
        ids = await db.zrange(self._index(chat), 0, -1)
        cards = []
        for ident in ids:
            try:
                op, raw = await self._load(ident.decode() if isinstance(ident, bytes) else ident)
            except McpOAuthError:
                continue
            if op["chat_id"] != chat:
                continue
            if op["status"] == "running" and op["started"] + 120 < time.time():
                op["status"] = "unknown"
            if op["status"] not in _FINISHED and op["status"] != "running":
                if op["created"] + _TTL <= time.time():
                    op["status"] = "expired"
                else:
                    try:
                        state, _ = await self._active(op, raw)
                    except (BaseErrorCode, PermissionError, HTTPException):
                        op["status"] = "failed"
                    else:
                        cards.append(self._card(op, state))
                        continue
            if op["status"] == "completed":
                try:
                    await _check_access(self.user, op)
                except (BaseErrorCode, PermissionError, HTTPException):
                    continue
            cards.append(self._card(op))
        return cards

    async def _for_action(self, ident):
        op, raw = await self._load(ident)
        # A card may be indexed just before the worker saves its checkpoint.
        # Reject early or stale clicks without invalidating a pending save.
        if op["workflow"]:
            from bisheng.workflow.graph.mcp_resume import validate_checkpoint

            await validate_checkpoint(op)
        status, raw = await self._active(op, raw)
        return op, raw, status

    async def authorize(self, ident):
        op, raw, status = await self._for_action(ident)
        if op["status"] != "connect" or self._connected(op, status):
            raise McpOAuthError("stale")
        # The callback never receives tool arguments or authority to execute.
        owned = await self._replace(op, raw, authorized_at=time.time())
        link = await self.oauth.authorize(
            op["group"],
            op["version"],
            self.sid,
            ident,
            op["scopes"],
            expires_at=int(op["created"]) + _TTL,
            generation=op["generation"],
        )
        latest, current = await self._load(ident)
        if current != owned:
            if latest["status"] in ("cancelled", "failed"):
                await self.oauth.cancel(ident)
            raise McpOAuthError("stale")
        return link

    async def cancel(self, ident):
        op, raw = await self._load(ident)
        if op["status"] in _FINISHED or op["status"] == "running":
            raise McpOAuthError("stale")
        await self._replace(op, raw, status="cancelled")
        await self.oauth.cancel(ident)
        await self._wake_workflow(op)
        return self._card(op)

    async def resume(self, ident, confirm_write):
        op, raw, status = await self._for_action(ident)
        if not self._connected(op, status) or confirm_write != (op["status"] == "confirm"):
            raise McpOAuthError("stale")
        if op["write"] and not confirm_write:
            await self._replace(op, raw, status="confirm")
            return self._card(op, status)
        if op["workflow"]:
            op["resumed"] = True
        try:
            await self._send(op, raw, confirmed=confirm_write)
        finally:
            if op["status"] in _FINISHED:
                await asyncio.shield(self._wake_workflow(op))
        return self._card(op)

    @staticmethod
    async def _wake_workflow(op):
        if op["workflow"]:
            from bisheng.workflow.graph.mcp_resume import continue_checkpoint

            await continue_checkpoint(op)

    async def _send(self, op, raw, *, confirmed):
        raw = await self._replace(op, raw, status="running", started=time.time())
        prepared = None
        sending = False
        outcome = "failed"

        async def before_send():
            nonlocal prepared
            prepared = await prepare_tool_billing(
                tool_id=op["tool"],
                tool_key=op["key"],
                tool_group_id=op["group"],
                tool_group_name=op["service_name"],
                user_id=op["user"],
                app_type=ApplicationTypeEnum(op["app_type"]),
                app_id=op["app_id"],
                request_id=str(UUID(op["id"])),
            )
            actor = await resolve_web_runtime_identity(self.user._runtime_credential_reference)
            await _check_access(actor, op)
            if op["created"] + _TTL <= time.time() or session_id_of(actor) != self.sid:
                raise McpOAuthError("stale")
            if op["workflow"] and op.get("resumed"):
                from bisheng.workflow.graph.mcp_resume import validate_checkpoint

                await validate_checkpoint(op)

        def on_dispatch():
            nonlocal sending
            sending = True

        try:
            result = await self.oauth.invoke(
                op["group"],
                op["version"],
                op["generation"],
                op["tool_name"],
                op["arguments"],
                op["id"],
                confirmed=confirmed,
                before_send=before_send,
                on_dispatch=on_dispatch,
            )
        except McpOAuthError as error:
            if error.reason in ("reconnect", "scope") and not op.get("needs_authorization"):
                current = await self.oauth.status(op["group"], op["version"])
                await self._replace(
                    op,
                    raw,
                    status="connect",
                    generation=current["generation"],
                    scopes=sorted(set(op["scopes"]) | set(error.scopes or [])),
                    additional_scopes=sorted(set(error.scopes or []) - set(op["scopes"])),
                    needs_authorization=True,
                )
            elif error.reason == "confirm" and not confirmed:
                await self._replace(op, raw, status="confirm", write=True)
            else:
                await self._replace(
                    op,
                    raw,
                    status="unknown" if error.reason == "unknown" else "failed",
                    message=error.message,
                    reason=error.reason,
                )
        except (asyncio.CancelledError, Exception):
            await asyncio.shield(self._replace(op, raw, status="unknown" if sending else "failed"))
            raise
        else:
            outcome = "success"
            await self._replace(op, raw, status="completed", result=result)
        finally:
            logger.info("Personal MCP operation={} state={}", op["id"], op["status"])
            if prepared and sending and op["status"] in _FINISHED:
                await asyncio.shield(settle_tool_billing(prepared, result=outcome))


async def personal_call(executor, tool, version, arguments):
    turn = current_turn.get()
    if (
        not turn
        or turn.reference["user_id"] != executor.user_id
        or turn.reference["tenant_id"] != get_current_tenant_id()
    ):
        raise McpOAuthError("identity")
    user = await resolve_web_runtime_identity(turn.reference)
    service = PendingService(user)
    definition = _extra(tool)
    # An empty registry disables remote resolution of JSON Schema references.
    schema = definition["inputSchema"]
    try:
        Draft202012Validator.check_schema(schema)
        if not isinstance(arguments, dict) or not Draft202012Validator(schema, registry=Registry()).is_valid(arguments):
            raise ValueError("invalid tool parameters")
    except Exception as exc:
        raise McpOAuthError("denied") from exc
    identity = [service.owner, turn.chat_id, turn.run_id]
    if executor.app_type != ApplicationTypeEnum.DSH_DESKTOP:
        identity.extend([tool.id, arguments])
    ident = _digest(identity)[:32]
    op = {
        "id": ident,
        "owner": service.owner,
        "tenant": get_current_tenant_id(),
        "user": user.user_id,
        "tool": tool.id,
        "group": tool.type,
        "key": tool.tool_key,
        "tool_name": definition["name"],
        "schema": _digest(definition),
        "version": version,
        "arguments": arguments,
        "write": (definition.get("annotations") or {}).get("readOnlyHint") is not True,
        "chat_id": turn.chat_id,
        "debug": turn.debug,
        "workflow": turn.workflow,
        "worker_key": turn.worker_key,
        "app_type": executor.app_type.value,
        "app_id": executor.app_id,
        "switch": uses_account_availability(executor.app_type) and executor.require_personal_switch,
        "created": time.time(),
    }
    await _check_access(user, op)
    state = await service.oauth.status(tool.type, version)
    op.update(
        service_name=state["name"],
        purpose=state["purpose"],
        scopes=state["scopes"],
        generation=state["generation"],
        status="connect" if not state["connected"] else "confirm" if op["write"] else "ready",
    )
    raw = encrypt_token(json.dumps(op, ensure_ascii=False, allow_nan=False))
    db = (await get_redis_client()).async_connection
    if not await db.set(service._key(ident), raw, nx=True, ex=_TTL + 60):
        saved, _ = await service._load(ident)
        if any(
            saved[key] != op[key]
            for key in (
                "version",
                "schema",
                "user",
                "chat_id",
                "workflow",
                "group",
                "generation",
                "tool",
                "arguments",
                "app_type",
                "app_id",
            )
        ):
            raise McpOAuthError("stale")
        op = saved
    elif op["status"] == "ready":
        await service._send(op, raw, confirmed=False)
    if op["status"] == "completed":
        return _display(op["result"])
    if op["status"] in _FINISHED:
        raise McpOAuthError(op.get("reason", "unknown" if op["status"] == "unknown" else "denied"))
    if op["status"] == "running":
        raise McpOAuthError("unavailable")
    await service._index_card(op)
    if op["workflow"]:
        raise McpPause(ident)
    return "Waiting for the user to connect or confirm in the current conversation. Stop here. Do not retry or claim success."
