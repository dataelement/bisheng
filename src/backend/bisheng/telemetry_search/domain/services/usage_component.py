"""Static adapter for the three built-in usage datasets, not a formula engine."""

from datetime import UTC, datetime, timedelta

from bisheng.common.errcode.telemetry import QueryVirtualMaxError, UsageInvalidQueryError, UsageQueryBudgetExceededError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.application.usage_analytics import query_usage
from bisheng.telemetry_search.domain.schemas.component import (
    AggregationType,
    ComponentDataConfig,
    DataQueryResult,
    OperatorType,
    TimeRangeMode,
)
from bisheng.telemetry_search.domain.schemas.usage_analytics import (
    ACTIVITY_INDEX,
    INTERVAL_INDEX,
    MODEL_CALL_INDEX,
    STAT_ZONE,
    USAGE_INDICES,
    UsageAnalyticsQuery,
)

DATASET_METRICS = {
    MODEL_CALL_INDEX: {"tokens"},
    ACTIVITY_INDEX: {"active_submissions"},
    INTERVAL_INDEX: {"absolute_active_seconds", "relative_active_seconds"},
}
TIME_FIELDS = {"timestamp", "event_time_ms", "stat_date"}
MEMBER_FIELDS = {"user_id", "user_name"}
DEPARTMENT_FIELDS = {"user_department_infos.department_id", "user_department_infos.department_name"}
MODEL_FIELDS = {"model_id", "model_name"}


