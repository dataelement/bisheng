"""F002 AC-01/02/08/11/13/23/24/28: strict submission fields and identity."""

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
        "query_text": "  本次输入\n保持换行  ",
        "has_attachment": False,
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
    changed_text = UsageEventBatch(version=1, events=[submission(query_text="different", has_attachment=True)]).events[
        0
    ]
    assert event.storage_id(6, 2) == changed_text.storage_id(6, 2)


@pytest.mark.parametrize("text,attached", [("  中文\n原文  ", False), ("", True), (None, True)])
def test_submission_keeps_original_or_unavailable_text(text, attached):
    event = UsageEventBatch(version=1, events=[submission(query_text=text, has_attachment=attached)]).events[0]
    assert event.query_text == text
    assert event.has_attachment is attached


@pytest.mark.parametrize("field", ["query_text", "has_attachment"])
def test_both_submission_details_are_required(field):
    payload = submission()
    del payload[field]
    with pytest.raises(ValidationError):
        UsageEventBatch(version=1, events=[payload])


@pytest.mark.parametrize("value", [0, 1, "false", "true", None, []])
def test_attachment_flag_never_coerces(value):
    with pytest.raises(ValidationError):
        UsageEventBatch(version=1, events=[submission(has_attachment=value)])


@pytest.mark.parametrize("value", [123, True, [], "\ud800", "x" * 65537, "中" * 21846])
def test_query_text_is_strict_utf8_with_a_byte_budget(value):
    with pytest.raises(ValidationError):
        UsageEventBatch(version=1, events=[submission(query_text=value)])


def test_query_byte_budget_includes_valid_boundary_and_other_events_stay_metadata_only():
    event = UsageEventBatch(version=1, events=[submission(query_text="x" * 65536)]).events[0]
    assert len(event.query_text.encode()) == 65536
    with pytest.raises(ValidationError):
        UsageEventBatch(version=1, events=[span(query_text="must-not-leak", has_attachment=False)])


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
