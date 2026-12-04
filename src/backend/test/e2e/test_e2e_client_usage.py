"""Client usage API-chain E2E, isolated from all deployment resources.

覆盖 AC: AC-01, AC-02, AC-03, AC-04, AC-05, AC-06, AC-07, AC-08, AC-09,
AC-10, AC-11, AC-12, AC-13, AC-14, AC-15, AC-16, AC-17, AC-18, AC-19,
AC-20, AC-21, AC-22, AC-24, AC-25, AC-26, AC-27, AC-28, AC-29, AC-30,
AC-31, AC-32, AC-33, AC-34, AC-35, AC-36, AC-37, AC-38, AC-40, AC-41.

Real: HTTP routes, DTO/prefixed logger serialization, raw ES reader, SQL export,
T+1 partition replacement, shared query application, ES repository and reducers.
External boundaries: identity/admin/directory lookups, ES transport and Redis.
SQLite exercises the actual DshModelCall source; this is not deployed ES,
MySQL/DM8, broker, browser or physical desktop acceptance.

Optional public-client smoke artifact: E2E_CLIENT_USAGE_OWNER_EVENTS=/path.json.
Its original DTO is validated first, then every timestamp is shifted by the same
offset into the fixed historical date, preserving all observed time differences.
"""

import json
import os
from copy import deepcopy
from datetime import timedelta
from pathlib import Path

import pytest
from elastic_transport._node._base import NodeApiResponse
from elasticsearch import ApiError

from bisheng.common.schemas.telemetry.client_usage import UsageEventBatch
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.telemetry.domain.mid_table.client_usage import ACTIVE_INTERVAL_INDEX as INTERVAL_INDEX
from bisheng.telemetry.domain.mid_table.client_usage import CLIENT_ACTIVITY_INDEX as ACTIVITY_INDEX
from bisheng.telemetry.domain.mid_table.client_usage import MODEL_CALL_INDEX
from bisheng.telemetry.domain.services.client_usage_sync import ClientUsageSyncService
from test.e2e.helpers.api import assert_resp_200
from test.e2e.helpers.auth import auth_headers
from test.e2e.helpers.client_usage import (
    ALL_METRICS,
    MS,
    PREFIX,
    QUERY_PATH,
    RAW_INDEX,
    START,
    USAGE_INDICES,
    capture,
    isolated_usage,
    span,
    submission,
)


@pytest.fixture
async def usage(monkeypatch, tmp_path):
    async with isolated_usage(monkeypatch, tmp_path) as harness:
        yield harness


