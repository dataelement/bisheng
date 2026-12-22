"""Classify LLM / provider exceptions for fault tolerance + user-facing copy.

Shared by Linsight task mode (resilience middleware + ``TaskErrorCard``) and
daily-mode chat (workstation), so it lives in ``common`` rather than under any
single domain module.

Two intentionally decoupled layers (design: 灵思LLM容错与失败态友好交互):

1. ``classify_behavior(exc) -> Behavior`` — drives the resilience middleware.
   Vendor-AGNOSTIC: decided purely by HTTP status + standard exception types
   (OpenAI SDK / httpx / stdlib). It uses NO per-vendor error codes. Content
   moderation ("safety guardrail") errors need no dedicated bucket — they fall
   into the default ``DEGRADABLE`` bucket like any other non-retryable client
   error. This layer is what makes the resilience behaviour stable across every
   model vendor without per-vendor adapters.

2. ``label_error(exc) -> ErrorType`` — drives the user-facing copy ONLY.
   Best-effort: a single flat shared signature set (keywords ∪ known vendor
   codes) tags ``content_filter`` etc. A miss simply degrades to a generic
   ``unknown`` label (still rendered as friendly localized copy on the
   frontend) — it never changes fault-tolerance behaviour and never raises.

Adding a new vendor only ever means extending the flat signature constants
below — never writing a new class or per-vendor branch.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

import httpx
import openai
from langchain_core.exceptions import ContextOverflowError
from langgraph.errors import GraphRecursionError

from bisheng.common.errcode.dsh import DshMonthlyTokenLimitExceededError
from bisheng.common.errcode.linsight import (
    LinsightBishengLLMError,
    LinsightContextCompressFailedError,
    LinsightContextOverflowError,
    LinsightTaskExecutionError,
)
from bisheng.common.errcode.llm import PrivacyRedactionBlockedError, PrivacyRedactionUnavailableError


class Behavior(str, enum.Enum):
    """Coarse fault-tolerance bucket consumed by the resilience middleware."""

    RETRYABLE = "retryable"
    """Transient (network / 5xx / non-quota 429) — exponential-backoff retry."""

    FAIL_FAST = "fail_fast"
    """Unrecoverable (quota / auth / permission) — fail immediately, no retry,
    no degrade-budget waste."""

    DEGRADABLE = "degradable"
    """Non-retryable but skippable (content filter, plain 400, anything else) —
    the middleware degrades the step (subagent) or fails cleanly (main graph)."""


class ErrorType(str, enum.Enum):
    """Fine-grained label consumed ONLY for the user-facing failure copy."""

    CONTENT_FILTER = "content_filter"
    QUOTA_EXHAUSTED = "quota_exhausted"
    # The user's own monthly credits on this platform (client module / DSH) are
    # used up. Distinct from QUOTA_EXHAUSTED, which is the provider account's
    # balance: the remedy here is the platform admin's credit settings.
    CREDIT_EXHAUSTED = "credit_exhausted"
    AUTH_ERROR = "auth_error"
    RATE_LIMIT = "rate_limit"
    SERVICE_UNAVAILABLE = "service_unavailable"
    NETWORK_TIMEOUT = "network_timeout"
    TASK_ABORTED = "task_aborted"
    # F087: still over the model's context window after compression and a retry.
    CONTEXT_OVERFLOW = "context_overflow"
    # F087: summarising the task history for compression failed twice.
    CONTEXT_COMPRESS_FAILED = "context_compress_failed"
    # The model spent its whole output budget (usually on reasoning) without a
    # tool call or an answer, twice in a row.
    OUTPUT_TRUNCATED = "output_truncated"
    UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# Flat shared signatures — extend these (and only these) for a new vendor.
# ---------------------------------------------------------------------------

# Billing/balance EXHAUSTION ONLY — the account owes money or its balance/credit
# is depleted. Retrying is useless (the sole remedy is "top up"), so this bucket
# FAIL_FASTs. MUST be checked before rate-limit, because such an error can surface
# as HTTP 429 just like a transient rate limit. Kept DELIBERATELY NARROW to
# unambiguous *money* wording only. The generic quota/配额/额度 family — including
# the OpenAI ``insufficient_quota`` code and the "exceeded your current quota" /
# "allocated quota exceeded" messages — lives in _RATE_LIMIT_SIGNATURES instead:
# MaaS gateways (Aliyun Bailian / DashScope and other OpenAI-compatible endpoints)
# reuse those OpenAI-shaped signals for TPM/TPS *throttling* (429-Throttling.*),
# which DOES recover. Product decision: only arrears/balance wording is treated as
# unrecoverable exhaustion. Because quota is checked first, a body carrying any of
# these strong money signals still wins over a co-occurring throttle word, pinning
# genuine arrears to the "top up" copy.
_QUOTA_SIGNATURES: tuple[str, ...] = (
    "arrearage",
    "insufficient balance",
    "余额不足",
    "欠费",
    # one-api / new-api style relay gateways (what kimi-k3 sits behind here). The
    # gateway PRE-DEDUCTS an estimated cost before forwarding, so the body is
    # "token quota is not enough, token remain quota: $0.073168, need quota:
    # $0.173140" with HTTP 403 — money wording, but none of the strings above, and
    # a 403 rather than the 429 this bucket was written around. It therefore fell
    # through to the auth branch and told the user to "检查模型配置" when the only
    # remedy was topping up (114, 2026-08-14). Both signals are specific to the
    # pre-deduction path, so they cannot collide with TPM/TPS throttling wording.
    #
    # Note the amount is per-REQUEST: the same balance serves a fresh session fine
    # and 403s a long-context one, because the estimate scales with input size.
    "pre_consume_token_quota_failed",
    "token quota is not enough",
)

# Transient throttling — RPM (requests/min), TPM (tokens/min) and burst-rate
# protection. Recovers on its own → RETRYABLE + "service busy, try again later"
# copy. On MaaS gateways the generic quota family denotes token/rate-quota
# throttling, NOT billing exhaustion, so the OpenAI ``insufficient_quota`` code,
# "exceeded your current quota" / "allocated quota exceeded" messages and the
# 配额/额度 wording all live here (429-Throttling.AllocationQuota). Only true
# arrears/balance wording stays in _QUOTA_SIGNATURES above. Checked AFTER _is_quota
# so genuine billing exhaustion (a strong money signal) is never retried.
_RATE_LIMIT_SIGNATURES: tuple[str, ...] = (
    "rate limit",
    "rate_limit",
    "ratelimit",
    "requests rate limit",
    "exceeded your current requests",  # "You exceeded your current requests list"
    "request rate increased too quickly",
    "allocated quota exceeded",
    "exceeded your current quota",  # throttling, not billing (per product decision)
    "insufficient_quota",  # MaaS reuses OpenAI's code for TPM/TPS throttling
    "insufficient quota",
    "quota used up",
    "quota_used_up",
    "额度不足",
    "配额",
    "too many requests",
    "请求过于频繁",
    "请求频率过高",  # PaddleOCR / Baidu AI Studio throttle wording (errorCode 12002)
    "限流",
)

# Transient TRANSPORT failures a provider reports from ITS OWN upstream fetch,
# wrapped in an otherwise non-transient status. When an endpoint fetches something
# on our behalf — staging a data-URI image into object storage, a sandbox pulling a
# file, a RAG fetcher — its I/O error surfaces as a 4xx even though the REQUEST was
# fine; only their fetch of it failed. Retrying is exactly right, and a plain 400
# otherwise DEGRADEs, which on the main graph means the whole run dies.
#
# Measured on 180 (2026-08-09, session 649ba617): a deck screenshot handed to the
# model came back as
#   400 {"code":"DOWNLOAD_FAILED", ... "read tcp 10.0.2.60:46976->10.86.10.104:6000:
#        read: connection reset by peer"}
# — both endpoints inside the vendor's own network — and killed a 21-minute run
# with zero retries.
#
# These are Go/POSIX transport phrases, not vendor error codes, so this stays
# vendor-agnostic like the other flat signature sets. DELIBERATELY transport-only:
# a fetch that failed with 404 / bad URL / unsupported format is a genuine client
# error and MUST keep degrading rather than burn three backoffs on a sure failure.
_TRANSIENT_TRANSPORT_SIGNATURES: tuple[str, ...] = (
    "connection reset",
    "connection refused",
    "connectionrefusederror",
    "broken pipe",
    "i/o timeout",
    "unexpected eof",
    "no route to host",
)

# Content-moderation / safety-guardrail codes across mainstream vendors:
# Aliyun DashScope (data_inspection_failed / inappropriate_content),
# Baidu Qianfan (336003/336005), Zhipu (1301), MiniMax (2013),
# iFlytek Spark (10019/10014), Ctyun (600003 / TEXT_AUDIT_QUESTION_NOT_PASS),
# OpenAI (content_policy_violation / content_filter). Matched case-insensitively.
_CONTENT_FILTER_CODES: frozenset[str] = frozenset(
    {
        "data_inspection_failed",
        "datainspectionfailed",
        "inappropriate_content",
        "content_policy_violation",
        "content_filter",
        "text_audit_question_not_pass",
        "600003",
        "336003",
        "336005",
        "1301",
        "2013",
        "10019",
        "10014",
    }
)

# Substrings matched against code + message. Kept reasonably specific so a miss
# (generic label) is preferred over a false positive — either way behaviour is
# unaffected (label only).
_CONTENT_FILTER_KEYWORDS: tuple[str, ...] = (
    "inappropriate content",
    "inappropriate_content",
    "data_inspection",
    "data inspection",
    "data may contain",
    "content policy",
    "content_policy",
    "content filter",
    "content_filter",
    "not_pass",
    "risk control",
    "risk_control",
    "敏感",
    "安全策略",
    "内容安全",
    "违规内容",
    "审核不通过",
    "风控",
)


# ---------------------------------------------------------------------------
# Exception field extraction helpers
# ---------------------------------------------------------------------------


# Body keys various OpenAI-compatible vendors use to carry their error code.
_CODE_KEYS: tuple[str, ...] = ("code", "error_code", "err_code", "errcode", "sub_code")


def _exc_code(exc: BaseException) -> str | None:
    """Best-effort provider error ``code`` (OpenAI SDK ``.code`` or a body code key).

    Vendors disagree on the field name (Baidu uses ``error_code``, others ``code``),
    so a small set of common keys is probed. Used for EXACT matches against the
    known-code set only — never substring — to avoid false positives.
    """
    code = getattr(exc, "code", None)
    if code in (None, ""):
        body = getattr(exc, "body", None)
        if isinstance(body, dict):
            for key in _CODE_KEYS:
                if body.get(key) not in (None, ""):
                    code = body.get(key)
                    break
    return str(code).strip().lower() if code not in (None, "") else None


def _exc_text(exc: BaseException) -> str:
    """Lower-cased blob of message + code + all body values + str(exc).

    All body values are folded in so string codes (e.g. Ctyun's
    ``TEXT_AUDIT_QUESTION_NOT_PASS``) are reachable by keyword matching regardless
    of which body key holds them.
    """
    parts: list[str] = []
    msg = getattr(exc, "message", None)
    if msg:
        parts.append(str(msg))
    code = getattr(exc, "code", None)
    if code is not None:
        parts.append(str(code))
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        for value in body.values():
            if value not in (None, ""):
                parts.append(str(value))
    parts.append(str(exc))
    return " ".join(parts).lower()


def _status_code(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    return status if isinstance(status, int) else None


def _is_credit_exhausted(exc: BaseException) -> bool:
    """The platform's own per-user monthly credit check rejected the call."""
    return isinstance(exc, DshMonthlyTokenLimitExceededError)


