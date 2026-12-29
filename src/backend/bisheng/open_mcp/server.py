"""Stateless Streamable HTTP MCP server and exact-path dispatcher."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx
from anyio.abc import ObjectReceiveStream, ObjectSendStream
from fastapi import HTTPException
from mcp import types
from mcp.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError

from bisheng.common.errcode import BaseErrorCode
from bisheng.common.services.config_service import settings
from bisheng.core.logger import trace_id_var
from bisheng.database.models.audit_log import AuditLog
from bisheng.open_api.domain.context import get_current_open_api_principal
from bisheng.open_api.domain.services.call_audit_service import open_api_call_audit_service
from bisheng.open_mcp import diagnostics
from bisheng.open_mcp.auth import (
    AUTH_METHOD_SCOPE_KEY,
    MCP_PATH,
    WORKBUDDY_MCP_PATH,
    OpenMcpTransportAuth,
    get_current_mcp_scope,
)
from bisheng.open_mcp.registry import SERVER_INSTRUCTIONS, TOOL_REGISTRY, list_tools_for
from bisheng.open_mcp.result import error_result, error_result_from_exception, success_result
from bisheng.open_mcp.tools import execute_tool
from bisheng.open_mcp.upload import McpUploadError


class _StreamableHttpApp:
    def __init__(self, manager: StreamableHTTPSessionManager) -> None:
        self.manager = manager

    async def __call__(self, scope, receive, send) -> None:
        await self.manager.handle_request(scope, receive, send)


class _InitializeObservation:
    """Inspect typed SDK envelopes, never stringify RPC IDs, params or results."""

    def __init__(self):
        self.pending_id = None
        self.seen = False
        self.responded = False

    def received(self, message):
        try:
            root = getattr(getattr(message, "message", None), "root", None)
            if isinstance(root, types.JSONRPCRequest) and root.method == "initialize":
                self.pending_id = root.id
                self.seen = True
                diagnostics.emit("backend_mcp_initialize", "started", "rpc_received")
        except Exception:
            # Optional observation cannot change an SDK message or its flow.
            diagnostics.emit("backend_telemetry", "unavailable", "diagnostic_unclassified")

    def sent(self, message):
        try:
            root = getattr(getattr(message, "message", None), "root", None)
            if (
                self.seen
                and not self.responded
                and isinstance(root, (types.JSONRPCResponse, types.JSONRPCError))
                and root.id == self.pending_id
            ):
                self.responded = True
                success = isinstance(root, types.JSONRPCResponse)
                diagnostics.emit(
                    "backend_mcp_initialize",
                    "success" if success else "failed",
                    "rpc_response_ready" if success else "rpc_response_rejected",
                )
        except Exception:
            # Optional observation cannot change an SDK response or its flow.
            diagnostics.emit("backend_telemetry", "unavailable", "diagnostic_unclassified")


class _ObservedReceive(ObjectReceiveStream):
    def __init__(self, stream, observation):
        self.stream, self.observation = stream, observation

    async def receive(self):
        message = await self.stream.receive()
        self.observation.received(message)
        return message

    async def aclose(self):
        await self.stream.aclose()


class _ObservedSend(ObjectSendStream):
    def __init__(self, stream, observation):
        self.stream, self.observation = stream, observation

    async def send(self, message):
        await self.stream.send(message)
        self.observation.sent(message)

    async def aclose(self):
        await self.stream.aclose()


class _DiagnosticServer(Server):
    async def run(self, read_stream, write_stream, *args, **kwargs):
        observation = _InitializeObservation()
        try:
            await super().run(
                _ObservedReceive(read_stream, observation), _ObservedSend(write_stream, observation), *args, **kwargs
            )
        finally:
            if observation.seen and not observation.responded:
                diagnostics.emit("backend_mcp_initialize", "unknown", "rpc_response_unobserved")


class OpenMcpDispatchMiddleware:
    """Route only the fixed MCP path without changing the existing v2 router."""

    def __init__(self, app, *, mcp_app, workbuddy_app=None) -> None:
        self.app = app
        self.mcp_app = mcp_app
        self.workbuddy_app = workbuddy_app

    async def __call__(self, scope, receive, send) -> None:
        path = str(scope.get("path") or "").rstrip("/")
        if scope.get("type") == "http":
            if path == MCP_PATH:
                await self.mcp_app(scope, receive, send)
                return
            if path == WORKBUDDY_MCP_PATH and self.workbuddy_app and settings.open_mcp.workbuddy.enabled:
                await self.workbuddy_app(scope, receive, send)
                return
        await self.app(scope, receive, send)


@dataclass(slots=True)
class OpenMcpRuntime:
    app: Any
    manager: StreamableHTTPSessionManager
    workbuddy_app: Any = None

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        async with self.manager.run():
            yield


def create_open_mcp_runtime() -> OpenMcpRuntime:
    server = _DiagnosticServer("bisheng-open-mcp", instructions=SERVER_INSTRUCTIONS)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        diagnostics.emit("backend_mcp_tools_list", "started", "rpc_received")
        principal = get_current_open_api_principal()
        if principal is None:
            diagnostics.emit("backend_mcp_tools_list", "rejected", "unauthenticated")
            return []
        tools = list_tools_for(principal)
        diagnostics.emit("backend_mcp_tools_list", "success", "tools_available" if tools else "tools_empty")
        return tools

    async def call_tool(name: str, arguments: dict[str, Any]) -> types.CallToolResult | types.ErrorData:
        started_at = time.perf_counter()
        definition = TOOL_REGISTRY.get(name)
        principal = get_current_open_api_principal()
        result_code: int | str | None = None
        result_name = "failed"
        diagnostic_reason = "internal_error"
        diagnostic_outcome = "failed"
        dispatched = False
        diagnostics.emit("backend_mcp_tools_call", "started", "rpc_received")
        try:
            if definition is None:
                diagnostic_reason = "unknown_tool"
                result_code = types.INVALID_PARAMS
                return types.ErrorData(code=types.INVALID_PARAMS, message="Unknown tool")
            if principal is None:
                diagnostic_reason = "unauthenticated"
                result_code = "UNAUTHENTICATED"
                return error_result(result_code, "MCP execution identity is missing")
            if not definition.visible_to(principal):
                diagnostic_reason = "resource_permission_denied"
                result_code = "PERMISSION_DENIED"
                return error_result(result_code, "Credential is not allowed to call this tool")

            try:
                definition.input_model.model_validate(arguments)
            except ValidationError as exc:
                diagnostic_reason = "input_invalid"
                tool_result = error_result_from_exception(exc)
                result_code = _tool_error_code(tool_result)
                return tool_result

            if definition.scope == "knowledge:write":
                scope = get_current_mcp_scope()
                if scope is not None:
                    scope[diagnostics.WRITE_STARTED_SCOPE_KEY] = True
            dispatched = True
            result = await execute_tool(name, arguments)
            result_name = "success"
            diagnostic_outcome, diagnostic_reason = "success", "tool_response_ready"
            return success_result(result)
        except (BaseErrorCode, HTTPException, McpUploadError) as exc:
            diagnostic_reason = (
                "business_http_503"
                if isinstance(exc, HTTPException) and exc.status_code == 503
                else "business_rejected"
            )
            tool_result = error_result_from_exception(exc)
            result_code = _tool_error_code(tool_result)
            return tool_result
        except asyncio.CancelledError:
            diagnostic_outcome = "unknown"
            diagnostic_reason = (
                "write_outcome_unknown"
                if dispatched and definition is not None and definition.scope == "knowledge:write"
                else "response_delivery_unknown"
            )
            raise
        except Exception as exc:
            result_code = types.INTERNAL_ERROR
            upstream_503 = isinstance(exc, httpx.HTTPStatusError) and getattr(exc.response, "status_code", None) == 503
            diagnostic_reason = (
                "upstream_http_503"
                if upstream_503
                else "write_outcome_unknown"
                if dispatched and definition is not None and definition.scope == "knowledge:write"
                else "internal_error"
            )
            diagnostic_outcome = "unknown" if diagnostic_reason == "write_outcome_unknown" else "failed"
            # Fixed diagnostic replaces a raw exception stack that can contain
            # RPC arguments, credential-bearing URLs or resource names.
            return types.ErrorData(code=types.INTERNAL_ERROR, message="Internal error")
        finally:
            diagnostics.emit(
                "backend_mcp_tools_call",
                diagnostic_outcome,
                diagnostic_reason,
                elapsed_ms=diagnostics.elapsed(started_at),
            )
            if definition is not None:
                _audit_tool_call(
                    name=name,
                    scope_code=definition.scope,
                    result=result_name,
                    error_code=result_code,
                    started_at=started_at,
                    diagnostic_outcome=diagnostic_outcome,
                    diagnostic_reason=diagnostic_reason,
                )

    async def handle_call_tool(request: types.CallToolRequest):
        result = await call_tool(request.params.name, request.params.arguments or {})
        if isinstance(result, types.ErrorData):
            return result
        return types.ServerResult(result)

    # Register directly instead of using ``Server.call_tool``. The SDK decorator
    # intentionally converts every exception into a tool result, while F067 must
    # preserve the MCP distinction between expected tool failures and JSON-RPC
    # protocol/internal errors.
    server.request_handlers[types.CallToolRequest] = handle_call_tool

    manager = StreamableHTTPSessionManager(
        app=server,
        json_response=True,
        stateless=True,
        max_request_body_size=settings.open_mcp.max_request_body_bytes,
        security_settings=_transport_security_settings(),
    )
    return OpenMcpRuntime(
        app=OpenMcpTransportAuth(_StreamableHttpApp(manager)),
        manager=manager,
        workbuddy_app=OpenMcpTransportAuth(_StreamableHttpApp(manager), workbuddy=True),
    )


def _transport_security_settings() -> TransportSecuritySettings:
    allowed_hosts = list(settings.open_mcp.transport_allowed_hosts)
    allowed_origins = list(settings.open_mcp.transport_allowed_origins)
    if settings.open_api.public_base_url:
        parsed = urlsplit(settings.open_api.public_base_url)
        if parsed.netloc and parsed.netloc not in allowed_hosts:
            allowed_hosts.append(parsed.netloc)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if parsed.scheme and parsed.netloc and origin not in allowed_origins:
            allowed_origins.append(origin)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=settings.open_mcp.enable_dns_rebinding_protection,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )


def _tool_error_code(result: types.CallToolResult) -> int | str | None:
    if not result.content or not isinstance(result.content[0], types.TextContent):
        return None
    import json

    try:
        return json.loads(result.content[0].text)["error"]["code"]
    except (KeyError, TypeError, json.JSONDecodeError):
        return None


@diagnostics.best_effort_audit
def _audit_tool_call(
    *,
    name: str,
    scope_code: str | None,
    result: str,
    error_code: int | str | None,
    started_at: float,
    diagnostic_outcome: str = "failed",
    diagnostic_reason: str = "business_rejected",
) -> None:
    principal = get_current_open_api_principal()
    scope = get_current_mcp_scope() or {}
    client = scope.get("client")
    ip_address = client[0] if isinstance(client, (tuple, list)) and client else None
    tenant_id = principal.tenant_id if principal else None
    metadata = {
        **diagnostics.fields(
            "backend_mcp_tools_call", diagnostic_outcome, diagnostic_reason, elapsed_ms=diagnostics.elapsed(started_at)
        ),
        "channel": "mcp",
        "auth_method": scope.get(AUTH_METHOD_SCOPE_KEY)
        if scope.get(AUTH_METHOD_SCOPE_KEY) in {"sso", "bearer", "workbuddy"}
        else None,
        "credential_id": principal.credential_id if principal else None,
        "actor_kind": principal.actor_kind if principal else None,
        "actor_id": principal.actor_id if principal else None,
        "identity_mode": principal.mode if principal else None,
        "authorization_subject_type": principal.authorization_subject_type if principal else None,
        "authorization_subject_id": principal.authorization_subject_id if principal else None,
        "scope": scope_code,
        "result": result,
        "error_code": error_code,
        "latency_ms": max(0, round((time.perf_counter() - started_at) * 1000)),
        "trace_id": str(trace_id_var.get() or ""),
    }
    return open_api_call_audit_service.enqueue(
        AuditLog(
            tenant_id=tenant_id,
            operator_id=(principal.actor_id if principal and principal.actor_kind == "natural_person" else 0),
            operator_name=(principal.actor_name if principal and principal.actor_kind == "service_account" else None),
            operator_tenant_id=tenant_id,
            action="open_api.call",
            target_type="mcp_tool",
            target_id=name,
            ip_address=ip_address,
            audit_metadata=metadata,
        )
    )


__all__ = ["MCP_PATH", "OpenMcpDispatchMiddleware", "OpenMcpRuntime", "create_open_mcp_runtime"]
