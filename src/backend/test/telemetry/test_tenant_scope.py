"""AC-05..11: old missing tenant belongs exclusively to tenant 1."""

from dataclasses import FrozenInstanceError

import pytest

from bisheng.common.errcode.telemetry import UsageScopeDeniedError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope


def matches(query, document):
    if "term" in query:
        return all(str(document.get(key)) == str(value) for key, value in query["term"].items())
    if "exists" in query:
        return document.get(query["exists"]["field"]) is not None
    part = query["bool"]
    return (
        all(matches(q, document) for q in part.get("filter", []))
        and not any(matches(q, document) for q in part.get("must_not", []))
        and sum(matches(q, document) for q in part.get("should", [])) >= part.get("minimum_should_match", 0)
    )


@pytest.mark.parametrize(
    "tenant,expected", [(1, [True, True, True, False, False]), (6, [False, False, False, False, True])]
)
def test_mid_scope_matrix(tenant, expected):
    docs = [{"tenant_id": "1"}, {}, {"tenant_id": None}, {"tenant_id": "0"}, {"tenant_id": "6"}]
    scope = TelemetryReadScope(tenant)
    assert [matches(scope.es_filter(), d) for d in docs] == expected


def test_raw_path_and_immutable_scope():
    scope = TelemetryReadScope(6)
    assert scope.es_filter(raw=True) == {"term": {"user_context.tenant_id": 6}}
    with pytest.raises(FrozenInstanceError):
        scope.tenant_id = 1
    one = scope.es_filter()
    one["term"]["tenant_id"] = 1
    assert scope.es_filter() == {"term": {"tenant_id": "6"}}


@pytest.mark.parametrize("value", [None, 0, -1, True, "6", 1.0])
def test_request_tenant_missing_does_not_default_to_one(value):
    with pytest.raises(UsageScopeDeniedError):
        TelemetryReadScope(value)
