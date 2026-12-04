"""F002 覆盖 AC: AC-02, AC-03, AC-09, AC-10, AC-11, AC-16, AC-17, AC-22, AC-23, AC-25."""

from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest

from bisheng.telemetry.domain.mid_table.client_usage import CLIENT_ACTIVITY_INDEX
from bisheng.telemetry.domain.repositories.client_usage_raw import ClientUsageRawRepository
from bisheng.telemetry.domain.services.client_usage_sync import ClientUsageSyncService, iter_stat_days


def submission(**changes):
    _, start, _ = next(iter_stat_days("2026-11-30", "2026-12-01"))
    return {
        "tenant_id": 6,
        "user_id": 42,
        "user_name": "fixture",
        "schema_version": 1,
        "capture_version": 1,
        "event_type": "dsh_user_submission",
        "submission_id": "same-id",
        "agent_session_id": "agent",
        "root_session_id": "root",
        "accepted_at_ms": start + 1001,
        "query_text": "  中文\n原文  ",
        "has_attachment": True,
        "user_department_infos": [{"department_id": 4, "department_name": "当时部门"}],
        **changes,
    }


class Table:
    def __init__(self):
        self.partitions = {}

    def replace_day_sync(self, tenant_id, day, records):
        rows = list(records)
        self.partitions[(tenant_id, day)] = {row["doc_key"]: row for row in rows}
        return len(self.partitions[(tenant_id, day)])


@pytest.mark.parametrize("query", ["  中文\n原文  ", "", None])
def test_original_activity_job_copies_details_and_stable_identity(query):
    rows = [submission(query_text=query), submission(user_id=43, query_text="other user")]
    table, results = Table(), []

    def table_factory(index):
        assert index == CLIENT_ACTIVITY_INDEX
        return table

    def events(tenant, kinds, start, end):
        assert tenant == 6 and kinds == ("dsh_user_submission", "dsh_client_capture")
        yield from deepcopy(rows)
        yield {
            "tenant_id": 6,
            "user_id": 42,
            "schema_version": 1,
            "capture_version": 1,
            "event_type": "dsh_client_capture",
            "observed_at_ms": start,
            "collector_instance_id": "fixture-instance",
            "runtime": "web",
        }

    service = ClientUsageSyncService(
        raw=SimpleNamespace(events=events),
        table_factory=table_factory,
        results=SimpleNamespace(record=lambda *args, **kwargs: results.append(kwargs) or True),
        now_ms=lambda: 1796256000000,
    )
    service.sync_client_activity(6, "2026-11-30", "2026-12-01")
    first = deepcopy(table.partitions[(6, date(2026, 11, 30))])
    items = [row for row in first.values() if row["record_kind"] == "submission"]
    assert len(items) == 2 and items[0]["doc_key"] != items[1]["doc_key"]
    assert items[0]["query_text"] == query and items[0]["has_attachment"] is True
    assert items[0]["event_time_ms"] == rows[0]["accepted_at_ms"]
    assert items[0]["agent_session_id"] == "agent" and items[0]["root_session_id"] == "root"
    assert items[0]["org_basis"] == "captured_at_ingest"
    assert items[0]["user_department_infos"] == rows[0]["user_department_infos"]
    capture = next(row for row in first.values() if row["record_kind"] == "capture")
    assert "query_text" not in capture and "has_attachment" not in capture
    rows.append(submission(submission_id="late-input", query_text="late"))
    service.sync_client_activity(6, "2026-11-30", "2026-12-01")
    second = table.partitions[(6, date(2026, 11, 30))]
    assert first.keys() < second.keys() and all(second[key] == value for key, value in first.items())
    assert all(item["outcome"] == "success" for item in results)


def test_activity_raw_pages_are_smaller_without_changing_span_pages():
    calls = []

    class Source:
        indices = property(lambda self: self)

        def get_mapping(self, **kwargs):
            return {
                "raw": {"mappings": {"properties": {"user_context": {"properties": {"tenant_id": {"type": "long"}}}}}}
            }

        def search(self, *, index, body):
            calls.append(deepcopy(body))
            return {"hits": {"hits": []}}

    raw = ClientUsageRawRepository(Source())
    list(raw.events(6, ("dsh_user_submission", "dsh_client_capture"), 0, 1000))
    list(raw.events(6, ("dsh_agent_span",), 0, 1000, spans=True))
    assert [body["size"] for body in calls] == [100, 1000]
