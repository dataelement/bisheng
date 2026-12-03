"""覆盖 AC: AC-08, AC-38: partial ES transport responses are not complete fact batches."""

from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.telemetry import UsageDependencyUnavailableError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.domain.repositories.usage_analytics import UsageAnalyticsRepository
from bisheng.telemetry_search.domain.schemas.usage_analytics import MODEL_CALL_INDEX, STAT_ZONE, UsageAnalyticsQuery


@pytest.mark.parametrize("failure", [{"timed_out": True}, {"timed_out": False, "_shards": {"failed": 1}}])
@pytest.mark.parametrize("has_rows", [False, True])
@pytest.mark.parametrize("later_page", [False, True])
async def test_query_rejects_incomplete_first_or_later_page(failure, has_rows, later_page):
    start = datetime(2026, 11, 30, tzinfo=STAT_ZONE)
    request = UsageAnalyticsQuery(start_at=start, end_at=start + timedelta(days=1), metrics=["tokens"])

    def hit(key):
        return {"_source": {"doc_key": key, "tenant_id": 6, "user_id": 42}, "sort": [key]}

    bad = {**deepcopy(failure), "hits": {"hits": [hit("b")] if has_rows else []}}
    pages = ([{"hits": {"hits": [hit("a")]}}] if later_page else []) + [bad, {"hits": {"hits": []}}]
    client = SimpleNamespace(
        indices=SimpleNamespace(
            get_mapping=AsyncMock(
                return_value={MODEL_CALL_INDEX: {"mappings": {"properties": {"tenant_id": {"type": "keyword"}}}}}
            )
        ),
        search=AsyncMock(side_effect=pages),
    )
    with pytest.raises(UsageDependencyUnavailableError):
        await UsageAnalyticsRepository(client, page_size=1).fetch(
            TelemetryReadScope(6), request, request.start_ms, request.end_ms
        )
