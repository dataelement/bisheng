"""Elasticsearch reads owned by statistics; no business or billing writes."""

from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta

from elastic_transport import TransportError
from elasticsearch import ApiError, NotFoundError
from loguru import logger

from bisheng.common.errcode.telemetry import (
    UsageDependencyUnavailableError,
    UsageInvalidQueryError,
    UsageQueryBudgetExceededError,
)
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.search.elasticsearch.manager import get_es_connection
from bisheng.telemetry_search.domain.schemas.usage_analytics import (
    ACTIVITY_INDEX,
    INTERVAL_INDEX,
    MODEL_CALL_INDEX,
    STAT_ZONE,
    UsageAnalyticsQuery,
    epoch_ms,
)


async def ensure_tenant_mapping(client, index_name: str, *, _allow_add: bool = True) -> None:
    """Add metadata for legacy indices, and reject an unindexable tenant field.

    This never rewrites documents. Existing untagged documents still match the
    tenant-1 compatibility branch. A mapping with dynamic=false and no tenant
    cannot prove that an existing source value was indexed, so it fails closed.
    """
    if not index_name or any(char in index_name for char in "*,?[]:/\\"):
        raise UsageInvalidQueryError("A concrete registered statistics index is required.")
    try:
        response = await client.indices.get_mapping(index=index_name)
        mappings = getattr(response, "body", response)
        if not isinstance(mappings, Mapping) or not mappings:
            raise UsageDependencyUnavailableError("Statistics tenant mapping could not be verified.")
        missing = False
        for entry in mappings.values():
            schema = entry.get("mappings", {})
            field = schema.get("properties", {}).get("tenant_id")
            if schema.get("enabled") is False:
                raise UsageDependencyUnavailableError("Statistics tenant mapping is not indexed.")
            if field is None:
                if schema.get("dynamic") is False or schema.get("dynamic") == "false":
                    raise UsageDependencyUnavailableError("Statistics tenant mapping is not indexed.")
                missing = True
            elif (
                field.get("type") not in {"keyword", "long", "integer", "short", "byte"}
                or field.get("index") is False
                or field.get("null_value") is not None
            ):
                raise UsageDependencyUnavailableError("Statistics tenant mapping is incompatible.")
        if missing:
            if not _allow_add:
                raise UsageDependencyUnavailableError("Statistics tenant mapping could not be verified.")
            await client.indices.put_mapping(index=index_name, body={"properties": {"tenant_id": {"type": "keyword"}}})
            # Metadata acknowledgement alone is not enough to accept a source
            # whose field has index:false or an incompatible pre-existing type.
            await ensure_tenant_mapping(client, index_name, _allow_add=False)
    except NotFoundError:
        raise
    except (ApiError, TransportError, OSError, RuntimeError) as error:
        logger.warning("Statistics mapping unavailable for {} ({})", index_name, type(error).__name__)
        raise UsageDependencyUnavailableError() from None


def required_indices(metrics: list[str]) -> list[str]:
    indices = []
    if "tokens" in metrics:
        indices.append(MODEL_CALL_INDEX)
    if any(metric != "tokens" for metric in metrics):
        indices.append(ACTIVITY_INDEX)
    if any(metric.endswith("active_seconds") for metric in metrics):
        indices.append(INTERVAL_INDEX)
    return indices


class UsageFactBatch(dict):
    def __init__(self, rows, *, missing_sources=()):
        super().__init__(rows)
        self.missing_sources = frozenset(missing_sources)


