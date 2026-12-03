"""Synthetic ES facts for submission tests; no application credentials or I/O."""

import hashlib
from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from bisheng.telemetry_search.domain.schemas.usage_analytics import ACTIVITY_INDEX, STAT_ZONE, epoch_ms

START = datetime(2026, 12, 1, tzinfo=STAT_ZONE)
START_MS = epoch_ms(START)


def parameters(**changes):
    return {"start_at": START.isoformat(), "end_at": (START + timedelta(days=1)).isoformat(), "limit": 2, **changes}


def fact(sid="first", *, tenant=6, user=42, offset=1, **changes):
    return {
        "doc_key": hashlib.sha256(f"{tenant}:{user}:{sid}".encode()).hexdigest(),
        "record_kind": "submission",
        "tenant_id": str(tenant) if tenant is not None else None,
        "user_id": str(user),
        "user_name": f"fixture-{user}",
        "event_time_ms": START_MS + offset,
        "stat_date": START.date().isoformat(),
        "processed_at_ms": START_MS + 86400000,
        "submission_id": sid,
        "agent_session_id": "agent",
        "root_session_id": "root",
        "query_text": "  本次正文\n保持原样  ",
        "has_attachment": True,
        "user_department_infos": [{"department_id": 4, "department_name": "fixture-department"}],
        "org_basis": "captured_at_ingest",
        **changes,
    }


def field(document, path):
    value = document
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def matches(document, query):
    if "bool" in query:
        body = query["bool"]
        must = body.get("filter", [])
        deny = body.get("must_not", [])
        should = body.get("should", [])
        return (
            all(matches(document, one) for one in must)
            and not any(matches(document, one) for one in deny)
            and sum(matches(document, one) for one in should) >= body.get("minimum_should_match", 0)
        )
    if "term" in query:
        return all(
            field(document, key) is not None and str(field(document, key)) == str(value)
            for key, value in query["term"].items()
        )
    if "terms" in query:
        return all(
            str(field(document, key)) in [str(value) for value in values] for key, values in query["terms"].items()
        )
    if "exists" in query:
        return field(document, query["exists"]["field"]) is not None
    if "range" in query:
        comparisons = {
            "gte": lambda a, b: a >= b,
            "gt": lambda a, b: a > b,
            "lte": lambda a, b: a <= b,
            "lt": lambda a, b: a < b,
        }
        return all(
            field(document, key) is not None
            and all(comparisons[op](field(document, key), value) for op, value in bounds.items())
            for key, bounds in query["range"].items()
        )
    raise AssertionError(f"Unsupported test query operator: {list(query)}")


class MemoryES:
    def __init__(self, records=()):
        self.records = [deepcopy(record) for record in records]
        self.calls = []
        self.failure = None
        self.indices = SimpleNamespace(
            get_mapping=AsyncMock(
                return_value={ACTIVITY_INDEX: {"mappings": {"properties": {"tenant_id": {"type": "keyword"}}}}}
            )
        )

    async def search(self, *, index, body):
        assert index == ACTIVITY_INDEX
        self.calls.append(deepcopy(body))
        if self.failure is not None:
            return deepcopy(self.failure)
        keys = [next(iter(one)) for one in body["sort"]]
        rows = sorted(
            (row for row in self.records if matches(row, body["query"])),
            key=lambda row: tuple(row[key] for key in keys),
        )
        total = len(rows)
        if body.get("search_after") is not None:
            rows = [row for row in rows if tuple(row[key] for key in keys) > tuple(body["search_after"])]
        selected = rows[: body["size"]]
        projection = body.get("_source")
        return {
            "timed_out": False,
            "_shards": {"failed": 0},
            "hits": {
                "total": {"value": total, "relation": "eq"},
                "hits": [
                    {
                        "_id": row["doc_key"],
                        "sort": [row[key] for key in keys],
                        "_source": {
                            key: deepcopy(value)
                            for key, value in row.items()
                            if not isinstance(projection, list) or key in projection
                        },
                    }
                    for row in selected
                ],
            },
        }


async def successful_sync(tenant, index, start, end):
    assert index == ACTIVITY_INDEX
    result = {}
    day = start
    while day < end:
        at = datetime(day.year, day.month, day.day, tzinfo=STAT_ZONE)
        result[day.isoformat()] = {
            "tenant_id": tenant,
            "index_name": index,
            "stat_date": day.isoformat(),
            "outcome": "success",
            "range_start": epoch_ms(at),
            "range_end": epoch_ms(at + timedelta(days=1)),
            "completed_at": epoch_ms(at + timedelta(days=1, hours=1)),
        }
        day += timedelta(days=1)
    return result
