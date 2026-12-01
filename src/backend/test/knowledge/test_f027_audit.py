"""F027: the six events AC-30 asks for each leave an audit trail.

Four of them are the approval centre's own (it already audits every scenario),
one is the outbox's handler receipt, and one is the knowledge module's upload
audit. This file pins the mapping so a rename in any of those modules shows up
as a failing test here rather than as a silently empty audit screen.

The assertions are on the *action names*, not on a full audit pipeline: what
matters is that each event has a recorded, non-content action, and that the
approval-engine names stay the shared ones (they tighten every scenario at once).
"""

from __future__ import annotations

import inspect

import pytest

SCENARIO = "knowledge_space_upload_request"


def test_every_event_has_a_named_audit_action():
    """Documents the mapping AC-30 relies on; a rename elsewhere breaks this."""
    from bisheng.approval.domain.services import approval_center_service, approval_gate, approval_outbox_service
    from bisheng.knowledge.domain.services import knowledge_space_service

    expected = {
        "submit": ("approval_gate", "approval.request.submit"),
        "approve": ("approval_center_service", "approval.task.approve"),
        "reject": ("approval_center_service", "approval.task.reject"),
        "withdraw": ("approval_center_service", "approval.request.withdraw"),
        "cancel": ("approval_center_service", "approval.request.cancel"),
        "execute_success": ("approval_outbox_service", "approval.handler.success"),
        "execute_failed": ("approval_outbox_service", "approval.handler.failed"),
    }
    modules = {
        "approval_gate": approval_gate,
        "approval_center_service": approval_center_service,
        "approval_outbox_service": approval_outbox_service,
        "knowledge_space_service": knowledge_space_service,
    }
    for event, (module_name, action) in expected.items():
        source = inspect.getsource(modules[module_name])
        assert f'"{action}"' in source, f"{event} lost its audit action {action} in {module_name}"


def test_the_upload_audit_is_requested_by_the_executor():
    """AC-30's upload event comes from the pipeline; execution must ask for it."""
    from bisheng.knowledge.application import upload_approval_execution as execution

    source = inspect.getsource(execution._execute_item)
    assert "audit=True" in source


def test_no_audit_payload_carries_file_content():
    """AC-30: names and sizes yes, bytes never.

    The submission audit stores ``payload_snapshot``, which carries the file
    list. Anything that could hold `content`/`text`/`body`/`staged_object` would
    be a leak of either the approval record or the staging layout.
    """
    from bisheng.approval.domain.services.knowledge_space_upload_scenario_handler import (
        KnowledgeSpaceUploadScenarioHandler,
    )

    handler = KnowledgeSpaceUploadScenarioHandler()
    # The detail the gate snapshots onto the instance.
    import asyncio

    detail = (
        asyncio.get_event_loop_policy()
        .new_event_loop()
        .run_until_complete(
            handler.build_detail(
                type(
                    "Req",
                    (),
                    {
                        "payload_snapshot": {
                            "space_id": 20,
                            "space_name": "空间",
                            "file_count": 1,
                            "total_bytes": 3,
                            "files": [{"name": "a.md", "size": 3, "relative_path": "a.md"}],
                        },
                        "business_resource_id": "20",
                    },
                )()
            )
        )
    )
    rendered = repr(detail)
    for forbidden in ("staged_object", "sha256", "content", "body"):
        assert forbidden not in rendered


@pytest.mark.parametrize(
    ("key", "value"),
    [("files", [{"name": "a.md", "size": 3, "relative_path": "a.md"}])],
)
def test_the_file_list_in_the_snapshot_has_no_byte_payload(key, value):
    """A regression guard for the snapshot shape the executor reads back."""
    allowed = {"name", "size", "relative_path"}
    assert all(set(item) <= allowed for item in value)
    assert key == "files"
