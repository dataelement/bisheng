"""Scoped raw-event reads from the statistics ES, including cross-day spans."""

from collections.abc import Mapping

from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.search.elasticsearch.manager import get_statistics_es_connection_sync

RAW_INDEX = "base_telemetry_events"
CLIENT_EVENT_TYPES = frozenset({"dsh_user_submission", "dsh_client_capture", "dsh_agent_span"})


class ClientUsageRawRepository:
    def __init__(self, client=None):
        self.client = client
        self._mapping_ready = False

    @staticmethod
    def _mapping_updates(response) -> list[str]:
        response = getattr(response, "body", response)
        if not isinstance(response, Mapping) or not response:
            raise ValueError("Cannot verify raw usage tenant mapping")
        missing = []
        for index, document in response.items():
            mapping = document.get("mappings", {})
            user = mapping.get("properties", {}).get("user_context", {})
            if (
                mapping.get("enabled") is False
                or user.get("enabled") is False
                or user.get("type", "object") != "object"
            ):
                raise ValueError("Raw usage context is not indexed as an object")
            field = user.get("properties", {}).get("tenant_id")
            if field is None:
                if user.get("dynamic", mapping.get("dynamic", True)) in (False, "false"):
                    raise ValueError("Unmapped raw tenant may be present in non-indexed legacy source")
                missing.append(index)
            elif (
                field.get("type") not in {"long", "integer", "keyword"}
                or field.get("index") is False
                or "null_value" in field
            ):
                raise ValueError("Raw usage tenant mapping is unsafe")
        return missing

    def _ensure_scope_mapping(self, client) -> None:
        if self._mapping_ready:
            return
        missing = self._mapping_updates(client.indices.get_mapping(index=RAW_INDEX))
        for index in missing:
            client.indices.put_mapping(
                index=index, body={"properties": {"user_context": {"properties": {"tenant_id": {"type": "long"}}}}}
            )
        if missing and self._mapping_updates(client.indices.get_mapping(index=RAW_INDEX)):
            raise ValueError("Raw usage tenant mapping was not installed")
        self._mapping_ready = True

    def model_names(self, tenant_id: int, request_ids: list[str]) -> dict[tuple[str, str, str], str]:
        """Read call-time labels in bounded request batches, never a model catalog.

        Receipt dates need not equal call-start dates (long/cross-day calls).
        The complete tenant/request/user/model identity must agree at the join.
        Conflicting labels stay unknown rather than depending on hit order.
        """
        scope = TelemetryReadScope(tenant_id)
        if len(request_ids) > 500 or any(not isinstance(key, str) or not key for key in request_ids):
            raise ValueError("Model-name reads require at most 500 request IDs")
        if not request_ids:
            return {}
        client = self.client if self.client is not None else get_statistics_es_connection_sync()
        if not client.indices.exists(index=RAW_INDEX):
            # No telemetry yet: labels are unknown; reliable SQL usage remains valid.
            return {}
        self._ensure_scope_mapping(client)
        prefix = "event_data.model_invoke_"
        body = {
            "size": 500,
            "sort": [{"timestamp": "asc"}, {"event_id": "asc"}],
            "_source": [
                "user_context.tenant_id",
                "user_context.user_id",
                *[prefix + field for field in ("request_id", "model_id", "model_name")],
            ],
            "query": {
                "bool": {
                    "filter": [
                        scope.es_filter(raw=True),
                        {"term": {"event_type": "model_invoke"}},
                        {"terms": {prefix + "request_id": request_ids}},
                    ]
                }
            },
        }
        labels = {}
        after = None
        while True:
            if after is not None:
                body["search_after"] = after
            response = client.search(index=RAW_INDEX, body=body)
            if response.get("timed_out") or response.get("_shards", {}).get("failed", 0):
                raise RuntimeError("Model-name search returned incomplete results")
            rows = response.get("hits", {}).get("hits", [])
            if not rows:
                break
            for hit in rows:
                source = hit["_source"]
                context, data = source.get("user_context") or {}, source.get("event_data") or {}
                tenant = context.get("tenant_id")
                tenant = 1 if tenant is None else tenant
                if isinstance(tenant, str) and tenant.isascii() and tenant.isdigit():
                    tenant = int(tenant)
                if type(tenant) is not int or tenant != tenant_id or context.get("user_id") is None:
                    raise ValueError("Model-name identity disagrees with the scoped read")
                request, model = data.get("model_invoke_request_id"), data.get("model_invoke_model_id")
                if request not in request_ids or model is None:
                    raise ValueError("Model-name response escaped the requested calls")
                name = data.get("model_invoke_model_name")
                if isinstance(name, str) and name.strip():
                    labels.setdefault((request, str(context["user_id"]), str(model)), set()).add(name)
            next_after = rows[-1].get("sort")
            if next_after is None or next_after == after:
                raise RuntimeError("Model-name cursor did not advance")
            after = next_after
            if len(rows) < body["size"]:
                break
        return {key: next(iter(names)) for key, names in labels.items() if len(names) == 1}

    @staticmethod
    def _time_filter(event_types, start_ms: int, end_ms: int, spans: bool) -> dict:
        if spans:
            prefix = "event_data.dsh_agent_span_"
            closed = {
                "bool": {
                    "filter": [
                        {"range": {prefix + "started_at_ms": {"lt": end_ms}}},
                        {"range": {prefix + "ended_at_ms": {"gt": start_ms}}},
                    ]
                }
            }
            gap = {
                "bool": {
                    "filter": [{"term": {prefix + "boundary_kind": "gap"}}],
                    "should": [
                        {
                            "bool": {
                                "filter": [
                                    {"range": {prefix + "started_at_ms": {"lt": end_ms}}},
                                    {"range": {prefix + "observed_at_ms": {"gte": start_ms}}},
                                ]
                            }
                        },
                        {
                            "bool": {
                                "filter": [
                                    {"range": {prefix + "observed_at_ms": {"lt": end_ms}}},
                                    {"range": {prefix + "started_at_ms": {"gte": start_ms}}},
                                ]
                            }
                        },
                        {
                            "bool": {
                                "must_not": [{"exists": {"field": prefix + "started_at_ms"}}],
                                "filter": [{"range": {prefix + "observed_at_ms": {"gte": start_ms, "lt": end_ms}}}],
                            }
                        },
                    ],
                    "minimum_should_match": 1,
                }
            }
            return {"bool": {"should": [closed, gap], "minimum_should_match": 1}}
        alternatives = []
        for event_type in event_types:
            field = "accepted_at_ms" if event_type == "dsh_user_submission" else "observed_at_ms"
            alternatives.append(
                {
                    "bool": {
                        "filter": [
                            {"term": {"event_type": event_type}},
                            {"range": {f"event_data.{event_type}_{field}": {"gte": start_ms, "lt": end_ms}}},
                        ]
                    }
                }
            )
        return {"bool": {"should": alternatives, "minimum_should_match": 1}}

    def events(self, tenant_id: int, event_types: tuple[str, ...], start_ms: int, end_ms: int, *, spans: bool = False):
        scope = TelemetryReadScope(tenant_id)
        if (
            not event_types
            or not set(event_types) <= CLIENT_EVENT_TYPES
            or (spans and tuple(event_types) != ("dsh_agent_span",))
        ):
            raise ValueError("Unsupported raw usage event selection")
        client = self.client if self.client is not None else get_statistics_es_connection_sync()
        self._ensure_scope_mapping(client)
        body = {
            "size": 100 if "dsh_user_submission" in event_types else 1000,
            "sort": [{"timestamp": "asc"}, {"event_id": "asc"}],
            "query": {
                "bool": {
                    "filter": [
                        scope.es_filter(raw=True),
                        {"terms": {"event_type": list(event_types)}},
                        self._time_filter(event_types, start_ms, end_ms, spans),
                    ]
                }
            },
        }
        after = None
        while True:
            if after is not None:
                body["search_after"] = after
            response = client.search(index=RAW_INDEX, body=body)
            if response.get("timed_out") or response.get("_shards", {}).get("failed", 0):
                raise RuntimeError("Raw usage search returned incomplete results")
            rows = response.get("hits", {}).get("hits", [])
            if not rows:
                return
            for hit in rows:
                source = hit["_source"]
                context = dict(source["user_context"])
                source_tenant = context.get("tenant_id")
                effective = 1 if source_tenant is None else source_tenant
                if isinstance(effective, str) and effective.isascii() and effective.isdigit():
                    effective = int(effective)
                if type(effective) is not int or effective != tenant_id or context.get("user_id") is None:
                    raise ValueError("Raw event identity disagrees with the scoped read")
                prefix = source["event_type"] + "_"
                fields = {
                    key[len(prefix) :]: value
                    for key, value in (source.get("event_data") or {}).items()
                    if key.startswith(prefix)
                }
                yield {
                    **context,
                    **fields,
                    "tenant_id": effective,
                    "source_event_id": source.get("event_id") or hit["_id"],
                    "event_type": source["event_type"],
                }
            next_after = rows[-1].get("sort")
            if next_after is None or next_after == after:
                raise RuntimeError("Raw event cursor did not advance")
            after = next_after
            if len(rows) < body["size"]:
                return
