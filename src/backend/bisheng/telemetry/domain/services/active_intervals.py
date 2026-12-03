"""Exact half-open interval arithmetic and ordinary client-span normalization."""

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

Interval = tuple[int, int]
MAX_SAFE_INTEGER = 2**53 - 1
STAT_ZONE = ZoneInfo("Asia/Shanghai")
POSITIVE_TYPES = frozenset({"driver", "model", "tool"})
NEGATIVE_TYPES = frozenset({"wait_user", "retry_backoff"})
KNOWN_REASONS = frozenset(
    {"capture_gap", "missing_start", "missing_end", "root_unresolved", "clock_invalid", "wait_unresolved"}
)


def _boundary(value) -> bool:
    return type(value) is int and 0 <= value <= MAX_SAFE_INTEGER


def _validated(intervals: Iterable[Interval]) -> list[Interval]:
    result = []
    for start, end in intervals:
        if not _boundary(start) or not _boundary(end) or end < start:
            raise ValueError("Intervals require ordered safe integer milliseconds")
        if start != end:
            result.append((start, end))
    return result


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    merged: list[Interval] = []
    for start, end in sorted(_validated(intervals)):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def subtract_intervals(intervals: Iterable[Interval], excluded: Iterable[Interval]) -> list[Interval]:
    result: list[Interval] = []
    cuts = merge_intervals(excluded)
    cursor = 0
    for start, end in merge_intervals(intervals):
        while cursor < len(cuts) and cuts[cursor][1] <= start:
            cursor += 1
        position = start
        index = cursor
        while index < len(cuts) and cuts[index][0] < end:
            a, b = cuts[index]
            if a > position:
                result.append((position, min(a, end)))
            position = max(position, b)
            if position >= end:
                break
            index += 1
        if position < end:
            result.append((position, end))
    return result


def intersect_intervals(intervals: Iterable[Interval], start: int, end: int) -> list[Interval]:
    if any(type(value) is not int or abs(value) > MAX_SAFE_INTEGER for value in (start, end)) or end < start:
        raise ValueError("Intersection requires ordered safe integer milliseconds")
    return [(max(a, start), min(b, end)) for a, b in merge_intervals(intervals) if max(a, start) < min(b, end)]


def duration_ms(intervals: Iterable[Interval]) -> int:
    return sum(end - start for start, end in merge_intervals(intervals))


def organization_key(departments: list[dict], basis: str = "captured_at_ingest") -> str:
    ids = sorted({str(one["department_id"]) for one in departments if one.get("department_id") is not None})
    return hashlib.sha256(json.dumps([basis, ids], separators=(",", ":")).encode()).hexdigest()


def _same_execution(one: dict, other: dict) -> bool:
    if any(str(one.get(field)) != str(other.get(field)) for field in ("tenant_id", "user_id", "agent_session_id")):
        return False
    return one.get("turn") is None or other.get("turn") is None or one["turn"] == other["turn"]


def _reason(span: dict) -> str | None:
    if span.get("boundary_kind") == "gap":
        return span.get("partial_reason") if span.get("partial_reason") in KNOWN_REASONS else "capture_gap"
    start, end = span.get("started_at_ms"), span.get("ended_at_ms")
    if not _boundary(start):
        return "missing_start"
    if not _boundary(end):
        return "missing_end"
    if end < start:
        return "clock_invalid"
    return None


def _affects_day(span: dict, start: int, end: int) -> bool:
    a = span.get("started_at_ms")
    b = span.get("ended_at_ms")
    observed = span.get("observed_at_ms")
    if not _boundary(a):
        a = observed
    if not _boundary(b):
        b = observed
    if not _boundary(a) or not _boundary(b):
        return False
    a, b = min(a, b), max(a, b)
    return start <= a < end if a == b else a < end and b > start


