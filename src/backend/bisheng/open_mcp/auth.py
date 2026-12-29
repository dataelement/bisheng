"""ASGI authentication and request-size gate for the MCP transport."""

from __future__ import annotations

import asyncio
import re
import time
from contextvars import ContextVar
from functools import partial
from typing import Any

from fastapi.encoders import jsonable_encoder
from loguru import logger
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, Response

from bisheng.common.errcode.open_api import (
    OpenApiAuthDependencyUnavailableError,
    OpenApiAuthError,
    OpenApiCredentialInvalidError,
    QwenworkSsoTokenInvalidError,
)
from bisheng.common.services.config_service import settings
from bisheng.core.logger import trace_id_var
from bisheng.database.models.audit_log import AuditLog
from bisheng.open_api.api.exception_handlers import open_api_http_status
from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_api.domain.scopes import OpenApiScopeMarker
from bisheng.open_api.domain.services.access_context import (
    OPEN_API_PRINCIPAL_SCOPE_KEY,
    SCOPE_LIMIT_HEADER,
    open_api_access_context,
)
from bisheng.open_api.domain.services.call_audit_service import open_api_call_audit_service
from bisheng.open_api.domain.services.credential_validator import validate_bearer
from bisheng.open_mcp import diagnostics

_SSO_HEADER = b"x-qwenwork-sso-token"
_PROBE_HEADER = b"x-bisheng-mcp-auth-probe"
_RESULT_HEADER = b"x-bisheng-mcp-auth-result"
AUTH_METHOD_SCOPE_KEY = "mcp_auth_method"


def _managed_upload_origin(headers: Headers) -> str | None:
    values = headers.getlist("x-bisheng-upload-origin")
    if len(values) != 1:
        return None
    match = re.fullmatch(r"https?://([A-Za-z0-9.-]+)(?::([0-9]{1,5}))?", values[0])
    if not match or ".." in match[1]:
        return None
    if match[2] and not 1 <= int(match[2]) <= 65535:
        return None
    return values[0]


def _managed_token(values: list[bytes], headers: Headers, method: str) -> str:
    if (
        method != "POST"
        or len(values) != 1
        or any(name in headers for name in ("authorization", "x-on-behalf-of", "x-end-user"))
    ):
        raise OpenApiCredentialInvalidError()
    limits = headers.getlist(SCOPE_LIMIT_HEADER)
    if len(limits) != 1 or limits[0] not in {
        "knowledge:read",
        "knowledge:write",
        "knowledge:read knowledge:write",
        "knowledge:write knowledge:read",
    }:
        raise OpenApiCredentialInvalidError()
    raw = values[0]
    if not 0 < len(raw) <= 8192 or b"," in raw or any(c < 33 or c > 126 for c in raw):
        raise OpenApiCredentialInvalidError()
    return raw.decode("ascii")


def _no_store(send):
    async def wrapped(message):
        if message["type"] == "http.response.start":
            MutableHeaders(scope=message)["cache-control"] = "no-store"
        await send(message)

    return wrapped


def _business_send(send):
    async def wrapped(message):
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            name = _RESULT_HEADER.decode("ascii")
            if name in headers:
                del headers[name]
        await send(message)

    return wrapped


MCP_PATH = "/api/v2/mcp"
WORKBUDDY_MCP_PATH = "/api/v2/mcp/workbuddy"
# Personal keys may reach the MCP endpoint; which tools they see is decided by the tool registry (allow_pat).
_MCP_MARKER = OpenApiScopeMarker(scope=None, modes=frozenset({"S", "D"}), session=False, pat_allowed=True)
current_mcp_scope: ContextVar[dict[str, Any] | None] = ContextVar("current_mcp_scope", default=None)


class McpRequestTooLargeError(Exception):
    """Raised before MCP parses a request body that exceeds the configured cap."""


