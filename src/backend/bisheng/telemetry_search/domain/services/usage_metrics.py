"""Exact reducers shared by fixed analytics and the three static datasets."""

from collections import defaultdict
from dataclasses import dataclass, field

from bisheng.common.errcode.telemetry import UsageQueryBudgetExceededError
from bisheng.telemetry.domain.services.active_intervals import duration_ms, intersect_intervals, merge_intervals
from bisheng.telemetry_search.domain.schemas.usage_analytics import (
    ACTIVITY_INDEX,
    INTERVAL_INDEX,
    MAX_SAFE_INTEGER,
    MODEL_CALL_INDEX,
    MetricValue,
)


def _integer(value) -> bool:
    return type(value) is int and value >= 0


def model_name_for(model_id: str, calls) -> str:
    """A missing label on one call must not hide another call's known label."""
    unknown = f"unknown_model:{model_id}"
    return next((row["model_name"] for row in calls if row.get("model_name") and row["model_name"] != unknown), unknown)


def _safe(value: int) -> int:
    if value > MAX_SAFE_INTEGER:
        raise UsageQueryBudgetExceededError("Usage totals exceed JSON integer precision.")
    return value


def _value(value: int | float | None, unit: str, reasons=(), *, confirmed=True) -> MetricValue:
    reasons = sorted(set(reasons))
    if not confirmed and reasons:
        return MetricValue(value=None, unit=unit, availability="unavailable", reasons=reasons)
    return MetricValue(value=value, unit=unit, availability="partial" if reasons else "complete", reasons=reasons)


@dataclass
class ReducedUsage:
    values: dict[str, MetricValue] = field(default_factory=dict)
    confirmed: set[str] = field(default_factory=set)
    token_breakdown: dict[str, MetricValue] = field(default_factory=dict)
    token_models: list[dict] = field(default_factory=list)


def _token_values(rows: list[dict]) -> tuple[MetricValue, dict[str, MetricValue], bool]:
    input_total = output_total = read_total = write_total = 0
    known = write_known = 0
    unknown = write_unknown = False
    split_reasons = set()
    write_reasons = set()
    for row in rows:
        incoming, outgoing = row.get("input_tokens"), row.get("output_tokens")
        if (
            row.get("usage_source") not in {"PROVIDER", "RECONCILED"}
            or row.get("usage_known") is False
            or not _integer(incoming)
            or not _integer(outgoing)
        ):
            unknown = True
            continue
        known += 1
        input_total += incoming
        output_total += outgoing
        read, write = row.get("cache_read_tokens"), row.get("cache_creation_tokens")
        read_known = _integer(read) and row.get("cache_read_known") is not False
        has_write = _integer(write) and row.get("cache_write_known") is not False
        inconsistent = (
            (read is not None and not _integer(read))
            or (write is not None and not _integer(write))
            or (read_known and read > incoming)
            or (has_write and write > incoming)
            or (read_known and has_write and read + write > incoming)
        )
        if inconsistent:
            split_reasons.add("cache_inconsistent")
            write_reasons.add("cache_inconsistent")
        if not read_known:
            split_reasons.add("cache_read_unknown")
        elif not inconsistent:
            read_total += read
        if has_write:
            write_known += 1
            write_total += write
        else:
            write_unknown = True
    _safe(input_total)
    _safe(output_total)
    total = _safe(input_total + output_total)
    usage_reasons = ["usage_unknown"] if unknown else []
    value = _value(total, "tokens", usage_reasons, confirmed=known > 0)
    actual_input = _value(input_total, "tokens", usage_reasons, confirmed=known > 0)
    actual_output = _value(output_total, "tokens", usage_reasons, confirmed=known > 0)
    split_quality = sorted(set(usage_reasons) | split_reasons)
    split_available = not split_reasons and (known > 0 or not rows)
    split = {
        "input_tokens": actual_input,
        "output_tokens": actual_output,
        "input_without_cache_read": _value(
            input_total - read_total if split_available else None, "tokens", split_quality, confirmed=split_available
        ),
        "cache_read": _value(
            read_total if split_available else None, "tokens", split_quality, confirmed=split_available
        ),
        "output": _value(output_total if split_available else None, "tokens", split_quality, confirmed=split_available),
        "cache_creation": _value(
            _safe(write_total),
            "tokens",
            usage_reasons + sorted(write_reasons) + (["cache_write_unknown"] if write_unknown else []),
            confirmed=write_known > 0 or not rows,
        ),
    }
    # A single unknown read or contradiction makes the complete three-way
    # breakdown unavailable, rather than presenting a subset as the total.
    if split_reasons:
        for key in ("input_without_cache_read", "cache_read", "output"):
            split[key] = MetricValue(value=None, unit="tokens", availability="unavailable", reasons=split_quality)
    return value, split, known > 0