def _is_quota(exc: BaseException) -> bool:
    text = _exc_text(exc)
    return any(sig in text for sig in _QUOTA_SIGNATURES)


def _is_rate_limit(exc: BaseException) -> bool:
    """Keyword rate-limit/throttle signal — catches non-standard 429s and limits
    embedded in a 200 body that never surface as ``openai.RateLimitError``."""
    text = _exc_text(exc)
    return any(sig in text for sig in _RATE_LIMIT_SIGNATURES)


def _is_transient_transport(exc: BaseException) -> bool:
    """A transport-level failure the PROVIDER hit on its own upstream fetch.

    Checked only after the FAIL_FAST branches, so a quota/auth error carrying such
    wording in a nested message can never be turned into a retry.
    """
    text = _exc_text(exc)
    return any(sig in text for sig in _TRANSIENT_TRANSPORT_SIGNATURES)


def _is_task_aborted(exc: BaseException) -> bool:
    """The task was aborted by a framework/loop guard, not a provider error.

    Covers LangGraph's ``GraphRecursionError`` (step ceiling reached) and the
    Linsight ``LinsightToolLoopError`` (same-tool consecutive-failure breaker).
    The loop error is matched by class name to avoid a ``common -> linsight``
    import (this module lives in ``common``).
    """
    return isinstance(exc, GraphRecursionError) or type(exc).__name__ == "LinsightToolLoopError"


