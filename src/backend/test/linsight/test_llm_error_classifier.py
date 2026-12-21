"""Unit tests for the Linsight LLM error classifier (灵思LLM容错).

Covers the two layers separately:
- ``classify_behavior`` (vendor-agnostic RETRYABLE / FAIL_FAST / DEGRADABLE)
- ``label_error`` / ``label_text`` (best-effort friendly label)
plus the order-sensitivity trap (quota must win over the 429 rate-limit branch)
and the cross-vendor content-filter signatures.
"""

import openai
import pytest

from bisheng.common.services.llm_error_classifier import (
    Behavior,
    ErrorType,
    classify_behavior,
    classify_for_event,
    label_error,
    label_text,
    unwrap,
)


def make_exc(cls, *, message="", code=None, body=None, status_code=None):
    """Build an openai exception instance without running its __init__.

    isinstance checks still hold; the classifier only reads message/code/body/
    status_code attributes.
    """
    exc = cls.__new__(cls)
    exc.message = message
    exc.code = code
    exc.body = body
    if status_code is not None:
        exc.status_code = status_code
    return exc


# --------------------------------------------------------------------------- #
# Layer 1 — behaviour bucket
# --------------------------------------------------------------------------- #


def test_content_filter_is_degradable():
    exc = make_exc(
        openai.BadRequestError,
        message="Output data may contain inappropriate content",
        code="data_inspection_failed",
        body={"code": "data_inspection_failed", "message": "inappropriate content"},
        status_code=400,
    )
    assert classify_behavior(exc) is Behavior.DEGRADABLE


def test_billing_exhaustion_is_fail_fast_even_on_429():
    """A genuine billing/balance error can arrive as HTTP 429 — it must NOT retry
    (remedy is "top up", not "wait"). Only true arrears/balance wording qualifies;
    the OpenAI ``insufficient_quota`` code is MaaS throttling — see
    ``test_insufficient_quota_is_maas_throttling``."""
    exc = make_exc(
        openai.RateLimitError,
        message="账户余额不足，请充值后重试",
        code="arrearage",
        status_code=429,
    )
    assert classify_behavior(exc) is Behavior.FAIL_FAST


def test_plain_rate_limit_is_retryable():
    exc = make_exc(
        openai.RateLimitError,
        message="Rate limit reached, please slow down",
        code="rate_limit_exceeded",
        status_code=429,
    )
    assert classify_behavior(exc) is Behavior.RETRYABLE


def test_timeout_and_connection_are_retryable():
    assert classify_behavior(make_exc(openai.APITimeoutError, message="timeout")) is Behavior.RETRYABLE
    assert classify_behavior(make_exc(openai.APIConnectionError, message="conn reset")) is Behavior.RETRYABLE
    assert classify_behavior(TimeoutError("slow")) is Behavior.RETRYABLE
    assert classify_behavior(ConnectionError("reset")) is Behavior.RETRYABLE


def test_5xx_is_retryable():
    assert classify_behavior(make_exc(openai.InternalServerError, status_code=500)) is Behavior.RETRYABLE
    # bare APIStatusError with a 5xx status (not the InternalServerError subclass)
    assert classify_behavior(make_exc(openai.APIStatusError, status_code=503)) is Behavior.RETRYABLE


def test_auth_and_permission_are_fail_fast():
    assert classify_behavior(make_exc(openai.AuthenticationError, status_code=401)) is Behavior.FAIL_FAST
    assert classify_behavior(make_exc(openai.PermissionDeniedError, status_code=403)) is Behavior.FAIL_FAST


def test_unknown_400_is_degradable_by_default():
    exc = make_exc(openai.BadRequestError, message="malformed request", status_code=400)
    assert classify_behavior(exc) is Behavior.DEGRADABLE
    # a non-API error also falls into the default skippable bucket
    assert classify_behavior(ValueError("boom")) is Behavior.DEGRADABLE


# --------------------------------------------------------------------------- #
# Layer 2 — friendly label (cross-vendor content-filter signatures)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "kwargs",
    [
        # aliyun dashscope
        {"code": "data_inspection_failed", "message": "Output data may contain inappropriate content"},
        # openai
        {"code": "content_policy_violation", "message": "content policy"},
        # ctyun — string code carried in a non-standard body key, caught via keyword
        {"body": {"err_code": "TEXT_AUDIT_QUESTION_NOT_PASS"}, "message": "audit not_pass"},
        # baidu — numeric code in error_code body field (exact match)
        {"body": {"error_code": "336005"}, "message": "output filtered"},
        # zhipu numeric code
        {"code": "1301", "message": "blocked by safety"},
        # generic chinese guardrail text
        {"message": "命中内容安全策略，已拦截"},
    ],
)
def test_content_filter_label_across_vendors(kwargs):
    exc = make_exc(openai.BadRequestError, status_code=400, **kwargs)
    assert label_error(exc) is ErrorType.CONTENT_FILTER


