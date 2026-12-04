"""Scoped T+1 usage analysis with exact metrics and full-scope presentation."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from loguru import logger
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from bisheng.common.errcode.telemetry import (
    UsageDependencyUnavailableError,
    UsageInvalidQueryError,
    UsageQueryBudgetExceededError,
    UsageScopeDeniedError,
)
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.domain.repositories.usage_analytics import required_indices
from bisheng.telemetry_search.domain.schemas.usage_analytics import (
    ACTIVITY_INDEX,
    DAY_MS,
    INTERVAL_INDEX,
    MODEL_CALL_INDEX,
    STAT_ZONE,
    MetricValue,
    UsageAnalyticsQuery,
    epoch_ms,
    timestamp_text,
)
from bisheng.telemetry_search.domain.services.usage_metrics import model_name_for, reduce_usage


@dataclass(frozen=True)
class UsageQueryLimits:
    max_documents: int = 1_000_000
    max_intervals: int = 1_000_000
    max_groups: int = 50_000
    max_cells: int = 1_000_000
    max_output_cells: int = 200_000


@dataclass
class _Group:
    group_id: str
    name: str
    members: set[str] = field(default_factory=set)
    departments: set[str] | None = None
    extra: dict = field(default_factory=dict)
    roster: set[str] = field(default_factory=set)


def _dump(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {key: _dump(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_dump(item) for item in value]
    return value


def _departments(row: dict) -> set[str]:
    return {
        str(item["department_id"])
        for item in row.get("user_department_infos") or []
        if item.get("department_id") is not None
    }


def _day_bounds(day: date) -> tuple[int, int]:
    return epoch_ms(datetime.combine(day, time(), STAT_ZONE)), epoch_ms(
        datetime.combine(day + timedelta(days=1), time(), STAT_ZONE)
    )


def _days(start: int, end: int) -> list[tuple[date, int, int]]:
    current = datetime.fromtimestamp(start / 1000, UTC).astimezone(STAT_ZONE).date()
    result = []
    while True:
        a, b = _day_bounds(current)
        if a >= end:
            return result
        result.append((current, max(start, a), min(end, b)))
        current += timedelta(days=1)


def _buckets(start: int, end: int, granularity: str) -> list[dict]:
    current = datetime.fromtimestamp(start / 1000, UTC).astimezone(STAT_ZONE)
    current = current.replace(minute=0, second=0, microsecond=0)
    if granularity == "day":
        current = current.replace(hour=0)
    step = timedelta(days=1) if granularity == "day" else timedelta(hours=1)
    result = []
    while epoch_ms(current) < end:
        following = current + step
        result.append(
            {
                "start_ms": max(start, epoch_ms(current)),
                "end_ms": min(end, epoch_ms(following)),
                "label": current.isoformat(),
            }
        )
        current = following
    return result


def _date_of(point: int) -> date:
    return datetime.fromtimestamp(point / 1000, UTC).astimezone(STAT_ZONE).date()


def _within(row: dict, index: str, start: int, end: int) -> bool:
    if index == INTERVAL_INDEX:
        day = row.get("stat_date")
        if isinstance(day, str):
            return _date_of(start).isoformat() <= day <= _date_of(end - 1).isoformat()
        return any(
            type(span.get("start_ms")) is int
            and type(span.get("end_ms")) is int
            and span["start_ms"] < end
            and span["end_ms"] > start
            for span in row.get("active_intervals") or []
        )
    point = row.get("event_time_ms")
    if type(point) is not int:
        return False
    if index == ACTIVITY_INDEX and row.get("record_kind") == "capture":
        return _date_of(start) <= _date_of(point) <= _date_of(end - 1)
    return start <= point < end


def _empty_facts() -> dict[str, list[dict]]:
    return {MODEL_CALL_INDEX: [], ACTIVITY_INDEX: [], INTERVAL_INDEX: []}


class UsageAnalyticsService:
    def __init__(
        self,
        repository,
        directory_loader,
        sync_results_loader,
        *,
        support_from: date | None = None,
        now: Callable[[], datetime] | None = None,
        limits: UsageQueryLimits | None = None,
    ):
        self.repository = repository
        self.directory_loader = directory_loader
        self.sync_results_loader = sync_results_loader
        self.support_from = support_from
        self.now = now or (lambda: datetime.now(UTC))
        self.limits = limits or UsageQueryLimits()

    async def query(self, scope: TelemetryReadScope, query: UsageAnalyticsQuery) -> dict:
        if not isinstance(scope, TelemetryReadScope):
            raise UsageScopeDeniedError()
        query = UsageAnalyticsQuery.model_validate(query.model_dump())
        maximum = 7 if query.granularity == "hour" else 366
        if query.end_ms - query.start_ms > maximum * DAY_MS:
            raise UsageQueryBudgetExceededError(f"{query.granularity} queries support at most {maximum} days.")
        directory = await self._directory(scope)
        members, departments = self._directory_maps(directory)
        selected_departments = self._selected_departments(query, departments)
        start, end = query.start_ms, query.end_ms
        previous_start = start - (end - start) if query.include_previous else start
        facts = await self.repository.fetch(scope, query, previous_start, end, department_ids=selected_departments)
        missing_sources = getattr(facts, "missing_sources", frozenset())
        facts = self._filter_facts(facts, scope, query, selected_departments, previous_start, end)
        if sum(len(rows) for rows in facts.values()) > self.limits.max_documents:
            raise UsageQueryBudgetExceededError("Usage query exceeds the fact document budget.")
        if (
            sum(len(row.get("active_intervals") or []) for row in facts.get(INTERVAL_INDEX, []))
            > self.limits.max_intervals
        ):
            raise UsageQueryBudgetExceededError("Usage query exceeds the interval budget.")
        groups, population = self._groups(query, facts, members, departments, selected_departments)
        if len(groups) > self.limits.max_groups:
            raise UsageQueryBudgetExceededError("Usage query exceeds the candidate group budget.")
        needed = required_indices(query.metrics)
        days = _days(previous_start, end)
        summaries = {}
        for index in needed:
            summaries[index] = await self.sync_results_loader(
                scope.tenant_id, index, days[0][0], days[-1][0] + timedelta(days=1)
            )
        source_cache = {"today": self.now().astimezone(STAT_ZONE).date(), "missing_sources": missing_sources}
        current = self._evaluate(query, facts, groups, population, summaries, start, end, source_cache)
        previous = (
            self._evaluate(query, facts, groups, population, summaries, previous_start, start, source_cache)
            if query.include_previous
            else None
        )
        if current["cells"] + (previous["cells"] if previous else 0) > self.limits.max_cells:
            raise UsageQueryBudgetExceededError("Usage query exceeds the populated cell budget.")
        group_ids = sorted(groups)
        if query.sort is not None:
            metric, descending = query.sort.metric, query.sort.direction == "desc"

            def order(group_id):
                value = current["rows"][group_id][metric].value
                return value is None, (-value if descending else value) if value is not None else 0, group_id

            group_ids.sort(key=order)
        page_ids = group_ids[query.offset : query.offset + query.limit]

        def response_cells(evaluation):
            # Count every serialized MetricValue, including repeated/full-scope
            # maps, before expanding the page's dense group/time buckets.
            windows, rows, page = len(evaluation["windows"]), len(evaluation["rows"]), len(page_ids)
            maps = 1 + 2 * windows + page + page * windows + rows * (1 + int(query.per_capita))
            reduced = evaluation["reduced"]
            return (
                len(query.metrics) * maps
                + len(evaluation["peak"])
                + len(reduced.token_breakdown)
                + sum(1 + len(item["token_breakdown"]) for item in reduced.token_models)
            )

        output_cells = response_cells(current) + (response_cells(previous) if previous else 0)
        if output_cells > self.limits.max_output_cells:
            raise UsageQueryBudgetExceededError("Usage query exceeds the response cell budget.")
        result = self._present(current, page_ids, groups, query)
        result.update(
            {
                "scope": {"tenant_id": scope.tenant_id},
                "effective_filters": {
                    "start_at": timestamp_text(start),
                    "end_at": timestamp_text(end),
                    "timezone": "Asia/Shanghai",
                    "granularity": query.granularity,
                    "department_scopes": [one.model_dump() for one in query.department_scopes],
                    "user_ids": query.user_ids,
                    "token_model_ids": query.token_model_ids,
                    "token_model_filter_applies_to": ["tokens"],
                    "token_source": "platform_metered_model_calls",
                    "org_basis": {
                        MODEL_CALL_INDEX: "current_at_sync",
                        ACTIVITY_INDEX: "captured_at_ingest",
                        INTERVAL_INDEX: "captured_at_ingest",
                    },
                },
                "groups_overlap": self._overlap(groups) if query.group_by == "department" else False,
            }
        )
        if previous is not None:
            result["previous"] = self._present(previous, page_ids, groups, query)
            result["previous"]["changes"] = {
                metric: self._change(current["totals"][metric], previous["totals"][metric]) for metric in query.metrics
            }
        return _dump(result)

    async def _directory(self, scope):
        try:
            result = await self.directory_loader(scope.tenant_id)
            if (
                not isinstance(result, Mapping)
                or not isinstance(result.get("members"), list)
                or not isinstance(result.get("departments"), list)
            ):
                raise UsageDependencyUnavailableError("Statistics directory could not be decoded.")
            return result
        except (SQLAlchemyError, OSError, RuntimeError, TimeoutError) as error:
            logger.warning("Statistics directory unavailable ({})", type(error).__name__)
            raise UsageDependencyUnavailableError() from None

    @staticmethod
    def _directory_maps(directory):
        members, departments = {}, {}
        for row in directory["members"]:
            if (
                not isinstance(row, dict)
                or row.get("user_id") is None
                or not isinstance(row.get("department_ids"), list)
            ):
                raise UsageDependencyUnavailableError("Statistics directory member is incomplete.")
            user_id = str(row["user_id"])
            existing = members.setdefault(user_id, {"name": row.get("user_name") or user_id, "departments": set()})
            existing["departments"].update(str(value) for value in row["department_ids"])
        for row in directory["departments"]:
            if not isinstance(row, dict) or row.get("department_id") is None:
                raise UsageDependencyUnavailableError("Statistics directory department is incomplete.")
            departments[str(row["department_id"])] = {
                "name": row.get("department_name") or str(row["department_id"]),
                "parent": str(row["parent_id"]) if row.get("parent_id") is not None else None,
            }
        return members, departments

    @staticmethod
    def _expand(department_id: str, mode: str, departments: dict) -> set[str]:
        if mode == "DIRECT":
            return {department_id}
        if department_id not in departments:
            raise UsageInvalidQueryError("Subtree selection requires a current directory department.")
        children = defaultdict(list)
        for identifier, row in departments.items():
            children[row["parent"]].append(identifier)
        result, pending = set(), [department_id]
        while pending:
            identifier = pending.pop()
            if identifier in result:
                raise UsageDependencyUnavailableError("Statistics directory contains a department cycle.")
            result.add(identifier)
            pending.extend(children[identifier])
        return result

    def _selected_departments(self, query, departments):
        if not query.department_scopes:
            return None
        result = set()
        for one in query.department_scopes:
            result.update(self._expand(str(one.department_id), one.mode, departments))
        return result

    @staticmethod
    def _filter_facts(facts, scope, query, selected_departments, start, end):
        result = _empty_facts()
        users = {str(value) for value in query.user_ids}
        models = {str(value) for value in query.token_model_ids}
        for index in required_indices(query.metrics):
            for row in facts.get(index, []):
                tenant = row.get("tenant_id")
                belongs = (
                    scope.tenant_id == 1
                    if tenant is None
                    else type(tenant) in {str, int} and str(tenant) == str(scope.tenant_id)
                )
                if not belongs or (users and str(row.get("user_id")) not in users):
                    continue
                if selected_departments is not None and not (_departments(row) & selected_departments):
                    continue
                if index == MODEL_CALL_INDEX and models and str(row.get("model_id")) not in models:
                    continue
                if _within(row, index, start, end):
                    result[index].append(row)
        return result

    def _groups(self, query, facts, members, departments, selected_departments):
        users = {str(value) for value in query.user_ids}
        population = {
            identifier
            for identifier, row in members.items()
            if (not users or identifier in users)
            and (selected_departments is None or row["departments"] & selected_departments)
        }
        if query.group_by == "none":
            return {}, population
        groups = {}
        if query.group_by == "member":
            fact_users = {str(row.get("user_id", "unknown")) for rows in facts.values() for row in rows}
            if len(fact_users | (population if query.include_zero_members else set())) > self.limits.max_groups:
                raise UsageQueryBudgetExceededError("Usage query exceeds the candidate group budget.")
            if query.include_zero_members:
                groups = {
                    identifier: _Group(
                        identifier,
                        members[identifier]["name"],
                        {identifier},
                        extra={"historical": False},
                        roster={identifier},
                    )
                    for identifier in population
                    if identifier in members
                }
            for rows in facts.values():
                for row in rows:
                    identifier = str(row.get("user_id", "unknown"))
                    name = (
                        members[identifier]["name"]
                        if identifier in members
                        else row.get("user_name") or f"historical_user:{identifier}"
                    )
                    groups.setdefault(
                        identifier,
                        _Group(
                            identifier,
                            name,
                            {identifier},
                            extra={"historical": identifier not in members},
                            roster={identifier} if identifier in members else set(),
                        ),
                    )
        elif query.group_by == "model":
            for row in facts.get(MODEL_CALL_INDEX, []):
                identifier = str(row.get("model_id", "unknown"))
                group = groups.setdefault(identifier, _Group(identifier, f"unknown_model:{identifier}"))
                if group.name == f"unknown_model:{identifier}":
                    group.name = model_name_for(identifier, [row])
        else:
            by_department = defaultdict(set)
            for uid, member in members.items():
                if not users or uid in users:
                    for department in member["departments"]:
                        by_department[department].add(uid)
            selections = (
                [(str(item.department_id), item.mode) for item in query.department_scopes]
                if query.department_scopes
                else [(identifier, "DIRECT") for identifier in departments]
            )
            if len(selections) > self.limits.max_groups:
                raise UsageQueryBudgetExceededError("Usage query exceeds the candidate group budget.")
            for identifier, mode in selections:
                descendants = self._expand(identifier, mode, departments)
                group_id = f"{identifier}:{mode}"
                roster = set().union(*(by_department[department] for department in descendants))
                if identifier not in departments:
                    roster = set()
                groups[group_id] = _Group(
                    group_id,
                    departments.get(identifier, {}).get("name", f"historical_department:{identifier}"),
                    set(roster),
                    descendants,
                    {"department_id": identifier, "mode": mode, "historical": identifier not in departments},
                    set(roster),
                )
            if not query.department_scopes:
                for rows in facts.values():
                    for row in rows:
                        for identifier in _departments(row) - departments.keys():
                            groups.setdefault(
                                f"historical:{identifier}:DIRECT",
                                _Group(
                                    f"historical:{identifier}:DIRECT",
                                    f"historical_department:{identifier}",
                                    departments={identifier},
                                    extra={"department_id": identifier, "mode": "DIRECT", "historical": True},
                                ),
                            )
                if any(not _departments(row) for rows in facts.values() for row in rows):
                    groups["unassigned"] = _Group(
                        "unassigned", "unassigned", departments=set(), extra={"historical": True}
                    )
            for group_id, pack in self._assign_groups(facts, groups, query.group_by).items():
                groups[group_id].members.update(
                    str(row.get("user_id", "unknown")) for rows in pack.values() for row in rows
                )
        return groups, population

    @staticmethod
    def _assign_groups(facts, groups, group_by):
        result = {}
        by_department = defaultdict(set)
        if group_by == "department":
            for group_id, group in groups.items():
                for department in group.departments or []:
                    by_department[department].add(group_id)
        for index, rows in facts.items():
            for row in rows:
                if group_by == "member":
                    identifiers = {str(row.get("user_id", "unknown"))}
                elif group_by == "model":
                    identifiers = {str(row.get("model_id", "unknown"))}
                else:
                    tags = _departments(row)
                    identifiers = set().union(*(by_department[tag] for tag in tags)) if tags else {"unassigned"}
                for identifier in identifiers & groups.keys():
                    result.setdefault(identifier, _empty_facts())[index].append(row)
        return result

    @staticmethod
    def _in_group(row, group, group_by):
        if group_by == "member":
            return str(row.get("user_id", "unknown")) == group.group_id
        if group_by == "model":
            return str(row.get("model_id", "unknown")) == group.group_id
        tags = _departments(row)
        return bool(tags & group.departments) if group.departments else not tags

    @staticmethod
    def _overlap(groups):
        seen = set()
        for group in groups.values():
            if seen & group.members:
                return True
            seen.update(group.members)
        return False

    def _source_quality(self, metric, summaries, start, end, today, missing_sources):
        sources = (
            [MODEL_CALL_INDEX]
            if metric == "tokens"
            else [ACTIVITY_INDEX]
            if metric == "active_submissions"
            else [ACTIVITY_INDEX, INTERVAL_INDEX]
        )
        reasons, complete_days = set(), set()
        for day, a, b in _days(start, end):
            complete = True
            if day >= today:
                reasons.add("not_synced")
                complete = False
            if metric != "tokens" and self.support_from is not None and day < self.support_from:
                reasons.add("before_support")
                complete = False
            for index in sources:
                if index in missing_sources:
                    reasons.add("source_index_missing")
                    complete = False
                value = summaries.get(index, {}).get(day.isoformat())
                if not value:
                    reasons.add("sync_status_unknown")
                    complete = False
                    continue
                if value.get("outcome") != "success":
                    reasons.add("sync_failed")
                    complete = False
                if type(value.get("completed_at")) is not int or value["completed_at"] < 0:
                    reasons.add("sync_status_unknown")
                    complete = False
                range_start, range_end = value.get("range_start"), value.get("range_end")
                if type(range_start) is not int or type(range_end) is not int or range_start > a or range_end < b:
                    reasons.add("not_synced")
                    complete = False
                partial = value.get("source_partial_reasons") or []
                if partial:
                    reasons.update(str(reason) for reason in partial)
                    complete = False
            if complete:
                complete_days.add(day.isoformat())
        return reasons, complete_days

    @staticmethod
    def _support(facts, start, end):
        result = {}
        for row in facts.get(ACTIVITY_INDEX, []):
            point = row.get("event_time_ms")
            if type(point) is int:
                key = str(row.get("user_id", "unknown")), _date_of(point).isoformat()
                result[key] = min(point, result.get(key, point))
        for row in facts.get(INTERVAL_INDEX, []):
            for span in row.get("active_intervals") or []:
                a, b = span.get("start_ms"), span.get("end_ms")
                if type(a) is int and type(b) is int and a < b and a < end and b > start:
                    for day, day_start, _ in _days(max(start, a), min(end, b)):
                        key = str(row.get("user_id", "unknown")), day.isoformat()
                        result[key] = min(day_start, result.get(key, day_start))
        return result

    def _quality(self, reduced, population, support, summaries, start, end, source_cache):
        values = {}
        for metric, value in reduced.values.items():
            key = metric, start, end
            if key not in source_cache:
                source_cache[key] = self._source_quality(
                    metric, summaries, start, end, source_cache["today"], source_cache["missing_sources"]
                )
            cached_reasons, complete_days = source_cache[key]
            reasons = set(cached_reasons)
            # A successful empty day cannot establish zero for a different
            # requested day whose source status remains unknown or failed.
            confirmed_zero = bool(complete_days) and not reasons if metric == "tokens" else False
            if metric != "tokens" and not support:
                reasons.add("no_capture_evidence")
            elif metric != "tokens":
                for day, a, b in _days(start, end):
                    for member in population:
                        observed = support.get((member, day.isoformat()))
                        if observed is None:
                            reasons.add("no_capture_evidence")
                        elif observed >= b:
                            reasons.add("before_support")
                        else:
                            if observed > a:
                                reasons.add("before_support")
                            if day.isoformat() in complete_days:
                                confirmed_zero = True
                if not population:
                    reasons.add("no_capture_evidence")
            confirmed = metric in reduced.confirmed or confirmed_zero
            reasons.update(value.reasons)
            scalar = value.value if confirmed else None
            # Reducer-unavailable means all actual rows are unknown. A completed
            # empty day cannot turn unknown actual usage into a confirmed zero.
            if value.value is None:
                scalar = None
            values[metric] = MetricValue(
                value=scalar,
                unit=value.unit,
                availability="unavailable" if scalar is None else "partial" if reasons else "complete",
                reasons=sorted(reasons),
            )
        return values

    def _bucket_packs(self, facts, windows):
        packs = {}
        starts, ends = [row["start_ms"] for row in windows], [row["end_ms"] for row in windows]
        for index, rows in facts.items():
            for row in rows:
                positions = set()
                if index == INTERVAL_INDEX:
                    for span in row.get("active_intervals") or []:
                        a, b = span.get("start_ms"), span.get("end_ms")
                        if type(a) is int and type(b) is int and a < b:
                            positions.update(range(bisect_right(ends, a), bisect_left(starts, b)))
                    if row.get("partial_reasons") and row.get("stat_date"):
                        try:
                            a, b = _day_bounds(date.fromisoformat(row["stat_date"]))
                            positions.update(range(bisect_right(ends, a), bisect_left(starts, b)))
                        except ValueError:
                            raise UsageDependencyUnavailableError("Statistics date could not be decoded.") from None
                else:
                    point = row.get("event_time_ms")
                    if type(point) is int:
                        if index == ACTIVITY_INDEX and row.get("record_kind") == "capture":
                            _, day_end = _day_bounds(_date_of(point))
                            position = bisect_right(ends, max(point, starts[0]))
                            if position < len(windows) and starts[position] < day_end:
                                positions.add(position)
                        else:
                            position = bisect_right(ends, point)
                            if position < len(windows) and starts[position] <= point < ends[position]:
                                positions.add(position)
                for position in positions:
                    if 0 <= position < len(windows):
                        packs.setdefault(position, _empty_facts())[index].append(row)
        return packs

    def _evaluate(self, query, facts, groups, population, summaries, start, end, source_cache):
        window_facts = {
            index: [row for row in rows if _within(row, index, start, end)] for index, rows in facts.items()
        }
        population = population | {
            str(row.get("user_id", "unknown")) for items in window_facts.values() for row in items
        }
        windows = _buckets(start, end, query.granularity)
        support = self._support(window_facts, start, end)
        reduced = reduce_usage(window_facts, query.metrics, start, end)
        totals = self._quality(reduced, population, support, summaries, start, end, source_cache)
        global_packs = self._bucket_packs(window_facts, windows)
        buckets = []
        for position, window in enumerate(windows):
            one = reduce_usage(
                global_packs.get(position, _empty_facts()), query.metrics, window["start_ms"], window["end_ms"]
            )
            values = self._quality(
                one, population, support, summaries, window["start_ms"], window["end_ms"], source_cache
            )
            buckets.append(
                {
                    "start_at": timestamp_text(window["start_ms"]),
                    "end_at": timestamp_text(window["end_ms"]),
                    "label": window["label"],
                    "metrics": values,
                }
            )
        rows, group_facts, group_support, sparse_cells = {}, {}, {}, {}
        peak = {
            metric: {
                "value": None,
                "unit": totals[metric].unit,
                "availability": "unavailable",
                "reasons": [],
                "group_id": None,
                "bucket_start": None,
            }
            for metric in query.metrics
        }
        cell_count = len(global_packs)
        assignments = self._assign_groups(window_facts, groups, query.group_by)
        empty_rows = None
        empty_cells = {}
        for group_id, group in groups.items():
            selected = assignments.get(group_id, _empty_facts())
            group_population = group.roster | {
                str(row.get("user_id", "unknown")) for items in selected.values() for row in items
            }
            evidence = self._support(selected, start, end)
            row_reduced = reduce_usage(selected, query.metrics, start, end)
            if not any(selected.values()):
                if empty_rows is None:
                    empty_rows = self._quality(
                        row_reduced, group_population, evidence, summaries, start, end, source_cache
                    )
                rows[group_id] = empty_rows
            else:
                rows[group_id] = self._quality(
                    row_reduced, group_population, evidence, summaries, start, end, source_cache
                )
            group_facts[group_id], group_support[group_id] = selected, evidence
            packs = self._bucket_packs(selected, windows)
            if not packs:
                packs = {0: _empty_facts()}
            cell_count += len(packs)
            if cell_count > self.limits.max_cells:
                raise UsageQueryBudgetExceededError("Usage query exceeds the populated cell budget.")
            for position, pack in packs.items():
                window = windows[position]
                one = reduce_usage(pack, query.metrics, window["start_ms"], window["end_ms"])
                if not any(selected.values()) and position in empty_cells:
                    values = empty_cells[position]
                else:
                    values = self._quality(
                        one, group_population, evidence, summaries, window["start_ms"], window["end_ms"], source_cache
                    )
                    if not any(selected.values()):
                        empty_cells[position] = values
                sparse_cells[group_id, position] = values
                self._update_peak(peak, values, group_id, timestamp_text(window["start_ms"]))
        for bucket in buckets:
            # Empty fact cells stay sparse, but unknown dates still affect
            # confidence in the full-scope maximum. Scope sums only supply
            # quality here; they cannot replace a member/department cell peak.
            self._update_peak(peak, bucket["metrics"], None, bucket["start_at"], allow_value=not groups)
        return {
            "totals": totals,
            "reduced": reduced,
            "buckets": buckets,
            "rows": rows,
            "group_facts": group_facts,
            "support": group_support,
            "sparse_cells": sparse_cells,
            "windows": windows,
            "peak": peak,
            "cells": cell_count,
            "summaries": summaries,
            "start": start,
            "end": end,
            "population": population,
            "source_cache": source_cache,
        }

    @staticmethod
    def _update_peak(peak, values, group_id, bucket_start, *, allow_value=True):
        for metric, item in values.items():
            reasons = set(peak[metric]["reasons"])
            if item.availability != "complete":
                reasons.update(item.reasons)
                reasons.add("incomplete_peak_scope")
            if (
                allow_value
                and item.value is not None
                and (peak[metric]["value"] is None or item.value > peak[metric]["value"])
            ):
                peak[metric] = {**item.model_dump(), "group_id": group_id, "bucket_start": bucket_start}
            peak[metric]["reasons"] = sorted(reasons)
            peak[metric]["availability"] = (
                "unavailable" if peak[metric]["value"] is None else "partial" if reasons else "complete"
            )

    def _present(self, evaluation, page_ids, groups, query):
        group_rows, group_buckets = [], []
        for group_id in page_ids:
            group = groups[group_id]
            group_rows.append(
                {"group_id": group_id, "name": group.name, **group.extra, "metrics": evaluation["rows"][group_id]}
            )
            packs = self._bucket_packs(evaluation["group_facts"][group_id], evaluation["windows"])
            cells = []
            for position, window in enumerate(evaluation["windows"]):
                values = evaluation["sparse_cells"].get((group_id, position))
                if values is None:
                    reduced = reduce_usage(
                        packs.get(position, _empty_facts()), query.metrics, window["start_ms"], window["end_ms"]
                    )
                    group_population = group.roster | {
                        str(row.get("user_id", "unknown"))
                        for items in evaluation["group_facts"][group_id].values()
                        for row in items
                    }
                    values = self._quality(
                        reduced,
                        group_population,
                        evaluation["support"][group_id],
                        evaluation["summaries"],
                        window["start_ms"],
                        window["end_ms"],
                        evaluation["source_cache"],
                    )
                cells.append(
                    {
                        "start_at": timestamp_text(window["start_ms"]),
                        "end_at": timestamp_text(window["end_ms"]),
                        "metrics": values,
                    }
                )
            group_buckets.append({"group_id": group_id, "buckets": cells})
        base_reasons = set(evaluation["totals"].get("tokens", MetricValue(value=0, unit="tokens")).reasons) - {
            "usage_unknown"
        }
        token_breakdown = {
            key: self._extra_quality(value, base_reasons)
            for key, value in evaluation["reduced"].token_breakdown.items()
        }
        if (
            "tokens" in evaluation["totals"]
            and evaluation["totals"]["tokens"].value is None
            and "tokens" not in evaluation["reduced"].confirmed
        ):
            token_breakdown = {
                key: MetricValue(
                    value=None,
                    unit="tokens",
                    availability="unavailable",
                    reasons=sorted(set(value.reasons) | base_reasons),
                )
                for key, value in token_breakdown.items()
            }
        token_models = []
        for item in evaluation["reduced"].token_models:
            token_models.append(
                {
                    **item,
                    "tokens": self._extra_quality(item["tokens"], base_reasons),
                    "token_breakdown": {
                        key: self._extra_quality(value, base_reasons) for key, value in item["token_breakdown"].items()
                    },
                }
            )
        result = {
            "totals": evaluation["totals"],
            "buckets": evaluation["buckets"],
            "groups": group_rows,
            "group_buckets": group_buckets,
            "total_groups": len(groups),
            "row_totals": evaluation["rows"],
            "column_totals": evaluation["buckets"],
            "peak": evaluation["peak"],
            "token_models": token_models,
            "token_breakdown": token_breakdown,
            "freshness": self._freshness(
                evaluation["summaries"], evaluation["start"], evaluation["end"], evaluation["source_cache"]
            ),
        }
        if query.per_capita:
            per_capita = {}
            for group_id, group in groups.items():
                # Only current directory members form the denominator; fact
                # users added for overlap detection are not an HR roster.
                denominator = len(group.roster)
                per_capita[group_id] = {
                    metric: MetricValue(
                        value=value.value / denominator if denominator and value.value is not None else None,
                        unit=value.unit,
                        availability=value.availability if denominator else "unavailable",
                        reasons=value.reasons if denominator else ["zero_denominator"],
                    )
                    for metric, value in evaluation["rows"][group_id].items()
                }
            result["per_capita"] = {"denominator_policy": "current_directory_all", "groups": per_capita}
        return result

    @staticmethod
    def _extra_quality(value, reasons):
        merged = sorted(set(value.reasons) | set(reasons))
        return MetricValue(
            value=value.value,
            unit=value.unit,
            availability="unavailable" if value.value is None else "partial" if merged else "complete",
            reasons=merged,
        )

    def _freshness(self, summaries, start, end, source_cache):
        sources = {}
        all_stamps, all_ends = [], []
        for index, values in summaries.items():
            entries, stamps, ends = {}, [], []
            complete = index not in source_cache["missing_sources"]
            for day, a, b in _days(start, end):
                value = values.get(day.isoformat())
                entries[day.isoformat()] = value
                if not value or value.get("outcome") != "success" or day >= source_cache["today"]:
                    complete = False
                elif (
                    type(value.get("completed_at")) is not int
                    or value["completed_at"] < 0
                    or type(value.get("range_start")) is not int
                    or type(value.get("range_end")) is not int
                    or value["range_start"] > a
                    or value["range_end"] < b
                ):
                    complete = False
                if value and value.get("outcome") == "success":
                    if type(value.get("completed_at")) is int and value["completed_at"] >= 0:
                        stamps.append(value["completed_at"])
                    if type(value.get("range_end")) is int:
                        ends.append(value["range_end"])
            sources[index] = {
                "days": entries,
                "last_sync_at": timestamp_text(max(stamps)) if stamps else None,
                "data_through": timestamp_text(max(ends)) if ends and complete else None,
                "read_status": "source_index_missing" if index in source_cache["missing_sources"] else "available",
            }
            all_stamps.extend(stamps)
            if ends and complete:
                all_ends.append(max(ends))
        return {
            "support_from": self.support_from.isoformat() if self.support_from else None,
            "sources": sources,
            "last_sync_at": timestamp_text(max(all_stamps)) if all_stamps else None,
            "data_through": timestamp_text(min(all_ends)) if len(all_ends) == len(summaries) and all_ends else None,
        }

    @staticmethod
    def _change(current: MetricValue, previous: MetricValue):
        if current.availability != "complete" or previous.availability != "complete":
            return {"amount": None, "rate": None, "reasons": ["incomplete_period"]}
        amount = current.value - previous.value
        if previous.value == 0:
            return {
                "amount": amount,
                "rate": 0 if current.value == 0 else None,
                "reasons": [] if current.value == 0 else ["previous_zero"],
            }
        return {"amount": amount, "rate": amount / previous.value, "reasons": []}
