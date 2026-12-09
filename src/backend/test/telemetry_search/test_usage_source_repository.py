"""覆盖 AC: AC-08, AC-29, AC-33, AC-38: source reads never use a top-N approximation."""

from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.telemetry import UsageQueryBudgetExceededError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.domain.repositories.usage_analytics import UsageAnalyticsRepository
from bisheng.telemetry_search.domain.schemas.usage_analytics import (
    MODEL_CALL_INDEX,
    STAT_ZONE,
    UsageAnalyticsQuery,
    epoch_ms,
)


async def test_source_uses_stable_search_after_and_uneditable_tenant_filter():
    start = datetime(2026, 12, 1, tzinfo=STAT_ZONE)
    request = UsageAnalyticsQuery(start_at=start, end_at=start + timedelta(days=1), metrics=["tokens"], user_ids=[42])
    rows = [{"doc_key": str(i), "event_time_ms": epoch_ms(start), "user_id": "42", "tenant_id": "6"} for i in range(3)]
    captured = []

    async def search(**kwargs):
        captured.append(deepcopy(kwargs["body"]))
        page = rows[:2] if "search_after" not in kwargs["body"] else rows[2:]
        return {"hits": {"hits": [{"_source": row, "sort": [row["doc_key"]]} for row in page]}}

    client = SimpleNamespace(
        indices=SimpleNamespace(
            get_mapping=AsyncMock(
                return_value={MODEL_CALL_INDEX: {"mappings": {"properties": {"tenant_id": {"type": "keyword"}}}}}
            )
        ),
        search=search,
    )
    repo = UsageAnalyticsRepository(client, page_size=2)
    actual = await repo.fetch(TelemetryReadScope(6), request, request.start_ms, request.end_ms)
    assert actual[MODEL_CALL_INDEX] == rows
    assert captured[0]["query"]["bool"]["filter"][0] == {"term": {"tenant_id": "6"}}
    assert captured[1]["search_after"] == ["1"]
    assert all(body["sort"] == [{"doc_key": "asc"}] and "aggs" not in body for body in captured)
    # F002 AC-26/28: the original aggregation must not load submission text.
    assert all("query_text" in body["_source"]["excludes"] for body in captured)
    with pytest.raises(UsageQueryBudgetExceededError):
        await UsageAnalyticsRepository(client, page_size=2, max_documents=2).fetch(
            TelemetryReadScope(6), request, request.start_ms, request.end_ms
        )


async def test_builtin_dataset_unique_conflict_reads_the_winner_after_rollback(monkeypatch):
    from sqlalchemy.exc import IntegrityError

    from bisheng.telemetry_search.domain.models.dashboard_dataset import DashboardDataset
    from bisheng.telemetry_search.domain.repositories.implementations.dataset_repository_impl import (
        DashboardDatasetRepositoryImpl,
    )

    session = SimpleNamespace(rollback=AsyncMock())
    repository = DashboardDatasetRepositoryImpl(session)
    entity = DashboardDataset(dataset_name="new", dataset_code="new", es_index_name="new", schema_config={})
    winner = entity.model_copy(update={"id": 1})
    monkeypatch.setattr(repository, "find_one", AsyncMock(side_effect=[None, winner]))
    monkeypatch.setattr(
        repository, "save", AsyncMock(side_effect=IntegrityError("insert", None, RuntimeError("unique code")))
    )
    assert await repository.ensure_builtin(entity) is winner
    session.rollback.assert_awaited_once()
