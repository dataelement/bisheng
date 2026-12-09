"""覆盖 AC: AC-06, AC-07, AC-08, AC-09, AC-10, AC-11: every query keeps its server scope."""

from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from bisheng.common.errcode.telemetry import UsageDependencyUnavailableError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.telemetry_search.domain.models.dashboard_dataset import FormulaEnum, MetricConfig
from bisheng.telemetry_search.domain.repositories.usage_analytics import ensure_tenant_mapping
from bisheng.telemetry_search.domain.schemas.component import AggregationType, ComponentDataConfig
from bisheng.telemetry_search.domain.schemas.query_builder import (
    AggregationExpression,
    AggsTypeEnum,
    FilterExpression,
    TermOp,
)
from bisheng.telemetry_search.domain.services.component import DataQueryService
from bisheng.telemetry_search.domain.services.search_engine_service import (
    QueryBuilder,
    SearchEngineService,
    SearchParameters,
)


def parameters(**changes):
    return SearchParameters(
        scope=TelemetryReadScope(6),
        index_name="mid_test",
        metrics=[AggregationExpression(type=AggsTypeEnum.SUM, field="amount")],
        dimensions=[],
        **changes,
    )


def test_scope_is_required_and_not_an_editable_filter():
    with pytest.raises(ValidationError):
        SearchParameters(
            index_name="mid_test", metrics=[AggregationExpression(type=AggsTypeEnum.SUM, field="amount")], dimensions=[]
        )
    with pytest.raises(ValidationError):
        DataQueryService(dataset_code="mid_test", data_config=ComponentDataConfig())
    query = parameters(
        filters=[
            FilterExpression(
                bool_operator="should",
                filters=[TermOp(field="tenant_id", value="1"), TermOp(field="tag", value="selected")],
            )
        ]
    )
    dsl = QueryBuilder(query).build_query_dsl()["query"]
    assert dsl["bool"]["filter"][0] == {"term": {"tenant_id": "6"}}
    # Wrapping preserves ES's OR minimum_should_match default; inserting a
    # filter beside should would make every editable OR condition optional.
    assert dsl["bool"]["filter"][1] == {
        "bool": {"should": [{"term": {"tenant_id": "1"}}, {"term": {"tag": "selected"}}]}
    }
    assert "scope" not in query.model_dump()


@pytest.mark.parametrize("kind", ["ordinary", "virtual", "formula", "sum", "index"])
async def test_all_metric_subqueries_share_the_same_scope(monkeypatch, kind):
    seen = []

    async def search(self):
        seen.append(self.parameters.scope)
        return [[2]]

    monkeypatch.setattr(SearchEngineService, "search", search)
    config = {"field": "amount", "name": "amount"}
    if kind != "ordinary":
        config.update(
            is_virtual=True, aggregations=[AggregationExpression(name="first", type=AggsTypeEnum.SUM, field="amount")]
        )
    if kind == "formula":
        config.update(
            formula=FormulaEnum.ADD,
            aggregations=[
                AggregationExpression(name="first", type=AggsTypeEnum.SUM, field="amount"),
                AggregationExpression(name="second", type=AggsTypeEnum.SUM, field="other"),
            ],
        )
    if kind == "sum":
        config["sum_field"] = "user_id"
    if kind == "index":
        config["index"] = 0
    scope = TelemetryReadScope(6)
    service = DataQueryService(scope=scope, dataset_code="mid_test", data_config=ComponentDataConfig())
    await service.query_one_metric(
        MetricConfig(**config),
        AggregationType.SUM,
        -1,
        index_name="mid_test",
        dimensions=[],
        stack_dimension=None,
        filters=None,
    )
    assert len(seen) == (2 if kind == "formula" else 1)
    assert all(item is scope for item in seen)


def mapping(tenant=None, **options):
    props = {} if tenant is None else {"tenant_id": tenant}
    return {"mid_test": {"mappings": {"properties": props, **options}}}


async def test_legacy_mapping_adds_only_index_metadata():
    client = AsyncMock()
    client.indices.get_mapping.side_effect = [mapping(), mapping({"type": "keyword"})]
    await ensure_tenant_mapping(client, "mid_test")
    client.indices.put_mapping.assert_awaited_once_with(
        index="mid_test", body={"properties": {"tenant_id": {"type": "keyword"}}}
    )
    client.update_by_query.assert_not_awaited()
    client.reindex.assert_not_awaited()


@pytest.mark.parametrize(
    "properties,options",
    [
        ({"type": "keyword", "index": False}, {}),
        ({"type": "keyword", "null_value": "6"}, {}),
        ({"type": "object"}, {}),
        (None, {"dynamic": False}),
    ],
)
async def test_unindexed_or_conflicting_tenant_is_not_treated_as_legacy(properties, options):
    client = AsyncMock()
    client.indices.get_mapping.return_value = mapping(properties, **options)
    with pytest.raises(UsageDependencyUnavailableError):
        await ensure_tenant_mapping(client, "mid_test")
    client.search.assert_not_awaited()
