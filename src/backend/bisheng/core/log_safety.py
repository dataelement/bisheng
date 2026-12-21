"""Bound log messages before the console, file sinks and their queues see them."""

import re
import traceback
from collections import deque

MAX_MESSAGE_BYTES = 8192
_TRUNCATED = "…[truncated]"
# Stop at the first sensitive field: provider payloads can be nested, multiline
# and even malformed. Trying to match a closing quote can expose the remainder.
_PRIVATE = re.compile(
    r"""(?ix)
    \b(?:authorization|(?:set-)?cookie|(?:x-)?api[-_]?key|password|passwd|secret|client_secret|
        (?:access[_-]?|refresh[_-]?|id[_-]?)?token|(?:x-amz-)?signature|x-amz-credential|
        request[ _]options|request[ _]body|json_data|messages|prompt|api_secret|secret_key|access_key|access_key_id)
    ["']?\s*[:=]\s* | \bbearer\s+ | \bsk-[a-z0-9_-]{12,}
    """
)


def safe_message(text: str) -> str:
    prefix = text[:MAX_MESSAGE_BYTES]
    match = _PRIVATE.search(prefix)
    if match:
        prefix = prefix[: match.start()] + "[redacted]"
    if prefix.isascii() and len(text) <= MAX_MESSAGE_BYTES and len(prefix) <= MAX_MESSAGE_BYTES:
        return prefix
    encoded = prefix.encode("utf-8", errors="replace")
    if len(encoded) > MAX_MESSAGE_BYTES or (not match and len(text) > MAX_MESSAGE_BYTES):
        return encoded[: MAX_MESSAGE_BYTES - len(_TRUNCATED.encode())].decode("utf-8", errors="ignore") + _TRUNCATED
    return encoded.decode("utf-8")


def sanitize_record(record):
    record["message"] = safe_message(record["message"])
    exc = record["exception"]
    if not exc or exc.value is None:
        return
    # Loguru separately renders exception chains and source lines. If any
    # part is sensitive, keep frame locations and class names without source,
    # locals or the original exception object in the logging queue.
    chain = []
    value = exc.value
    while value is not None and all(value is not item for item in chain):
        chain.append(value)
        value = value.__cause__ or (None if value.__suppress_context__ else value.__context__)
    if all(_safe_exception(item) for item in chain):
        return
    frames = deque(traceback.walk_tb(exc.traceback), maxlen=20)
    locations = [f"  {frame.f_code.co_filename}:{line} in {frame.f_code.co_name}" for frame, line in frames]
    summary = " caused by ".join(type(item).__name__ for item in chain)
    record["message"] += "\nTraceback (most recent call last):\n" + "\n".join(locations) + f"\n{summary}: [redacted]"
    record["exception"] = None


def _safe_exception(value):
    try:
        text = str(value)
    except Exception:
        # A broken third-party exception formatter must not break error handling.
        return False
    if getattr(value, "__notes__", None) or safe_message(text) != text:
        return False
    if isinstance(value, BaseExceptionGroup):
        return all(_safe_exception(member) for member in value.exceptions)
    return True
