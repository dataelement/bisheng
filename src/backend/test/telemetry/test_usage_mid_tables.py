"""AC-01, AC-02, AC-05, AC-12, AC-13, AC-14, AC-20, AC-27, AC-29, AC-40."""

from contextlib import contextmanager
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlmodel import Session

from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.dsh.application.usage_export import count_missing_started_calls, iter_usage_calls
from bisheng.dsh.domain.models.model_call import DshModelCall
from bisheng.telemetry.domain.mid_table.client_usage import ClientActivityUsageTable, ModelCallUsageTable
from bisheng.telemetry.domain.repositories.sync_results import SyncResultsRepository
from bisheng.telemetry.domain.services.client_usage_sync import ClientUsageSyncService, iter_stat_days


def test_activity_details_store_query_without_full_text_indexing():
    fields = ClientActivityUsageTable.model_construct()._mappings
    assert fields["query_text"]["type"] == "text" and fields["query_text"]["index"] is False
    assert fields["has_attachment"] == {"type": "boolean"}


@pytest.mark.parametrize("field", ["model_id", "model_name"])
def test_model_enum_dimensions_have_the_shared_keyword_search_contract(field):
    """AC-09/13/39: enum match_phrase queries must target an indexed subfield."""
    from bisheng.telemetry.domain.mid_table.base import common_properties, common_settings
    from bisheng.telemetry_search.domain.init_dataset import DASHBOARD_DATASET

    table = ModelCallUsageTable.model_construct()
    dataset = next(item for item in DASHBOARD_DATASET if item.es_index_name == table.index_name)
    assert field in {item["field"] for item in dataset.schema_config["dimensions"]}
    mapping = table._mappings[field]
    assert mapping["type"] == "keyword"  # Existing terms aggregation remains valid.
    assert mapping["fields"]["text"] == common_properties["user_name"]["fields"]["text"]
    assert mapping["fields"]["text"]["analyzer"] in common_settings["analysis"]["analyzer"]


def test_shanghai_explicit_date_range_is_not_a_max_event_cursor():
    days = list(iter_stat_days("2026-11-30", "2026-12-02", now=datetime(2030, 1, 1, tzinfo=UTC)))
    assert [row[0].isoformat() for row in days] == ["2026-11-30", "2026-12-01"]
    assert days[0][1] == int(datetime(2026, 11, 29, 16, tzinfo=UTC).timestamp()) * 1000
    assert days[0][2] - days[0][1] == 86_400_000
    with pytest.raises(ValueError):
        list(iter_stat_days("2026-12-02", "2026-12-01"))
    with pytest.raises(ValueError):
        list(iter_stat_days("2026-12-01", None))


def test_sql_export_keeps_failed_unknown_and_explicit_tenant(monkeypatch):
    from bisheng.dsh.domain.repositories import usage_export as repository

    engine = create_engine("sqlite://")
    DshModelCall.__table__.create(engine)
    at = datetime(2026, 11, 30, 1)
    with bypass_tenant_filter(), Session(engine) as session:
        for key, tenant, status, known in [
            ("a", 6, "FAILED", True),
            ("b", 6, "USAGE_UNKNOWN", False),
            ("c", 1, "SUCCEEDED", True),
        ]:
            session.add(
                DshModelCall(
                    request_id=key,
                    tenant_id=tenant,
                    user_id=42,
                    model_id=1,
                    session_id="login",
                    usage_month="2026-11",
                    policy_version=1,
                    event_version=1,
                    quota_epoch=1,
                    started_at=at,
                    status=status,
                    usage_source="PROVIDER" if known else None,
                    input_tokens=1000 if known else None,
                    output_tokens=200 if known else None,
                    total_tokens=1200 if known else None,
                    cache_read_tokens=600 if known else None,
                    cache_creation_tokens=100 if known else None,
                )
            )
        session.add(
            DshModelCall(
                request_id="missing",
                tenant_id=6,
                user_id=42,
                model_id=1,
                session_id="login",
                usage_month="2026-11",
                policy_version=1,
                event_version=1,
                quota_epoch=1,
                started_at=None,
                create_time=at,
                update_time=at,
            )
        )
        session.commit()

    @contextmanager
    def sessions():
        with Session(engine) as session:
            yield session

    monkeypatch.setattr(repository, "get_sync_db_session", sessions)
    rows = list(iter_usage_calls(6, datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC), page_size=1))
    assert [row["request_id"] for row in rows] == ["a", "b"]
    assert rows[0]["input_tokens"] == 1000 and rows[1]["input_tokens"] is None
    assert count_missing_started_calls(6, datetime(2026, 11, 30, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC)) == 1


