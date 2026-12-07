"""覆盖 AC: AC-01, AC-06, AC-07, AC-08, AC-09, AC-10, AC-11, AC-30, AC-31,
AC-32, AC-33, AC-34, AC-35, AC-36, AC-37, AC-38: scoped presentation oracles.
"""

from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from bisheng.common.errcode.telemetry import UsageQueryBudgetExceededError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.domain.schemas.usage_analytics import (
    ACTIVITY_INDEX,
    INTERVAL_INDEX,
    MODEL_CALL_INDEX,
    STAT_ZONE,
    UsageAnalyticsQuery,
    epoch_ms,
)
from bisheng.telemetry_search.domain.services.usage_analytics import UsageAnalyticsService, UsageQueryLimits

START = datetime(2026, 12, 1, tzinfo=STAT_ZONE)
MS = epoch_ms(START)
DIRECTORY = {
    "members": [
        {"user_id": "1", "user_name": "one", "department_ids": ["10", "11"]},
        {"user_id": "2", "user_name": "two", "department_ids": ["11"]},
        {"user_id": "3", "user_name": "zero", "department_ids": ["10"]},
    ],
    "departments": [
        {"department_id": "10", "parent_id": None, "department_name": "parent"},
        {"department_id": "11", "parent_id": "10", "department_name": "child"},
    ],
}


class Repository:
    def __init__(self, facts):
        self.facts = facts

    async def fetch(self, *args, **kwargs):
        return deepcopy(self.facts)


async def directory(_tenant):
    return deepcopy(DIRECTORY)


async def synced(_tenant, _index, start_date, end_date):
    result = {}
    while start_date < end_date:
        day_start = datetime.combine(start_date, datetime.min.time(), STAT_ZONE)
        result[start_date.isoformat()] = {
            "completed_at": MS + 3 * 86_400_000,
            "outcome": "success",
            "range_start": epoch_ms(day_start),
            "range_end": epoch_ms(day_start + timedelta(days=1)),
            "source_partial_reasons": [],
        }
        start_date += timedelta(days=1)
    return result


def service(facts, **changes):
    return UsageAnalyticsService(
        Repository(facts), directory, synced, now=lambda: datetime(2026, 12, 5, tzinfo=UTC), **changes
    )


def query(**changes):
    return UsageAnalyticsQuery(start_at=START, end_at=START + timedelta(days=1), metrics=["tokens"], **changes)


def token(user, amount, *, tenant=6, point=MS + 1000, departments=("10",), request_id=None):
    return {
        "tenant_id": tenant,
        "user_id": str(user),
        "user_name": f"user-{user}",
        "request_id": request_id or f"call-{user}-{point}",
        "event_time_ms": point,
        "model_id": "1",
        "input_tokens": amount,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "usage_source": "PROVIDER",
        "user_department_infos": [{"department_id": one} for one in departments],
    }


def capture(user, departments=("10",), point=MS):
    return {
        "tenant_id": 6,
        "user_id": str(user),
        "record_kind": "capture",
        "event_time_ms": point,
        "user_department_infos": [{"department_id": one} for one in departments],
    }


def span(root, departments):
    return {
        "tenant_id": 6,
        "user_id": "1",
        "root_session_id": root,
        "stat_date": "2026-12-01",
        "active_intervals": [{"start_ms": MS, "end_ms": MS + 600_000}],
        "user_department_infos": [{"department_id": one} for one in departments],
    }


