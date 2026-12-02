"""AC-24, AC-25, AC-26, AC-27, AC-28, AC-29, AC-35 interval semantics."""

import random

import pytest

from bisheng.telemetry.domain.services.active_intervals import (
    duration_ms,
    intersect_intervals,
    merge_intervals,
    normalize_agent_spans,
    subtract_intervals,
)


def span(kind="driver", start=0, end=600_000, **changes):
    return {
        "tenant_id": 6,
        "user_id": "42",
        "user_name": "member",
        "root_session_id": "root-a",
        "agent_session_id": "root-a",
        "turn": 1,
        "span_type": kind,
        "started_at_ms": start,
        "ended_at_ms": end,
        "observed_at_ms": end if end is not None else 600_000,
        "boundary_kind": "closed",
        "user_department_infos": [{"department_id": 10, "department_name": "D10"}],
        **changes,
    }


def test_union_subtraction_and_clipping_are_exact():
    assert merge_intervals([(3, 5), (0, 3), (2, 4), (5, 5)]) == [(0, 5)]
    assert subtract_intervals([(0, 600)], [(120, 420)]) == [(0, 120), (420, 600)]
    assert intersect_intervals([(0, 600)], 300, 900) == [(300, 600)]
    assert intersect_intervals([(0, 600)], -1000, 300) == [(0, 300)]
    assert intersect_intervals([(0, 600)], -1000, -1) == []
    assert duration_ms([(0, 600), (120, 420)]) == 600


@pytest.mark.parametrize("interval", [(3, 1), (-1, 3), (True, 3), (1.2, 3)])
def test_primitives_reject_invalid_boundaries(interval):
    with pytest.raises(ValueError):
        merge_intervals([interval])


def test_root_and_subagent_intervals_are_merged():
    rows = normalize_agent_spans([span(), span(start=120_000, end=420_000, agent_session_id="child")], 0, 900_000)
    assert len(rows) == 1
    assert rows[0]["active_intervals"] == [{"start_ms": 0, "end_ms": 600_000}]


def test_two_roots_stay_separate_and_two_users_never_merge():
    rows = normalize_agent_spans(
        [span(), span(root_session_id="root-b", agent_session_id="root-b"), span(user_id="43")], 0, 900_000
    )
    assert len(rows) == 3
    assert sum(duration_ms([(i["start_ms"], i["end_ms"]) for i in r["active_intervals"]]) for r in rows) == 1_800_000


def test_wait_is_removed_before_org_attribution():
    waiting = span(
        "wait_user",
        120_000,
        420_000,
        related_call_id="a",
        wait_scope="call",
        user_department_infos=[{"department_id": 20}],
    )
    rows = normalize_agent_spans([span(), waiting], 0, 900_000)
    assert rows[0]["active_intervals"] == [{"start_ms": 0, "end_ms": 120_000}, {"start_ms": 420_000, "end_ms": 600_000}]
    assert rows[0]["user_department_infos"][0]["department_id"] == 10


def test_parallel_tool_survives_other_tools_human_wait():
    spans = [
        span(),
        span("tool", related_call_id="a"),
        span("tool", 120_000, 420_000, related_call_id="b"),
        span("wait_user", 120_000, 420_000, related_call_id="a", wait_scope="call"),
    ]
    rows = normalize_agent_spans(spans, 0, 900_000)
    assert rows[0]["active_intervals"] == [{"start_ms": 0, "end_ms": 600_000}]


def test_retry_backoff_is_not_active_model_or_driver_time():
    rows = normalize_agent_spans([span(), span("model"), span("retry_backoff", 120_000, 420_000)], 0, 900_000)
    assert duration_ms([(i["start_ms"], i["end_ms"]) for i in rows[0]["active_intervals"]]) == 300_000


def test_unknown_root_and_missing_end_have_no_invented_duration():
    rows = normalize_agent_spans(
        [span(root_session_id=None), span(end=None, boundary_kind="gap", partial_reason="missing_end")], 0, 900_000
    )
    assert all(not r["active_intervals"] for r in rows)
    assert {p for r in rows for p in r["partial_reasons"]} >= {"root_unresolved", "missing_end"}


def test_cross_day_clipping_and_org_keys_remain_separate():
    rows = normalize_agent_spans(
        [span(start=100, end=700), span(start=300, end=800, user_department_infos=[{"department_id": 20}])], 500, 1000
    )
    assert len(rows) == 2
    assert {tuple((i["start_ms"], i["end_ms"]) for i in r["active_intervals"]) for r in rows} == {
        ((500, 700),),
        ((500, 800),),
    }
    assert len({r["org_key"] for r in rows}) == 2


def test_gap_marks_every_intersecting_day_without_running_through_it():
    gap = span(start=100, end=None, boundary_kind="gap", partial_reason="capture_gap", observed_at_ms=900)
    for start, end in [(0, 500), (500, 1000)]:
        rows = normalize_agent_spans([gap], start, end)
        assert rows[0]["active_intervals"] == []
        assert "capture_gap" in rows[0]["partial_reasons"]


def test_unclosed_wait_does_not_reappear_as_confirmed_driver_time():
    wait = span(
        "wait_user",
        120_000,
        None,
        boundary_kind="gap",
        partial_reason="missing_end",
        related_call_id="a",
        wait_scope="call",
    )
    rows = normalize_agent_spans([span(), wait], 0, 900_000)
    confirmed = next(row for row in rows if row["active_intervals"])
    assert confirmed["active_intervals"] == [{"start_ms": 0, "end_ms": 120_000}]
    assert "missing_end" in confirmed["partial_reasons"]


def test_union_duration_is_additive_across_disjoint_time_buckets():
    rng = random.Random(3102)
    for _ in range(200):
        spans = [(rng.randrange(1000), rng.randrange(1000)) for _ in range(20)]
        spans = [(min(a, b), max(a, b)) for a, b in spans]
        assert duration_ms(spans) == duration_ms(intersect_intervals(spans, 0, 500)) + duration_ms(
            intersect_intervals(spans, 500, 1000)
        )