class FakeES:
    def __init__(self):
        self.documents = {}
        self.indices = self
        self.mapping_calls = []
        self.fail_after = None

    def exists(self, **kwargs):
        return True

    def put_mapping(self, **kwargs):
        self.mapping_calls.append(kwargs)
        return {"acknowledged": True}

    def refresh(self, **kwargs):
        return {"_shards": {"failed": 0}}

    def search(self, *, index, body):
        filters = body["query"]["bool"]["filter"]
        terms = {key: value for one in filters if "term" in one for key, value in one["term"].items()}
        matches = [
            (key, value)
            for (idx, key), value in self.documents.items()
            if idx == index and all(str(value.get(field)) == str(expected) for field, expected in terms.items())
        ]
        matches.sort(key=lambda row: row[1]["doc_key"])
        after = body.get("search_after", [""])[0]
        matches = [(key, value) for key, value in matches if value["doc_key"] > after][: body["size"]]
        return {"hits": {"hits": [{"_id": key, "sort": [value["doc_key"]]} for key, value in matches]}}

    def bulk_actions(self, actions):
        count = 0
        for action in actions:
            if self.fail_after is not None and count >= self.fail_after:
                raise RuntimeError("injected bulk failure")
            key = (action["_index"], action["_id"])
            if action["_op_type"] == "delete":
                self.documents.pop(key, None)
            else:
                self.documents[key] = action["_source"]
            count += 1
        return count, []


def make_table(client, monkeypatch):
    from bisheng.telemetry.domain.mid_table import client_usage as module

    monkeypatch.setattr(module.helpers, "bulk", lambda client, actions, **kwargs: client.bulk_actions(actions))
    table = ModelCallUsageTable.model_construct()
    table._es_client_sync = client
    return table


def test_partition_replay_removes_stale_ids_without_deleting_other_tenants(monkeypatch):
    es = FakeES()
    table = make_table(es, monkeypatch)
    index = table.index_name
    es.documents[(index, "stale")] = {"tenant_id": 6, "stat_date": "2026-11-30", "doc_key": "stale"}
    es.documents[(index, "foreign")] = {"tenant_id": 1, "stat_date": "2026-11-30", "doc_key": "foreign"}
    rows = [{"tenant_id": 6, "stat_date": "2026-11-30", "doc_key": "new", "event_time_ms": 10}]
    table.replace_day_sync(6, date(2026, 11, 30), rows)
    table.replace_day_sync(6, date(2026, 11, 30), rows)
    assert set(es.documents) == {(index, "new"), (index, "foreign")}
    table.replace_day_sync(6, date(2026, 11, 30), [])
    assert set(es.documents) == {(index, "foreign")}


def test_partial_bulk_failure_is_replayable_and_never_marked_success(monkeypatch):
    es = FakeES()
    table = make_table(es, monkeypatch)
    rows = [{"tenant_id": 6, "stat_date": "2026-11-30", "doc_key": key} for key in ["a", "b"]]
    es.fail_after = 1
    with pytest.raises(RuntimeError):
        table.replace_day_sync(6, date(2026, 11, 30), rows)
    es.fail_after = None
    table.replace_day_sync(6, date(2026, 11, 30), rows)
    assert len(es.documents) == 2


class FakeResults:
    def __init__(self):
        self.rows = []

    def record(self, *args, **kwargs):
        self.rows.append((args, kwargs))
        return True


class FakeTable:
    def __init__(self):
        self.rows = []

    def replace_day_sync(self, tenant_id, day, records):
        self.rows = list(records)
        return len(self.rows)


