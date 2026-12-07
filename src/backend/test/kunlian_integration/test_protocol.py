import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from bisheng.kunlian_integration.domain.schemas.protocol import Event, ExecutionActive, ProtocolError, parse_event


def event(sequence=1, kind="identity.tenant.changed", payload=None):
    return {
        "schema_version": "1.0",
        "event_id": str(uuid4()),
        "event_type": kind,
        "integration_id": "bisheng-workflow",
        "producer": "kunlian",
        "recipient": "bisheng-workflow",
        "tenant_id": "demo-tenant",
        "sequence": str(sequence),
        "occurred_at": "2026-12-04T00:00:00.000Z",
        "correlation_id": str(uuid4()),
        "causation_id": None,
        "payload": payload or {"revision": "1", "code": "demo", "display_name": "测试租户", "status": "ACTIVE"},
    }


def raw(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


@pytest.mark.parametrize(
    "change",
    [
        {"sequence": 1},
        {"sequence": "9223372036854775808"},
        {"sequence": "01"},
        {"sequence": "0"},
        {"occurred_at": "2026-12-04T00:00:00Z"},
        {"occurred_at": "2026-02-30T00:00:00.000Z"},
        {"event_id": "AAAAAAAA-aaaa-aaaa-aaaa-aaaaaaaaaaaa"},
        {"extra": "ignored?"},
        {"producer": "bisheng-modelith"},
        {"tenant_id": "not-registered"},
        {"schema_version": "2.0"},
    ],
)
def test_rejects_non_contract_envelopes(change):
    with pytest.raises(ProtocolError):
        parse_event(raw({**event(), **change}), inbound=True, tenants={"demo-tenant"})


@pytest.mark.parametrize(
    "body", [b'{"schema_version":"1.0","schema_version":"1.0"}', b"\xff", b"{}" * 40000, b'{"x":NaN}']
)
def test_invalid_bytes_and_duplicate_keys(body):
    with pytest.raises(ProtocolError):
        parse_event(body, inbound=True, tenants={"demo-tenant"})


def test_nested_duplicate_keys_not_accepted():
    body = raw(event()).replace(b'"revision":"1"', b'"revision":"1","revision":"1"')
    with pytest.raises(ProtocolError):
        parse_event(body, inbound=True, tenants={"demo-tenant"})


def test_strict_revision_and_disabled_membership():
    p = {"user": {"iss": "https://id.example", "sub": "u"}, "revision": "1", "status": "DELETED", "role_ids": ["r"]}
    with pytest.raises(ValidationError):
        Event.model_validate(event(kind="identity.member.changed", payload=p))
    p["role_ids"] = []
    Event.model_validate(event(kind="identity.member.changed", payload=p))


def test_outbound_catalog_cannot_arrive_from_kunlian():
    with pytest.raises(ProtocolError):
        parse_event(
            raw(event(kind="catalog.resource.changed", payload={"x": "y"})), inbound=True, tenants={"demo-tenant"}
        )


def test_max_revision_does_not_lose_precision():
    v = event(2**63 - 1)
    assert parse_event(raw(v), inbound=True, tenants={"demo-tenant"}).sequence == str(2**63 - 1)


def test_execution_false_is_not_a_valid_active_claim():
    with pytest.raises(ValidationError):
        ExecutionActive.model_validate({"active": False})


def test_official_workflow_samples_match_strict_wire_model():
    samples = json.loads(Path(__file__).with_name("contract-workflow-v1.json").read_text())
    assert len(samples) == 6
    for value in samples:
        assert Event.model_validate(value).integration_id == "bisheng-workflow"
