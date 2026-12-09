"""F002 覆盖 AC: AC-02, AC-08, AC-09, AC-10, AC-12, AC-15, AC-16, AC-17, AC-18, AC-19, AC-20, AC-21, AC-22, AC-23, AC-28."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.telemetry import (
    UsageDependencyUnavailableError,
    UsageInvalidQueryError,
    UsageQueryBudgetExceededError,
)
from bisheng.common.schemas.api import resp_200
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.domain.repositories.submission_details import (
    SubmissionDetailsRepository,
    SubmissionFactPage,
)
from bisheng.telemetry_search.domain.schemas.submission_details import SubmissionDetailsQuery
from bisheng.telemetry_search.domain.services.submission_details import SubmissionDetailsService
from test.fixtures.submission_details import START, START_MS, MemoryES, fact, parameters, successful_sync

NOW = START + timedelta(days=2, hours=12)


def service(records=(), **kwargs):
    client = MemoryES(records)
    target = SubmissionDetailsService(SubmissionDetailsRepository(client), successful_sync, now=lambda: NOW, **kwargs)
    return target, client


async def test_pages_cover_same_millisecond_without_live_roster_or_body_reconstruction():
    records = [fact(str(i), offset=1) for i in range(7)] + [fact("foreign", tenant=2)]
    target, client = service(records)
    items, cursor, pages = [], None, []
    while True:
        page = await target.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters(cursor=cursor)))
        pages.append(page)
        assert page.total == 7 and page.sync.status == "success"
        items.extend(page.data)
        if not page.has_more:
            assert page.next_cursor is None
            break
        assert page.next_cursor != cursor
        cursor = page.next_cursor
    assert len(items) == len({row.submission_id for row in items}) == 7
    assert [row.submission_id for row in items] == [
        row["submission_id"] for row in sorted(records[:7], key=lambda one: one["doc_key"])
    ]
    assert items[0].query_text == records[0]["query_text"] and items[0].has_attachment is True
    assert items[0].accepted_at_ms == START_MS + 1 and items[0].accepted_at.endswith("+08:00")
    assert items[0].org_basis == "captured_at_ingest"
    assert len(client.calls) == 4
    again = await target.query(
        TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters(cursor=pages[0].next_cursor))
    )
    assert again.model_dump() == pages[1].model_dump()


@pytest.mark.parametrize("change", [{"limit": 3}, {"user_ids": [43]}, {"submission_id": "other"}])
async def test_cursor_cannot_be_reused_with_another_filter_or_limit(change):
    target, client = service([fact(str(i)) for i in range(4)])
    page = await target.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters()))
    calls = len(client.calls)
    with pytest.raises(UsageInvalidQueryError):
        await target.query(
            TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters(cursor=page.next_cursor, **change))
        )
    assert len(client.calls) == calls


@pytest.mark.parametrize("tenant,reader", [(2, 100), (6, 101)])
async def test_cursor_binds_trusted_tenant_and_reader(tenant, reader):
    target, client = service([fact(str(i)) for i in range(4)])
    page = await target.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters()))
    with pytest.raises(UsageInvalidQueryError):
        await target.query(
            TelemetryReadScope(tenant), reader, SubmissionDetailsQuery(**parameters(cursor=page.next_cursor))
        )
    assert len(client.calls) == 1


async def test_expired_corrupt_and_noncanonical_cursor_fail_before_io():
    target, client = service([fact(str(i)) for i in range(4)])
    request = SubmissionDetailsQuery(**parameters())
    page = await target.query(TelemetryReadScope(6), 100, request)
    expired = SubmissionDetailsService(
        SubmissionDetailsRepository(client), successful_sync, now=lambda: NOW + timedelta(days=1)
    )
    with pytest.raises(UsageInvalidQueryError):
        await expired.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters(cursor=page.next_cursor)))
    for cursor in ["not-base64-json", page.next_cursor + "=", "W10"]:
        with pytest.raises(UsageInvalidQueryError):
            await target.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters(cursor=cursor)))
    assert len(client.calls) == 1


async def test_response_budget_never_advances_over_unreturned_text():
    target, _ = service([fact(str(i), query_text="x" * 65536) for i in range(36)])
    first = await target.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters(limit=100)))
    assert 0 < len(first.data) < 36 and first.has_more
    envelope = resp_200(data=first).model_dump(mode="json")
    assert len(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode()) <= 2 * 1024 * 1024
    second = await target.query(
        TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters(limit=100, cursor=first.next_cursor))
    )
    assert not second.has_more and len(first.data) + len(second.data) == 36
    assert len({row.submission_id for row in first.data + second.data}) == 36
    assert all(row.query_text == "x" * 65536 for row in first.data + second.data)
    tiny, _ = service([fact()], max_response_bytes=1)
    with pytest.raises(UsageQueryBudgetExceededError):
        await tiny.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters()))


async def test_empty_and_unavailable_text_are_distinct_and_departed_members_remain():
    target, _ = service(
        [
            fact("file", query_text="", user_name="former-user"),
            fact("unavailable", query_text=None, root_session_id=None),
        ]
    )
    page = await target.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters()))
    values = {row.submission_id: row for row in page.data}
    assert values["file"].query_text == "" and values["unavailable"].query_text is None
    assert values["file"].user_name == "former-user" and values["unavailable"].root_session_id is None


async def test_known_sync_failure_is_error_and_missing_ordinary_metadata_stays_unknown():
    _target, client = service([fact()])

    async def failed(*args):
        rows = await successful_sync(*args)
        next(iter(rows.values()))["outcome"] = "failed"
        return rows

    failing = SubmissionDetailsService(SubmissionDetailsRepository(client), failed, now=lambda: NOW)
    with pytest.raises(UsageDependencyUnavailableError):
        await failing.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters()))
    missing = SubmissionDetailsService(SubmissionDetailsRepository(client), AsyncMock(return_value={}), now=lambda: NOW)
    page = await missing.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters()))
    assert len(page.data) == 1 and page.sync.status == "unknown"
    assert page.sync.data_through is None and page.sync.last_sync_at is None


@pytest.mark.parametrize("changes", [{"tenant_id": "2"}, {"has_attachment": "false"}, {"stat_date": "2026-11-30"}])
async def test_invalid_source_rows_cannot_leak_or_be_silently_coerced(changes):
    source = fact(**changes)
    repo = SimpleNamespace(page=AsyncMock(return_value=SubmissionFactPage([source], 1)))
    target = SubmissionDetailsService(repo, successful_sync, now=lambda: NOW)
    with pytest.raises(UsageDependencyUnavailableError):
        await target.query(TelemetryReadScope(6), 100, SubmissionDetailsQuery(**parameters()))