def _range(config, time_filters):
    ranges = []
    for value in ([config.time_filter] if config.time_filter is not None else []) + list(time_filters or []):
        if value.mode == TimeRangeMode.DYNAMIC:
            if type(value.recent_days) is not int or value.recent_days <= 0:
                raise UsageInvalidQueryError("A positive recent-day range is required.")
            if value.recent_days > 366:
                raise UsageQueryBudgetExceededError("Usage components support at most 366 days.")
            end = datetime.now(STAT_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
            start = end - timedelta(days=value.recent_days)
        else:
            if value.start_date is None and value.end_date is None:
                continue
            if value.start_date is None or value.end_date is None:
                raise UsageInvalidQueryError("A component time range requires both endpoints.")
            try:
                start = datetime.fromtimestamp(value.start_date, UTC)
                # Old component fixed ranges use inclusive epoch seconds.
                # Convert the entire final second to the new half-open range.
                end = datetime.fromtimestamp(value.end_date + 1, UTC)
            except (ValueError, OverflowError, OSError):
                raise UsageInvalidQueryError("Component time range is outside the supported calendar.") from None
        if start >= end:
            raise UsageInvalidQueryError("Component start must precede its end.")
        ranges.append((start, end))
    if not ranges:
        raise UsageInvalidQueryError("Usage components require a finite time range.")
    start, end = max(value[0] for value in ranges), min(value[1] for value in ranges)
    if start >= end:
        raise UsageInvalidQueryError("Component time ranges do not overlap.")
    return start, end


def _id(value) -> int:
    if type(value) is int and 0 < value <= 2**63 - 1:
        return value
    if isinstance(value, str) and value.isdecimal() and value == str(int(value)) and 0 < int(value) <= 2**63 - 1:
        return int(value)
    raise UsageInvalidQueryError("Usage filters require positive identity IDs.")


def _filters(config):
    if len(config.filters) > 1 and config.filters_logic == "or":
        raise UsageInvalidQueryError("Usage component filters must use intersection semantics.")
    result = {"user_id": None, "department_id": None, "model_id": None}
    fields = {"user_id": "user_id", "user_department_infos.department_id": "department_id", "model_id": "model_id"}
    for item in config.filters:
        field = fields.get(item.field_id)
        if field is None or item.operator not in {OperatorType.EQUAL, OperatorType.IN}:
            raise UsageInvalidQueryError("Only identity equals/in filters are supported for usage components.")
        values = item.value if item.operator == OperatorType.IN else [item.value]
        if not isinstance(values, list) or not values:
            raise UsageInvalidQueryError("Usage identity filters require at least one ID.")
        selected = {_id(value) for value in values}
        result[field] = selected if result[field] is None else result[field] & selected
    if any(value == set() for value in result.values()):
        raise UsageInvalidQueryError("Usage identity filters do not overlap.")
    return {key: sorted(value) if value is not None else [] for key, value in result.items()}


def _dimension(row, field, bucket, granularity):
    if field in TIME_FIELDS:
        moment = datetime.fromisoformat(bucket["start_at"]).astimezone(STAT_ZONE)
        return moment.strftime("%Y-%m-%d %H") if granularity == "hour" else moment.strftime("%Y-%m-%d")
    if field in {"user_name", "model_name", "user_department_infos.department_name"}:
        return row["name"]
    if field == "user_department_infos.department_id":
        return row.get("department_id", row["group_id"])
    return row["group_id"]


async def query_usage_component(
    scope: TelemetryReadScope, dataset_code: str, config: ComponentDataConfig, time_filters=None
) -> DataQueryResult:
    if dataset_code not in USAGE_INDICES:
        raise UsageInvalidQueryError("Unsupported usage dataset.")
    metrics = [item.field_id for item in config.metrics]
    if not metrics or len(set(metrics)) != len(metrics) or not set(metrics) <= DATASET_METRICS[dataset_code]:
        raise UsageInvalidQueryError("Metrics do not belong to the selected usage dataset.")
    if dataset_code == INTERVAL_INDEX and len(metrics) > 1:
        raise QueryVirtualMaxError()
    if any(item.aggregation not in {None, "", AggregationType.SUM} for item in config.metrics):
        raise UsageInvalidQueryError("Usage metrics support sum/display aggregation only.")
    dimensions = list(config.dimensions) + ([config.stack_dimension] if config.stack_dimension else [])
    group_kinds = set()
    time_dimensions = []
    for item in dimensions:
        if item.field_id in TIME_FIELDS:
            time_dimensions.append(item)
        elif item.field_id in MEMBER_FIELDS:
            group_kinds.add("member")
        elif item.field_id in DEPARTMENT_FIELDS:
            group_kinds.add("department")
        elif item.field_id in MODEL_FIELDS:
            group_kinds.add("model")
        else:
            raise UsageInvalidQueryError("Unsupported usage component dimension.")
    if len(group_kinds) > 1 or len(time_dimensions) > 1:
        raise UsageInvalidQueryError("Usage components support one subject and one time dimension.")
    group_by = next(iter(group_kinds), "none")
    if group_by == "model" and dataset_code != MODEL_CALL_INDEX:
        raise UsageInvalidQueryError("Model grouping is available for tokens only.")
    granularity = (time_dimensions[0].time_granularity or "day") if time_dimensions else "day"
    if granularity not in {"day", "hour"}:
        raise UsageInvalidQueryError("Usage components support day/hour buckets only.")
    start, end = _range(config, time_filters)
    filters = _filters(config)
    if filters["model_id"] and dataset_code != MODEL_CALL_INDEX:
        raise UsageInvalidQueryError("Model filters are available for token components only.")
    sorts = [item for item in config.metrics if item.sort in {"asc", "desc"}]
    requested_limit = config.result_limit.get_limit_number() if config.result_limit else 0
    if requested_limit is None:
        requested_limit = 0
    direct_top_groups = (
        bool(group_kinds)
        and not time_dimensions
        and bool(sorts)
        and not any(item.sort for item in dimensions)
        and 0 < requested_limit <= 500
    )
    request = UsageAnalyticsQuery(
        start_at=start,
        end_at=end,
        granularity=granularity,
        metrics=metrics,
        group_by=group_by,
        department_scopes=[{"department_id": value, "mode": "DIRECT"} for value in filters["department_id"]],
        user_ids=filters["user_id"],
        token_model_ids=filters["model_id"],
        sort={"metric": sorts[0].field_id, "direction": sorts[0].sort} if direct_top_groups else None,
        limit=requested_limit if direct_top_groups else 500,
    )
    result = await query_usage(scope, request)
    if result["total_groups"] > 500 and not direct_top_groups:
        raise UsageQueryBudgetExceededError(
            "This component needs all groups; narrow its scope or use the paginated usage API."
        )
    entries = []
    if group_by == "none":
        source = result["buckets"] if time_dimensions else [{"metrics": result["totals"]}]
        for bucket in source:
            entries.append(
                (
                    [_dimension({}, item.field_id, bucket, granularity) for item in dimensions],
                    [bucket["metrics"][metric]["value"] for metric in metrics],
                    [bucket["metrics"][metric] for metric in metrics],
                    ("", bucket.get("start_at", "")),
                )
            )
    else:
        groups = {row["group_id"]: row for row in result["groups"]}
        if time_dimensions:
            source = [(groups[one["group_id"]], bucket) for one in result["group_buckets"] for bucket in one["buckets"]]
        else:
            source = [(row, {"metrics": row["metrics"]}) for row in result["groups"]]
        for row, bucket in source:
            entries.append(
                (
                    [_dimension(row, item.field_id, bucket, granularity) for item in dimensions],
                    [bucket["metrics"][metric]["value"] for metric in metrics],
                    [bucket["metrics"][metric] for metric in metrics],
                    (row["group_id"], bucket.get("start_at", "")),
                )
            )
    entries.sort(key=lambda entry: entry[3])
    fields = {
        item.field_id: (position, item.sort or ("asc" if item.field_id in TIME_FIELDS else None))
        for position, item in enumerate(dimensions)
    }
    fields.update(
        {item.field_id: (len(dimensions) + position, item.sort) for position, item in enumerate(config.metrics)}
    )
    priority = [item.field_id for item in config.field_order] or list(fields)
    for identifier in reversed(priority):
        if identifier not in fields or fields[identifier][1] is None:
            continue
        position, direction = fields[identifier]
        if direction not in {"asc", "desc"}:
            raise UsageInvalidQueryError("Unsupported component sort direction.")

        def getter(entry, position=position):
            return (entry[0] + entry[1])[position]

        known = [entry for entry in entries if getter(entry) is not None]
        missing = [entry for entry in entries if getter(entry) is None]
        known.sort(key=getter, reverse=direction == "desc")
        entries = known + missing
    if requested_limit > 0:
        entries = entries[:requested_limit]
    return DataQueryResult(
        dimensions=[entry[0] for entry in entries] if dimensions else [],
        value=[entry[1] for entry in entries],
        availability={
            "metrics": metrics,
            "rows": [entry[2] for entry in entries],
            "scope_totals": result["totals"],
            "groups_overlap": result.get("groups_overlap", False),
            "peak": result.get("peak", {}),
        },
        freshness=result.get("freshness"),
    )
