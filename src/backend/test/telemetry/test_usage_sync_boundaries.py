"""AC-02, AC-05, AC-06, AC-07, AC-08, AC-10, AC-27, AC-30, AC-32, AC-40."""

import importlib.util
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlmodel import Session

from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    get_current_tenant_id,
    is_strict_tenant_filter,
    is_tenant_filter_bypassed,
    tenant_execution_scope,
)
from bisheng.telemetry.domain.mid_table.base import BaseMidTable, tenant_mapping_updates
from bisheng.telemetry.domain.repositories.client_usage_raw import ClientUsageRawRepository


def test_existing_safe_tenant_types_are_not_forced_to_keyword():
    for kind in ["long", "integer", "keyword"]:
        assert tenant_mapping_updates({"index": {"mappings": {"properties": {"tenant_id": {"type": kind}}}}}) == []
    assert tenant_mapping_updates({"index": {"mappings": {"properties": {}}}}) == ["index"]


@pytest.mark.parametrize("disabled", [False, "false"])
def test_missing_tenant_cannot_be_added_over_ignored_legacy_source(disabled):
    with pytest.raises(ValueError):
        tenant_mapping_updates({"index": {"mappings": {"dynamic": disabled, "properties": {}}}})
    for root, user in [(disabled, {}), (True, {"dynamic": disabled})]:
        with pytest.raises(ValueError):
            ClientUsageRawRepository._mapping_updates(
                {"raw": {"mappings": {"dynamic": root, "properties": {"user_context": user}}}}
            )


def test_inner_dynamic_override_and_preexisting_indexed_field_are_safe():
    # Inner objects explicitly override inherited dynamic; no document scan/rewrite.
    assert ClientUsageRawRepository._mapping_updates(
        {"raw": {"mappings": {"dynamic": False, "properties": {"user_context": {"dynamic": True}}}}}
    ) == ["raw"]
    assert (
        tenant_mapping_updates(
            {"index": {"mappings": {"dynamic": False, "properties": {"tenant_id": {"type": "keyword"}}}}}
        )
        == []
    )


def test_sdk_response_wrapper_is_unwrapped_before_mapping_checks():
    assert tenant_mapping_updates(SimpleNamespace(body={"index": {"mappings": {"properties": {}}}})) == ["index"]
    assert ClientUsageRawRepository._mapping_updates(
        SimpleNamespace(body={"raw": {"mappings": {"properties": {"user_context": {}}}}})
    ) == ["raw"]


@pytest.mark.parametrize(
    "mapping",
    [
        {"properties": {"tenant_id": {"type": "long", "null_value": 6}}},
        {"properties": {"tenant_id": {"type": "keyword", "index": False}}},
        {"enabled": False},
        {"properties": {"tenant_id": {"type": "text"}}},
    ],
)
def test_unsafe_tenant_mapping_is_rejected(mapping):
    with pytest.raises(ValueError):
        tenant_mapping_updates({"index": {"mappings": mapping}})


def test_legacy_raw_reader_uses_statistics_es(monkeypatch):
    from bisheng.telemetry.domain.mid_table import base

    target, source = MagicMock(), MagicMock()
    source.search.return_value = {"hits": {"hits": [{"_id": "one"}]}}
    monkeypatch.setattr(base, "get_statistics_es_connection_sync", lambda: source)
    table = BaseMidTable.model_construct()
    table._es_client_sync = target
    assert table.search_from_base_sync(body={}) == [{"_id": "one"}]
    target.search.assert_not_called()
    source.search.assert_called_once()


