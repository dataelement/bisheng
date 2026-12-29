"""Bounded, best-effort MCP evidence; correlation is never an identity input."""

from __future__ import annotations

import json
import re
import secrets
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

from loguru import logger

REQUEST_ID_HEADER = "X-Bisheng-Request-Id"
REQUEST_ID_SCOPE_KEY = "mcp_request_id"
WRITE_STARTED_SCOPE_KEY = "mcp_write_started"
_request_id: ContextVar[str | None] = ContextVar("mcp_diagnostic_request_id", default=None)
_STAGES = frozenset(
    {
        "backend_auth",
        "backend_auth_probe",
        "backend_iam",
        "backend_mcp_initialize",
        "backend_mcp_tools_list",
        "backend_mcp_tools_call",
        "backend_mcp_transport",
        "backend_telemetry",
    }
)
_OUTCOMES = frozenset({"started", "success", "failed", "rejected", "unknown", "unavailable"})
_REASONS = frozenset(
    {
        "request_received",
        "authentication_check",
        "authentication_accepted",
        "credential_rejected",
        "sso_token_invalid",
        "identity_unavailable",
        "personal_access_disabled",
        "invalid_probe",
        "probe_valid",
        "probe_invalid",
        "auth_dependency_unavailable",
        "iam_http_200",
        "iam_http_401",
        "iam_http_403",
        "iam_http_429",
        "iam_http_503",
        "iam_http_other",
        "iam_timeout",
        "iam_transport_error",
        "rpc_received",
        "rpc_response_ready",
        "rpc_response_rejected",
        "rpc_response_unobserved",
        "tools_available",
        "tools_empty",
        "unauthenticated",
        "unknown_tool",
        "input_invalid",
        "resource_permission_denied",
        "upstream_http_503",
        "business_http_503",
        "dependency_unavailable",
        "business_rejected",
        "tool_completed",
        "tool_response_ready",
        "internal_error",
        "write_outcome_unknown",
        "response_complete",
        "backend_http_503",
        "backend_http_rejected",
        "response_delivery_unknown",
        "audit_unavailable",
        "diagnostic_unclassified",
    }
)


def current_request_id() -> str | None:
    return _request_id.get()


@contextmanager
def request_context(scope):
    values = [v for k, v in scope.get("headers", []) if k.lower() == b"x-bisheng-request-id"]
    valid = len(values) == 1 and isinstance(values[0], bytes) and re.fullmatch(rb"[0-9a-f]{32}", values[0])
    try:
        request_id = values[0].decode("ascii") if valid else secrets.token_hex(16)
    except Exception:
        # Optional correlation must not prevent authentication if entropy or
        # telemetry infrastructure is unavailable. Never fabricate an ID.
        request_id = None
    scope[REQUEST_ID_SCOPE_KEY] = request_id
    scope.pop(WRITE_STARTED_SCOPE_KEY, None)
    scope["headers"] = [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"x-bisheng-request-id"]
    if request_id is not None:
        scope["headers"].append((b"x-bisheng-request-id", request_id.encode("ascii")))
    token = _request_id.set(request_id)
    try:
        yield request_id
    finally:
        _request_id.reset(token)


def elapsed(started_at):
    try:
        return min(3_600_000, max(0, round((time.perf_counter() - started_at) * 1000)))
    except Exception:
        # Timing evidence is optional; a failed clock must not affect a call.
        return None


def fields(stage, outcome, reason_code, *, elapsed_ms=None):
    if stage not in _STAGES or outcome not in _OUTCOMES or reason_code not in _REASONS:
        stage, outcome, reason_code = "backend_telemetry", "unknown", "diagnostic_unclassified"
    event = {"stage": stage, "outcome": outcome, "reason_code": reason_code, "request_id": current_request_id()}
    if type(elapsed_ms) is int and 0 <= elapsed_ms <= 3_600_000:
        event["elapsed_ms"] = elapsed_ms
    return event


def _write(event):
    logger.bind(mcp_diagnostic=event).info("open_mcp.diagnostic {}", json.dumps(event, separators=(",", ":")))


def emit(stage, outcome, reason_code, *, elapsed_ms=None):
    try:
        _write(fields(stage, outcome, reason_code, elapsed_ms=elapsed_ms))
    except Exception:
        # Telemetry is explicitly noncritical. Do not log the original sink
        # error (which may contain secrets), recurse, or alter the operation.
        return False
    return True


def best_effort_audit(function):
    @wraps(function)
    def guarded(*args, **kwargs):
        try:
            result = function(*args, **kwargs)
        except Exception:
            emit("backend_telemetry", "unavailable", "audit_unavailable")
            return False
        if result is False:
            emit("backend_telemetry", "unavailable", "audit_unavailable")
        return result

    return guarded