def normalize_agent_spans(spans: Iterable[dict], day_start_ms: int, day_end_ms: int) -> list[dict]:
    """Remove waits by execution identity before retaining positive organization tags.

    Input rows have decoded span fields and trusted ``tenant_id/user_id`` plus
    the captured UserContext fields. Unknown windows are quality metadata only.
    """
    intersect_intervals([], day_start_ms, day_end_ms)
    source = [one for one in spans if _affects_day(one, day_start_ms, day_end_ms)]
    groups: dict[tuple, dict] = {}
    execution_events = defaultdict(list)
    agent_events = defaultdict(list)
    for one in source:
        if one.get("span_type") in NEGATIVE_TYPES or _reason(one):
            agent = tuple(str(one.get(field)) for field in ("tenant_id", "user_id", "agent_session_id"))
            execution_events[(*agent, one.get("turn"))].append(one)
            agent_events[agent].append(one)
    stat_date = datetime.fromtimestamp(day_start_ms // 1000, UTC).astimezone(STAT_ZONE).date().isoformat()

    def group_for(span: dict) -> dict:
        tenant = span.get("tenant_id")
        if type(tenant) is not int or tenant <= 0 or span.get("user_id") is None:
            raise ValueError("Span identity must be verified before normalization")
        departments = span.get("user_department_infos") or []
        org_key = organization_key(departments)
        root = span.get("root_session_id")
        key = (tenant, str(span["user_id"]), root or "", org_key)
        if key not in groups:
            groups[key] = {
                "tenant_id": tenant,
                "user_id": str(span["user_id"]),
                "user_name": span.get("user_name") or str(span["user_id"]),
                "user_group_infos": span.get("user_group_infos") or [],
                "user_role_infos": span.get("user_role_infos") or [],
                "user_department_infos": departments,
                "root_session_id": root,
                "stat_date": stat_date,
                "org_basis": "captured_at_ingest",
                "org_key": org_key,
                "active_intervals": [],
                "partial_reasons": set() if root else {"root_unresolved"},
            }
        return groups[key]

    for span in source:
        reason = _reason(span)
        kind = span.get("span_type")
        if kind in NEGATIVE_TYPES and reason is None:
            continue
        group = group_for(span)
        if reason:
            group["partial_reasons"].add(reason)
            continue
        if kind not in POSITIVE_TYPES:
            group["partial_reasons"].add("unknown_span")
            continue
        if not span.get("root_session_id"):
            group["partial_reasons"].add("root_unresolved")
            continue
        excluded: list[Interval] = []
        agent = tuple(str(span.get(field)) for field in ("tenant_id", "user_id", "agent_session_id"))
        candidates = (
            agent_events[agent]
            if span.get("turn") is None
            else execution_events[(*agent, span["turn"])] + execution_events[(*agent, None)]
        )
        for other in candidates:
            if not _same_execution(span, other):
                continue
            other_reason = _reason(other)
            if other_reason:
                group["partial_reasons"].add(other_reason)
                if other.get("span_type") in NEGATIVE_TYPES:
                    # An unfinished wait cannot establish any later positive
                    # time. Its conservative cut discards uncertainty rather
                    # than asserting a synthetic waiting duration.
                    cut_start = other.get("started_at_ms")
                    if not _boundary(cut_start):
                        cut_start = span["started_at_ms"]
                    call = other.get("related_call_id")
                    if (
                        kind != "tool"
                        or other.get("wait_scope") == "agent"
                        or not call
                        or call == span.get("related_call_id")
                    ):
                        excluded.append((cut_start, max(cut_start, span["ended_at_ms"])))
                continue
            other_kind = other.get("span_type")
            if other_kind == "wait_user":
                call = other.get("related_call_id")
                agent_wait = other.get("wait_scope") == "agent" or not call
                if agent_wait:
                    group["partial_reasons"].add("wait_unresolved")
                if kind != "tool" or agent_wait or call == span.get("related_call_id"):
                    excluded.append((other["started_at_ms"], other["ended_at_ms"]))
            elif other_kind == "retry_backoff" and kind != "tool":
                excluded.append((other["started_at_ms"], other["ended_at_ms"]))
        active = subtract_intervals([(span["started_at_ms"], span["ended_at_ms"])], excluded)
        group["active_intervals"].extend(intersect_intervals(active, day_start_ms, day_end_ms))

    result = []
    for key in sorted(groups):
        group = groups[key]
        group["active_intervals"] = [
            {"start_ms": a, "end_ms": b} for a, b in merge_intervals(group["active_intervals"])
        ]
        group["partial_reasons"] = sorted(group["partial_reasons"])
        result.append(group)
    return result
