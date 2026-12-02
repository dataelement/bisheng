"""AC-04, AC-05, AC-20, AC-28, AC-38, AC-41: strict metadata boundary."""

import pytest
from pydantic import ValidationError

from bisheng.common.schemas.telemetry.base_telemetry_schema import UserContext
from bisheng.common.schemas.telemetry.client_usage import UsageEventBatch


def submission(**changes):
    return {
        "event_type": "dsh_user_submission",
        "submission_id": "request-a",
        "agent_session_id": "root-a",
        "root_session_id": "root-a",
        "accepted_at_ms": 1000,
        **changes,
    }


def test_legacy_context_is_readable_but_no_new_implicit_tenant():
    assert UserContext(user_id=2, user_name="old").tenant_id is None
    assert UserContext(user_id=2, user_name="new", tenant_id=6).tenant_id == 6


def test_submission_storage_id_is_scoped_and_stable():
    event = UsageEventBatch(version=1, events=[submission()]).events[0]
    assert event.storage_id(6, 2) == event.storage_id(6, 2)
    assert len(event.storage_id(6, 2)) == 64
    assert event.storage_id(6, 2) != event.storage_id(1, 2)
    assert event.storage_id(6, 2) != event.storage_id(6, 3)
    copied = UsageEventBatch(version=1, events=[submission(root_session_id="fork-b")]).events[0]
    assert event.storage_id(6, 2) == copied.storage_id(6, 2)


@pytest.mark.parametrize(
    "field,value",
    [("tenant_id", 1), ("user_id", 3), ("text", "private"), ("arguments", {}), ("trigger_source", "automatic")],
)
def test_cannot_upload_identity_content_or_task_classification(field, value):
    with pytest.raises(ValidationError):
        UsageEventBatch(version=1, events=[submission(**{field: value})])


@pytest.mark.parametrize("value", [True, "1000", -1, 2**53, 1.5])
def test_time_is_positive_safe_integer(value):
    with pytest.raises(ValidationError):
        UsageEventBatch(version=1, events=[submission(accepted_at_ms=value)])


def test_batch_limits_and_version():
    for value in [[], [submission()] * 33]:
        with pytest.raises(ValidationError):
            UsageEventBatch(version=1, events=value)
    with pytest.raises(ValidationError):
        UsageEventBatch(version=2, events=[submission()])


def test_identifier_must_be_utf8_before_namespacing():
    with pytest.raises(ValidationError):
        UsageEventBatch(version=1, events=[submission(submission_id="\ud800")])


def span(**changes):
    return {
        "event_type": "dsh_agent_span",
        "span_id": "span-1",
        "agent_session_id": "root-a",
        "root_session_id": "root-a",
        "span_type": "driver",
        "observed_at_ms": 2000,
        "boundary_kind": "closed",
        "started_at_ms": 1000,
        "ended_at_ms": 2000,
        **changes,
    }


@pytest.mark.parametrize("changes", [{"ended_at_ms": None}, {"started_at_ms": 2001}, {"span_type": "unknown"}])
def test_closed_span_requires_usable_boundaries(changes):
    with pytest.raises(ValidationError):
        UsageEventBatch(version=1, events=[span(**changes)])


def test_gap_never_becomes_a_closed_span():
    event = UsageEventBatch(
        version=1, events=[span(boundary_kind="gap", ended_at_ms=None, partial_reason="missing_end")]
    ).events[0]
    assert event.ended_at_ms is None
    assert event.event_name.value == "dsh_agent_span"


def test_capture_is_not_a_submission():
    event = UsageEventBatch(
        version=1,
        events=[
            {
                "event_type": "dsh_client_capture",
                "collector_instance_id": "instance-a",
                "observed_at_ms": 1000,
                "runtime": "web",
            }
        ],
    ).events[0]
    assert event.event_name.value == "dsh_client_capture"
    assert not hasattr(event, "submission_id")