def test_model_sync_preserves_unknown_and_cache_facts():
    table, results = FakeTable(), FakeResults()
    facts = [
        {
            "tenant_id": 6,
            "user_id": 42,
            "request_id": "one",
            "model_id": 8,
            "started_at": datetime(2026, 11, 30, 1, tzinfo=UTC),
            "input_tokens": 1000,
            "output_tokens": 200,
            "total_tokens": 1200,
            "cache_read_tokens": 600,
            "cache_creation_tokens": None,
            "usage_source": "PROVIDER",
            "status": "CANCELLED",
        },
        {
            "tenant_id": 6,
            "user_id": 42,
            "request_id": "two",
            "model_id": 8,
            "started_at": datetime(2026, 11, 30, 2, tzinfo=UTC),
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
            "usage_source": None,
            "status": "USAGE_UNKNOWN",
        },
    ]
    service = ClientUsageSyncService(
        table_factory=lambda index: table,
        raw=SimpleNamespace(model_names=lambda *args: {}),
        calls=lambda *args: iter(facts),
        missing_started=lambda *args: 0,
        directory=lambda tenant: {"members": [], "departments": []},
        results=results,
        now_ms=lambda: 123,
    )
    service.sync_model_calls(6, "2026-11-30", "2026-12-01")
    assert len(table.rows) == 2
    assert table.rows[0]["usage_known"] is True
    assert table.rows[0]["cache_read_known"] is True and table.rows[0]["cache_write_known"] is False
    assert table.rows[1]["usage_known"] is False and table.rows[1]["total_tokens"] is None
    assert table.rows[0]["org_basis"] == "current_at_sync"
    assert results.rows[-1][1]["outcome"] == "success"


def test_empty_activity_day_is_recorded_as_success():
    table, results = FakeTable(), FakeResults()

    class Raw:
        def events(self, *args, **kwargs):
            return iter(())

    service = ClientUsageSyncService(table_factory=lambda index: table, raw=Raw(), results=results, now_ms=lambda: 123)
    service.sync_client_activity(6, "2026-11-30", "2026-12-01")
    assert table.rows == [] and results.rows[-1][1]["outcome"] == "success"


def test_source_failure_is_not_successful_empty_sync():
    results = FakeResults()

    class Raw:
        def events(self, *args, **kwargs):
            raise RuntimeError("source unavailable")

    service = ClientUsageSyncService(
        table_factory=lambda index: FakeTable(), raw=Raw(), results=results, now_ms=lambda: 123
    )
    with pytest.raises(RuntimeError):
        service.sync_client_activity(6, "2026-11-30", "2026-12-01")
    assert results.rows[-1][1]["outcome"] == "failed"


def test_inconsistent_cache_does_not_change_actual_usage():
    table = FakeTable()
    fact = {
        "tenant_id": 6,
        "user_id": 42,
        "request_id": "one",
        "model_id": 8,
        "started_at": datetime(2026, 11, 30, 1, tzinfo=UTC),
        "input_tokens": 1000,
        "output_tokens": 200,
        "total_tokens": 1200,
        "cache_read_tokens": 1200,
        "cache_creation_tokens": 0,
        "usage_source": "PROVIDER",
    }
    service = ClientUsageSyncService(
        table_factory=lambda index: table,
        raw=SimpleNamespace(model_names=lambda *args: {}),
        calls=lambda *args: iter([fact]),
        missing_started=lambda *args: 0,
        directory=lambda tenant: {"members": [], "departments": []},
        results=FakeResults(),
        now_ms=lambda: 123,
    )
    service.sync_model_calls(6, "2026-11-30", "2026-12-01")
    assert table.rows[0]["usage_known"] is True and table.rows[0]["total_tokens"] == 1200
    assert table.rows[0]["cache_read_tokens"] == 1200 and table.rows[0]["cache_consistency"] == "invalid"


async def test_missing_redis_days_keep_their_own_positions():
    class Cache:
        async def amget(self, keys):
            return [
                {
                    "tenant_id": 6,
                    "index_name": "mid_dsh_model_call_dtl_v1",
                    "stat_date": "2026-12-01",
                    "outcome": "success",
                    "completed_at": 123,
                }
            ]

    rows = await SyncResultsRepository(client=Cache()).aread(
        6, "mid_dsh_model_call_dtl_v1", date(2026, 11, 30), date(2026, 12, 2)
    )
    assert rows["2026-11-30"] is None
    assert rows["2026-12-01"]["completed_at"] == 123
