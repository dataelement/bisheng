"""F027 AC-16: route / flow / scenario admin changes each write one audit row.

Only the repository and the DAO are patched, so the real service code runs.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.approval.domain.services import approval_scenario_admin_service as svc_mod
from bisheng.approval.domain.services.approval_scenario_admin_service import ApprovalScenarioAdminService as Svc

Repo = svc_mod.ApprovalScenarioRepository
OP = {"operator_user_id": 7, "operator_user_name": "admin"}


def _row(**kw):
    return SimpleNamespace(model_dump=lambda: dict(kw), **kw)


SCENARIO = _row(id=1, tenant_id=1, scenario_code="menu_access_request", scenario_name="菜单权限申请")
ROUTE = _row(
    id=9, tenant_id=1, scenario_id=1, route_name="默认分支", route_type="flow", flow_definition_id=12, match_config={}
)
FLOW = _row(id=12, tenant_id=1, scenario_id=1, flow_name="默认流程")


@pytest.fixture
def audit(monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr(svc_mod.AuditLogDao, "ainsert_v2", mock)
    monkeypatch.setattr(Repo, "get_scenario", AsyncMock(return_value=SCENARIO))
    monkeypatch.setattr(Repo, "get_route_rule", AsyncMock(return_value=ROUTE))
    monkeypatch.setattr(Repo, "get_flow_definition", AsyncMock(return_value=FLOW))
    for name in (
        "delete_scenario",
        "delete_route_rule",
        "delete_flow_definition",
        "bulk_update_route_sort_order",
        "create_flow_version",
    ):
        monkeypatch.setattr(Repo, name, AsyncMock())
    monkeypatch.setattr(Repo, "create_route_rule", AsyncMock(return_value=ROUTE))
    monkeypatch.setattr(Repo, "update_route_rule", AsyncMock(return_value=ROUTE))
    monkeypatch.setattr(Repo, "create_flow_definition", AsyncMock(return_value=FLOW))
    monkeypatch.setattr(Repo, "list_route_rules", AsyncMock(return_value=[ROUTE]))
    monkeypatch.setattr(Repo, "list_route_rules_by_flow_definition", AsyncMock(return_value=[]))
    return mock


CASES = [
    (
        "approval.route.create",
        lambda: Svc.create_route(tenant_id=1, scenario_id=1, payload={"route_name": "x", "route_type": "flow"}, **OP),
        ("approval_route", "9", "默认分支"),
    ),
    (
        "approval.route.update",
        lambda: Svc.update_route(tenant_id=1, route_rule_id=9, payload={"route_name": "默认分支"}, **OP),
        ("approval_route", "9", "默认分支"),
    ),
    (
        "approval.route.delete",
        lambda: Svc.delete_route(tenant_id=1, route_rule_id=9, **OP),
        ("approval_route", "9", "默认分支"),
    ),
    (
        "approval.route.reorder",
        lambda: Svc.reorder_routes(tenant_id=1, scenario_id=1, ordered_route_ids=[9], **OP),
        ("approval_scenario", "1", "菜单权限申请"),
    ),
    (
        "approval.flow.create",
        lambda: Svc.create_flow(tenant_id=1, scenario_id=1, payload={"flow_name": "默认流程"}, **OP),
        ("approval_flow", "12", "默认流程"),
    ),
    (
        "approval.flow.delete",
        lambda: Svc.delete_flow(tenant_id=1, flow_definition_id=12, **OP),
        ("approval_flow", "12", "默认流程"),
    ),
    (
        "approval.scenario.delete",
        lambda: Svc.delete_scenario(tenant_id=1, scenario_id=1, **OP),
        ("approval_scenario", "1", "菜单权限申请"),
    ),
]


@pytest.mark.parametrize(("action", "call", "target"), CASES, ids=[c[0] for c in CASES])
async def test_admin_change_writes_one_row(audit, action, call, target):
    await call()

    audit.assert_awaited_once()
    kw = audit.await_args.kwargs
    assert kw["action"] == action
    assert (kw["operator_id"], kw["operator_name"]) == (7, "admin")
    assert (kw["target_type"], kw["target_id"], kw["object_name"]) == target
    assert kw["metadata"]["scenario_code"] == "menu_access_request"
    assert kw["note"]


async def test_reorder_note_lists_new_order(audit):
    await Svc.reorder_routes(tenant_id=1, scenario_id=1, ordered_route_ids=[9], **OP)
    assert audit.await_args.kwargs["note"] == "新顺序=默认分支"


async def test_failed_change_writes_nothing(audit, monkeypatch):
    monkeypatch.setattr(Repo, "get_route_rule", AsyncMock(return_value=None))
    with pytest.raises(ValueError):
        await Svc.delete_route(tenant_id=1, route_rule_id=9, **OP)
    monkeypatch.setattr(Repo, "list_route_rules_by_flow_definition", AsyncMock(return_value=[ROUTE]))
    with pytest.raises(svc_mod.ApprovalFlowInUseByRoutesError):
        await Svc.delete_flow(tenant_id=1, flow_definition_id=12, **OP)
    audit.assert_not_awaited()


async def test_audit_failure_does_not_fail_the_change(audit):
    audit.side_effect = RuntimeError("db down")
    await Svc.delete_route(tenant_id=1, route_rule_id=9, **OP)
    svc_mod.ApprovalScenarioRepository.delete_route_rule.assert_awaited_once_with(9)