def test_quota_label():
    exc = make_exc(openai.RateLimitError, message="账户余额不足", status_code=429)
    assert label_error(exc) is ErrorType.QUOTA_EXHAUSTED


def _relay_pre_consume_403():
    """The verbatim 403 a one-api/new-api style relay returns when its PRE-DEDUCTED
    cost estimate exceeds the remaining balance (114, 2026-08-14, kimi-k3)."""
    return make_exc(
        openai.PermissionDeniedError,
        message=(
            "Error code: 403 - {'error': {'message': 'token quota is not enough, "
            "token remain quota: $0.073168, need quota: $0.173140 "
            "(request id: 20260814123904962529180kpTepsN4)', 'type': 'api_error', "
            "'param': '', 'code': 'pre_consume_token_quota_failed'}, 'id': 123}"
        ),
        code="pre_consume_token_quota_failed",
        status_code=403,
    )


def test_relay_pre_consume_403_is_quota_not_auth():
    """Regression: this used to fall through to the auth branch, so the user was
    told "凭证无效或没有权限 / 检查模型配置" when the only remedy was topping up.

    It is money wording but arrives as 403 (not the 429 this bucket was written
    around) and matches none of the arrears/balance strings, which is exactly how
    it slipped past.
    """
    assert label_error(_relay_pre_consume_403()) is ErrorType.QUOTA_EXHAUSTED


def test_relay_pre_consume_403_still_fails_fast():
    """Behaviour must not change: retrying a balance shortfall is pointless."""
    assert classify_behavior(_relay_pre_consume_403()) is Behavior.FAIL_FAST


def test_relay_quota_signal_survives_in_body_only():
    """Some relays put the code only in the body — _exc_text folds body values in."""
    exc = make_exc(
        openai.PermissionDeniedError,
        message="request failed",
        body={"error": {"code": "pre_consume_token_quota_failed"}},
        status_code=403,
    )
    assert label_error(exc) is ErrorType.QUOTA_EXHAUSTED


def test_plain_403_is_still_auth_error():
    """The narrow signals must not swallow genuine credential/permission failures."""
    exc = make_exc(openai.PermissionDeniedError, message="invalid api key", status_code=403)
    assert label_error(exc) is ErrorType.AUTH_ERROR


def test_network_and_service_labels():
    assert label_error(make_exc(openai.APITimeoutError, message="t")) is ErrorType.NETWORK_TIMEOUT
    assert label_error(make_exc(openai.InternalServerError, status_code=500)) is ErrorType.SERVICE_UNAVAILABLE


def test_rate_limit_and_auth_labels():
    assert label_error(make_exc(openai.RateLimitError, message="slow down", status_code=429)) is ErrorType.RATE_LIMIT
    assert label_error(make_exc(openai.AuthenticationError, status_code=401)) is ErrorType.AUTH_ERROR


def test_unknown_label_falls_through():
    assert label_error(ValueError("boom")) is ErrorType.UNKNOWN


def test_label_text_best_effort():
    assert label_text("Output data may contain inappropriate content") is ErrorType.CONTENT_FILTER
    assert label_text("账户余额不足，请充值") is ErrorType.QUOTA_EXHAUSTED
    # OpenAI's insufficient_quota code is MaaS throttling → friendly rate-limit copy.
    assert label_text("insufficient_quota: you exceeded your current quota") is ErrorType.RATE_LIMIT
    assert label_text("some random failure") is ErrorType.UNKNOWN


# --------------------------------------------------------------------------- #
# Rate-limit / throttling — RPM / TPM / burst signatures (限流友好文案)
# --------------------------------------------------------------------------- #

# The five provider strings the product flagged as "limit reached, try later".
# All must land on RATE_LIMIT + RETRYABLE whether they arrive as a standard
# RateLimitError, a non-standard BadRequestError, or a bare string.
_RATE_LIMIT_STRINGS = [
    "Requests rate limit exceeded",
    "You exceeded your current requests list",
    "Allocated quota exceeded",
    "You exceeded your current quota",
    "Request rate increased too quickly",
]


