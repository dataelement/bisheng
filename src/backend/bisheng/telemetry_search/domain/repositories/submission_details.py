"""Fixed, tenant-scoped ES pages of accepted submissions."""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from elastic_transport import TransportError
from elasticsearch import ApiError
from loguru import logger

from bisheng.common.errcode.telemetry import UsageDependencyUnavailableError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.search.elasticsearch.manager import get_es_connection
from bisheng.telemetry_search.domain.repositories.usage_analytics import ensure_tenant_mapping
from bisheng.telemetry_search.domain.schemas.submission_details import SubmissionDetailsQuery
from bisheng.telemetry_search.domain.schemas.usage_analytics import ACTIVITY_INDEX

SOURCE_FIELDS = [
    "doc_key",
    "record_kind",
    "tenant_id",
    "user_id",
    "user_name",
    "event_time_ms",
    "stat_date",
    "processed_at_ms",
    "submission_id",
    "agent_session_id",
    "root_session_id",
    "query_text",
    "has_attachment",
    "user_department_infos",
    "org_basis",
]
DOC_KEY = re.compile(r"[0-9a-f]{64}\Z")


def canonical_identity(value) -> int:
    if isinstance(value, str):
        if not value.isascii() or not value.isdecimal() or len(value) > 19:
            raise ValueError("Invalid stored identity")
        number = int(value)
        if value != str(number):
            raise ValueError("Non-canonical stored identity")
        value = number
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise ValueError("Invalid stored identity")
    return value


def validate_source(scope: TelemetryReadScope, query: SubmissionDetailsQuery, row: dict) -> list:
    tenant = canonical_identity(1 if row.get("tenant_id") is None else row["tenant_id"])
    user = canonical_identity(row.get("user_id"))
    at, key = row.get("event_time_ms"), row.get("doc_key")
    if (
        tenant != scope.tenant_id
        or row.get("record_kind") != "submission"
        or type(at) is not int
        or not query.start_ms <= at < query.end_ms
        or not isinstance(key, str)
        or DOC_KEY.fullmatch(key) is None
        or (query.user_ids and user not in query.user_ids)
        or (query.submission_id is not None and row.get("submission_id") != query.submission_id)
    ):
        raise ValueError("Submission source disagrees with the scoped query")
    return [at, key]


@dataclass(frozen=True)
class SubmissionFactPage:
    rows: list[dict]
    total: int


class SubmissionDetailsRepository:
    def __init__(self, client=None):
        self.client = client

    async def page(self, scope: TelemetryReadScope, query: SubmissionDetailsQuery, *, after=None) -> SubmissionFactPage:
        conditions = [
            scope.es_filter(),
            {"term": {"record_kind": "submission"}},
            {"range": {"event_time_ms": {"gte": query.start_ms, "lt": query.end_ms}}},
        ]
        if query.user_ids:
            conditions.append({"terms": {"user_id": [str(value) for value in query.user_ids]}})
        if query.submission_id is not None:
            conditions.append({"term": {"submission_id": query.submission_id}})
        body = {
            "size": query.limit + 1,
            "track_total_hits": True,
            "sort": [{"event_time_ms": "asc"}, {"doc_key": "asc"}],
            "query": {"bool": {"filter": conditions}},
            "_source": SOURCE_FIELDS,
        }
        if after is not None:
            body["search_after"] = list(after)
        try:
            client = self.client if self.client is not None else await get_es_connection()
            await ensure_tenant_mapping(client, ACTIVITY_INDEX)
            response = await client.search(index=ACTIVITY_INDEX, body=body)
            response = getattr(response, "body", response)
            if (
                not isinstance(response, Mapping)
                or response.get("timed_out")
                or response.get("_shards", {}).get("failed", 0)
            ):
                raise ValueError("Incomplete submission search")
            facts = response["hits"]
            total = facts["total"]
            hits = facts["hits"]
            if (
                not isinstance(total, Mapping)
                or total.get("relation") != "eq"
                or type(total.get("value")) is not int
                or total["value"] < 0
                or not isinstance(hits, list)
                or len(hits) > query.limit + 1
                or total["value"] < len(hits)
                or (after is None and len(hits) != min(total["value"], query.limit + 1))
            ):
                raise ValueError("Incomplete submission page")
            rows, previous = [], after
            for hit in hits:
                row = hit["_source"]
                if not isinstance(row, dict):
                    raise ValueError("Invalid submission source")
                position = validate_source(scope, query, row)
                if hit.get("sort") != position or (previous is not None and position <= previous):
                    raise ValueError("Invalid submission page position")
                rows.append(row)
                previous = position
            return SubmissionFactPage(rows, total["value"])
        except (
            ApiError,
            TransportError,
            OSError,
            RuntimeError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as error:
            # Neither upstream error messages nor stored text belong in ordinary diagnostics.
            logger.warning("Submission source unavailable ({})", type(error).__name__)
            raise UsageDependencyUnavailableError() from None
