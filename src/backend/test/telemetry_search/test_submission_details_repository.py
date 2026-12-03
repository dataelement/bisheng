"""F002 覆盖 AC: AC-12, AC-13, AC-15, AC-17, AC-18, AC-21, AC-22, AC-25."""

from copy import deepcopy

import pytest

from bisheng.common.errcode.telemetry import UsageDependencyUnavailableError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.domain.repositories.submission_details import SubmissionDetailsRepository
from bisheng.telemetry_search.domain.schemas.submission_details import SubmissionDetailsQuery
from test.fixtures.submission_details import MemoryES, fact, parameters


@pytest.mark.parametrize("tenant,expected", [(1, {"legacy", "one", "null"}), (2, {"two"})])
async def test_tenant_filter_keeps_legacy_only_in_one(tenant, expected):
    legacy = fact("legacy", tenant=1)
    del legacy["tenant_id"]
    records = [
        legacy,
        fact("null", tenant=None),
        fact("one", tenant=1),
        fact("two", tenant=2),
        fact("invalid", tenant=0),
        fact("capture", tenant=1, record_kind="capture"),
    ]
    client = MemoryES(records)
    query = SubmissionDetailsQuery(**parameters(limit=100))
    page = await SubmissionDetailsRepository(client).page(TelemetryReadScope(tenant), query)
    assert {row["submission_id"] for row in page.rows} == expected
    assert page.total == len(expected)
    body = client.calls[0]
    assert body["sort"] == [{"event_time_ms": "asc"}, {"doc_key": "asc"}]
    assert body["size"] == 101 and body["track_total_hits"] is True
    assert "query_text" in body["_source"] and "user_role_infos" not in body["_source"]


async def test_stable_search_after_and_filters_do_not_consult_live_roster():
    records = [fact(str(i), user=42, offset=1) for i in range(4)] + [fact("other", user=43)]
    client = MemoryES(records)
    query = SubmissionDetailsQuery(**parameters(user_ids=[42]))
    repo = SubmissionDetailsRepository(client)
    first = await repo.page(TelemetryReadScope(6), query)
    assert len(first.rows) == 3 and first.total == 4
    last = first.rows[1]
    second = await repo.page(TelemetryReadScope(6), query, after=[last["event_time_ms"], last["doc_key"]])
    assert len(second.rows) == 2
    assert first.rows[:2] + second.rows == sorted(records[:4], key=lambda row: (row["event_time_ms"], row["doc_key"]))
    single = SubmissionDetailsQuery(**parameters(submission_id="other", user_ids=[43]))
    assert (await repo.page(TelemetryReadScope(6), single)).rows == [records[-1]]


@pytest.mark.parametrize(
    "failure",
    [
        {"timed_out": True},
        {"_shards": {"failed": 1}},
        {"hits": {"total": {"value": 10000, "relation": "gte"}, "hits": []}},
        {"hits": {"total": {"value": 1, "relation": "eq"}, "hits": []}},
    ],
)
async def test_incomplete_reads_are_never_complete_empty_pages(failure):
    client = MemoryES()
    client.failure = failure
    with pytest.raises(UsageDependencyUnavailableError):
        await SubmissionDetailsRepository(client).page(TelemetryReadScope(6), SubmissionDetailsQuery(**parameters()))


async def test_short_first_page_cannot_hide_matching_rows():
    client = MemoryES([fact()])
    client.failure = await client.search(
        index="mid_dsh_client_activity_dtl_v1",
        body={"query": {"bool": {}}, "size": 3, "sort": [{"event_time_ms": "asc"}, {"doc_key": "asc"}]},
    )
    client.failure["hits"]["total"]["value"] = 7
    with pytest.raises(UsageDependencyUnavailableError):
        await SubmissionDetailsRepository(client).page(TelemetryReadScope(6), SubmissionDetailsQuery(**parameters()))


@pytest.mark.parametrize("change", [{"tenant_id": "2"}, {"tenant_id": 0}, {"doc_key": "bad"}, {"event_time_ms": True}])
async def test_source_and_sort_are_verified_even_if_backend_filter_misbehaves(change):
    client = MemoryES([fact()])
    query = SubmissionDetailsQuery(**parameters())
    reply = await client.search(
        index="mid_dsh_client_activity_dtl_v1",
        body={
            "query": {"bool": {}},
            "size": 3,
            "sort": [{"event_time_ms": "asc"}, {"doc_key": "asc"}],
        },
    )
    reply = deepcopy(reply)
    reply["hits"]["hits"][0]["_source"].update(change)
    client.failure = reply
    with pytest.raises(UsageDependencyUnavailableError):
        await SubmissionDetailsRepository(client).page(TelemetryReadScope(6), query)