@pytest.mark.parametrize("message", _RATE_LIMIT_STRINGS)
def test_rate_limit_strings_label_rate_limit(message):
    # standard 429 RateLimitError
    assert label_error(make_exc(openai.RateLimitError, message=message, status_code=429)) is ErrorType.RATE_LIMIT
    # non-standard: throttling text carried by a BadRequestError / 200 body
    assert label_error(make_exc(openai.BadRequestError, message=message, status_code=400)) is ErrorType.RATE_LIMIT


@pytest.mark.parametrize("message", _RATE_LIMIT_STRINGS)
def test_rate_limit_strings_label_text(message):
    assert label_text(message) is ErrorType.RATE_LIMIT


@pytest.mark.parametrize("message", _RATE_LIMIT_STRINGS)
def test_rate_limit_strings_are_retryable(message):
    # body-embedded throttling (not a RateLimitError) must still retry, not degrade
    assert classify_behavior(make_exc(openai.BadRequestError, message=message, status_code=400)) is Behavior.RETRYABLE


def test_exceeded_current_quota_is_throttling_not_billing():
    """Regression: 'exceeded your current quota' moved out of the quota bucket to
    rate-limit (product decision: TPM throttling, not unrecoverable billing)."""
    exc = make_exc(openai.BadRequestError, message="You exceeded your current quota", status_code=400)
    assert label_error(exc) is ErrorType.RATE_LIMIT
    assert classify_behavior(exc) is Behavior.RETRYABLE


def test_insufficient_quota_is_maas_throttling():
    """Regression (COFCO 图一): the OpenAI ``insufficient_quota`` code + "exceeded
    your current quota" message on HTTP 429 is MaaS TPM/TPS throttling, not billing
    exhaustion → RETRYABLE + friendly RATE_LIMIT copy, never the scary quota card."""
    exc = make_exc(
        openai.RateLimitError,
        message="You exceeded your current quota, please check your plan and billing details.",
        code="insufficient_quota",
        body={"type": "insufficient_quota", "message": "You exceeded your current quota"},
        status_code=429,
    )
    assert classify_behavior(exc) is Behavior.RETRYABLE
    assert label_error(exc) is ErrorType.RATE_LIMIT


def test_genuine_billing_exhaustion_stays_quota():
    """Balance / credit exhaustion must still FAIL_FAST + QUOTA_EXHAUSTED."""
    for msg in ("arrearage", "insufficient balance", "账户余额不足", "您已欠费"):
        exc = make_exc(openai.RateLimitError, message=msg, status_code=429)
        assert classify_behavior(exc) is Behavior.FAIL_FAST, msg
        assert label_error(exc) is ErrorType.QUOTA_EXHAUSTED, msg


def test_billing_beats_rate_limit_when_both_present():
    """Order invariant: a message carrying BOTH a true money signal and a throttle
    word must FAIL_FAST as quota, never retry as a transient rate limit."""
    exc = make_exc(
        openai.RateLimitError,
        message="rate limit hit; also 余额不足 — please top up",
        status_code=429,
    )
    assert classify_behavior(exc) is Behavior.FAIL_FAST
    assert label_error(exc) is ErrorType.QUOTA_EXHAUSTED


# --------------------------------------------------------------------------- #
# unwrap + classify_for_event
# --------------------------------------------------------------------------- #


def test_unwrap_follows_cause_chain():
    inner = make_exc(openai.BadRequestError, code="data_inspection_failed", status_code=400)
    try:
        try:
            raise inner
        except openai.BadRequestError as cause:
            raise RuntimeError("Agent task execution failed") from cause
    except RuntimeError as wrapper:
        assert unwrap(wrapper) is inner


def test_classify_for_event_unwraps_and_labels():
    inner = make_exc(
        openai.BadRequestError,
        message="inappropriate content",
        code="data_inspection_failed",
        status_code=400,
    )
    try:
        try:
            raise inner
        except openai.BadRequestError as cause:
            raise RuntimeError("Agent task execution failed: ...") from cause
    except RuntimeError as wrapper:
        result = classify_for_event(wrapper)
    assert result.error_type == ErrorType.CONTENT_FILTER.value
    assert result.error_code == 11090
    assert "Agent task execution failed" in result.detail


def test_classify_for_event_accepts_bare_string():
    result = classify_for_event("Task execution failed: inappropriate content detected")
    assert result.error_type == ErrorType.CONTENT_FILTER.value
    assert result.error_code == 11090
    assert result.detail.startswith("Task execution failed")