def test_raw_cross_day_query_uses_span_overlap_not_receipt_date():
    class Source:
        def __init__(self):
            self.indices = self

        def get_mapping(self, **kwargs):
            return {
                "raw": {
                    "mappings": {
                        "properties": {
                            "user_context": {"type": "object", "properties": {"tenant_id": {"type": "long"}}}
                        }
                    }
                }
            }

        def search(self, *, index, body):
            self.body = body
            return {
                "hits": {
                    "hits": [
                        {
                            "_id": "one",
                            "sort": [2000, "one"],
                            "_source": {
                                "event_id": "one",
                                "event_type": "dsh_agent_span",
                                "timestamp": 2000,
                                "user_context": {"tenant_id": 6, "user_id": 42},
                                "event_data": {
                                    "dsh_agent_span_started_at_ms": 100,
                                    "dsh_agent_span_ended_at_ms": 900,
                                    "dsh_agent_span_observed_at_ms": 900,
                                },
                            },
                        }
                    ]
                }
            }

    source = Source()
    rows = list(ClientUsageRawRepository(source).events(6, ("dsh_agent_span",), 500, 1000, spans=True))
    assert rows[0]["started_at_ms"] == 100 and rows[0]["tenant_id"] == 6
    filters = source.body["query"]["bool"]["filter"]
    assert filters[0] == {"term": {"user_context.tenant_id": 6}}
    closed = filters[2]["bool"]["should"][0]["bool"]["filter"]
    assert {"range": {"event_data.dsh_agent_span_started_at_ms": {"lt": 1000}}} in closed
    assert {"range": {"event_data.dsh_agent_span_ended_at_ms": {"gt": 500}}} in closed


@pytest.mark.parametrize(
    "user",
    [
        {"type": "nested", "properties": {"tenant_id": {"type": "long"}}},
        {"enabled": False},
        {"properties": {"tenant_id": {"type": "long", "null_value": 6}}},
    ],
)
def test_raw_scope_rejects_mapping_that_changes_missing_tenant_semantics(user):
    with pytest.raises(ValueError):
        ClientUsageRawRepository._mapping_updates({"raw": {"mappings": {"properties": {"user_context": user}}}})


def test_current_directory_is_scoped_and_keeps_zero_disabled_members(monkeypatch):
    from bisheng.database.models.department import Department, UserDepartment
    from bisheng.database.models.tenant import UserTenant
    from bisheng.department.application.statistics_directory import (
        statistics_directory_sync,
        statistics_member_departments_sync,
    )
    from bisheng.department.domain.repositories import statistics_directory as repository
    from bisheng.department.domain.schemas.directory_scope import DirectoryScope
    from bisheng.user.domain.models.user import User

    engine = create_engine("sqlite://")
    for model in [User, UserTenant, Department, UserDepartment]:
        model.__table__.create(engine)
    with bypass_tenant_filter(), Session(engine) as session:
        session.add_all(
            [
                User(user_id=42, user_name="disabled-zero", password="", delete=1),
                User(user_id=43, user_name="foreign", password=""),
            ]
        )
        session.add_all(
            [
                UserTenant(user_id=42, tenant_id=6, is_active=1, status="active"),
                UserTenant(user_id=43, tenant_id=1, is_active=1, status="active"),
            ]
        )
        session.add_all(
            [
                Department(id=2, dept_id="d2", name="Root6", tenant_id=1, path="/1/2/", parent_id=1),
                Department(id=3, dept_id="d3", name="ForeignMount", tenant_id=1, path="/1/2/3/", parent_id=2),
                Department(id=4, dept_id="d4", name="Child6", tenant_id=1, path="/1/2/4/", parent_id=2),
            ]
        )
        session.add_all(
            [
                UserDepartment(id=1, user_id=42, department_id=2),
                UserDepartment(id=2, user_id=42, department_id=4),
                UserDepartment(id=3, user_id=43, department_id=3),
            ]
        )
        session.commit()

    @contextmanager
    def sessions():
        with Session(engine) as session:
            yield session

    monkeypatch.setattr(repository, "get_sync_db_session", sessions)
    monkeypatch.setattr(
        repository.DirectoryRepository, "scope_sync", lambda tenant: DirectoryScope(tenant, 1, 2, "/1/2/", ("/1/2/3/",))
    )
    result = statistics_directory_sync(6)
    assert result["members"] == [{"user_id": "42", "user_name": "disabled-zero", "department_ids": ["2", "4"]}]
    assert {row["department_id"] for row in result["departments"]} == {"2", "4"}
    assert next(row for row in result["departments"] if row["department_id"] == "2")["parent_id"] is None
    with tenant_execution_scope(6):
        assert statistics_member_departments_sync(6, 42) == [
            {"department_id": "2", "department_name": "Root6"},
            {"department_id": "4", "department_name": "Child6"},
        ]
        assert statistics_member_departments_sync(6, 43) == []
        assert get_current_tenant_id() == 6