class OpenMcpTransportAuth:
    def __init__(self, app, *, workbuddy: bool = False) -> None:
        self.app = app
        self.workbuddy = workbuddy

    async def __call__(self, scope, receive, send) -> None:
        transport_started_at = time.perf_counter()
        with diagnostics.request_context(scope) as request_id:
            probe = not self.workbuddy and any(
                k.lower() in {_PROBE_HEADER, _RESULT_HEADER} for k, _ in scope["headers"]
            )
            stage = "backend_auth_probe" if probe else "backend_auth"
            diagnostics.emit(stage, "started", "authentication_check")
            status = 0

            async def observed_send(message):
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                    if request_id is not None:
                        MutableHeaders(scope=message)[diagnostics.REQUEST_ID_HEADER] = request_id
                await send(message)
                if message["type"] == "http.response.body" and not message.get("more_body", False):
                    reason = (
                        "backend_http_503"
                        if status == 503
                        else "backend_http_rejected"
                        if status >= 400
                        else "response_complete"
                    )
                    diagnostics.emit(
                        "backend_mcp_transport",
                        "failed" if status >= 400 else "success",
                        reason,
                        elapsed_ms=diagnostics.elapsed(transport_started_at),
                    )

            try:
                await self._handle(scope, receive, observed_send)
            except BaseException:
                reason = (
                    "write_outcome_unknown"
                    if scope.get(diagnostics.WRITE_STARTED_SCOPE_KEY)
                    else "response_delivery_unknown"
                )
                diagnostics.emit(
                    "backend_mcp_transport", "unknown", reason, elapsed_ms=diagnostics.elapsed(transport_started_at)
                )
                raise

    async def _handle(self, scope, receive, send) -> None:
        started_at = time.perf_counter()
        scope.pop(AUTH_METHOD_SCOPE_KEY, None)
        tickets = [v for k, v in scope["headers"] if k.lower() == _SSO_HEADER]
        probes = [v for k, v in scope["headers"] if k.lower() == _PROBE_HEADER]
        results = [v for k, v in scope["headers"] if k.lower() == _RESULT_HEADER]
        if not self.workbuddy and (probes or results):
            # Probe controls and employee credentials never enter the MCP app.
            scope["headers"] = [
                (k.lower(), v)
                for k, v in scope["headers"]
                if k.lower() not in {_SSO_HEADER, _PROBE_HEADER, _RESULT_HEADER, b"cookie"}
            ]
            await self._auth_probe(scope, receive, _no_store(send), tickets, probes, results)
            return
        send = _business_send(send)
        if self.workbuddy:
            send = _no_store(send)
        if tickets:
            # Tool implementations can access the ASGI scope. Never expose the enterprise credential there.
            scope["headers"] = [
                (k.lower(), v) for k, v in scope["headers"] if k.lower() not in {_SSO_HEADER, b"cookie"}
            ]
            send = _no_store(send)
        headers = Headers(scope=scope)
        try:
            if self.workbuddy:
                from bisheng.open_api.domain.services.workbuddy_mcp_auth import validate_workbuddy_mcp

                if (
                    tickets or probes or results or len(headers.getlist("authorization")) != 1
                    or any(key in headers for key in ("x-on-behalf-of", "x-end-user", SCOPE_LIMIT_HEADER))
                ):
                    raise OpenApiCredentialInvalidError()
                credential = headers.get("authorization")
                validator = validate_workbuddy_mcp
                scope["managed_upload_origin"] = settings.open_mcp.workbuddy.upload_origin or None
                scope["headers"] = [
                    (key, value)
                    for key, value in scope["headers"]
                    if key.lower() not in {b"authorization", b"cookie"}
                ]
                headers = Headers(scope=scope)
            elif tickets:
                from bisheng.open_api.domain.services.qwenwork_exchange_service import QwenworkExchangeService

                credential = _managed_token(tickets, headers, scope["method"])
                validator = QwenworkExchangeService.validate_mcp
                scope["managed_upload_origin"] = _managed_upload_origin(headers)
            else:
                if len(headers.getlist("authorization")) > 1:
                    raise OpenApiCredentialInvalidError()
                credential = headers.get("Authorization")
                validator = partial(validate_bearer, fresh_personal=True)
            async with open_api_access_context(
                authorization=credential,
                credential_validator=validator,
                headers=headers.items(),
                marker=_MCP_MARKER,
                on_behalf_of=headers.get("X-On-Behalf-Of"),
                end_user=headers.get("X-End-User"),
                connection_scope=scope,
            ):
                # Backend-selected verifier only. A header named auth_method
                # (or any client-supplied equivalent) is never consulted.
                scope[AUTH_METHOD_SCOPE_KEY] = "workbuddy" if self.workbuddy else ("sso" if tickets else "bearer")
                diagnostics.emit(
                    "backend_auth", "success", "authentication_accepted", elapsed_ms=diagnostics.elapsed(started_at)
                )
                declared = headers.get("content-length")
                if declared:
                    try:
                        declared_size = int(declared)
                    except ValueError:
                        _audit_transport_rejection(scope, "INVALID_CONTENT_LENGTH", started_at)
                        await _send_invalid_content_length(scope, receive, send)
                        return
                else:
                    declared_size = 0
                if declared_size > settings.open_mcp.max_request_body_bytes:
                    _audit_transport_rejection(scope, "REQUEST_TOO_LARGE", started_at)
                    await _send_body_too_large(scope, receive, send)
                    return
                scope_token = current_mcp_scope.set(scope)
                try:
                    await self.app(scope, _limited_receive(receive), send)
                finally:
                    current_mcp_scope.reset(scope_token)
        except OpenApiAuthError as exc:
            reason = (
                "sso_token_invalid"
                if isinstance(exc, QwenworkSsoTokenInvalidError)
                else "auth_dependency_unavailable"
                if open_api_http_status(exc) >= 500
                else "credential_rejected"
            )
            diagnostics.emit(
                "backend_auth",
                "unavailable" if open_api_http_status(exc) >= 500 else "rejected",
                reason,
                elapsed_ms=diagnostics.elapsed(started_at),
            )
            scope["open_api_error_code"] = exc.code
            _audit_transport_rejection(
                scope,
                exc.code,
                started_at,
                diagnostic_stage="backend_auth",
                diagnostic_outcome="unavailable" if open_api_http_status(exc) >= 500 else "rejected",
                diagnostic_reason=reason,
            )
            response = JSONResponse(
                status_code=open_api_http_status(exc),
                content=jsonable_encoder(exc.to_dict()),
            )
            await response(scope, receive, send)
        except McpRequestTooLargeError:
            _audit_transport_rejection(scope, "REQUEST_TOO_LARGE", started_at)
            await _send_body_too_large(scope, receive, send)

    async def _auth_probe(self, scope, receive, send, tickets, probes, results) -> None:
        invalid_error = None
        headers = Headers(scope=scope)
        try:
            if probes != [b"sso-v1"] or results or scope.get("path") != MCP_PATH or scope.get("query_string", b""):
                raise OpenApiCredentialInvalidError()
            credential = _managed_token(tickets, headers, scope["method"])
            lengths = headers.getlist("content-length")
            if (lengths and lengths != ["0"]) or any(
                name in headers for name in ("transfer-encoding", "trailer", "expect")
            ):
                raise OpenApiCredentialInvalidError()
            # ASGI may deliver an empty stream in several empty frames (HTTPX
            # emits an empty chunk then a final empty frame). Never renew the
            # deadline per frame or accept any nonempty/truncated stream.
            async with asyncio.timeout(1):
                for _ in range(4):
                    message = await receive()
                    more = message.get("more_body", False)
                    if (
                        message.get("type") != "http.request"
                        or message.get("body", b"") != b""
                        or type(more) is not bool
                    ):
                        raise OpenApiCredentialInvalidError()
                    if not more:
                        break
                else:
                    raise OpenApiCredentialInvalidError()

            async def validator(token):
                nonlocal invalid_error
                from bisheng.open_api.domain.services.qwenwork_exchange_service import QwenworkExchangeService

                try:
                    return await QwenworkExchangeService.validate_mcp(token, strict_probe=True)
                except QwenworkSsoTokenInvalidError as error:
                    if type(error) is QwenworkSsoTokenInvalidError:
                        invalid_error = error
                    raise

            # Use actual identity/tenant/personal-access policy checks, but do
            # not install a business scope, call MCP, issue a PAT, or audit a tool.
            async with open_api_access_context(
                authorization=credential,
                credential_validator=validator,
                headers=headers.items(),
                marker=_MCP_MARKER,
                on_behalf_of=None,
                end_user=None,
            ):
                pass
            response = Response(status_code=204, headers={_RESULT_HEADER.decode("ascii"): "sso-valid-v1"})
            diagnostics.emit("backend_auth_probe", "success", "probe_valid")
        except OpenApiAuthError as error:
            if error is invalid_error:
                response = Response(status_code=401, headers={_RESULT_HEADER.decode("ascii"): "sso-invalid-v1"})
                diagnostics.emit("backend_auth_probe", "rejected", "probe_invalid")
            else:
                diagnostics.emit(
                    "backend_auth_probe",
                    "unavailable" if open_api_http_status(error) >= 500 else "rejected",
                    "auth_dependency_unavailable" if open_api_http_status(error) >= 500 else "credential_rejected",
                )
                response = JSONResponse(
                    status_code=open_api_http_status(error), content=jsonable_encoder(error.to_dict())
                )
        except Exception as error:
            diagnostics.emit("backend_auth_probe", "unavailable", "auth_dependency_unavailable")
            logger.warning("mcp auth probe dependency failed: {}", type(error).__name__)
            failure = OpenApiAuthDependencyUnavailableError()
            response = JSONResponse(
                status_code=open_api_http_status(failure), content=jsonable_encoder(failure.to_dict())
            )
        await response(scope, receive, send)