# --------------------------------------------------------------------------- #
# Transient upstream-fetch failures wrapped in a 400
#
# Session 649ba617 (180 POC, 2026-08-09): a deck screenshot handed to the model
# came back as a 400 whose body said the PROVIDER's own fetch of the staged image
# was reset mid-flight — both endpoints inside the vendor's network. Plain 400s
# DEGRADE, and DEGRADABLE on the main graph re-raises, so one transport blip
# killed a 21-minute run with zero retries.
# --------------------------------------------------------------------------- #

_DOWNLOAD_RESET_BODY = {
    "message": (
        '{"error":{"code":"DOWNLOAD_FAILED","message":"failed to download image, err: '
        'Get \\"http://ds-restful-api-bj-prod.oss-cn-beijing.aliyuncs.com/restful/data-uri/null/'
        'd7f119b9/f7f86073?Expires=1786436767\\": read tcp 10.0.2.60:46976->10.86.10.104:6000: '
        'read: connection reset by peer"}}'
    ),
    "type": "UploadFailed",
    "code": "UploadFailed",
}


def test_provider_upstream_reset_is_retryable():
    """The exact production payload."""
    exc = make_exc(
        openai.BadRequestError,
        message=_DOWNLOAD_RESET_BODY["message"],
        code="UploadFailed",
        body=_DOWNLOAD_RESET_BODY,
        status_code=400,
    )
    assert classify_behavior(exc) is Behavior.RETRYABLE


@pytest.mark.parametrize(
    "message",
    [
        "failed to download image, err: read: connection reset by peer",
        "upstream fetch: write: broken pipe",
        "dial tcp 10.0.0.1:6000: i/o timeout",
        "unexpected EOF while reading the staged object",
        "dial tcp 10.0.0.1:6000: connect: connection refused",
        "no route to host",
    ],
)
def test_transport_phrases_are_retryable(message):
    exc = make_exc(openai.BadRequestError, message=message, status_code=400)
    assert classify_behavior(exc) is Behavior.RETRYABLE


@pytest.mark.parametrize(
    "message",
    [
        "failed to download image, err: 404 Not Found",
        "failed to download image: unsupported image format",
        "invalid_request_error: image url is not accessible",
        "malformed request",
    ],
)
def test_permanent_fetch_failures_still_degrade(message):
    """Transport-only on purpose: a 404 / bad URL / bad format will fail every
    retry, so it must keep degrading instead of burning three backoffs."""
    exc = make_exc(openai.BadRequestError, message=message, status_code=400)
    assert classify_behavior(exc) is Behavior.DEGRADABLE


def test_fail_fast_still_wins_over_a_transport_phrase():
    """Ordering guard: the FAIL_FAST branches run first, so an arrears/auth error
    that happens to mention a reset connection is never turned into a retry."""
    arrears = make_exc(
        openai.BadRequestError,
        message="欠费 stopped the request; connection reset by peer",
        status_code=400,
    )
    assert classify_behavior(arrears) is Behavior.FAIL_FAST

    auth = make_exc(
        openai.AuthenticationError,
        message="invalid api key (connection reset by peer)",
        status_code=401,
    )
    assert classify_behavior(auth) is Behavior.FAIL_FAST


def test_content_filter_is_not_hijacked_by_a_transport_phrase():
    """Content moderation must keep degrading — retrying it is pointless."""
    exc = make_exc(
        openai.BadRequestError,
        message="Output data may contain inappropriate content",
        code="data_inspection_failed",
        status_code=400,
    )
    assert classify_behavior(exc) is Behavior.DEGRADABLE


def test_upstream_reset_labels_as_service_unavailable():
    """If retries do run out, the user gets "service busy", not the unknown card."""
    exc = make_exc(
        openai.BadRequestError,
        message=_DOWNLOAD_RESET_BODY["message"],
        body=_DOWNLOAD_RESET_BODY,
        status_code=400,
    )
    assert label_error(exc) is ErrorType.SERVICE_UNAVAILABLE


# ---------------------------------------------------------------------------
# F087: context overflow / context compression failure
# ---------------------------------------------------------------------------

_VLLM_OVERFLOW = (
    "This model's maximum context length is 133120 tokens. However, you requested 0 output tokens and "
    "your prompt contains at least 133121 input tokens"
)


def _overflow_chain():
    """What BishengLLM raises: the recognised overflow, chained to the SDK error."""
    import httpx

    from bisheng.llm.domain.llm.context_overflow import as_context_overflow

    request = httpx.Request("POST", "http://vllm.local/v1/chat/completions")
    original = openai.BadRequestError(
        _VLLM_OVERFLOW, response=httpx.Response(400, request=request), body={"error": {"message": _VLLM_OVERFLOW}}
    )
    overflow = as_context_overflow(original)
    overflow.__cause__ = original
    return overflow


