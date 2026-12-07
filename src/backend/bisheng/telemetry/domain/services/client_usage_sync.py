"""Ordinary independent T+1 production from existing SQL facts and raw events."""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from itertools import islice
from zoneinfo import ZoneInfo

from loguru import logger

from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.department.application.statistics_directory import statistics_directory_sync
from bisheng.dsh.application.usage_export import count_missing_started_calls, iter_usage_calls
from bisheng.telemetry.domain.mid_table.client_usage import (
    ACTIVE_INTERVAL_INDEX,
    CLIENT_ACTIVITY_INDEX,
    MODEL_CALL_INDEX,
    usage_table,
)
from bisheng.telemetry.domain.repositories.client_usage_raw import ClientUsageRawRepository
from bisheng.telemetry.domain.repositories.sync_results import SyncResultsRepository
from bisheng.telemetry.domain.services.active_intervals import normalize_agent_spans

STAT_ZONE = ZoneInfo("Asia/Shanghai")
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def epoch_ms(value: datetime) -> int:
    value = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    delta = value - EPOCH
    return delta.days * 86_400_000 + delta.seconds * 1000 + delta.microseconds // 1000


def iter_stat_days(start_date: str | None = None, end_date: str | None = None, *, now: datetime | None = None):
    if (start_date is None) != (end_date is None):
        raise ValueError("Both explicit statistic dates are required")
    if start_date is None:
        today = (now or datetime.now(UTC)).astimezone(STAT_ZONE).date()
        start, end = today - timedelta(days=1), today
    else:
        start, end = date.fromisoformat(start_date), date.fromisoformat(end_date)
    if start >= end:
        raise ValueError("Statistic start date must be earlier than end date")
    current = start
    while current < end:
        following = current + timedelta(days=1)
        yield (
            current,
            epoch_ms(datetime.combine(current, time(), STAT_ZONE)),
            epoch_ms(datetime.combine(following, time(), STAT_ZONE)),
        )
        current = following


def _key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _nonnegative(value) -> bool:
    return type(value) is int and value >= 0


def _stamp(value) -> int:
    if type(value) is not int or not 0 <= value < 2**53:
        raise ValueError("Source event timestamp is not a safe integer")
    return value


def _context(row: dict, tenant_id: int, *, basis: str) -> dict:
    if type(row.get("tenant_id")) is not int or row["tenant_id"] != tenant_id or row.get("user_id") is None:
        raise ValueError("Source event identity disagrees with the task scope")
    return {
        "tenant_id": tenant_id,
        "user_id": str(row["user_id"]),
        "user_name": row.get("user_name") or str(row["user_id"]),
        "user_group_infos": row.get("user_group_infos") or [],
        "user_role_infos": row.get("user_role_infos") or [],
        "user_department_infos": row.get("user_department_infos") or [],
        "org_basis": basis,
    }


