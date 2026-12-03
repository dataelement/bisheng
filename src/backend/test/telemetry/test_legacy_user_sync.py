"""覆盖 AC: AC-02, AC-05, AC-06, AC-08, AC-10, AC-39, AC-40: preserve existing user charts."""

import importlib.util
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from bisheng.common.schemas.telemetry.base_telemetry_schema import UserContext
from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    get_current_tenant_id,
    is_tenant_filter_bypassed,
    tenant_execution_scope,
)


@pytest.fixture
def legacy_worker(monkeypatch):
    class App:
        def task(self, **kwargs):
            return lambda function: function

    monkeypatch.setitem(sys.modules, "bisheng.worker.main", SimpleNamespace(bisheng_celery=App()))
    path = Path(__file__).parents[2] / "bisheng/worker/telemetry/mid_table.py"
    spec = importlib.util.spec_from_file_location("_legacy_user_sync_regression", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def configure_source(module, monkeypatch, latest=None):
    documents = {}
    table = SimpleNamespace(get_latest_record_time_sync=MagicMock(return_value=latest))
    table.insert_records_sync = lambda records: documents.update({row.es_id: row.model_dump() for row in records})
    monkeypatch.setattr(module, "UserIncrement", lambda: table, raising=False)
    rows = [
        {
            "tenant_id": 1,
            "statistics_scope": "global_identities",
            "user_id": uid,
            "user_name": f"review-{uid}",
            "create_time": datetime(2026, 12, 1),
        }
        for uid in (41, 42)
    ]
    seen = []

    def source(start, end, **kwargs):
        assert get_current_tenant_id() == 1 and not is_tenant_filter_bypassed()
        seen.append((start, end))
        return iter(rows)

    monkeypatch.setattr(module, "iter_global_user_creations", source, raising=False)
    monkeypatch.setattr(
        module,
        "_source_context",
        lambda tid, uid, cache: UserContext(tenant_id=tid, user_id=uid, user_name=str(uid)).model_dump(),
    )
    return documents, table, seen, rows


def test_existing_user_chart_feed_is_restored_and_rerunnable(legacy_worker, monkeypatch):
    documents, table, seen, _ = configure_source(legacy_worker, monkeypatch, latest=1893456000)
    for _ in range(2):
        with tenant_execution_scope(6), bypass_tenant_filter():
            result = legacy_worker.sync_mid_user_increment(start_date="2026-12-01", end_date="2026-12-02")
            assert get_current_tenant_id() == 6 and is_tenant_filter_bypassed()
        assert result["outcome"] == "success" and result["record_count"] == 2
    assert len(documents) == 2 and set(documents) == {"user_41", "user_42"}
    assert {row["tenant_id"] for row in documents.values()} == {1}
    assert seen == [(datetime(2026, 12, 1), datetime(2026, 12, 2))] * 2
    table.get_latest_record_time_sync.assert_not_called()  # Explicit correction range wins.


def test_global_identity_feed_rejects_a_foreign_or_unknown_source(legacy_worker, monkeypatch):
    documents, _, _, rows = configure_source(legacy_worker, monkeypatch)
    rows[0]["tenant_id"] = 6
    with pytest.raises(ValueError):
        legacy_worker.sync_mid_user_increment(start_date="2026-12-01", end_date="2026-12-02")
    assert not documents


def test_root_user_feed_resume_revisits_the_final_timestamp(legacy_worker, monkeypatch):
    latest = int(datetime(2026, 12, 1).timestamp())
    _, _, seen, _ = configure_source(legacy_worker, monkeypatch, latest=latest)
    legacy_worker.sync_mid_user_increment()
    assert seen[0][0] == datetime(2026, 12, 1)


def test_global_user_cursor_is_limited_to_root_and_compatible_history():
    from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
    from bisheng.telemetry.domain.mid_table.user_increment import UserIncrement

    table = UserIncrement.model_construct()
    table._es_client_sync = SimpleNamespace(
        search=MagicMock(return_value={"hits": {"hits": [{"_source": {"timestamp": 1796054400}}]}})
    )
    assert table.get_latest_record_time_sync() == 1796054400
    body = table._es_client_sync.search.call_args.kwargs["body"]
    assert body["query"] == TelemetryReadScope(1).es_filter()


@pytest.mark.parametrize("legacy_tenant", [None, "1", 1, 6, 0])
def test_global_user_upsert_preserves_explicit_foreign_legacy_document(monkeypatch, legacy_tenant):
    from bisheng.telemetry.domain.mid_table import base
    from bisheng.telemetry.domain.mid_table.user_increment import UserIncrement, UserIncrementRecord

    table = UserIncrement.model_construct()
    root_hits = [{"_id": "user_42"}] if legacy_tenant in (None, "1", 1) else []
    table._es_client_sync = SimpleNamespace(
        mget=MagicMock(
            return_value={"docs": [{"_id": "user_42", "found": True}, {"_id": "global_user_1_42", "found": False}]}
        ),
        search=MagicMock(
            side_effect=[
                {"hits": {"hits": root_hits}},
                {"hits": {"hits": [{"_id": "user_42"}]}},
            ]
        ),
    )
    bulk = MagicMock()
    monkeypatch.setattr(base.helpers, "bulk", bulk)
    record = UserIncrementRecord(tenant_id=1, user_id=42, user_name="fixture", timestamp=1796054400, es_id="user_42")
    table.insert_records_sync([record])
    expected = "user_42" if legacy_tenant in (None, "1", 1) else "global_user_1_42"
    actions = bulk.call_args.args[1]
    assert len(actions) == 1 and actions[0]["_id"] == expected
    assert actions[0]["_source"]["tenant_id"] == 1 and record.es_id == "user_42"


@pytest.mark.parametrize("owned", [True, False])
def test_root_user_fallback_namespace_is_stable_and_cannot_overwrite_foreign(monkeypatch, owned):
    from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
    from bisheng.telemetry.domain.mid_table import base
    from bisheng.telemetry.domain.mid_table.user_increment import UserIncrement, UserIncrementRecord

    table = UserIncrement.model_construct()
    table._es_client_sync = SimpleNamespace(
        mget=MagicMock(
            return_value={"docs": [{"_id": "user_42", "found": False}, {"_id": "global_user_1_42", "found": True}]}
        ),
        search=MagicMock(return_value={"hits": {"hits": [{"_id": "global_user_1_42"}] if owned else []}}),
    )
    bulk = MagicMock()
    monkeypatch.setattr(base.helpers, "bulk", bulk)
    records = [UserIncrementRecord(tenant_id=1, user_id=42, user_name="fixture", timestamp=1, es_id="user_42")]
    if owned:
        table.insert_records_sync(records)
        assert bulk.call_args.args[1][0]["_id"] == "global_user_1_42"
    else:
        with pytest.raises(ValueError):
            table.insert_records_sync(records)
        bulk.assert_not_called()
    query = table._es_client_sync.search.call_args.kwargs["body"]["query"]
    assert TelemetryReadScope(1).es_filter() in query["bool"]["filter"]
    assert table._es_client_sync.mget.call_args.kwargs["source"] is False


def test_recent_root_user_write_cannot_be_copied_to_a_second_id_before_refresh(monkeypatch):
    from bisheng.telemetry.domain.mid_table import base
    from bisheng.telemetry.domain.mid_table.user_increment import UserIncrement, UserIncrementRecord

    table = UserIncrement.model_construct()
    table._es_client_sync = SimpleNamespace(
        mget=MagicMock(
            return_value={"docs": [{"_id": "user_42", "found": True}, {"_id": "global_user_1_42", "found": False}]}
        ),
        search=MagicMock(return_value={"hits": {"hits": []}}),
    )
    bulk = MagicMock()
    monkeypatch.setattr(base.helpers, "bulk", bulk)
    records = [UserIncrementRecord(tenant_id=1, user_id=42, user_name="fixture", timestamp=1, es_id="user_42")]
    with pytest.raises(ValueError, match="retry after refresh"):
        table.insert_records_sync(records)
    bulk.assert_not_called()
    queries = [call.kwargs["body"]["query"] for call in table._es_client_sync.search.call_args_list]
    assert "must_not" in queries[1]["bool"]


@pytest.mark.parametrize("flag", [None, "timed_out", "failed_shards"])
@pytest.mark.parametrize("empty", [False, True])
def test_global_user_cursor_rejects_incomplete_es_response(flag, empty):
    """AC-03/08/39: only a complete Root search may provide the legacy cursor."""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
    from bisheng.telemetry.domain.mid_table.user_increment import UserIncrement

    response = {
        "timed_out": flag == "timed_out",
        "_shards": {"failed": 1 if flag == "failed_shards" else 0},
        "hits": {"hits": [] if empty else [{"_source": {"timestamp": 123}}]},
    }
    table = UserIncrement.model_construct()
    table._es_client_sync = SimpleNamespace(search=Mock(return_value=response))
    if flag:
        with pytest.raises(RuntimeError, match="incomplete"):
            table.get_latest_record_time_sync()
    else:
        assert table.get_latest_record_time_sync() == (None if empty else 123)
    assert table._es_client_sync.search.call_args.kwargs["body"]["query"] == TelemetryReadScope(1).es_filter()
