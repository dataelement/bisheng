"""F002 isolated API E2E: real ingest, ES SDK, T+1, detail service and router.

The F001 helper owns fresh in-memory ES wire nodes, Redis and a temporary SQLite
file, and cleans only its test namespace before and after every test. External
identity resolution is explicit fixture identity, not production JWT/FGA proof.
No deployed middleware, services or real user data are accessed.
"""

import hashlib
import json
import os
from copy import deepcopy
from datetime import timedelta
from pathlib import Path

import pytest

from bisheng.common.schemas.telemetry.client_usage import UsageEventBatch
from bisheng.telemetry.domain.mid_table.client_usage import CLIENT_ACTIVITY_INDEX as ACTIVITY_INDEX
from bisheng.telemetry_search.domain.repositories import submission_details
from test.e2e.helpers.api import assert_resp_200
from test.e2e.helpers.auth import auth_headers
from test.e2e.helpers.client_usage import (
    MS,
    PREFIX,
    RAW_INDEX,
    START,
    capture,
    isolated_usage,
    submission,
)

PATH = "/api/v1/dsh/usage-analytics/submissions/query"


@pytest.fixture
async def usage(monkeypatch, tmp_path):
    async with isolated_usage(monkeypatch, tmp_path) as harness:
        # Reuse the helper's async ES SDK transport, not a service/repo mock.
        from bisheng.telemetry_search.domain.repositories import usage_analytics

        monkeypatch.setattr(submission_details, "get_es_connection", usage_analytics.get_es_connection)
        yield harness


def parameters(**changes):
    return {
        "start_at": START.isoformat(),
        "end_at": (START + timedelta(days=1)).isoformat(),
        "limit": 2,
        **changes,
    }


async def query(usage, *, tenant=6, user=None, role="admin", **changes):
    return await usage.client.post(
        PATH,
        json=parameters(**changes),
        headers=auth_headers(usage.token(tenant=tenant, user=user, role=role)),
    )