def test_application_union_only_adds_tenant_for_telemetry_opt_in():
    from bisheng.database.models.flow import FlowDao

    with tenant_execution_scope(6):
        plain = FlowDao._build_apps_subquery()
        telemetry = FlowDao._build_apps_subquery(include_tenant=True)
    assert len(plain.c) == 10 and "tenant_id" not in plain.c
    assert len(telemetry.c) == 11 and "tenant_id" in telemetry.c


@pytest.fixture
def worker_module(monkeypatch):
    class Task:
        def __init__(self, function, name):
            self.function, self.name = function, name
            self.stack = [SimpleNamespace(headers={}, called_directly=True)]

        @property
        def request(self):
            return self.stack[-1]

        def run(self, **kwargs):
            return self.function(self, **kwargs)

        def push_request(self, **kwargs):
            self.stack.append(SimpleNamespace(**kwargs))

        def pop_request(self):
            self.stack.pop()

        def apply_async(self, **kwargs):
            raise AssertionError("Test must inspect the broker boundary")

    class App:
        def task(self, *, name, **kwargs):
            return lambda function: Task(function, name)

    app = App()
    monkeypatch.setitem(sys.modules, "bisheng.worker.main", SimpleNamespace(bisheng_celery=app))
    path = Path(__file__).parents[2] / "bisheng/worker/telemetry/client_usage.py"
    spec = importlib.util.spec_from_file_location("_client_usage_worker_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module


def test_dispatch_publishes_each_tenant_under_its_own_header(worker_module, monkeypatch):
    seen = []
    monkeypatch.setattr(worker_module, "active_statistics_tenants", lambda: [1, 6])
    task = worker_module.sync_model_calls

    def publish(**kwargs):
        seen.append((get_current_tenant_id(), kwargs))
        return SimpleNamespace(id=f"queued-{len(seen)}")

    monkeypatch.setattr(task, "apply_async", publish)
    result = task.run(start_date="2026-11-30", end_date="2026-12-01")
    assert result["queued"] == 2
    assert [row[0] for row in seen] == [1, 6]
    assert [row[1]["headers"]["tenant_id"] for row in seen] == [1, 6]


def test_worker_rejects_conflicting_header_and_clears_inherited_bypass(worker_module, monkeypatch):
    seen = []

    class Service:
        def sync_model_calls(self, *args):
            seen.append((get_current_tenant_id(), is_strict_tenant_filter(), is_tenant_filter_bypassed()))
            return []

    monkeypatch.setattr(worker_module, "ClientUsageSyncService", Service)
    task = worker_module.sync_model_calls
    task.push_request(headers={"tenant_id": 1}, called_directly=False)
    try:
        with pytest.raises(ValueError):
            task.run(tenant_id=6, start_date="2026-11-30", end_date="2026-12-01")
    finally:
        task.pop_request()
    assert seen == []
    task.push_request(headers={"tenant_id": 6}, called_directly=False)
    try:
        with tenant_execution_scope(7), bypass_tenant_filter():
            task.run(tenant_id=6, start_date="2026-11-30", end_date="2026-12-01")
            assert get_current_tenant_id() == 7 and is_tenant_filter_bypassed()
    finally:
        task.pop_request()
    assert seen == [(6, True, False)]