def reduce_usage(facts: dict[str, list[dict]], metrics: list[str], start_ms: int, end_ms: int) -> ReducedUsage:
    """Reduce already scoped facts; every attribution uses a half-open range."""
    result = ReducedUsage()
    if "tokens" in metrics:
        by_call = {}
        for row in facts.get(MODEL_CALL_INDEX, []):
            point = row.get("event_time_ms")
            if _integer(point) and start_ms <= point < end_ms:
                key = (str(row.get("tenant_id", "1")), str(row.get("request_id", row.get("doc_key"))))
                by_call.setdefault(key, row)
        rows = list(by_call.values())
        value, result.token_breakdown, confirmed = _token_values(rows)
        result.values["tokens"] = value
        if confirmed:
            result.confirmed.add("tokens")
        models = defaultdict(list)
        for row in rows:
            models[str(row.get("model_id", "unknown"))].append(row)
        for model_id, calls in sorted(models.items()):
            model_value, breakdown, _ = _token_values(calls)
            name = model_name_for(model_id, calls)
            result.token_models.append(
                {"model_id": model_id, "model_name": name, "tokens": model_value, "token_breakdown": breakdown}
            )

    if "active_submissions" in metrics:
        submissions = set()
        reasons = set()
        for row in facts.get(ACTIVITY_INDEX, []):
            point = row.get("event_time_ms")
            if row.get("record_kind") == "submission" and _integer(point) and start_ms <= point < end_ms:
                if not row.get("submission_id") or row.get("user_id") is None:
                    reasons.add("submission_identity_missing")
                    continue
                submissions.add((str(row.get("tenant_id", "1")), str(row.get("user_id")), row.get("submission_id")))
        result.values["active_submissions"] = _value(
            _safe(len(submissions)), "rounds", reasons, confirmed=bool(submissions)
        )
        if submissions:
            result.confirmed.add("active_submissions")

    duration_metrics = {"absolute_active_seconds", "relative_active_seconds"} & set(metrics)
    if duration_metrics:
        roots = defaultdict(list)
        reasons = set()
        confirmed = False
        for row in facts.get(INTERVAL_INDEX, []):
            reasons.update(row.get("partial_reasons") or [])
            root = row.get("root_session_id")
            if not root or row.get("user_id") is None:
                reasons.add("root_unresolved" if not root else "user_unresolved")
                continue
            valid = []
            for span in row.get("active_intervals") or []:
                start, end = span.get("start_ms"), span.get("end_ms")
                if not _integer(start) or not _integer(end) or end < start:
                    reasons.add("invalid_interval")
                    continue
                valid.extend(intersect_intervals([(start, end)], max(0, start_ms), max(0, end_ms)))
            if valid:
                confirmed = True
                roots[str(row.get("user_id")), str(root)].extend(valid)
        absolute = 0
        users = defaultdict(list)
        for (user_id, _), spans in roots.items():
            merged = merge_intervals(spans)
            absolute += duration_ms(merged)
            users[user_id].extend(merged)
        relative = sum(duration_ms(merge_intervals(spans)) for spans in users.values())
        for metric, count in (("absolute_active_seconds", absolute), ("relative_active_seconds", relative)):
            if metric in duration_metrics:
                result.values[metric] = _value(_safe(count) / 1000, "seconds", reasons, confirmed=confirmed)
                if confirmed:
                    result.confirmed.add(metric)
    return result