def _is_output_truncated(exc: BaseException) -> bool:
    """The model hit its output-token limit without a tool call or answer.

    Matched by class name (``ModelOutputTruncatedError``) to avoid a
    ``common -> linsight`` import, like ``_is_task_aborted``.
    """
    return type(exc).__name__ == "ModelOutputTruncatedError"


def _is_content_filter(exc: BaseException) -> bool:
    if isinstance(exc, openai.ContentFilterFinishReasonError):
        return True
    code = _exc_code(exc)
    if code and code in _CONTENT_FILTER_CODES:
        return True
    text = _exc_text(exc)
    return any(keyword in text for keyword in _CONTENT_FILTER_KEYWORDS)


def _is_context_overflow(exc: BaseException) -> bool:
    """The provider rejected the request as longer than the model's context window.

    ``BishengLLM`` re-raises such rejections as ``ContextOverflowError`` (F087);
    nothing else in the chain needs inspecting.
    """
    return isinstance(exc, ContextOverflowError)


def _is_context_compress_failed(exc: BaseException) -> bool:
    # Matched by class name: the task-mode summarization middleware raises it and
    # this module must not import ``linsight``.
    return type(exc).__name__ == LinsightContextCompressFailedError.__name__


def unwrap(error: BaseException) -> BaseException:
    """Follow the ``__cause__`` chain to the original provider exception.

    ``task_exec`` wraps the real cause in ``TaskExecutionError(...) from e``;
    classification should skip that wrapper. Stop at recognised SDK or transport
    exceptions before their lower-level causes lose the useful error type.
    Context overflow and compression failures also keep their classified form
    rather than the plain SDK 400 they may chain to. A credit rejection keeps its
    form too: the DSH admission raises it ``from`` the internal ``QuotaRejected``.
    """
    current = error
    depth = 0
    while getattr(current, "__cause__", None) is not None and depth < 10:
        # SDK/status errors retain semantics which their low-level cause may lose.
        if (
            _is_context_overflow(current)
            or _is_context_compress_failed(current)
            or _is_credit_exhausted(current)
            or isinstance(
                current,
                (
                    openai.APIError,
                    httpx.NetworkError,
                    httpx.TimeoutException,
                    httpx.RemoteProtocolError,
                    ConnectionError,
                    TimeoutError,
                ),
            )
        ):
            return current
        current = current.__cause__  # type: ignore[assignment]
        depth += 1
    return current