class ClientUsageSyncService:
    def __init__(
        self,
        *,
        table_factory: Callable | None = None,
        raw=None,
        calls=None,
        missing_started=None,
        directory=None,
        results=None,
        now_ms=None,
    ):
        self.table_factory = table_factory or usage_table
        self.raw = raw if raw is not None else ClientUsageRawRepository()
        self.calls = calls or iter_usage_calls
        self.missing_started = missing_started or count_missing_started_calls
        self.directory = directory or statistics_directory_sync
        self.results = results if results is not None else SyncResultsRepository()
        self.now_ms = now_ms or (lambda: epoch_ms(datetime.now(UTC)))

    def _run(self, index: str, tenant_id: int, start_date, end_date, build: Callable) -> list[dict]:
        TelemetryReadScope(tenant_id)
        periods = list(iter_stat_days(start_date, end_date))
        table = None
        summaries = []
        for day, start_ms, end_ms in periods:
            partial = []
            try:
                if table is None:
                    table = self.table_factory(index)
                records = build(day, start_ms, end_ms, partial)
                count = table.replace_day_sync(tenant_id, day, records)
            except Exception:
                # Report a failed ordinary task and propagate to Celery. A
                # partially indexed day must never become a successful empty day.
                logger.exception("usage middle-table sync failed tenant={} index={} day={}", tenant_id, index, day)
                self.results.record(
                    tenant_id,
                    index,
                    day,
                    completed_at=self.now_ms(),
                    range_start=start_ms,
                    range_end=end_ms,
                    outcome="failed",
                    source_partial_reasons=[*partial, "source_failure"],
                )
                raise
            summary = {
                "tenant_id": tenant_id,
                "index_name": index,
                "stat_date": day.isoformat(),
                "completed_at": self.now_ms(),
                "range_start": start_ms,
                "range_end": end_ms,
                "outcome": "success",
                "source_partial_reasons": sorted(set(partial)),
                "record_count": count,
            }
            recorded = self.results.record(
                tenant_id,
                index,
                day,
                **{
                    key: summary[key]
                    for key in (
                        "completed_at",
                        "range_start",
                        "range_end",
                        "outcome",
                        "source_partial_reasons",
                        "record_count",
                    )
                },
            )
            summaries.append({**summary, "summary_recorded": recorded})
            logger.info(
                "usage middle-table synced tenant={} index={} day={} records={} partial={}",
                tenant_id,
                index,
                day,
                count,
                summary["source_partial_reasons"],
            )
        return summaries

    def sync_model_calls(self, tenant_id: int, start_date=None, end_date=None) -> list[dict]:
        TelemetryReadScope(tenant_id)
        directory = None

        def build(day, start_ms, end_ms, partial):
            nonlocal directory
            if directory is None:
                directory = self.directory(tenant_id)
            members = {str(row["user_id"]): row for row in directory.get("members", [])}
            departments = {
                str(row["department_id"]): row["department_name"] for row in directory.get("departments", [])
            }
            start, end = datetime.fromtimestamp(start_ms // 1000, UTC), datetime.fromtimestamp(end_ms // 1000, UTC)
            if self.missing_started(tenant_id, start, end):
                partial.append("missing_started_at")
            calls = iter(self.calls(tenant_id, start, end))
            while batch := list(islice(calls, 500)):
                names = self.raw.model_names(tenant_id, [row["request_id"] for row in batch])
                for row in batch:
                    row = dict(row)
                    member = members.get(str(row["user_id"]), {})
                    row["user_name"] = member.get("user_name") or str(row["user_id"])
                    row["user_department_infos"] = [
                        {
                            "department_id": identifier,
                            "department_name": departments.get(str(identifier), str(identifier)),
                        }
                        for identifier in member.get("department_ids", [])
                    ]
                    context = _context(row, tenant_id, basis="current_at_sync")
                    at = epoch_ms(row["started_at"])
                    if not start_ms <= at < end_ms:
                        raise ValueError("Usage export escaped its requested day")
                    input_tokens, output_tokens = row.get("input_tokens"), row.get("output_tokens")
                    total, read, write = (
                        row.get("total_tokens"),
                        row.get("cache_read_tokens"),
                        row.get("cache_creation_tokens"),
                    )
                    known = (
                        row.get("usage_source") in {"PROVIDER", "RECONCILED"}
                        and _nonnegative(input_tokens)
                        and _nonnegative(output_tokens)
                        and _nonnegative(total)
                        and total == input_tokens + output_tokens
                    )
                    read_known, write_known = _nonnegative(read), _nonnegative(write)
                    inconsistent = known and (
                        (read is not None and not read_known)
                        or (write is not None and not write_known)
                        or (read_known and read > input_tokens)
                        or (write_known and write > input_tokens)
                        or (read_known and write_known and read + write > input_tokens)
                    )
                    yield {
                        **context,
                        "doc_key": _key(MODEL_CALL_INDEX, tenant_id, row["request_id"]),
                        "request_id": row["request_id"],
                        "model_id": str(row["model_id"]),
                        "model_name": names.get((row["request_id"], str(row["user_id"]), str(row["model_id"])))
                        or f"unknown_model:{row['model_id']}",
                        "status": row.get("status"),
                        "usage_source": row.get("usage_source"),
                        "input_tokens": input_tokens,
                        "output_tokens": output_tokens,
                        "total_tokens": total,
                        "cache_read_tokens": read,
                        "cache_creation_tokens": write,
                        "usage_known": bool(known),
                        "cache_read_known": read_known,
                        "cache_write_known": write_known,
                        "cache_consistency": "invalid"
                        if inconsistent
                        else "valid"
                        if known and read_known and write_known
                        else "unknown",
                        "event_time_ms": at,
                        "timestamp": at // 1000,
                        "stat_date": day.isoformat(),
                        "processed_at_ms": self.now_ms(),
                    }

        return self._run(MODEL_CALL_INDEX, tenant_id, start_date, end_date, build)

    def sync_client_activity(self, tenant_id: int, start_date=None, end_date=None) -> list[dict]:
        def build(day, start_ms, end_ms, partial):
            for row in self.raw.events(tenant_id, ("dsh_user_submission", "dsh_client_capture"), start_ms, end_ms):
                if row.get("schema_version") != 1 or row.get("capture_version") != 1:
                    raise ValueError("Unsupported raw client usage version")
                kind = "submission" if row["event_type"] == "dsh_user_submission" else "capture"
                at = _stamp(row["accepted_at_ms"] if kind == "submission" else row["observed_at_ms"])
                if not start_ms <= at < end_ms:
                    raise ValueError("Raw activity escaped its requested day")
                common = {
                    **_context(row, tenant_id, basis="captured_at_ingest"),
                    "record_kind": kind,
                    "event_time_ms": at,
                    "timestamp": at // 1000,
                    "stat_date": day.isoformat(),
                    "processed_at_ms": self.now_ms(),
                    "capture_version": row["capture_version"],
                }
                if kind == "submission":
                    yield {
                        **common,
                        "doc_key": _key(
                            CLIENT_ACTIVITY_INDEX, tenant_id, str(row["user_id"]), kind, row["submission_id"]
                        ),
                        "submission_id": row["submission_id"],
                        "root_session_id": row.get("root_session_id"),
                        "agent_session_id": row["agent_session_id"],
                        "query_text": row["query_text"],
                        "has_attachment": row["has_attachment"],
                    }
                else:
                    yield {
                        **common,
                        "doc_key": _key(
                            CLIENT_ACTIVITY_INDEX,
                            tenant_id,
                            str(row["user_id"]),
                            kind,
                            row["collector_instance_id"],
                            day.isoformat(),
                        ),
                        "collector_instance_id": row["collector_instance_id"],
                        "runtime": row["runtime"],
                    }

        return self._run(CLIENT_ACTIVITY_INDEX, tenant_id, start_date, end_date, build)

    def sync_active_intervals(self, tenant_id: int, start_date=None, end_date=None) -> list[dict]:
        def build(day, start_ms, end_ms, partial):
            def validated_spans():
                for row in self.raw.events(tenant_id, ("dsh_agent_span",), start_ms, end_ms, spans=True):
                    if row.get("schema_version") != 1 or row.get("capture_version") != 1:
                        raise ValueError("Unsupported raw client span version")
                    _context(row, tenant_id, basis="captured_at_ingest")
                    yield row

            rows = validated_spans()
            for row in normalize_agent_spans(rows, start_ms, end_ms):
                if row["tenant_id"] != tenant_id:
                    raise ValueError("Normalized span escaped its requested tenant")
                yield {
                    **row,
                    "doc_key": _key(
                        ACTIVE_INTERVAL_INDEX,
                        tenant_id,
                        row["user_id"],
                        row["root_session_id"],
                        day.isoformat(),
                        row["org_key"],
                    ),
                    "timestamp": start_ms // 1000,
                    "processed_at_ms": self.now_ms(),
                }

        return self._run(ACTIVE_INTERVAL_INDEX, tenant_id, start_date, end_date, build)