class TestE2EClientUsage:
    async def test_model_names_come_from_same_call_telemetry_without_billing_changes(self, usage):
        """AC-09/18/40: scoped call-time labels survive T+1 and API replay."""
        from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
        from bisheng.common.schemas.telemetry.base_telemetry_schema import BaseTelemetryEvent, UserContext
        from bisheng.common.schemas.telemetry.event_data_schema import ModelInvokeEventData

        usage.add_call(key="unlabelled", at=MS + 1_000)
        usage.add_call(key="named")
        before = usage.billing_snapshot()
        await usage.ingest([capture()])
        for tenant, name in [(6, "name-at-invocation"), (1, "foreign-name")]:
            raw = BaseTelemetryEvent(
                event_type=BaseTelemetryTypeEnum.MODEL_INVOKE,
                user_context=UserContext(tenant_id=tenant, user_id=42, user_name=PREFIX + "member"),
                # Receipt and end may be after the queried start-date partition.
                timestamp=MS // 1000 + 2 * 86400,
                trace_id="parent-trace-not-the-call-id",
                event_data=ModelInvokeEventData(
                    request_id=PREFIX + "named",
                    model_id=8,
                    model_name=name,
                    model_type="llm",
                    model_server_id=3,
                    model_server_name="provider-at-call",
                    app_id=PREFIX + "app",
                    app_name="test",
                    app_type=ApplicationTypeEnum.DSH_DESKTOP,
                    start_time=MS // 1000 + 60,
                    end_time=MS // 1000 + 86401,
                    first_token_cost_time=1,
                    status="success",
                    is_stream=True,
                    input_token=1000,
                    output_token=200,
                    cache_token=600,
                    total_token=1200,
                ),
            )
            usage.raw.index(index=RAW_INDEX, id=raw.event_id, document=raw.model_dump(mode="json"))
        usage.sync_model_calls()
        first = await usage.query(metrics=["tokens"], group_by="model")
        assert first["totals"]["tokens"]["value"] == 2400
        assert first["token_models"][0]["model_name"] == "name-at-invocation"
        assert first["groups"][0]["name"] == "name-at-invocation"
        ids = usage.document_ids(MODEL_CALL_INDEX)
        usage.sync_model_calls()
        assert usage.document_ids(MODEL_CALL_INDEX) == ids
        assert (await usage.query(metrics=["tokens"], group_by="model"))["totals"] == first["totals"]
        assert usage.billing_snapshot() == before
        other = await usage.query(tenant=1, metrics=["tokens"], group_by="model")
        assert other["token_models"] == []

    async def test_concurrent_roots_failed_tokens_and_replay(self, usage):
        """AC-01/02/05/12/13/15/18/20/21/24/25/35/40/41: full vertical chain."""
        events = [
            capture(),
            submission("a"),
            submission("b"),
            span("driver-a", "a", MS + 60_000, MS + 660_000),
            span("driver-b", "b", MS + 60_000, MS + 660_000),
            span("child", "a", MS + 120_000, MS + 420_000, agent="child", parent="a", kind="tool"),
            span("model", "a", MS + 60_000, MS + 660_000, kind="model"),
        ]
        usage.add_call()
        await usage.ingest(events)
        await usage.ingest(events)
        raw = usage.documents(RAW_INDEX)
        assert len(raw) == len(events)
        for document in raw:
            assert document["user_context"]["tenant_id"] == 6
            assert document["user_context"]["user_id"] == 42
            assert document["timestamp"] < 10**11  # Existing seconds contract.
            assert len(document["event_id"]) == 64
            assert all(key.startswith(document["event_type"] + "_") for key in document["event_data"])
            assert "text" not in document["event_data"]
        usage.sync()
        first = await usage.query(user_ids=[42])
        assert {metric: value["value"] for metric, value in first["totals"].items()} == {
            "tokens": 1200,
            "active_submissions": 2,
            "absolute_active_seconds": 1200,
            "relative_active_seconds": 600,
        }
        assert all(value["availability"] == "complete" for value in first["totals"].values())
        assert [
            first["token_breakdown"][key]["value"] for key in ("input_without_cache_read", "cache_read", "output")
        ] == [
            400,
            600,
            200,
        ]
        assert first["token_breakdown"]["cache_creation"]["value"] == 100
        assert first["token_models"][0]["tokens"]["value"] == 1200
        assert first["freshness"]["data_through"] == "2026-12-01T00:00:00+08:00"
        assert first["freshness"]["last_sync_at"]
        assert [row["status"] for row in usage.documents(MODEL_CALL_INDEX)] == ["FAILED"]
        assert len(usage.documents(INTERVAL_INDEX)) == 2
        assert len(usage.documents(ACTIVITY_INDEX)) == 3  # Capture is not a round.
        before = {index: usage.document_ids(index) for index in USAGE_INDICES}
        stale = {**usage.documents(MODEL_CALL_INDEX)[0], "doc_key": PREFIX + "stale"}
        usage.business.index(index=MODEL_CALL_INDEX, id=stale["doc_key"], document=stale)
        usage.sync()
        assert {index: usage.document_ids(index) for index in USAGE_INDICES} == before
        assert (await usage.query(user_ids=[42]))["totals"] == first["totals"]
        assert usage.billing_snapshot() == [(PREFIX + "call", "FAILED", 1000, 200, 1200, 1777)]

    @pytest.mark.parametrize("write,split_available", [(None, True), (600, False)])
    async def test_cache_write_unknown_and_contradiction(self, usage, write, split_available):
        """AC-12/15/17: unknown write preserves the split; inconsistent cache is explicit."""
        usage.add_call(write=write)
        usage.sync_model_calls()
        result = await usage.query(metrics=["tokens"])
        assert result["totals"]["tokens"]["value"] == 1200
        for key, expected in (("input_without_cache_read", 400), ("cache_read", 600), ("output", 200)):
            value = result["token_breakdown"][key]
            assert value["value"] == (expected if split_available else None)
            if not split_available:
                assert "cache_inconsistent" in value["reasons"]
        creation = result["token_breakdown"]["cache_creation"]
        assert creation["value"] == write
        assert ("cache_write_unknown" if split_available else "cache_inconsistent") in creation["reasons"]

    async def test_hour_groups_department_intersection_and_global_paging(self, usage):
        """AC-27/29/30/31/32/33/34/35/37: hours, scopes and full-scope totals."""
        at = MS + (9 * 60 + 55) * 60_000
        await usage.ingest(
            [
                capture(),
                submission("a", at=at),
                span("a", "a", at, at + 600_000),
                span("b", "b", at, at + 600_000),
            ]
        )
        await usage.ingest([capture(), span("other", "other", at, at + 300_000)], user=43)
        await usage.ingest([capture()], user=44)
        usage.add_call(at=at)
        usage.add_call(key="second", user=43, at=at, incoming=200, outgoing=0, read=0, write=0, status="CANCELLED")
        usage.sync()
        options = {
            "granularity": "hour",
            "group_by": "member",
            "include_zero_members": True,
            "sort": {"metric": "tokens", "direction": "desc"},
            "limit": 1,
        }
        first = await usage.query(**options)
        second = await usage.query(**{**options, "offset": 1})
        zero = await usage.query(**{**options, "offset": 2})
        assert [item["groups"][0]["group_id"] for item in (first, second, zero)] == ["42", "43", "44"]
        assert all(item["total_groups"] == 3 for item in (first, second, zero))
        assert first["totals"] == second["totals"] == zero["totals"]
        assert first["totals"]["tokens"]["value"] == 1400
        assert first["totals"]["absolute_active_seconds"]["value"] == 1500
        assert first["totals"]["relative_active_seconds"]["value"] == 900
        assert len(first["buckets"]) == 24
        assert [first["buckets"][hour]["metrics"]["relative_active_seconds"]["value"] for hour in (9, 10)] == [600, 300]
        assert sum(cell["metrics"]["relative_active_seconds"]["value"] for cell in first["buckets"]) == 900
        assert first["peak"] == second["peak"] == zero["peak"]
        assert zero["groups"][0]["metrics"]["tokens"]["value"] == 0
        assert zero["groups"][0]["metrics"]["relative_active_seconds"]["value"] == 0
        overlapping = await usage.query(
            metrics=["tokens"],
            group_by="department",
            per_capita=True,
            department_scopes=[{"department_id": 10, "mode": "SUBTREE"}, {"department_id": 11, "mode": "DIRECT"}],
        )
        assert overlapping["groups_overlap"] is True
        assert overlapping["totals"]["tokens"]["value"] == 1400
        assert [row["metrics"]["tokens"]["value"] for row in overlapping["groups"]] == [1400, 1200]
        assert overlapping["per_capita"]["groups"]["10:SUBTREE"]["tokens"]["value"] == pytest.approx(1400 / 3)
        direct = await usage.query(metrics=["tokens"], department_scopes=[{"department_id": 10, "mode": "DIRECT"}])
        assert direct["totals"]["tokens"]["value"] == 200
        intersection = await usage.query(
            metrics=["tokens"], user_ids=[42], department_scopes=[{"department_id": 10, "mode": "DIRECT"}]
        )
        assert intersection["totals"]["tokens"]["value"] == 0

    async def test_legacy_missing_null_and_explicit_tenants(self, usage):
        """AC-05/06/07/08/09/10/31: old facts stay tenant 1 without member remapping."""
        await usage.ingest([capture(), submission("explicit-child")])
        await usage.ingest([capture(), submission("explicit-root")], tenant=1, user=9)
        original = next(row for row in usage.documents(RAW_INDEX) if row["event_type"] == "dsh_user_submission")
        for suffix, tenant in (("missing", "missing"), ("null", None), ("zero", 0)):
            row = deepcopy(original)
            row["event_id"] = PREFIX + suffix
            row["event_data"]["dsh_user_submission_submission_id"] = PREFIX + suffix
            if tenant == "missing":
                row["user_context"].pop("tenant_id")
            else:
                row["user_context"]["tenant_id"] = tenant
            usage.raw.index(index=RAW_INDEX, id=PREFIX + suffix, document=row)
        usage.add_call()
        usage.sync(tenant=1)
        usage.sync()
        base = usage.documents(MODEL_CALL_INDEX)[0]
        for suffix, tenant, amount in (("legacy-missing", "missing", 7), ("legacy-null", None, 8), ("illegal", 0, 900)):
            row = {
                **deepcopy(base),
                "doc_key": PREFIX + suffix,
                "request_id": PREFIX + suffix,
                "user_id": "99",  # No current directory membership in either tenant.
                "user_name": PREFIX + "historical-member",
                "input_tokens": amount,
                "output_tokens": 0,
                "total_tokens": amount,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
            }
            if tenant == "missing":
                row.pop("tenant_id")
            else:
                row["tenant_id"] = tenant
            usage.business.index(index=MODEL_CALL_INDEX, id=row["doc_key"], document=row)
        root = await usage.query(tenant=1, metrics=["tokens", "active_submissions"], group_by="member")
        child = await usage.query(metrics=["tokens", "active_submissions"], group_by="member")
        assert root["scope"]["tenant_id"] == 1 and child["scope"]["tenant_id"] == 6
        assert root["totals"]["tokens"]["value"] == 15
        assert root["totals"]["active_submissions"]["value"] == 3
        assert "99" in {row["group_id"] for row in root["groups"]}
        assert child["totals"]["tokens"]["value"] == 1200
        assert child["totals"]["active_submissions"]["value"] == 1
        assert "99" not in {row["group_id"] for row in child["groups"]}
        # The raw predicate itself must select only matching facts, before reduction.
        assert any(
            "user_context.tenant_id" in json.dumps(body)
            for method, path, body in usage.raw_wire.requests
            if path.endswith("/_search")
        )
        assert any(
            '"tenant_id"' in json.dumps(body)
            for method, path, body in usage.business_wire.requests
            if path.endswith("/_search")
        )

    async def test_permission_and_submission_contract_are_paired(self, usage):
        """F001 AC-05/08/11/19/38, F002 AC-24: reject roles and forged fields."""
        await usage.ingest([capture(), submission("allowed")])
        usage.sync()
        assert (await usage.query(user_ids=[42]))["totals"]["active_submissions"]["value"] == 1
        before = len(usage.raw_wire.documents)
        for extra in (
            {"tenant_id": 1},
            {"user_id": 9},
            {"text": "private-sentinel"},
            {"arguments": {"private-sentinel": True}},
        ):
            response = await usage.post_events([{**submission("rejected"), **extra}])
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "usage_invalid_events"
            assert "private-sentinel" not in response.text
        assert len(usage.raw_wire.documents) == before
        response = await usage.client.post(usage.ingest_path, json={"version": 1, "events": [submission("no-auth")]})
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "invalid_access_token"
        for role in ("member", "tenant-admin", "narrow-admin"):
            count = len(usage.business_wire.requests)
            response = await usage.client.post(
                QUERY_PATH, json=usage.query_body(), headers=auth_headers(usage.token(role=role))
            )
            assert response.status_code == 403
            assert response.json()["error"]["code"] == "usage_scope_denied"
            assert "data" not in response.json()
            assert len(usage.business_wire.requests) == count
        for change in ({"tenant_id": 1}, {"group_by": "model"}, {"end_at": START.isoformat()}):
            response = await usage.client.post(
                QUERY_PATH, json=usage.query_body(**change), headers=auth_headers(usage.token())
            )
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "usage_invalid_query"

    async def test_unknown_usage_gap_and_unsynced_period_are_not_zero(self, usage):
        """AC-01/14/16/22/28/36/38: confirmed subtotal, gaps and unknown support."""
        await usage.ingest(
            [
                capture(),
                submission("cancelled"),
                {
                    "event_type": "dsh_agent_span",
                    "span_id": PREFIX + "unresolved",
                    "agent_session_id": PREFIX + "orphan",
                    "span_type": "driver",
                    "boundary_kind": "gap",
                    "started_at_ms": MS + 1000,
                    "observed_at_ms": MS + 10_000,
                    "partial_reason": "root_unresolved",
                },
            ]
        )
        usage.add_call(read=None)
        usage.add_call(key="unknown", incoming=None, outgoing=None, read=None, write=None, status="USAGE_UNKNOWN")
        usage.sync()
        result = await usage.query(user_ids=[42], include_previous=True)
        assert result["totals"]["tokens"]["value"] == 1200
        assert result["totals"]["tokens"]["availability"] == "partial"
        assert "usage_unknown" in result["totals"]["tokens"]["reasons"]
        assert result["token_breakdown"]["cache_read"]["value"] is None
        assert result["totals"]["active_submissions"]["value"] == 1
        for metric in ("absolute_active_seconds", "relative_active_seconds"):
            assert result["totals"][metric]["value"] is None
            assert "root_unresolved" in result["totals"][metric]["reasons"]
        assert result["previous"]["totals"]["tokens"]["value"] is None
        assert result["previous"]["changes"]["tokens"]["rate"] is None
        empty = await usage.query(
            start_at=(START + timedelta(days=1)).isoformat(), end_at=(START + timedelta(days=2)).isoformat()
        )
        assert all(value["value"] is None for value in empty["totals"].values())
        assert empty["freshness"]["data_through"] is None

    async def test_cross_day_waits_and_half_open_ranges(self, usage):
        """AC-26/27/29/35: subtract waits before day/hour/query intersection."""
        midnight = MS + 86_400_000
        await usage.ingest(
            [
                capture(),
                capture(at=midnight, key="next-day"),
                submission("before", at=midnight - 1),
                submission("at-end", at=midnight),
                span("cross-day", "root", midnight - 300_000, midnight + 300_000),
                span("waiting", "root", midnight - 120_000, midnight + 120_000, kind="wait_user"),
            ]
        )
        usage.sync(end_date="2026-12-02")
        first = await usage.query(user_ids=[42])
        second = await usage.query(
            user_ids=[42], start_at="2026-12-01T00:00:00+08:00", end_at="2026-12-02T00:00:00+08:00"
        )
        for result in (first, second):
            assert result["totals"]["active_submissions"]["value"] == 1
            assert result["totals"]["absolute_active_seconds"]["value"] == 180
            assert result["totals"]["relative_active_seconds"]["value"] == 180
        clipped = await usage.query(
            user_ids=[42], start_at="2026-11-30T23:57:00+08:00", end_at="2026-12-01T00:03:00+08:00", granularity="hour"
        )
        assert clipped["totals"]["relative_active_seconds"]["value"] == 120
        assert [cell["metrics"]["relative_active_seconds"]["value"] for cell in clipped["buckets"]] == [60, 60]

    async def test_external_failures_keep_queued_semantics_and_replay(self, usage, caplog):
        """AC-02/03/20/40: ordinary acceptance and failed T+1 remain diagnosable."""
        usage.raw_wire.fail_creates = True
        response = await usage.post_events([submission("dropped")])
        assert assert_resp_200(response) == {"accepted_count": 1, "ingest_status": "queued"}
        await usage.drain()
        assert not usage.documents(RAW_INDEX)
        assert "Telemetry event dropped" in caplog.text
        usage.raw_wire.fail_creates = False
        await usage.ingest([capture()])
        usage.add_call()
        usage.business_wire.fail_bulk = True
        with pytest.raises(ApiError):
            usage.sync_model_calls()
        failed = await usage.query(metrics=["tokens"])
        assert failed["totals"]["tokens"]["value"] is None
        assert "sync_failed" in failed["totals"]["tokens"]["reasons"]
        usage.business_wire.fail_bulk = False
        usage.sync()
        replay = await usage.query(user_ids=[42])
        assert replay["totals"]["tokens"]["value"] == 1200
        assert len(usage.documents(MODEL_CALL_INDEX)) == 1

    @pytest.mark.parametrize("failure", [{"timed_out": True}, {"timed_out": False, "_shards": {"failed": 1}}])
    @pytest.mark.parametrize("path", ["raw", "partition", "query"])
    async def test_incomplete_es_read_preserves_facts_and_rejects_success(self, usage, monkeypatch, failure, path):
        """AC-02/03/08/38/40: real SDK flags fail tasks/HTTP without erasing an existing day."""
        await usage.ingest(
            [capture(), submission("keep-existing"), span("keep-driver", "keep-existing", MS + 60_000, MS + 120_000)]
        )
        usage.sync()
        baseline = await usage.query(metrics=["active_submissions"], user_ids=[42])
        assert baseline["totals"]["active_submissions"]["availability"] == "complete", baseline["totals"]
        before = usage.documents(ACTIVITY_INDEX)
        wire = usage.raw_wire if path == "raw" else usage.business_wire
        original = wire.request

        def incomplete(config, method, target, encoded):
            response = original(config, method, target, encoded)
            index = RAW_INDEX if path == "raw" else ACTIVITY_INDEX
            if target.split("?")[0].endswith(f"/{index}/_search"):
                value = json.loads(response.body)
                value.update(failure)
                value["hits"]["hits"] = []
                return NodeApiResponse(response.meta, json.dumps(value).encode())
            return response

        monkeypatch.setattr(wire, "request", incomplete)
        if path == "query":
            response = await usage.client.post(
                QUERY_PATH,
                headers=auth_headers(usage.token()),
                json=usage.query_body(metrics=["active_submissions"], user_ids=[42]),
            )
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "usage_dependency_unavailable"
        else:
            with tenant_execution_scope(6), pytest.raises(RuntimeError, match="incomplete"):
                ClientUsageSyncService().sync_client_activity(6, "2026-11-30", "2026-12-01")
        assert usage.documents(ACTIVITY_INDEX) == before

        monkeypatch.setattr(wire, "request", original)
        if path != "query":
            failed = await usage.query(metrics=["active_submissions"], user_ids=[42])
            assert "sync_failed" in failed["totals"]["active_submissions"]["reasons"]
        with tenant_execution_scope(6):
            ClientUsageSyncService().sync_client_activity(6, "2026-11-30", "2026-12-01")
        recovered = await usage.query(metrics=["active_submissions"], user_ids=[42])
        assert recovered["totals"]["active_submissions"]["value"] == 1
        assert recovered["totals"]["active_submissions"]["availability"] == "complete"

    async def test_public_client_owner_artifact(self, usage):
        """AC-04/20/21/24/41: optional real public-owner output through this chain."""
        artifact = os.environ.get("E2E_CLIENT_USAGE_OWNER_EVENTS")
        if not artifact:
            pytest.skip("Set E2E_CLIENT_USAGE_OWNER_EVENTS for the actual public-client owner artifact")
        original = json.loads(Path(artifact).read_text())
        UsageEventBatch.model_validate(original)  # Exact original wire contract first.
        events = deepcopy(original["events"])
        keys = ("accepted_at_ms", "observed_at_ms", "started_at_ms", "ended_at_ms")
        offset = MS - min(event[key] for event in events for key in keys if event.get(key) is not None)
        for event in events:
            for key in keys:
                if event.get(key) is not None:
                    event[key] += offset
            for key in (
                "collector_instance_id",
                "submission_id",
                "span_id",
                "agent_session_id",
                "root_session_id",
                "parent_session_id",
                "related_call_id",
            ):
                if event.get(key) is not None:
                    event[key] = PREFIX + event[key]
        assert len(events) == 4
        driver = next(event for event in events if event.get("span_type") == "driver")
        model = next(event for event in events if event.get("span_type") == "model")
        assert driver["started_at_ms"] <= model["started_at_ms"] <= model["ended_at_ms"] <= driver["ended_at_ms"]
        await usage.ingest(events)
        await usage.ingest(events)
        usage.sync()
        result = await usage.query(user_ids=[42], metrics=ALL_METRICS[1:])
        assert result["totals"]["active_submissions"]["value"] == 1
        expected = (driver["ended_at_ms"] - driver["started_at_ms"]) / 1000
        assert expected > 0
        assert result["totals"]["absolute_active_seconds"]["value"] == expected
        assert result["totals"]["relative_active_seconds"]["value"] == expected
        assert len(usage.documents(RAW_INDEX)) == 4
        assert len(usage.documents(INTERVAL_INDEX)) == 1
        assert usage.document_ids(ACTIVITY_INDEX)
