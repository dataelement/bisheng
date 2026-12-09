"""AC-09/18/40: call-time labels, exact identities and unchanged metering."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from bisheng.telemetry.domain.repositories.client_usage_raw import ClientUsageRawRepository
from bisheng.telemetry.domain.services.client_usage_sync import ClientUsageSyncService


class NameSource:
    def __init__(self, rows, *, page_size=500):
        self.rows, self.page_size = rows, page_size
        self.indices = self
        self.queries = []

    def get_mapping(self, **kwargs):
        return {"raw": {"mappings": {"properties": {"user_context": {"properties": {"tenant_id": {"type": "long"}}}}}}}

    def search(self, *, index, body):
        self.queries.append(body.copy())
        offset = body.get("search_after", [0])[0]
        rows = self.rows[offset : offset + self.page_size]
        return {
            "hits": {"hits": [{"_source": row, "sort": [offset + pos + 1, str(pos)]} for pos, row in enumerate(rows)]}
        }

    def exists(self, **kwargs):
        return True


def event(*, name="name-at-call", request="request", user=42, model=8, tenant=6):
    return {
        "user_context": {"tenant_id": tenant, "user_id": user},
        "event_data": {
            "model_invoke_request_id": request,
            "model_invoke_model_id": model,
            "model_invoke_model_name": name,
        },
    }


def test_raw_labels_are_scoped_and_do_not_depend_on_receipt_day():
    source = NameSource([event(), event(user=43, name="other-user"), event(model=9, name="other-model")])
    names = ClientUsageRawRepository(source).model_names(6, ["request"])
    assert names == {
        ("request", "42", "8"): "name-at-call",
        ("request", "43", "8"): "other-user",
        ("request", "42", "9"): "other-model",
    }
    query = source.queries[0]
    assert query["query"]["bool"]["filter"] == [
        {"term": {"user_context.tenant_id": 6}},
        {"term": {"event_type": "model_invoke"}},
        {"terms": {"event_data.model_invoke_request_id": ["request"]}},
    ]
    assert "event_data.model_invoke_model_name" in query["_source"]
    assert "event_data" not in query["_source"]


def test_conflicting_names_are_not_arbitrarily_selected():
    rows = [event(), event(), event(name="renamed"), event(request="other", name="stable")]
    assert ClientUsageRawRepository(NameSource(rows)).model_names(6, ["request", "other"]) == {
        ("other", "42", "8"): "stable"
    }


def test_name_paging_and_legacy_tenant_one_identity():
    source = NameSource([event()] * 501)
    assert ClientUsageRawRepository(source).model_names(6, ["request"]) == {("request", "42", "8"): "name-at-call"}
    assert len(source.queries) == 2
    assert ClientUsageRawRepository(NameSource([event(tenant=None)])).model_names(1, ["request"]) == {
        ("request", "42", "8"): "name-at-call"
    }
    with pytest.raises(ValueError):
        ClientUsageRawRepository(NameSource([event(tenant=None)])).model_names(6, ["request"])


@pytest.mark.parametrize("failure", [{"timed_out": True}, {"_shards": {"failed": 1}}])
def test_incomplete_name_reads_fail_instead_of_claiming_missing_names(failure):
    source = NameSource([])
    source.search = lambda **kwargs: {**failure, "hits": {"hits": []}}
    with pytest.raises(RuntimeError, match="incomplete"):
        ClientUsageRawRepository(source).model_names(6, ["request"])


def test_empty_and_oversized_name_batches_do_not_scan_the_index():
    source = NameSource([])
    repository = ClientUsageRawRepository(source)
    assert repository.model_names(6, []) == {} and source.queries == []
    with pytest.raises(ValueError):
        repository.model_names(6, [str(index) for index in range(501)])


@pytest.mark.parametrize("tenant", [1, 0, False, "bad"])
def test_raw_response_cannot_inject_another_tenant(tenant):
    with pytest.raises(ValueError):
        ClientUsageRawRepository(NameSource([event(tenant=tenant)])).model_names(6, ["request"])


def fact(key="request", **changes):
    return {
        "tenant_id": 6,
        "user_id": 42,
        "request_id": key,
        "model_id": 8,
        "model_name": "must-not-use-business-label",
        "started_at": datetime(2026, 11, 30, 1, tzinfo=UTC),
        "input_tokens": 100,
        "output_tokens": 20,
        "total_tokens": 120,
        "cache_read_tokens": None,
        "cache_creation_tokens": None,
        "usage_source": "PROVIDER",
        "status": "FAILED",
        **changes,
    }


def sync(facts, source):
    table = SimpleNamespace(rows=[])

    def replace(tenant, day, records):
        table.rows = list(records)
        return len(table.rows)

    table.replace_day_sync = replace
    results = []
    service = ClientUsageSyncService(
        table_factory=lambda index: table,
        raw=source,
        calls=lambda *args: iter(facts),
        missing_started=lambda *args: 0,
        directory=lambda tenant: {"members": [], "departments": []},
        results=SimpleNamespace(record=lambda *args, **kwargs: results.append(kwargs) or True),
    )
    service.sync_model_calls(6, "2026-11-30", "2026-12-01")
    return table.rows, results


def test_sync_uses_call_time_name_and_never_guesses_a_different_identity():
    source = ClientUsageRawRepository(NameSource([event(), event(request="missing", user=43, name="wrong")]))
    rows, results = sync(
        [
            fact(),
            fact("missing"),
            fact(
                "unknown",
                input_tokens=None,
                output_tokens=None,
                total_tokens=None,
                usage_source=None,
                status="USAGE_UNKNOWN",
            ),
        ],
        source,
    )
    assert [row["model_name"] for row in rows] == ["name-at-call", "unknown_model:8", "unknown_model:8"]
    assert [row["total_tokens"] for row in rows] == [120, 120, None]
    assert [row["usage_known"] for row in rows] == [True, True, False]
    assert results[-1]["outcome"] == "success"


def test_sync_bounds_name_reads_by_call_batch_and_skips_empty_days():
    batches = []
    source = SimpleNamespace(model_names=lambda tenant, ids: batches.append(ids) or {})
    rows, _ = sync([fact(str(index)) for index in range(1001)], source)
    assert len(rows) == 1001 and [len(batch) for batch in batches] == [500, 500, 1]
    batches.clear()
    assert sync([], source)[0] == [] and batches == []
