"""F008 — an employee's import of a plugin / workbench package goes through approval."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateDecision, ApprovalGateResult
from bisheng.dsh_market.domain import import_approval as module
from bisheng.dsh_market.domain import permission
from bisheng.dsh_market.domain.permission import PLUGIN_RESOURCE_TYPE, WORKBENCH_RESOURCE_TYPE
from test.dsh_market.test_market import bundle
from test.dsh_market.test_market import service as market_service  # noqa: F401 - pytest fixture
from test.dsh_market.test_workbench import MemoryStorage, archive

REAL_IMPORT_APPROVAL = True
HOLDER = SimpleNamespace(tenant_id=2, user_id=30, admin=False)


@pytest.fixture
def plugins(request):
    return request.getfixturevalue("market_service")


@pytest.fixture
def workbenches(plugins):
    from bisheng.dsh_market.domain.workbench_repository import WorkbenchRepository
    from bisheng.dsh_market.domain.workbench_service import WorkbenchService

    return WorkbenchService(WorkbenchRepository(plugins.repository.sessions), MemoryStorage())


@pytest.fixture
def gate(monkeypatch, plugins, workbenches):
    """The approval engine replaced by a recorder; ``decision`` picks the verdict."""
    state = {"decision": ApprovalGateDecision.PENDING, "requests": []}
    repositories = {PLUGIN_RESOURCE_TYPE: plugins.repository, WORKBENCH_RESOURCE_TYPE: workbenches.repository}
    monkeypatch.setattr(module, "_repository", lambda resource_type: repositories[resource_type])

    class FakeGate:
        async def request_or_pass(self, request):
            state["requests"].append(request)
            return ApprovalGateResult(decision=state["decision"], instance_id=501, task_ids=[9])

    monkeypatch.setattr(module, "_build_gate", lambda: (FakeGate(), module.MarketImportScenarioHandler()))
    monkeypatch.setattr(module, "_applicant", AsyncMock(return_value=("zhangsan", 7)))
    registered = AsyncMock(return_value=None)
    monkeypatch.setattr(permission, "ensure_owned_registered", registered)
    state["registered"] = registered
    return state


async def test_an_employee_plugin_import_is_pending_and_raises_a_request(plugins, gate):
    task = plugins.import_bundle(2, 30, bundle())
    assert task["status"] == "completed"
    result = await module.submit_import_request(PLUGIN_RESOURCE_TYPE, plugins.repository, HOLDER, task)
    assert result["review_state"] == "pending" and result["review_instance_id"] == 501
    row = plugins.repository.get(2, result["resource_id"])
    assert (row["review_state"], row["publisher_user_id"], row["review_instance_id"]) == ("pending", 30, 501)
    request = gate["requests"][0]
    assert request.scenario_code == module.SCENARIO_CODE
    assert (request.business_resource_type, request.business_resource_id) == (PLUGIN_RESOURCE_TYPE, row["id"])
    assert (request.applicant_user_id, request.applicant_user_name, request.applicant_department_id) == (
        30,
        "zhangsan",
        7,
    )
    payload = request.payload_snapshot
    assert payload["resource_type"] == PLUGIN_RESOURCE_TYPE and payload["version"] == "1.0.0"
    assert payload["importer_user_id"] == 30 and payload["tenant_id"] == 2 and payload["name"] == "company-demo"
    gate["registered"].assert_not_awaited()
    # Employees do not see it; the catalog and the sync policies both filter it out.
    assert plugins.repository.employee_candidates(2) == []
    assert all(one["plugin_id"] != row["id"] for one in plugins.repository.policies(2))
    # The importer's management list still lists it (F008: own records before any grant).
    candidates = plugins.repository.admin_candidates(2)
    assert candidates[0]["publisher_user_id"] == 30


async def test_approval_marks_the_record_approved_and_makes_the_importer_the_owner(plugins, gate):
    task = plugins.import_bundle(2, 30, bundle())
    result = await module.submit_import_request(PLUGIN_RESOURCE_TYPE, plugins.repository, HOLDER, task)
    payload = gate["requests"][0].payload_snapshot
    handler = module.MarketImportScenarioHandler()
    outcome = await handler.on_approved(501, payload)
    assert outcome["status"] == "approved"
    row = plugins.repository.get(2, result["resource_id"])
    assert row["review_state"] == "approved" and row["review_reason"] is None
    gate["registered"].assert_awaited_once_with(
        PLUGIN_RESOURCE_TYPE, tenant_id=2, resource_id=row["id"], owner_user_id=30
    )
    assert [one["id"] for one in plugins.repository.employee_candidates(2)] == [row["id"]]


@pytest.mark.parametrize(
    "callback,reason,expected",
    [
        ("on_rejected", "包里带了可执行文件", "包里带了可执行文件"),
        ("on_withdrawn", None, module.REASON_WITHDRAWN),
        ("on_cancelled", None, module.REASON_CANCELLED),
    ],
)
async def test_rejection_withdrawal_and_cancellation_record_the_reason(plugins, gate, callback, reason, expected):
    task = plugins.import_bundle(2, 30, bundle())
    result = await module.submit_import_request(PLUGIN_RESOURCE_TYPE, plugins.repository, HOLDER, task)
    payload = gate["requests"][0].payload_snapshot
    handler = module.MarketImportScenarioHandler()
    await getattr(handler, callback)(501, payload, reason)
    row = plugins.repository.get(2, result["resource_id"])
    assert (row["review_state"], row["review_reason"]) == ("rejected", expected)
    assert (await handler.on_approved(501, payload))["status"] == "superseded"
    gate["registered"].assert_not_awaited()
    assert plugins.repository.employee_candidates(2) == []


async def test_a_pass_route_approves_at_once_and_a_reimport_reopens_review(plugins, gate):
    gate["decision"] = ApprovalGateDecision.PASS
    task = plugins.import_bundle(2, 30, bundle())
    result = await module.submit_import_request(PLUGIN_RESOURCE_TYPE, plugins.repository, HOLDER, task)
    assert result["review_state"] == "approved"
    gate["registered"].assert_awaited_once()
    gate["decision"] = ApprovalGateDecision.PENDING
    again = plugins.import_bundle(2, 30, bundle("1.1.0"))
    second = await module.submit_import_request(PLUGIN_RESOURCE_TYPE, plugins.repository, HOLDER, again)
    assert second["resource_id"] == result["resource_id"] and second["review_state"] == "pending"
    assert plugins.repository.get(2, result["resource_id"])["review_reason"] is None
    assert len(gate["requests"]) == 2


async def test_a_workbench_import_follows_the_same_path(workbenches, gate):
    task = workbenches.import_bundle(2, 30, archive())
    assert task["status"] == "completed"
    result = await module.submit_import_request(WORKBENCH_RESOURCE_TYPE, workbenches.repository, HOLDER, task)
    row = workbenches.repository.get(2, result["resource_id"])
    assert row["review_state"] == "pending" and row["publisher_user_id"] == 30
    assert workbenches.repository.employee_candidates(2) == []
    assert gate["requests"][0].payload_snapshot["resource_type"] == WORKBENCH_RESOURCE_TYPE
    assert gate["requests"][0].payload_snapshot["name"] == "dsh-example-workbench"
    await module.MarketImportScenarioHandler().on_approved(501, gate["requests"][0].payload_snapshot)
    assert [one["id"] for one in workbenches.repository.employee_candidates(2)] == [row["id"]]
    assert workbenches.repository.review_state_of(row["id"]) == "approved"


async def test_the_handler_describes_the_request_and_skips_the_applicant(monkeypatch):
    handler = module.MarketImportScenarioHandler()
    req = SimpleNamespace(
        business_name="Demo",
        tenant_id=2,
        applicant_user_id=30,
        payload_snapshot={
            "resource_type": WORKBENCH_RESOURCE_TYPE,
            "resource_id": "w1",
            "display_name": "便签",
            "name": "dsh-notes",
            "version": "1.2.0",
            "importer_user_id": 30,
            "importer_user_name": "zhangsan",
            "permissions": ["fs"],
        },
    )
    assert await handler.build_title(req) == "便签 · 工作台导入审批"
    detail = await handler.build_detail(req)
    assert detail["kind_text"] == "工作台" and detail["version"] == "1.2.0" and detail["permissions"] == ["fs"]
    assert (await handler.build_business_link(req))["path"] == "/build/plugins?section=workbenches"
    monkeypatch.setattr(
        "bisheng.approval.domain.services.approver_resolver.resolve_approvers_from_sources",
        AsyncMock(return_value=[30, 20, 21]),
    )
    assert await handler.resolve_approvers({"sources": [{"type": "tenant_admin"}]}, req) == [20, 21]
    assert await handler.resolve_approvers({"approver_user_ids": [30, 22]}, req) == [22]


def test_the_scenario_is_a_preset_a_seed_and_a_runtime_handler():
    from bisheng.approval.domain.services import approval_seed_service
    from bisheng.approval.domain.services.approval_registry import ApprovalRegistry

    preset = ApprovalRegistry.with_default_presets().get_preset(module.SCENARIO_CODE)
    assert preset is not None and preset.handler_key == module.SCENARIO_CODE
    assert set(preset.approver_source_types) == {"department_admin", "tenant_admin", "direct_user"}
    seeds = [
        one
        for one in approval_seed_service.DEFAULT_APPROVAL_SCENARIO_SEEDS
        if one["scenario_code"] == module.SCENARIO_CODE
    ]
    assert len(seeds) == 1 and seeds[0]["sources"] == [{"type": "department_admin"}, {"type": "tenant_admin"}]


async def test_the_runtime_factory_builds_a_fresh_handler():
    from bisheng.approval.domain.services.approval_runtime_handler_factory import build_runtime_handler

    first = await build_runtime_handler(module.SCENARIO_CODE)
    second = await build_runtime_handler(module.SCENARIO_CODE)
    assert isinstance(first, module.MarketImportScenarioHandler) and first is not second