class TestE2EClientSubmissionDetails:
    async def test_body_attachment_identity_t1_replay_and_old_metrics(self, usage):
        """AC-01/02/03/05/06/07/09/10/11/13/16/17/23/24/25/26/28."""
        events = [
            capture(),
            submission("text", query_text="  中文\n第二段  "),
            submission("file", query_text="", has_attachment=True),
            submission("mixed", query_text="本次文本", has_attachment=True),
            submission("unavailable", query_text=None),
        ]
        await usage.ingest(events)
        await usage.ingest(events)
        # Conflicting replay retains the first event's body with the same ID.
        await usage.ingest([submission("text", query_text="must-not-replace")])
        await usage.ingest([submission("text", query_text="another-user")], user=43)
        await usage.ingest([submission("text", query_text="another-tenant")], tenant=1, user=9)
        assert len(usage.documents(RAW_INDEX)) == 7
        pending = await query(usage)  # Before the first T+1, the index does not exist.
        assert pending.status_code == 503
        assert pending.json()["error"]["code"] == "usage_dependency_unavailable"
        assert "data" not in pending.json()  # Raw acceptance never becomes a live detail read.
        usage.sync()
        usage.sync(tenant=1)
        first = assert_resp_200(await query(usage, user_ids=[42], limit=100))
        assert first["sync"]["status"] == "success"
        assert first["total"] == 4 and not first["has_more"]
        by_id = {row["submission_id"]: row for row in first["data"]}
        assert by_id[PREFIX + "text"]["query_text"] == "  中文\n第二段  "
        assert by_id[PREFIX + "file"]["query_text"] == ""
        assert by_id[PREFIX + "file"]["has_attachment"] is True
        assert by_id[PREFIX + "mixed"]["query_text"] == "本次文本"
        assert by_id[PREFIX + "mixed"]["has_attachment"] is True
        assert by_id[PREFIX + "unavailable"]["query_text"] is None
        assert all(row["tenant_id"] == 6 and row["user_id"] == "42" for row in first["data"])
        assert all(row["accepted_at_ms"] == MS + 60_000 for row in first["data"])
        assert first["timezone"] == "Asia/Shanghai"
        assert assert_resp_200(await query(usage, user_ids=[43]))["data"][0]["query_text"] == "another-user"
        assert assert_resp_200(await query(usage, tenant=1))["data"][0]["query_text"] == "another-tenant"
        old = await usage.query(metrics=["active_submissions"], user_ids=[42])
        assert old["totals"]["active_submissions"]["value"] == 4
        assert "query_text" not in json.dumps(old)
        assert "  中文" not in json.dumps(old, ensure_ascii=False)
        before = usage.document_ids(ACTIVITY_INDEX)
        usage.sync()
        assert usage.document_ids(ACTIVITY_INDEX) == before
        after = assert_resp_200(await query(usage, user_ids=[42], limit=100))["data"]
        for rows in (after, first["data"]):
            for row in rows:
                row.pop("processed_at_ms")  # The ordinary rerun updates processing time.
        assert after == first["data"]

    async def test_same_millisecond_pages_revalidate_scope_and_re_read_day(self, usage):
        """AC-02/12/14/17/18/19/20/21/22/25/28: cursor is only a position."""
        await usage.ingest([capture(), *(submission(str(i), query_text=str(i)) for i in range(7))])
        usage.sync()
        response = await query(usage)
        assert response.headers["cache-control"] == "no-store"
        first = assert_resp_200(response)
        cursor = first["next_cursor"]
        assert first["total"] == 7 and cursor
        for identity, changes, code in (
            ({"tenant": 1}, {}, "usage_invalid_query"),
            ({"user": 43}, {}, "usage_invalid_query"),
            ({}, {"limit": 3}, "usage_invalid_query"),
            ({}, {"user_ids": [42]}, "usage_invalid_query"),
            ({"role": "member"}, {}, "usage_scope_denied"),
            ({"role": "tenant-admin"}, {}, "usage_scope_denied"),
            ({"role": "narrow-admin"}, {}, "usage_scope_denied"),
        ):
            before = len(usage.business_wire.requests)
            denied = await query(usage, cursor=cursor, **identity, **changes)
            assert denied.json()["error"]["code"] == code
            assert denied.status_code == (403 if code == "usage_scope_denied" else 400)
            assert "data" not in denied.json()
            assert len(usage.business_wire.requests) == before
        replay = assert_resp_200(await query(usage, cursor=cursor))
        rows = first["data"] + replay["data"]
        page = replay
        while page["has_more"]:
            page = assert_resp_200(await query(usage, cursor=page["next_cursor"]))
            rows.extend(page["data"])
        assert len(rows) == 7 and len({row["submission_id"] for row in rows}) == 7
        assert page["next_cursor"] is None
        # A late accepted record requires re-reading the date after its normal rerun.
        await usage.ingest([submission("late", at=MS + 30_000, query_text="late正文")])
        assert assert_resp_200(await query(usage, limit=100))["total"] == 7
        usage.sync()
        reread = assert_resp_200(await query(usage, limit=100))
        assert reread["total"] == 8 and reread["data"][0]["query_text"] == "late正文"
        no_auth = await usage.client.post(PATH, json=parameters())
        assert no_auth.status_code == 401 and no_auth.json()["error"]["code"] == "invalid_access_token"

    async def test_legacy_tenant_default_has_no_roster_filter(self, usage):
        """AC-12/13/15/25: only missing/null tenant belongs to tenant 1."""
        await usage.ingest([capture(), submission("child", query_text="tenant6")])
        await usage.ingest([submission("root", query_text="tenant1")], tenant=1, user=9)
        usage.sync()
        usage.sync(tenant=1)
        source = next(row for row in usage.documents(ACTIVITY_INDEX) if row.get("submission_id") == PREFIX + "root")
        for suffix, tenant in (("missing", "missing"), ("null", None), ("zero", 0), ("other", 2)):
            row = deepcopy(source)
            row["doc_key"] = hashlib.sha256((PREFIX + suffix).encode()).hexdigest()
            row["submission_id"] = PREFIX + suffix
            row["user_id"] = "99"  # No current directory entry in either tenant.
            row["query_text"] = suffix
            if tenant == "missing":
                row.pop("tenant_id")
            else:
                row["tenant_id"] = tenant
            usage.business.index(index=ACTIVITY_INDEX, id=row["doc_key"], document=row)
        root = assert_resp_200(await query(usage, tenant=1, limit=100))
        child = assert_resp_200(await query(usage, limit=100))
        assert {row["query_text"] for row in root["data"]} == {"tenant1", "missing", "null"}
        assert all(row["tenant_id"] == 1 for row in root["data"])
        assert {row["query_text"] for row in child["data"]} == {"tenant6"}
        assert assert_resp_200(await query(usage, tenant=1, user_ids=[99]))["total"] == 2

    async def test_rejected_new_contract_never_echoes_text(self, usage):
        """AC-11/21/24/28: no metadata-only fallback or client tenant override."""
        for change in ({"tenant_id": 1}, {"has_attachment": "true"}):
            event = {**submission("invalid", query_text="private-query-sentinel"), **change}
            response = await usage.post_events([event])
            assert response.status_code == 400
            assert response.json()["error"]["code"] == "usage_invalid_events"
            assert "private-query-sentinel" not in response.text
        event = submission("missing", query_text="private-query-sentinel")
        del event["has_attachment"]
        response = await usage.post_events([event])
        assert response.status_code == 400 and response.json()["error"]["code"] == "usage_invalid_events"
        assert "private-query-sentinel" not in response.text
        assert not usage.documents(RAW_INDEX)
        response = await query(usage, tenant_id=1, query_text="private-query-sentinel")
        assert response.status_code == 400 and response.json()["error"]["code"] == "usage_invalid_query"
        assert "private-query-sentinel" not in response.text

    async def test_actual_public_client_artifact_body_to_details(self, usage):
        """AC-01/02/05/11/16/17/23/27: current public plugin output, unchanged DTO."""
        artifact = os.environ.get("E2E_CLIENT_USAGE_OWNER_EVENTS")
        if not artifact:
            pytest.skip("Set E2E_CLIENT_USAGE_OWNER_EVENTS to current public-plugin output")
        original = json.loads(Path(artifact).read_text())
        UsageEventBatch.model_validate(original)
        events = deepcopy(original["events"])
        keys = ("accepted_at_ms", "observed_at_ms", "started_at_ms", "ended_at_ms")
        offset = MS - min(event[key] for event in events for key in keys if event.get(key) is not None)
        for event in events:
            for key in keys:
                if event.get(key) is not None:
                    event[key] += offset
        accepted = next(event for event in events if event["event_type"] == "dsh_user_submission")
        assert accepted["query_text"] == "private owner input" and accepted["has_attachment"] is False
        await usage.ingest(events)
        await usage.ingest(events)
        usage.sync()
        page = assert_resp_200(await query(usage, submission_id=accepted["submission_id"]))
        assert page["total"] == 1 and len(page["data"]) == 1
        assert page["data"][0]["query_text"] == accepted["query_text"]
        assert page["data"][0]["has_attachment"] is False
        assert page["data"][0]["accepted_at_ms"] == accepted["accepted_at_ms"]
