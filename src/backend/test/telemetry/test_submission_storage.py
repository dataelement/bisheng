"""F002 覆盖 AC: AC-02, AC-11, AC-13, AC-28."""

from bisheng.common.schemas.telemetry.base_telemetry_schema import BaseTelemetryEvent, UserContext
from bisheng.common.schemas.telemetry.client_usage import UserSubmissionEventData
from bisheng.common.services.telemetry.telemetry_service import INDEX_MAPPING, TENANT_MAPPING


def test_raw_query_is_not_indexed_and_attachment_is_boolean():
    fields = TENANT_MAPPING["properties"]["event_data"]["properties"]
    query = fields["dsh_user_submission_query_text"]
    assert query["type"] == "text" and query["index"] is False
    assert fields["dsh_user_submission_has_attachment"] == {"type": "boolean"}
    assert INDEX_MAPPING["mappings"]["properties"]["event_data"]["properties"] == fields


def test_raw_event_keeps_same_identity_and_prefixed_details():
    details = UserSubmissionEventData(
        submission_id="same-request",
        agent_session_id="agent",
        accepted_at_ms=1001,
        query_text="  中文\n原文  ",
        has_attachment=True,
    )
    documents = []
    for tenant in [1, 2]:
        context = UserContext(tenant_id=tenant, user_id=42, user_name="fixture")
        record = BaseTelemetryEvent(
            event_id=details.storage_id(tenant, 42),
            event_type=details.event_name,
            user_context=context,
            event_data=details,
        ).model_dump(mode="json")
        documents.append(record)
        assert record["user_context"]["tenant_id"] == tenant
        assert record["event_data"]["dsh_user_submission_query_text"] == "  中文\n原文  "
        assert record["event_data"]["dsh_user_submission_has_attachment"] is True
    assert documents[0]["event_id"] != documents[1]["event_id"]