class LinsightContextCompressFailedError(Exception):
    """Stand-in matched by class name, like the real one in common.errcode.linsight."""


def test_context_overflow_is_fail_fast():
    assert classify_behavior(_overflow_chain()) is Behavior.FAIL_FAST


def test_context_overflow_label():
    assert label_error(_overflow_chain()) is ErrorType.CONTEXT_OVERFLOW


def test_unwrap_stops_at_the_recognised_overflow():
    overflow = _overflow_chain()
    try:
        try:
            raise overflow
        except Exception as e:
            raise RuntimeError("Task execution failed") from e
    except RuntimeError as wrapper:
        assert unwrap(wrapper) is overflow


def test_classify_for_event_overflow_code():
    try:
        try:
            raise _overflow_chain()
        except Exception as e:
            raise RuntimeError("Task execution failed") from e
    except RuntimeError as wrapper:
        result = classify_for_event(wrapper)

    assert result.error_type == "context_overflow"
    assert result.error_code == 11075


def test_compress_failed_label_and_code():
    exc = LinsightContextCompressFailedError("summary failed twice")

    assert classify_behavior(exc) is Behavior.FAIL_FAST
    assert label_error(exc) is ErrorType.CONTEXT_COMPRESS_FAILED
    result = classify_for_event(exc)
    assert (result.error_type, result.error_code) == ("context_compress_failed", 11076)


def test_daily_chat_path_sees_context_overflow():
    """chat_service labels with label_error(unwrap(exc)) — the same chain must resolve."""
    try:
        raise _overflow_chain()
    except Exception as exc:
        assert label_error(unwrap(exc)) is ErrorType.CONTEXT_OVERFLOW


def test_other_errors_keep_the_umbrella_code():
    assert classify_for_event(make_exc(openai.BadRequestError, message="bad", status_code=400)).error_code == 11090


# --------------------------------------------------------------------------- #
# Platform credits (client module / DSH) — the user's own monthly allowance
# --------------------------------------------------------------------------- #


def test_platform_credit_rejection_is_its_own_label_and_fails_fast():
    from bisheng.common.errcode.dsh import DshMonthlyTokenLimitExceededError

    exc = DshMonthlyTokenLimitExceededError()
    assert classify_behavior(exc) is Behavior.FAIL_FAST
    assert label_error(exc) is ErrorType.CREDIT_EXHAUSTED


def test_task_mode_wrapper_unwraps_to_credit_exhausted():
    """task_exec raises TaskExecutionError(...) from the rejection; the card must not read 'unknown'."""
    from bisheng.common.errcode.dsh import DshMonthlyTokenLimitExceededError
    from bisheng.dsh.infrastructure.quota_redis import QuotaRejected

    try:
        try:
            # The DSH admission chains the rejection to its internal cause
            # (116 test, 2026-12-08: the card read "unknown" because of it).
            try:
                raise QuotaRejected("quota_exceeded")
            except QuotaRejected as cause:
                raise DshMonthlyTokenLimitExceededError() from cause
        except Exception as e:
            raise RuntimeError("Agent task execution failed: model=deepseek-v4-pro: Monthly token limit reached") from e
    except RuntimeError as wrapper:
        result = classify_for_event(wrapper)

    assert (result.error_type, result.error_code) == ("credit_exhausted", 26121)


# --------------------------------------------------------------------------- #
# Unknown failures are only reported as the LLM umbrella code when they come
# from the model service. 116 test, 2026-11-12: an AttributeError in the quota
# check was shown as "LLM 相关错误" (11090).
# --------------------------------------------------------------------------- #


def test_unknown_platform_exception_gets_task_execution_code():
    try:
        try:
            raise AttributeError("'types.SimpleNamespace' object has no attribute 'sessions'")
        except AttributeError as cause:
            raise RuntimeError("Agent task execution failed") from cause
    except RuntimeError as wrapper:
        result = classify_for_event(wrapper)
    assert result.error_type == ErrorType.UNKNOWN.value
    assert result.error_code == 11091


def test_unknown_model_sdk_exception_keeps_llm_code():
    result = classify_for_event(make_exc(openai.BadRequestError, message="odd provider reply", status_code=400))
    assert result.error_type == ErrorType.UNKNOWN.value
    assert result.error_code == 11090