async def test_department_rows_overlap_but_scope_totals_are_reduced_once():
    facts = {
        MODEL_CALL_INDEX: [token(1, 100, departments=("10", "11")), token(2, 200, departments=("11",))],
        ACTIVITY_INDEX: [capture(1, ("10", "11")), capture(2, ("11",)), capture(3)],
        INTERVAL_INDEX: [span("a", ("10",)), span("b", ("11",))],
    }
    request = query(
        group_by="department",
        department_scopes=[{"department_id": 10, "mode": "SUBTREE"}, {"department_id": 11, "mode": "DIRECT"}],
    )
    request.metrics = ["tokens", "absolute_active_seconds", "relative_active_seconds"]
    actual = await service(facts).query(TelemetryReadScope(6), request)
    assert actual["totals"]["tokens"]["value"] == 300
    assert actual["totals"]["absolute_active_seconds"]["value"] == 1200
    assert actual["totals"]["relative_active_seconds"]["value"] == 600
    assert [row["metrics"]["tokens"]["value"] for row in actual["groups"]] == [300, 300]
    assert actual["groups_overlap"] is True


async def test_global_sort_page_and_peak_include_rows_beyond_the_page():
    facts = {MODEL_CALL_INDEX: [token(1, 10), token(2, 30)]}
    request = query(
        group_by="member", include_zero_members=True, sort={"metric": "tokens", "direction": "desc"}, limit=1
    )
    instance = service(facts)
    first = await instance.query(TelemetryReadScope(6), request)
    second = await instance.query(TelemetryReadScope(6), request.model_copy(update={"offset": 1}))
    assert first["groups"][0]["group_id"] == "2"
    assert second["groups"][0]["group_id"] == "1"
    assert first["total_groups"] == second["total_groups"] == 3
    assert first["totals"]["tokens"]["value"] == second["totals"]["tokens"]["value"] == 40
    assert first["peak"]["tokens"]["value"] == second["peak"]["tokens"]["value"] == 30


async def test_peak_carries_unknown_empty_dates_without_using_scope_sum_as_row_peak():
    async def missing_last_day(tenant, index, start, end):
        values = await synced(tenant, index, start, end)
        values["2026-12-02"] = None
        return values

    instance = UsageAnalyticsService(
        Repository({MODEL_CALL_INDEX: [token(1, 10), token(2, 30)]}),
        directory,
        missing_last_day,
        now=lambda: datetime(2026, 12, 5, tzinfo=UTC),
    )
    request = query(group_by="member").model_copy(update={"end_at": START + timedelta(days=2)})
    actual = await instance.query(TelemetryReadScope(6), request)
    assert actual["peak"]["tokens"]["value"] == 30
    assert actual["peak"]["tokens"]["availability"] == "partial"
    assert "incomplete_peak_scope" in actual["peak"]["tokens"]["reasons"]
    assert actual["freshness"]["data_through"] is None


async def test_sync_metadata_without_completion_timestamp_cannot_claim_data_through():
    async def missing_completion(tenant, index, start, end):
        values = await synced(tenant, index, start, end)
        for value in values.values():
            value.pop("completed_at")
        return values

    instance = UsageAnalyticsService(
        Repository({MODEL_CALL_INDEX: []}),
        directory,
        missing_completion,
        now=lambda: datetime(2026, 12, 5, tzinfo=UTC),
    )
    actual = await instance.query(TelemetryReadScope(6), query())
    assert actual["totals"]["tokens"]["value"] is None
    assert actual["freshness"]["last_sync_at"] is None
    assert actual["freshness"]["data_through"] is None


async def test_legacy_tenant_rules_do_not_use_the_current_directory_as_fact_allowlist():
    facts = {
        MODEL_CALL_INDEX: [
            token("old", 7, tenant=None),
            token("moved", 8, tenant=1),
            token(2, 90, tenant=6),
            token(3, 50, tenant=0),
        ]
    }
    root = await service(facts).query(TelemetryReadScope(1), query(group_by="member"))
    child = await service(facts).query(TelemetryReadScope(6), query(group_by="member"))
    assert root["totals"]["tokens"]["value"] == 15
    assert {row["group_id"] for row in root["groups"]} == {"old", "moved"}
    assert child["totals"]["tokens"]["value"] == 90


