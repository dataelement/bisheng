"""Three ordinary ES middle tables, replaced independently by tenant and day."""

from collections.abc import Iterable, Mapping
from datetime import date

from elasticsearch import helpers

from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry.domain.mid_table.base import BaseMidTable

MODEL_CALL_INDEX = "mid_dsh_model_call_dtl_v1"
CLIENT_ACTIVITY_INDEX = "mid_dsh_client_activity_dtl_v1"
ACTIVE_INTERVAL_INDEX = "mid_dsh_active_interval_v1"
USAGE_TABLE_NAMES = frozenset({MODEL_CALL_INDEX, CLIENT_ACTIVITY_INDEX, ACTIVE_INTERVAL_INDEX})

COMMON_USAGE_PROPERTIES = {
    "doc_key": {"type": "keyword"},
    "stat_date": {"type": "keyword"},
    "org_basis": {"type": "keyword"},
    "processed_at_ms": {"type": "date", "format": "epoch_millis"},
    "event_time_ms": {"type": "date", "format": "epoch_millis"},
}


class ClientUsageMidTable(BaseMidTable):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._es_client_sync.indices.put_mapping(index=self._index_name, body={"properties": self._mappings})

    def _partition_ids(self, tenant_id: int, day: date) -> set[str]:
        query = {
            "bool": {"filter": [{"term": {"tenant_id": str(tenant_id)}}, {"term": {"stat_date": day.isoformat()}}]}
        }
        body = {"size": 1000, "query": query, "sort": [{"doc_key": "asc"}], "_source": False}
        identifiers = set()
        after = None
        while True:
            if after is not None:
                body["search_after"] = after
            response = self._es_client_sync.search(index=self._index_name, body=body)
            if response.get("timed_out") or response.get("_shards", {}).get("failed", 0):
                raise RuntimeError("Middle-table partition search returned incomplete results")
            rows = response.get("hits", {}).get("hits", [])
            if not rows:
                return identifiers
            identifiers.update(row["_id"] for row in rows)
            next_after = rows[-1].get("sort")
            if next_after is None or next_after == after:
                raise RuntimeError("Middle-table partition cursor did not advance")
            after = next_after
            if len(rows) < body["size"]:
                return identifiers

    def replace_day_sync(self, tenant_id: int, day: date, records: Iterable[Mapping]) -> int:
        TelemetryReadScope(tenant_id)
        if type(day) is not date:
            raise ValueError("Middle-table partition requires a date")
        # A failed previous bulk may have left unrefreshed partial documents.
        # Ordinary ES visibility is sufficient; no publication version exists.
        self._es_client_sync.indices.refresh(index=self._index_name)
        previous = self._partition_ids(tenant_id, day)
        current = set()

        def actions():
            for record in records:
                if type(record.get("tenant_id")) is not int or record["tenant_id"] != tenant_id:
                    raise ValueError("Middle-table source tenant does not match the task")
                if (
                    record.get("stat_date") != day.isoformat()
                    or not isinstance(record.get("doc_key"), str)
                    or not record["doc_key"]
                ):
                    raise ValueError("Middle-table source partition or key is missing")
                current.add(record["doc_key"])
                yield {
                    "_op_type": "index",
                    "_index": self._index_name,
                    "_id": record["doc_key"],
                    "_source": dict(record),
                }

        helpers.bulk(self._es_client_sync, actions(), chunk_size=1000, raise_on_error=True, raise_on_exception=True)
        stale = previous - current
        if stale:
            helpers.bulk(
                self._es_client_sync,
                ({"_op_type": "delete", "_index": self._index_name, "_id": key} for key in sorted(stale)),
                chunk_size=1000,
                raise_on_error=True,
                raise_on_exception=True,
            )
        self._es_client_sync.indices.refresh(index=self._index_name)
        return len(current)


class ModelCallUsageTable(ClientUsageMidTable):
    _index_name: str = MODEL_CALL_INDEX
    _mappings: dict = {
        **COMMON_USAGE_PROPERTIES,
        **{field: {"type": "keyword"} for field in ("request_id", "status", "usage_source", "cache_consistency")},
        **{
            field: {"type": "keyword", "fields": {"text": {"type": "text", "analyzer": "single_char_analyzer"}}}
            for field in ("model_id", "model_name")
        },
        **{
            field: {"type": "long"}
            for field in ("input_tokens", "output_tokens", "total_tokens", "cache_read_tokens", "cache_creation_tokens")
        },
        **{field: {"type": "boolean"} for field in ("usage_known", "cache_read_known", "cache_write_known")},
    }


class ClientActivityUsageTable(ClientUsageMidTable):
    _index_name: str = CLIENT_ACTIVITY_INDEX
    _mappings: dict = {
        **COMMON_USAGE_PROPERTIES,
        **{
            field: {"type": "keyword"}
            for field in (
                "record_kind",
                "submission_id",
                "root_session_id",
                "agent_session_id",
                "collector_instance_id",
                "runtime",
            )
        },
        "capture_version": {"type": "integer"},
        "query_text": {"type": "text", "index": False},
        "has_attachment": {"type": "boolean"},
    }


class ActiveIntervalUsageTable(ClientUsageMidTable):
    _index_name: str = ACTIVE_INTERVAL_INDEX
    _mappings: dict = {
        **COMMON_USAGE_PROPERTIES,
        **{field: {"type": "keyword"} for field in ("root_session_id", "org_key", "partial_reasons")},
        "active_intervals": {
            "type": "object",
            "properties": {
                "start_ms": {"type": "date", "format": "epoch_millis"},
                "end_ms": {"type": "date", "format": "epoch_millis"},
            },
        },
    }


USAGE_TABLES = {
    MODEL_CALL_INDEX: ModelCallUsageTable,
    CLIENT_ACTIVITY_INDEX: ClientActivityUsageTable,
    ACTIVE_INTERVAL_INDEX: ActiveIntervalUsageTable,
}


def usage_table(index_name: str) -> ClientUsageMidTable:
    if index_name not in USAGE_TABLES:
        raise ValueError("Unsupported usage middle table")
    return USAGE_TABLES[index_name]()