# ---------------------------------------------------------------------------
# Layer 1 — behaviour bucket (vendor-agnostic; drives the middleware)
# ---------------------------------------------------------------------------


def classify_behavior(exc: BaseException) -> Behavior:
    """Bucket an exception into RETRYABLE / FAIL_FAST / DEGRADABLE.

    Pure HTTP-status + exception-type logic — zero per-vendor error codes.
    Order matters: quota (a 429 flavour that will not recover) is checked before
    the generic rate-limit retry branch.
    """
    # 1) FAIL_FAST — unrecoverable, do not retry and do not waste degrade budget.
    # A context overflow must reach the task-mode summarization middleware (the
    # OUTER layer, F087 design decision 7) untouched; retrying the same request or
    # degrading it would hide it from that middleware (design decision 9).
    if _is_context_overflow(exc) or _is_context_compress_failed(exc):
        return Behavior.FAIL_FAST
    # Already retried once by the resilience middleware; re-sending the same
    # request would just burn another full output budget.
    if _is_output_truncated(exc):
        return Behavior.FAIL_FAST
    if _is_credit_exhausted(exc) or _is_quota(exc):
        return Behavior.FAIL_FAST
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return Behavior.FAIL_FAST
    if _status_code(exc) in (401, 402, 403):
        return Behavior.FAIL_FAST

    # 2) RETRYABLE — transient network / server / non-quota rate-limit.
    if isinstance(
        exc,
        (
            openai.APITimeoutError,
            openai.APIConnectionError,
            httpx.NetworkError,
            httpx.TimeoutException,
            httpx.RemoteProtocolError,
        ),
    ):
        return Behavior.RETRYABLE
    if isinstance(exc, openai.RateLimitError):  # 429, non-quota (quota handled above)
        return Behavior.RETRYABLE
    if _is_rate_limit(exc):  # keyword rate-limit: non-standard 429 / body-embedded
        return Behavior.RETRYABLE
    if isinstance(exc, openai.InternalServerError):
        return Behavior.RETRYABLE
    status = _status_code(exc)
    if status is not None and 500 <= status < 600:
        return Behavior.RETRYABLE
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return Behavior.RETRYABLE
    if _is_transient_transport(exc):  # provider's own upstream fetch blew up mid-flight
        return Behavior.RETRYABLE

    # 3) DEGRADABLE — default bucket: content filter, plain 400, anything else.
    return Behavior.DEGRADABLE