async def test_missing_capture_is_unavailable_in_zero_rows_and_partial_in_scope_total():
    request = query(group_by="member", include_zero_members=True)
    request.metrics = ["relative_active_seconds"]
    actual = await service({ACTIVITY_INDEX: [capture(1)], INTERVAL_INDEX: [span("a", ("10",))]}).query(
        TelemetryReadScope(6), request
    )
    values = {row["group_id"]: row["metrics"]["relative_active_seconds"] for row in actual["groups"]}
    assert values["1"]["value"] == 600
    assert values["2"]["value"] is None
    assert actual["totals"]["relative_active_seconds"]["value"] == 600
    assert actual["totals"]["relative_active_seconds"]["availability"] == "partial"


async def test_previous_unknown_is_not_zero_and_zero_does_not_give_infinity():
    async def missing_previous(tenant, index, start, end):
        values = await synced(tenant, index, start, end)
        return {key: None if key < "2026-12-01" else value for key, value in values.items()}

    instance = service({MODEL_CALL_INDEX: [token(1, 5)]})
    instance.sync_results_loader = missing_previous
    unknown = await instance.query(TelemetryReadScope(6), query(include_previous=True))
    assert unknown["previous"]["totals"]["tokens"]["value"] is None
    assert unknown["previous"]["changes"]["tokens"]["rate"] is None
    instance.sync_results_loader = synced
    zero = await instance.query(TelemetryReadScope(6), query(include_previous=True))
    assert zero["previous"]["totals"]["tokens"]["value"] == 0
    assert zero["previous"]["changes"]["tokens"]["rate"] is None
    assert "previous_zero" in zero["previous"]["changes"]["tokens"]["reasons"]


async def test_independent_panel_requests_and_budget_guard():
    facts = {MODEL_CALL_INDEX: [token(1, 5), token(1, 7, point=MS + 86_400_000 + 1000)]}
    instance = service(facts)
    one = await instance.query(TelemetryReadScope(6), query())
    two = await instance.query(
        TelemetryReadScope(6),
        query().model_copy(update={"start_at": START + timedelta(days=1), "end_at": START + timedelta(days=2)}),
    )
    assert one["totals"]["tokens"]["value"] == 5
    assert two["totals"]["tokens"]["value"] == 7
    with pytest.raises(UsageQueryBudgetExceededError):
        await service(facts, limits=UsageQueryLimits(max_groups=2)).query(
            TelemetryReadScope(6), query(group_by="member", include_zero_members=True)
        )


async def test_current_roster_denominator_is_frozen_for_both_periods():
    facts = {MODEL_CALL_INDEX: [token(1, 12), token(9, 18), token(1, 12, point=MS - 86_400_000 + 1000)]}
    request = query(
        group_by="department",
        per_capita=True,
        include_previous=True,
        department_scopes=[{"department_id": 10, "mode": "SUBTREE"}],
    )
    actual = await service(facts).query(TelemetryReadScope(6), request)
    assert actual["per_capita"]["groups"]["10:SUBTREE"]["tokens"]["value"] == 10
    assert actual["previous"]["per_capita"]["groups"]["10:SUBTREE"]["tokens"]["value"] == 4
    assert actual["per_capita"]["denominator_policy"] == "current_directory_all"


async def test_direct_historical_department_is_filterable_without_a_current_roster():
    facts = {MODEL_CALL_INDEX: [token(9, 7, departments=("999",))]}
    request = query(
        group_by="department", per_capita=True, department_scopes=[{"department_id": 999, "mode": "DIRECT"}]
    )
    actual = await service(facts).query(TelemetryReadScope(6), request)
    assert actual["totals"]["tokens"]["value"] == 7
    assert actual["groups"][0]["historical"] is True
    assert actual["per_capita"]["groups"]["999:DIRECT"]["tokens"]["value"] is None


async def test_before_epoch_queries_remain_unavailable_without_interval_errors():
    request = UsageAnalyticsQuery(
        start_at="1969-12-30T00:00:00Z", end_at="1969-12-31T00:00:00Z", metrics=["relative_active_seconds"]
    )
    actual = await service({}).query(TelemetryReadScope(6), request)
    assert actual["totals"]["relative_active_seconds"]["value"] is None


