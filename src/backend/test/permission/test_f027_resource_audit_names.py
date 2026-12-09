"""F027 AC-19: grant / revoke / mode-change audit rows carry the resource display name."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from bisheng.api.services.audit_log import AuditLogService
from bisheng.permission.application import resource_api as m
from bisheng.permission.domain.services.permission_action_service import PermissionActor

ACTOR = PermissionActor(user_id=7, current_tenant_id=1)


def _api(subjects):
    return m.F048ResourcePermissionApi(resources=SimpleNamespace(), runtime=SimpleNamespace(), subjects=subjects)


async def test_audit_object_name_uses_resource_display_name():
    subjects = SimpleNamespace(resource_display_names=AsyncMock(return_value={("workflow", "wf-1"): "报销助手"}))
    assert await _api(subjects)._audit_object_name("workflow", "wf-1") == "报销助手"
    subjects.resource_display_names.assert_awaited_once_with((("workflow", "wf-1"),))


async def test_audit_object_name_lookup_failure_falls_back_to_empty():
    subjects = SimpleNamespace(resource_display_names=AsyncMock(side_effect=RuntimeError("db down")))
    assert await _api(subjects)._audit_object_name("workflow", "wf-1") == ""


def test_grant_and_mode_rows_carry_object_name(monkeypatch):
    rows = []
    monkeypatch.setattr(AuditLogService, "record", classmethod(lambda cls, **kw: rows.append(kw)))
    change = lambda op, sid: SimpleNamespace(  # noqa: E731
        op=SimpleNamespace(value=op),
        subject=SimpleNamespace(type="user", id=sid),
        model_key="viewer",
        target_model_key=None,
        assignee_row_id=None,
    )
    request = SimpleNamespace(changes=[change("ADD", "8"), change("REMOVE", "9")])
    m._audit_resource_grant_change(ACTOR, "workflow", "wf-1", request, object_name="报销助手")
    m._audit_resource_mode(ACTOR, "workflow", "wf-1", "CUSTOM", object_name="报销助手")
    assert [(r["event_type"], r["object_name"], r["operator_id"]) for r in rows] == [
        ("grant_resource", "报销助手", 7),
        ("revoke_resource", "报销助手", 7),
        ("update_resource_mode", "报销助手", 7),
    ]