# ---------------------------------------------------------------------------
# Layer 2 — error label (best-effort; drives the friendly UI copy only)
# ---------------------------------------------------------------------------


def label_text(text: str) -> ErrorType:
    """Label a bare error STRING when no exception object is available.

    Some failure paths only carry a message (e.g. the agent reported a failure
    answer that embeds the provider's moderation text). Best-effort keyword
    match; falls through to ``UNKNOWN``.
    """
    lowered = (text or "").lower()
    if any(keyword in lowered for keyword in _CONTENT_FILTER_KEYWORDS):
        return ErrorType.CONTENT_FILTER
    if any(sig in lowered for sig in _QUOTA_SIGNATURES):
        return ErrorType.QUOTA_EXHAUSTED
    if any(sig in lowered for sig in _RATE_LIMIT_SIGNATURES):
        return ErrorType.RATE_LIMIT
    if not any(
        marker in lowered
        for marker in (
            "authenticationerror",
            "permissiondeniederror",
            "unauthorized",
            "forbidden",
            "invalid api key",
            "invalid_api_key",
        )
    ) and any(sig in lowered for sig in _TRANSIENT_TRANSPORT_SIGNATURES):
        return ErrorType.SERVICE_UNAVAILABLE
    return ErrorType.UNKNOWN


def recover_model_transport_failure(payload: dict) -> dict:
    """Repair only unknown model failures with explicit persisted transport evidence.

    This is a read-time projection; original database results stay unchanged.
    Explicit terminal labels and non-model/platform error codes are preserved.
    """
    if payload.get("error_type") not in (None, "unknown") or payload.get("error_code") != LinsightBishengLLMError.Code:
        return payload
    detail = payload.get("detail")
    if isinstance(detail, str) and label_text(detail) is ErrorType.SERVICE_UNAVAILABLE:
        return {**payload, "error_type": ErrorType.SERVICE_UNAVAILABLE.value}
    return payload