async def test_empty_source_with_unknown_started_calls_is_unavailable():
    async def incomplete(tenant, index, start, end):
        values = await synced(tenant, index, start, end)
        for value in values.values():
            value["source_partial_reasons"] = ["missing_started_at"]
        return values

    instance = service({})
    instance.sync_results_loader = incomplete
    actual = await instance.query(TelemetryReadScope(6), query())
    assert actual["totals"]["tokens"]["value"] is None
    assert actual["token_breakdown"]["input_tokens"]["value"] is None


async def test_a_deleted_source_index_cannot_reuse_old_sync_success_as_zero():
    from bisheng.telemetry_search.domain.repositories.usage_analytics import UsageFactBatch

    class MissingRepository:
        async def fetch(self, *args, **kwargs):
            return UsageFactBatch({MODEL_CALL_INDEX: []}, missing_sources=[MODEL_CALL_INDEX])

    instance = service({})
    instance.repository = MissingRepository()
    actual = await instance.query(TelemetryReadScope(6), query())
    assert actual["totals"]["tokens"]["value"] is None
    assert "source_index_missing" in actual["totals"]["tokens"]["reasons"]
    assert actual["freshness"]["data_through"] is None


async def test_half_open_cross_midnight_buckets_reconcile():
    start = datetime(2026, 11, 30, 23, 55, tzinfo=STAT_ZONE)
    end = start + timedelta(minutes=10)
    facts = {
        ACTIVITY_INDEX: [capture(1, point=epoch_ms(start))],
        INTERVAL_INDEX: [
            {
                "tenant_id": 6,
                "user_id": "1",
                "root_session_id": "a",
                "active_intervals": [{"start_ms": epoch_ms(start), "end_ms": epoch_ms(end)}],
            }
        ],
    }
    request = UsageAnalyticsQuery(
        start_at=start, end_at=end, metrics=["relative_active_seconds"], granularity="hour", user_ids=[1]
    )
    actual = await service(facts).query(TelemetryReadScope(6), request)
    assert [item["metrics"]["relative_active_seconds"]["value"] for item in actual["buckets"]] == [300, 300]
    assert actual["totals"]["relative_active_seconds"]["value"] == 600


async def test_model_filter_does_not_filter_other_metrics():
    first = token(1, 5)
    second = dict(token(1, 90, request_id="second"), model_id="2")
    submission = dict(capture(1), record_kind="submission", submission_id="s1")
    request = UsageAnalyticsQuery(
        start_at=START,
        end_at=START + timedelta(days=1),
        metrics=["tokens", "active_submissions", "relative_active_seconds"],
        token_model_ids=[1],
        user_ids=[1],
    )
    actual = await service(
        {
            MODEL_CALL_INDEX: [first, second],
            ACTIVITY_INDEX: [capture(1), submission],
            INTERVAL_INDEX: [span("a", ("10",))],
        }
    ).query(TelemetryReadScope(6), request)
    assert actual["totals"]["tokens"]["value"] == 5
    assert actual["totals"]["active_submissions"]["value"] == 1
    assert actual["totals"]["relative_active_seconds"]["value"] == 600


@pytest.mark.parametrize(
    "changes",
    [
        {"start_at": "2026-12-01T00:00:00"},
        {"end_at": START},
        {"group_by": "model", "metrics": ["relative_active_seconds"]},
        {"per_capita": True},
        {"tenant_id": 1},
        {"limit": 501},
        {"start_at": "0001-01-01T00:00:00+08:00", "end_at": "0001-01-02T00:00:00+08:00"},
        {"start_at": "9999-12-31T00:00:00+08:00", "end_at": "9999-12-31T01:00:00+08:00"},
        {
            "start_at": "0001-01-02T00:00:00Z",
            "end_at": "0001-01-03T00:00:00Z",
            "include_previous": True,
        },
        {"start_at": "9999-12-30T23:00:00Z", "end_at": "9999-12-31T01:00:00Z"},
    ],
)
def test_query_rejects_undefined_combinations(changes):
    values = {"start_at": START, "end_at": START + timedelta(days=1), "metrics": ["tokens"], **changes}
    with pytest.raises(ValidationError):
        UsageAnalyticsQuery(**values)


