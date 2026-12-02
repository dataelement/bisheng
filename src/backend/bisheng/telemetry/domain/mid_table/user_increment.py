from typing import Any

from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.context.tenant import DEFAULT_TENANT_ID

from .base import BaseMidTable, BaseRecord


class UserIncrementRecord(BaseRecord):
    pass


class UserIncrement(BaseMidTable):
    _index_name: str = "mid_user_increment"
    _mappings: dict[str, Any] = {}

    def insert_records_sync(self, records: list[BaseRecord]) -> None:
        if not records:
            return
        ids = []
        for record in records:
            if type(record.tenant_id) is not int or record.tenant_id != DEFAULT_TENANT_ID:
                raise ValueError("Global identity statistics require the Root dataset scope")
            ids.extend((f"user_{record.user_id}", f"global_user_1_{record.user_id}"))
        ids = list(dict.fromkeys(ids))
        # Inspect existence only; tenant ownership is proven by the same Root
        # query predicate as reads, not inferred from possibly excluded _source.
        documents = self._es_client_sync.mget(index=self._index_name, ids=ids, source=False).get("docs")
        if (
            not isinstance(documents, list)
            or len(documents) != len(ids)
            or {row.get("_id") for row in documents} != set(ids)
            or any("error" in row or type(row.get("found")) is not bool for row in documents)
        ):
            raise ValueError("Cannot verify global identity target documents")
        existing = {row["_id"] for row in documents if row["found"]}
        response = self._es_client_sync.search(
            index=self._index_name,
            body={
                "size": len(ids),
                "_source": False,
                "query": {
                    "bool": {"filter": [{"ids": {"values": ids}}, TelemetryReadScope(DEFAULT_TENANT_ID).es_filter()]}
                },
            },
        )
        owned = {row["_id"] for row in response.get("hits", {}).get("hits", [])}
        foreign_candidates = {f"user_{record.user_id}" for record in records} & (existing - owned)
        if foreign_candidates:
            foreign_response = self._es_client_sync.search(
                index=self._index_name,
                body={
                    "size": len(foreign_candidates),
                    "_source": False,
                    "query": {
                        "bool": {
                            "filter": [{"ids": {"values": sorted(foreign_candidates)}}],
                            "must_not": [TelemetryReadScope(DEFAULT_TENANT_ID).es_filter()],
                        }
                    },
                },
            )
            foreign = {row["_id"] for row in foreign_response.get("hits", {}).get("hits", [])}
            # mget is realtime, while search waits for refresh. An invisible
            # Root write must not be mistaken for foreign and copied twice.
            if foreign_candidates - foreign:
                raise ValueError("Existing global identity targets are not yet searchable; retry after refresh")
        safe_records = []
        for record in records:
            legacy, scoped = f"user_{record.user_id}", f"global_user_1_{record.user_id}"
            if scoped in existing and scoped not in owned:
                raise ValueError("Global identity document namespace belongs to another scope")
            # Preserve an explicit foreign/invalid legacy row. The Root copy
            # gets a stable separate ID instead of reassigning that old fact.
            identifier = scoped if scoped in existing or (legacy in existing and legacy not in owned) else legacy
            safe_records.append(record.model_copy(update={"es_id": identifier}))
        super().insert_records_sync(safe_records)

    def get_latest_record_time_sync(self) -> int | None:
        # Only the legacy global-identity dataset (Root and untagged history)
        # may advance this cursor. An explicit foreign tenant must not hide it.
        query = {
            "size": 1,
            "query": TelemetryReadScope(DEFAULT_TENANT_ID).es_filter(),
            "sort": [{"timestamp": {"order": "desc"}}],
            "_source": ["timestamp"],
        }
        response = self._es_client_sync.search(index=self._index_name, body=query)
        if response.get("timed_out") or response.get("_shards", {}).get("failed", 0):
            raise RuntimeError("Global user cursor search returned incomplete results")
        rows = response.get("hits", {}).get("hits", [])
        return rows[0]["_source"]["timestamp"] if rows else None
