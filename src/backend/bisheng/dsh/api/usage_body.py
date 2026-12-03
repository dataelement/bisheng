"""Bounded strict JSON for the two usage-statistics endpoints."""

from bisheng.common.errcode.telemetry import UsagePayloadTooLargeError
from bisheng.utils.bounded_json import strict_json

MAX_USAGE_BODY_BYTES = 256 * 1024


async def read_usage_json(request, invalid_error) -> dict:
    if (
        request.url.query
        or request.headers.get("content-encoding", "identity").lower() != "identity"
        or request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json"
    ):
        raise invalid_error()
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_USAGE_BODY_BYTES:
            raise UsagePayloadTooLargeError()
        raw.extend(chunk)
    try:
        value = strict_json(bytes(raw).decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        raise invalid_error() from None
    if not isinstance(value, dict):
        raise invalid_error()
    return value
