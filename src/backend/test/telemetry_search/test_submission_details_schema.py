"""F002 覆盖 AC: AC-09, AC-12, AC-17, AC-19, AC-21."""

from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError

from bisheng.common.schemas.api import PageData
from bisheng.telemetry_search.domain.schemas.submission_details import (
    SubmissionDetailsPage,
    SubmissionDetailsQuery,
)
from bisheng.telemetry_search.domain.schemas.usage_analytics import STAT_ZONE


def query(**changes):
    return SubmissionDetailsQuery(
        **{"start_at": "2026-12-01T00:00:00+08:00", "end_at": "2026-12-02T00:00:00+08:00", **changes}
    )


def test_query_is_millisecond_half_open_and_normalizes_only_user_filter():
    value = query(user_ids=[43, 42, 43])
    assert value.end_ms - value.start_ms == 86400000
    assert value.user_ids == [42, 43] and value.limit == 50
    assert query(start_at="2026-11-30T16:00:00Z").start_ms == value.start_ms
    assert query(end_at="2026-12-01T00:00:00.001+08:00").end_ms == value.start_ms + 1
    assert issubclass(SubmissionDetailsPage, PageData)


@pytest.mark.parametrize(
    "changes",
    [
        {"start_at": "2026-12-01T00:00:00"},
        {"end_at": "2026-12-02"},
        {"start_at": 1796054400},
        {"end_at": "2026-12-01T00:00:00+08:00"},
        {"end_at": "2026-11-30T00:00:00+08:00"},
        {"start_at": "2026-10-01T00:00:00+08:00"},
        {"end_at": "9999-12-31T23:59:59-23:59"},
        {"limit": 0},
        {"limit": 101},
        {"limit": True},
        {"limit": "2"},
        {"cursor": ""},
        {"cursor": "x" * 4097},
        {"cursor": 1},
        {"user_ids": [True]},
        {"user_ids": [0]},
        {"user_ids": ["42"]},
        {"user_ids": list(range(1, 1002))},
        {"submission_id": "two words"},
        {"submission_id": "x" * 129},
        {"submission_id": "\ud800"},
        {"tenant_id": 2},
        {"index": "arbitrary"},
        {"query_text": "not a search endpoint"},
    ],
)
def test_invalid_query_and_untrusted_scope_are_rejected(changes):
    with pytest.raises(ValidationError):
        query(**changes)


def test_only_finished_statistic_dates_are_readable():
    today = datetime.now(STAT_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
    with pytest.raises(ValidationError):
        query(start_at=today, end_at=today + timedelta(hours=1))
    assert query(start_at=today - timedelta(days=1), end_at=today).end_ms > 0