def label_error(exc: BaseException) -> ErrorType:
    """Best-effort fine-grained label for the user-facing failure copy.

    A miss falls through to ``UNKNOWN`` (still rendered as friendly localized
    copy by the frontend). Never raises; never affects fault tolerance.
    """
    if _is_context_overflow(exc):
        return ErrorType.CONTEXT_OVERFLOW
    if _is_context_compress_failed(exc):
        return ErrorType.CONTEXT_COMPRESS_FAILED
    # Framework/loop aborts (recursion ceiling / tool-loop breaker) get their own
    # friendly label instead of falling through to the generic UNKNOWN card.
    if _is_task_aborted(exc):
        return ErrorType.TASK_ABORTED
    if _is_output_truncated(exc):
        return ErrorType.OUTPUT_TRUNCATED
    # content_filter is independent of the behaviour bucket (it lives in DEGRADABLE).
    if _is_content_filter(exc):
        return ErrorType.CONTENT_FILTER
    if _is_credit_exhausted(exc):
        return ErrorType.CREDIT_EXHAUSTED
    if _is_quota(exc):
        return ErrorType.QUOTA_EXHAUSTED
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)) or _status_code(exc) in (401, 403):
        return ErrorType.AUTH_ERROR
    if isinstance(exc, openai.RateLimitError) or _is_rate_limit(exc):
        return ErrorType.RATE_LIMIT
    if isinstance(exc, (openai.APITimeoutError, httpx.TimeoutException, TimeoutError)):
        return ErrorType.NETWORK_TIMEOUT
    if isinstance(exc, (openai.APIConnectionError, httpx.NetworkError, httpx.RemoteProtocolError, ConnectionError)):
        return ErrorType.SERVICE_UNAVAILABLE
    status = _status_code(exc)
    if isinstance(exc, openai.InternalServerError) or (status is not None and 500 <= status < 600):
        return ErrorType.SERVICE_UNAVAILABLE
    # Retries exhausted on the provider's own upstream fetch: "service busy" is the
    # honest story for the user, not the generic unknown card.
    if _is_transient_transport(exc):
        return ErrorType.SERVICE_UNAVAILABLE
    return ErrorType.UNKNOWN


@dataclass
class ClassifiedError:
    """Structured payload for the ``error_message`` event / ``output_result``."""

    error_type: str
    error_code: int
    detail: str


def classify_for_event(error: BaseException | str) -> ClassifiedError:
    """Unwrap → label → structured payload for ``_handle_task_failure``.

    Accepts either an exception (classified via the cause chain) or a bare
    message string (best-effort keyword label). ``error_code`` is the umbrella
    ``LinsightBishengLLMError`` (11090) except for redaction and context failures,
    which get their own codes so logs and Open API callers can tell them apart.
    The frontend still branches on ``error_type``.
    """
    if isinstance(error, str):
        return ClassifiedError(
            error_type=label_text(error).value,
            error_code=LinsightBishengLLMError.Code,
            detail=error,
        )
    if isinstance(error, (PrivacyRedactionUnavailableError, PrivacyRedactionBlockedError)):
        from bisheng.common.services.failure_context import FailureContextAdapter

        return ClassifiedError(
            error_type=ErrorType.UNKNOWN.value, error_code=error.code, detail=FailureContextAdapter.safe_detail(error)
        )
    error_type = label_error(unwrap(error))
    umbrella = LinsightBishengLLMError.Code
    if error_type is ErrorType.UNKNOWN and not _from_model_service(error):
        umbrella = LinsightTaskExecutionError.Code
    return ClassifiedError(
        error_type=error_type.value,
        error_code=_ERROR_CODES.get(error_type, umbrella),
        detail=str(error),
    )


_MODEL_SDK_MODULES = ("openai", "anthropic", "langchain", "dashscope", "google.genai", "httpx", "httpcore")


def _from_model_service(error: BaseException) -> bool:
    """Does any exception in the cause chain come from a model SDK or a model call?

    An unrecognised failure keeps the umbrella LLM code 11090 only when it does;
    otherwise it is a platform failure (e.g. an AttributeError in quota code) and
    gets 11091.
    """
    from bisheng.common.services.failure_context import FailureContextAdapter

    seen: set[int] = set()
    pending = [error]
    while pending and len(seen) < 64:
        current = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        module = type(current).__module__ or ""
        if module.startswith(_MODEL_SDK_MODULES) or isinstance(current, LinsightBishengLLMError):
            return True
        pending.extend(getattr(current, key, None) for key in ("__cause__", "__context__"))
    info = FailureContextAdapter.from_error(error)
    return bool(info and info.get("category") == "model_service")


_ERROR_CODES: dict[ErrorType, int] = {
    ErrorType.CONTEXT_OVERFLOW: LinsightContextOverflowError.Code,
    ErrorType.CONTEXT_COMPRESS_FAILED: LinsightContextCompressFailedError.Code,
    ErrorType.CREDIT_EXHAUSTED: DshMonthlyTokenLimitExceededError.Code,
}
