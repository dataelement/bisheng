"""覆盖 AC: AC-09, AC-19, AC-24, AC-25, AC-29, AC-33, AC-35, AC-38, AC-39."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from bisheng.common.errcode.telemetry import QueryVirtualMaxError, UsageInvalidQueryError, UsageQueryBudgetExceededError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.domain.schemas.component import ComponentDataConfig, DataQueryResult
from bisheng.telemetry_search.domain.schemas.usage_analytics import INTERVAL_INDEX, MODEL_CALL_INDEX, STAT_ZONE
from bisheng.telemetry_search.domain.services import usage_component
from bisheng.telemetry_search.domain.services.component import DataQueryService


def test_new_usage_datasets_are_builtin_with_only_supported_fields():
    from bisheng.telemetry_search.domain.init_dataset import DASHBOARD_DATASET
    from bisheng.telemetry_search.domain.schemas.usage_analytics import USAGE_INDICES

    registered = {item.dataset_code: item for item in DASHBOARD_DATASET}
    for code in USAGE_INDICES:
        assert code in registered
        assert registered[code].is_commercial_only is False
        dimensions = registered[code].schema_config["dimensions"]
        assert not any(item["field"] == "tenant_id" for item in dimensions)
    assert {item["field"] for item in registered[INTERVAL_INDEX].schema_config["metrics"]} == {
        "absolute_active_seconds",
        "relative_active_seconds",
    }
    assert all(item["is_virtual"] for item in registered[INTERVAL_INDEX].schema_config["metrics"])


async def test_existing_installation_receives_new_datasets_once():
    from bisheng.telemetry_search.domain.init_dataset import CLIENT_USAGE_DATASETS, _upgrade_datasets_add_client_usage

    existing = {}

    class Repository:
        async def find_one(self, dataset_code):
            return existing.get(dataset_code)

        async def save(self, entity):
            assert entity.dataset_code not in existing
            existing[entity.dataset_code] = entity

        async def ensure_builtin(self, entity):
            if await self.find_one(entity.dataset_code) is None:
                await self.save(entity)

    repository = Repository()
    await _upgrade_datasets_add_client_usage(repository)
    await _upgrade_datasets_add_client_usage(repository)
    assert set(existing) == {item.dataset_code for item in CLIENT_USAGE_DATASETS}


def component_config(**changes):
    start = datetime(2026, 12, 1, tzinfo=STAT_ZONE)
    return ComponentDataConfig(
        **{
            "metrics": [{"fieldId": "relative_active_seconds", "aggregation": "sum", "isVirtual": True}],
            "timeFilter": {
                "mode": "fixed",
                "startDate": int(start.timestamp()),
                "endDate": int((start + timedelta(days=1)).timestamp()) - 1,
            },
            **changes,
        }
    )


def response(value=600):
    metric = {
        "value": value,
        "unit": "seconds",
        "availability": "complete" if value is not None else "unavailable",
        "reasons": [] if value is not None else ["no_capture_evidence"],
    }
    return {
        "totals": {"relative_active_seconds": metric},
        "groups": [{"group_id": "1", "name": "One", "metrics": {"relative_active_seconds": metric}}],
        "group_buckets": [],
        "buckets": [],
        "total_groups": 1,
        "freshness": {"last_sync_at": None},
        "groups_overlap": False,
        "peak": {},
    }


async def test_new_duration_dataset_uses_shared_query_instead_of_sum(monkeypatch):
    shared = AsyncMock(return_value=response())
    monkeypatch.setattr(usage_component, "query_usage", shared)
    scope = TelemetryReadScope(6)
    result = await DataQueryService(
        scope=scope, dataset_code=INTERVAL_INDEX, data_config=component_config(dimensions=[{"fieldId": "user_name"}])
    ).query_telemetry_data()
    assert result.value == [[600]] and result.dimensions == [["One"]]
    assert shared.await_args.args[0] is scope
    request = shared.await_args.args[1]
    assert request.end_ms - request.start_ms == 86_400_000
    assert request.metrics == ["relative_active_seconds"]
    assert request.group_by == "member"


async def test_null_quality_is_not_converted_to_zero(monkeypatch):
    monkeypatch.setattr(usage_component, "query_usage", AsyncMock(return_value=response(None)))
    result = await DataQueryService(
        scope=TelemetryReadScope(6), dataset_code=INTERVAL_INDEX, data_config=component_config()
    ).query_telemetry_data()
    assert result.value == [[None]]
    assert result.availability["rows"][0][0]["reasons"] == ["no_capture_evidence"]
    assert result.freshness == {"last_sync_at": None}
    assert DataQueryResult(value=[[1]]).model_dump() == {"value": [[1]], "dimensions": []}


@pytest.mark.parametrize(
    "changes",
    [
        {"dimensions": [{"fieldId": "model_id"}]},
        {"filters": [{"fieldId": "tenant_id", "filterType": "string", "operator": "equals", "value": "1"}]},
        {"timeFilter": None},
        {"metrics": [{"fieldId": "relative_active_seconds", "aggregation": "average"}]},
        {"dimensions": [{"fieldId": "stat_date", "timeGranularity": "month"}]},
    ],
)
async def test_unsupported_component_conditions_are_explicit(changes):
    with pytest.raises(UsageInvalidQueryError):
        await DataQueryService(
            scope=TelemetryReadScope(6), dataset_code=INTERVAL_INDEX, data_config=component_config(**changes)
        ).query_telemetry_data()


async def test_old_editor_virtual_constraint_is_preserved():
    config = component_config(
        metrics=[
            {"fieldId": "absolute_active_seconds", "aggregation": "sum"},
            {"fieldId": "relative_active_seconds", "aggregation": "sum"},
        ]
    )
    with pytest.raises(QueryVirtualMaxError):
        await DataQueryService(
            scope=TelemetryReadScope(6), dataset_code=INTERVAL_INDEX, data_config=config
        ).query_telemetry_data()


async def test_wide_all_result_is_not_silently_cut_to_first_page(monkeypatch):
    result = response()
    result["total_groups"] = 501
    result["totals"] = {"tokens": {"value": 999, "unit": "tokens", "availability": "complete", "reasons": []}}
    monkeypatch.setattr(usage_component, "query_usage", AsyncMock(return_value=result))
    config = component_config(
        metrics=[{"fieldId": "tokens", "aggregation": "sum"}], dimensions=[{"fieldId": "user_id"}]
    )
    with pytest.raises(UsageQueryBudgetExceededError):
        await DataQueryService(
            scope=TelemetryReadScope(6), dataset_code=MODEL_CALL_INDEX, data_config=config
        ).query_telemetry_data()