def _limited_receive(receive):
    consumed = 0

    async def limited():
        nonlocal consumed
        message = await receive()
        if message.get("type") == "http.request":
            consumed += len(message.get("body") or b"")
            if consumed > settings.open_mcp.max_request_body_bytes:
                raise McpRequestTooLargeError
        return message

    return limited


async def _send_body_too_large(scope, receive, send) -> None:
    response = JSONResponse(
        status_code=413,
        content={"error": {"code": "REQUEST_TOO_LARGE", "message": "MCP request body exceeds configured limit"}},
    )
    await response(scope, receive, send)


async def _send_invalid_content_length(scope, receive, send) -> None:
    response = JSONResponse(
        status_code=400,
        content={"error": {"code": "INVALID_REQUEST", "message": "Invalid Content-Length header"}},
    )
    await response(scope, receive, send)


@diagnostics.best_effort_audit
def _audit_transport_rejection(
    scope: dict[str, Any],
    error_code: int | str,
    started_at: float,
    *,
    diagnostic_stage="backend_mcp_transport",
    diagnostic_outcome="rejected",
    diagnostic_reason="input_invalid",
) -> None:
    client = scope.get("client")
    ip_address = client[0] if isinstance(client, (tuple, list)) and client else None
    principal = scope.get(OPEN_API_PRINCIPAL_SCOPE_KEY)
    if not isinstance(principal, OpenApiPrincipal):
        principal = None
    tenant_id = principal.tenant_id if principal else None
    return open_api_call_audit_service.enqueue(
        AuditLog(
            operator_id=(principal.actor_id if principal and principal.actor_kind == "natural_person" else 0),
            operator_name=(principal.actor_name if principal and principal.actor_kind == "service_account" else None),
            tenant_id=tenant_id,
            operator_tenant_id=tenant_id,
            action="open_api.call",
            target_type="mcp_transport",
            target_id=MCP_PATH,
            ip_address=ip_address,
            audit_metadata={
                **diagnostics.fields(
                    diagnostic_stage, diagnostic_outcome, diagnostic_reason, elapsed_ms=diagnostics.elapsed(started_at)
                ),
                "channel": "mcp",
                "credential_id": principal.credential_id if principal else None,
                "actor_kind": principal.actor_kind if principal else None,
                "actor_id": principal.actor_id if principal else None,
                "identity_mode": principal.mode if principal else None,
                "authorization_subject_type": principal.authorization_subject_type if principal else None,
                "authorization_subject_id": principal.authorization_subject_id if principal else None,
                "result": "failed",
                "error_code": error_code,
                "latency_ms": max(0, round((time.perf_counter() - started_at) * 1000)),
                "trace_id": str(trace_id_var.get() or ""),
            },
        )
    )


def get_current_mcp_scope() -> dict[str, Any] | None:
    return current_mcp_scope.get()


__all__ = ["MCP_PATH", "OpenMcpTransportAuth", "get_current_mcp_scope"]