@pytest.mark.parametrize("outcome", ["missing", "failed", "success"])
@pytest.mark.parametrize("amount", [0, 7])
@pytest.mark.parametrize("group_by", ["none", "member"])
async def test_empty_token_range_needs_every_day_complete(outcome, amount, group_by):
    """AC-03/19/35/36: known empty days cannot prove another day's zero."""

    async def mixed_days(tenant, index, start, end):
        values = await synced(tenant, index, start, end)
        for day in sorted(values)[1::2]:
            if outcome == "missing":
                del values[day]
            elif outcome == "failed":
                values[day]["outcome"] = "failed"
        return values

    facts = {MODEL_CALL_INDEX: [token(1, amount), token(1, amount, point=MS - 2 * 86_400_000)]} if amount else {}
    instance = service(facts)
    instance.sync_results_loader = mixed_days
    request = UsageAnalyticsQuery(
        start_at=START,
        end_at=START + timedelta(days=2),
        metrics=["tokens"],
        group_by=group_by,
        include_zero_members=True,
        include_previous=True,
    )
    actual = await instance.query(TelemetryReadScope(6), request)
    expected = amount if amount or outcome == "success" else None
    for period in [actual, actual["previous"]]:
        value = period["totals"]["tokens"]
        assert value["value"] == expected
        assert value["availability"] == ("complete" if outcome == "success" else "partial" if amount else "unavailable")
        assert period["buckets"][0]["metrics"]["tokens"]["value"] == amount
        assert period["buckets"][1]["metrics"]["tokens"]["value"] == (0 if outcome == "success" else None)
        if group_by == "member":
            assert period["row_totals"]["1"]["tokens"]["value"] == expected


def metric_cells(value):
    if isinstance(value, dict):
        if {"value", "unit", "availability"} <= value.keys():
            return 1
        return sum(metric_cells(item) for item in value.values())
    if isinstance(value, list):
        return sum(metric_cells(item) for item in value)
    return 0


@pytest.mark.parametrize("per_capita", [False, True])
@pytest.mark.parametrize("include_previous", [False, True])
@pytest.mark.parametrize(
    "metrics", [["tokens"], ["tokens", "active_submissions", "absolute_active_seconds", "relative_active_seconds"]]
)
async def test_response_budget_counts_unpaged_and_paged_metric_maps(per_capita, include_previous, metrics):
    """AC-34/35/38: measure the actual payload, including repeated/full-scope maps."""
    second = {**token(2, 9), "model_id": "2"}
    facts = {MODEL_CALL_INDEX: [token(1, 7), second]}
    request = UsageAnalyticsQuery(
        start_at=START,
        end_at=START + timedelta(days=1),
        metrics=metrics,
        group_by="department" if per_capita else "member",
        per_capita=per_capita,
        include_zero_members=True,
        include_previous=include_previous,
        limit=1,
    )
    expected = await service(facts).query(TelemetryReadScope(6), request)
    count = metric_cells(expected)
    assert len(expected["groups"]) == 1 and len(expected["row_totals"]) > 1
    if per_capita:
        assert len(expected["per_capita"]["groups"]) > 1
    with pytest.raises(UsageQueryBudgetExceededError, match="response cell"):
        await service(facts, limits=UsageQueryLimits(max_output_cells=count - 1)).query(TelemetryReadScope(6), request)
    actual = await service(facts, limits=UsageQueryLimits(max_output_cells=count)).query(TelemetryReadScope(6), request)
    assert actual == expected
