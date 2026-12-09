"""覆盖 AC: AC-12, AC-13, AC-14, AC-15, AC-16, AC-17, AC-18, AC-19,
AC-20, AC-21, AC-24, AC-25, AC-26, AC-27, AC-28, AC-29: metric oracles.
"""

import pytest

from bisheng.common.errcode.telemetry import UsageQueryBudgetExceededError
from bisheng.telemetry_search.domain.schemas.usage_analytics import ACTIVITY_INDEX, INTERVAL_INDEX, MODEL_CALL_INDEX
from bisheng.telemetry_search.domain.services.usage_metrics import reduce_usage


def call(request_id="r1", **changes):
    return {
        "tenant_id": 6,
        "user_id": "u1",
        "request_id": request_id,
        "event_time_ms": 1000,
        "model_id": "1",
        "usage_source": "PROVIDER",
        "input_tokens": 1000,
        "output_tokens": 200,
        "cache_read_tokens": 600,
        "cache_creation_tokens": 100,
        **changes,
    }


def result(calls=(), activities=(), intervals=(), start=0, end=3_600_000):
    return reduce_usage(
        {MODEL_CALL_INDEX: list(calls), ACTIVITY_INDEX: list(activities), INTERVAL_INDEX: list(intervals)},
        ["tokens", "active_submissions", "absolute_active_seconds", "relative_active_seconds"],
        start,
        end,
    )


def interval(root="a", user="u1", start=0, end=600_000, **changes):
    return {
        "tenant_id": 6,
        "user_id": user,
        "root_session_id": root,
        "active_intervals": [{"start_ms": start, "end_ms": end}],
        **changes,
    }


def test_cache_inclusive_input_and_write_not_double_counted():
    actual = result([call()])
    assert actual.values["tokens"].value == 1200
    assert [actual.token_breakdown[key].value for key in ("input_without_cache_read", "cache_read", "output")] == [
        400,
        600,
        200,
    ]
    assert actual.token_breakdown["cache_creation"].value == 100
    assert actual.token_models[0]["model_name"] == "unknown_model:1"


def test_cache_read_unknown_does_not_destroy_actual_total():
    actual = result([call(cache_read_tokens=None)])
    assert actual.values["tokens"].value == 1200
    assert actual.token_breakdown["input_tokens"].value == 1000
    assert actual.token_breakdown["output_tokens"].value == 200
    assert actual.token_breakdown["input_without_cache_read"].value is None
    assert actual.token_breakdown["output"].availability == "unavailable"


def test_only_cache_write_unknown_keeps_three_parts():
    actual = result([call(cache_creation_tokens=None)])
    assert actual.token_breakdown["input_without_cache_read"].value == 400
    assert actual.token_breakdown["output"].availability == "complete"
    assert actual.token_breakdown["cache_creation"].value is None


def test_write_contradiction_is_independent_of_unknown_cache_read():
    actual = result([call(cache_read_tokens=None, cache_creation_tokens=2000)])
    assert actual.values["tokens"].value == 1200
    assert actual.token_breakdown["cache_creation"].value == 2000
    assert actual.token_breakdown["cache_creation"].availability == "partial"
    assert "cache_inconsistent" in actual.token_breakdown["cache_creation"].reasons


def test_submission_missing_identity_is_unknown_not_an_extra_round():
    missing = {"record_kind": "submission", "user_id": "u1", "event_time_ms": 1000}
    actual = result(activities=[missing])
    assert actual.values["active_submissions"].value is None
    assert actual.values["active_submissions"].availability == "unavailable"


def test_cache_contradiction_is_reported_without_clamping():
    actual = result([call(cache_read_tokens=1200)])
    assert actual.values["tokens"].value == 1200
    assert actual.token_breakdown["input_without_cache_read"].value is None
    assert "cache_inconsistent" in actual.token_breakdown["input_without_cache_read"].reasons


def test_failed_cancelled_actual_and_unknown_rows_are_not_filtered_out():
    actual = result(
        [
            call(status="FAILED"),
            call("r2", status="CANCELLED"),
            call("r3", input_tokens=None, output_tokens=None, usage_source=None),
        ]
    )
    assert actual.values["tokens"].value == 2400
    assert actual.values["tokens"].availability == "partial"
    unknown = result([call(input_tokens=None, output_tokens=None, usage_source=None)])
    assert unknown.values["tokens"].value is None
    assert unknown.values["tokens"].availability == "unavailable"


def test_calls_and_submissions_have_independent_unique_keys():
    row = {"tenant_id": 6, "user_id": "u1", "record_kind": "submission", "submission_id": "s1", "event_time_ms": 1000}
    actual = result([call(), call()], [row, dict(row, root_session_id="fork"), dict(row, record_kind="capture")])
    assert actual.values["tokens"].value == 1200
    assert actual.values["active_submissions"].value == 1


def test_root_then_user_union_and_never_cross_user_union():
    nested = result(intervals=[interval(), interval(start=120_000, end=420_000)])
    assert nested.values["absolute_active_seconds"].value == 600
    assert nested.values["relative_active_seconds"].value == 600
    parallel = result(intervals=[interval(), interval(root="b")])
    assert parallel.values["absolute_active_seconds"].value == 1200
    assert parallel.values["relative_active_seconds"].value == 600
    members = result(intervals=[interval(end=3_600_000), interval(user="u2", end=3_600_000)])
    assert members.values["absolute_active_seconds"].value == members.values["relative_active_seconds"].value == 7200


def test_intersection_does_not_miss_a_span_started_before_query():
    actual = result(intervals=[interval(start=1000, end=601_000)], start=301_000, end=901_000)
    assert actual.values["relative_active_seconds"].value == 300


def test_missing_root_is_excluded_from_both_confirmed_subtotals():
    actual = result(
        intervals=[interval(), interval(root=None, start=600_000, end=1_200_000, partial_reasons=["root_unresolved"])]
    )
    assert actual.values["absolute_active_seconds"].value == 600
    assert actual.values["relative_active_seconds"].value == 600
    assert actual.values["relative_active_seconds"].availability == "partial"
    assert result(intervals=[interval(root=None)]).values["relative_active_seconds"].value is None


def test_invalid_boundaries_and_terminal_edge_do_not_add_fake_time():
    actual = result(
        [call(event_time_ms=2000)],
        activities=[{"record_kind": "submission", "user_id": "u1", "submission_id": "s1", "event_time_ms": 2000}],
        intervals=[interval(start=2000, end=1000)],
        start=0,
        end=2000,
    )
    assert actual.values["tokens"].value == actual.values["active_submissions"].value == 0
    assert actual.values["relative_active_seconds"].value is None


def test_output_integer_precision_is_guarded():
    with pytest.raises(UsageQueryBudgetExceededError):
        result([call(input_tokens=2**53, output_tokens=0)])