class UsageAnalyticsRepository:
    """Read every matching new fact, bounded before appending each page."""

    def __init__(
        self, client=None, *, max_documents: int = 1_000_000, max_intervals: int = 1_000_000, page_size: int = 1000
    ):
        self.client = client
        self.max_documents = max_documents
        self.max_intervals = max_intervals
        self.page_size = page_size

    async def fetch(
        self,
        scope: TelemetryReadScope,
        query: UsageAnalyticsQuery,
        start_ms: int,
        end_ms: int,
        *,
        department_ids: set[str] | None = None,
    ) -> dict[str, list[dict]]:
        client = self.client if self.client is not None else await get_es_connection()
        start_day = datetime.fromtimestamp(start_ms / 1000, UTC).astimezone(STAT_ZONE).date()
        last_day = datetime.fromtimestamp((end_ms - 1) / 1000, UTC).astimezone(STAT_ZONE).date()
        day_start = epoch_ms(datetime.combine(start_day, time(), STAT_ZONE))
        day_end = epoch_ms(datetime.combine(last_day + timedelta(days=1), time(), STAT_ZONE))
        result = {}
        missing_sources = set()
        document_count = interval_count = 0
        for index in required_indices(query.metrics):
            result[index] = []
            conditions = [scope.es_filter()]
            if query.user_ids:
                conditions.append({"terms": {"user_id": [str(value) for value in query.user_ids]}})
            if department_ids is not None:
                conditions.append(
                    {
                        "nested": {
                            "path": "user_department_infos",
                            "query": {"terms": {"user_department_infos.department_id": sorted(department_ids)}},
                        }
                    }
                )
            if index == MODEL_CALL_INDEX:
                conditions.append({"range": {"event_time_ms": {"gte": start_ms, "lt": end_ms}}})
                if query.token_model_ids:
                    conditions.append({"terms": {"model_id": [str(value) for value in query.token_model_ids]}})
            elif index == INTERVAL_INDEX:
                conditions.append({"range": {"stat_date": {"gte": start_day.isoformat(), "lte": last_day.isoformat()}}})
            else:
                # Capture evidence at the start of a day still applies to a
                # narrower afternoon query. Future evidence never proves the
                # earlier part of that day available.
                conditions.append(
                    {
                        "bool": {
                            "should": [
                                {
                                    "bool": {
                                        "filter": [
                                            {"term": {"record_kind": "submission"}},
                                            {"range": {"event_time_ms": {"gte": start_ms, "lt": end_ms}}},
                                        ]
                                    }
                                },
                                {
                                    "bool": {
                                        "filter": [
                                            {"term": {"record_kind": "capture"}},
                                            {"range": {"event_time_ms": {"gte": day_start, "lt": day_end}}},
                                        ]
                                    }
                                },
                            ],
                            "minimum_should_match": 1,
                        }
                    }
                )
            body = {
                "size": self.page_size,
                "track_total_hits": False,
                "_source": {"excludes": ["query_text"]},
                "sort": [{"doc_key": "asc"}],
                "query": {"bool": {"filter": conditions}},
            }
            try:
                await ensure_tenant_mapping(client, index)
                previous_cursor = None
                while True:
                    response = await client.search(index=index, body=body)
                    if response.get("timed_out") or response.get("_shards", {}).get("failed", 0):
                        raise UsageDependencyUnavailableError("Statistics search returned incomplete results.")
                    hits = response.get("hits", {}).get("hits", [])
                    if not hits:
                        break
                    document_count += len(hits)
                    if document_count > self.max_documents:
                        raise UsageQueryBudgetExceededError("Usage query exceeds the fact document budget.")
                    for hit in hits:
                        row = hit.get("_source")
                        if not isinstance(row, dict):
                            raise UsageDependencyUnavailableError("Statistics fact could not be decoded.")
                        interval_count += len(row.get("active_intervals") or [])
                        if interval_count > self.max_intervals:
                            raise UsageQueryBudgetExceededError("Usage query exceeds the interval budget.")
                        result[index].append(row)
                    cursor = hits[-1].get("sort")
                    if not isinstance(cursor, list) or not cursor or cursor == previous_cursor:
                        raise UsageDependencyUnavailableError("Statistics pagination cursor is unavailable.")
                    if len(hits) < self.page_size:
                        break
                    body["search_after"] = cursor
                    previous_cursor = cursor
            except NotFoundError as error:
                payload = getattr(error, "body", {})
                if isinstance(payload, dict) and payload.get("error", {}).get("type") == "index_not_found_exception":
                    missing_sources.add(index)
                    continue
                logger.warning("Statistics source unavailable for {} ({})", index, type(error).__name__)
                raise UsageDependencyUnavailableError() from None
            except (ApiError, TransportError, OSError, RuntimeError) as error:
                logger.warning("Statistics source unavailable for {} ({})", index, type(error).__name__)
                raise UsageDependencyUnavailableError() from None
        return UsageFactBatch(result, missing_sources=missing_sources)
