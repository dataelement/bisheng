"""On app publish a ``pass`` route must name who is exempt (v3.2 F004, revising INV-34).

The admin surface refuses an unconditional ``pass`` route on such a scenario
(18119), and the gate treats one that reached the table by other means as no
usable route. Neither the shared regular_user identity nor the built-in default
role qualifies. An empty applicant account list cannot qualify either. Other
scenarios keep their unconditional ``pass`` routes.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.approval.domain.models.approval_instance import ApprovalInstanceStatus
from bisheng.approval.domain.models.approval_scenario import ApprovalRouteRule, ApprovalScenario
from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository
from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateRequest
from bisheng.approval.domain.services.approval_exception_service import ApprovalExceptionService
from bisheng.approval.domain.services.approval_gate import ApprovalGate
from bisheng.approval.domain.services.approval_registry import ApprovalRegistry
from bisheng.approval.domain.services.approval_scenario_admin_service import ApprovalScenarioAdminService
from bisheng.common.errcode.approval import ApprovalRetryNoFlowRouteError, ApprovalScenarioForbidsPassRouteError
from bisheng.core.context.tenant import get_current_tenant_id, set_current_tenant_id

MANDATORY = "app_publish_request"  # pass_requires_condition=True
EXEMPTABLE = "menu_access_request"


@pytest_asyncio.fixture
async def scenario_db(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [ApprovalScenario.__table__, ApprovalRouteRule.__table__]
    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: SQLModel.metadata.create_all(sync_conn, tables=tables))

    @asynccontextmanager
    async def _factory():
        async with AsyncSession(bind=engine) as session:
            yield session

    monkeypatch.setattr(
        "bisheng.approval.domain.repositories.approval_scenario_repository.get_async_db_session",
        _factory,
    )
    # The tenant filter raises when multi-tenancy is on and no context is set,
    # and whether it is on depends on which test loaded the settings first — so
    # running this file alone proved nothing. Restore the previous value rather
    # than clearing it: leaving an ambient tenant behind is how test/permission
    # came to poison test/audit.
    previous = get_current_tenant_id()
    set_current_tenant_id(1)
    try:
        yield engine
    finally:
        set_current_tenant_id(previous)
        await engine.dispose()


async def _scenario(code: str) -> ApprovalScenario:
    return await ApprovalScenarioRepository.create_scenario(
        ApprovalScenario(tenant_id=1, scenario_code=code, scenario_name=code, enabled=True)
    )


def _route_payload(route_type: str, match_config: dict | None = None) -> dict:
    return {"route_name": "默认分支", "route_type": route_type, "sort_order": 0, "match_config": match_config or {}}


ADMINS = {"field": "applicant_role", "value": "admin"}
EVERYONE = {"field": "applicant_role", "value": "regular_user"}
DEFAULT_ROLE = {"field": "applicant_role", "value": "role_2"}


@pytest.fixture
def eligible(monkeypatch):
    async def _eligible(tenant_id, user_ids):
        return tuple(uid for uid in user_ids if uid in {7, 8})

    monkeypatch.setattr(
        "bisheng.approval.domain.services.approval_scenario_admin_service.AppCandidateRepository.eligible_ids",
        _eligible,
    )


class TestTheAdminSurfaceRefuses:
    async def test_a_pass_route_cannot_be_created_on_the_release_scenario(self, scenario_db):
        scenario = await _scenario(MANDATORY)

        with pytest.raises(ApprovalScenarioForbidsPassRouteError):
            await ApprovalScenarioAdminService.create_route(
                tenant_id=1, scenario_id=scenario.id, payload=_route_payload("pass")
            )

        assert await ApprovalScenarioRepository.list_route_rules(1, scenario.id) == []

    @pytest.mark.parametrize(
        "condition",
        [
            EVERYONE,
            DEFAULT_ROLE,
            {"field": "applicant_role"},
            {"field": "applicant_role", "value": "role_x"},
            {"field": "menu_key", "value": "board"},
        ],
    )
    async def test_pass_requires_an_eligible_applicant_condition(self, scenario_db, condition):
        scenario = await _scenario(MANDATORY)

        with pytest.raises(ApprovalScenarioForbidsPassRouteError):
            await ApprovalScenarioAdminService.create_route(
                tenant_id=1, scenario_id=scenario.id, payload=_route_payload("pass", condition)
            )

    @pytest.mark.parametrize("role", ["admin", "tenant_admin", "dept_admin", "role_20"])
    async def test_a_pass_route_naming_a_role_or_accounts_is_saved(self, scenario_db, eligible, role):
        scenario = await _scenario(MANDATORY)

        by_role = await ApprovalScenarioAdminService.create_route(
            tenant_id=1,
            scenario_id=scenario.id,
            payload=_route_payload("pass", {"field": "applicant_role", "value": role}),
        )
        by_account = await ApprovalScenarioAdminService.create_route(
            tenant_id=1,
            scenario_id=scenario.id,
            payload=_route_payload("pass", {"field": "applicant_user", "user_ids": [7], "user_names": ["alice"]}),
        )

        assert by_role["route_type"] == "pass"
        assert by_account["match_config"]["user_ids"] == [7]

    @pytest.mark.parametrize("condition", [{}, DEFAULT_ROLE])
    async def test_replacing_a_pass_condition_with_a_forbidden_one_is_refused(self, scenario_db, condition):
        """An update that sends only the condition is checked against the row's route type."""
        scenario = await _scenario(MANDATORY)
        created = await ApprovalScenarioAdminService.create_route(
            tenant_id=1, scenario_id=scenario.id, payload=_route_payload("pass", ADMINS)
        )

        with pytest.raises(ApprovalScenarioForbidsPassRouteError):
            await ApprovalScenarioAdminService.update_route(
                tenant_id=1, route_rule_id=created["id"], payload={"match_config": condition}
            )

        still = await ApprovalScenarioRepository.get_route_rule(created["id"])
        assert still.match_config == ADMINS

    async def test_a_flow_route_on_the_same_scenario_is_untouched(self, scenario_db):
        scenario = await _scenario(MANDATORY)

        created = await ApprovalScenarioAdminService.create_route(
            tenant_id=1, scenario_id=scenario.id, payload=_route_payload("flow")
        )

        assert created["route_type"] == "flow"

    @pytest.mark.parametrize("condition", [{}, DEFAULT_ROLE])
    async def test_an_existing_flow_route_cannot_be_switched_to_pass(self, scenario_db, condition):
        """The create-side refusal buys nothing if the update side lets it through."""
        scenario = await _scenario(MANDATORY)
        created = await ApprovalScenarioAdminService.create_route(
            tenant_id=1, scenario_id=scenario.id, payload=_route_payload("flow", condition)
        )

        with pytest.raises(ApprovalScenarioForbidsPassRouteError):
            await ApprovalScenarioAdminService.update_route(
                tenant_id=1, route_rule_id=created["id"], payload={"route_type": "pass"}
            )

        still = await ApprovalScenarioRepository.get_route_rule(created["id"])
        assert still is not None and still.route_type == "flow"

    async def test_scenarios_that_never_promised_this_keep_their_pass_route(self, scenario_db):
        """The refusal is per scenario, not a change to the approval centre.

        Menu access, channel subscription and knowledge-space joining have always
        been allowed an auto-approval branch, and tightening those would be a
        silent behaviour change for tenants already running them.
        """
        scenario = await _scenario(EXEMPTABLE)

        created = await ApprovalScenarioAdminService.create_route(
            tenant_id=1, scenario_id=scenario.id, payload=_route_payload("pass")
        )

        assert created["route_type"] == "pass"


class TestTheGateRefusesToHonourOne:
    @staticmethod
    def _gate(
        scenario_code: str, route_type: str, match_config: dict | None = None
    ) -> tuple[ApprovalGate, SimpleNamespace]:
        handler = SimpleNamespace(
            build_detail=AsyncMock(return_value={}),
            build_title=AsyncMock(return_value="某应用"),
        )
        registry = ApprovalRegistry.with_default_presets()
        registry.get_handler = AsyncMock(return_value=handler)
        route = SimpleNamespace(
            id=5, route_type=route_type, route_name="默认分支", flow_definition_id=None, match_config=match_config or {}
        )
        scenario_repository = SimpleNamespace(
            get_scenario_by_code=AsyncMock(
                return_value=SimpleNamespace(id=1, scenario_name="托管应用发布", enabled=True)
            ),
            list_route_rules=AsyncMock(return_value=[route]),
        )
        instance_repository = SimpleNamespace(
            find_duplicate_active_instance=AsyncMock(return_value=None),
            create_instance=AsyncMock(return_value=SimpleNamespace(id=11, business_name="某应用")),
            create_exception=AsyncMock(return_value=SimpleNamespace(id=12)),
            create_outbox=AsyncMock(return_value=SimpleNamespace(id=13)),
            create_task=AsyncMock(),
        )
        gate = ApprovalGate(
            registry=registry,
            scenario_repository=scenario_repository,
            instance_repository=instance_repository,
        )
        gate.route_matcher = AsyncMock(return_value=route)
        return gate, instance_repository

    @staticmethod
    def _request(scenario_code: str, **extra) -> ApprovalGateRequest:
        return ApprovalGateRequest(
            tenant_id=1,
            scenario_code=scenario_code,
            business_key="deployment:1",
            business_resource_type="app",
            business_resource_id="app-1",
            business_name="某应用",
            applicant_user_id=7,
            applicant_user_name="alice",
            payload_snapshot={},
            **extra,
        )

    @pytest.mark.parametrize("condition", [{}, EVERYONE, DEFAULT_ROLE, {"field": "menu_key", "value": "board"}])
    async def test_a_pass_route_does_not_auto_approve_a_release(self, monkeypatch, condition):
        monkeypatch.setattr(
            "bisheng.approval.domain.services.approval_gate.AuditLogDao.ainsert_v2",
            AsyncMock(),
        )
        gate, instance_repository = self._gate(MANDATORY, "pass", condition)
        gate._notify_admins_of_exception = AsyncMock()

        result = await gate.request_or_pass(self._request(MANDATORY))

        assert result.exception_type == "route_missing"
        gate._notify_admins_of_exception.assert_awaited_once()
        created = instance_repository.create_instance.await_args.args[0]
        assert created.status == ApprovalInstanceStatus.EXCEPTION, (
            "an unconditional pass route on app publish must land in the exception queue, never come back approved"
        )
        instance_repository.create_outbox.assert_not_awaited()

    @pytest.mark.parametrize("condition", [{}, DEFAULT_ROLE])
    async def test_a_pass_route_still_works_for_a_scenario_that_allows_it(self, monkeypatch, condition):
        monkeypatch.setattr(
            "bisheng.approval.domain.services.approval_gate.AuditLogDao.ainsert_v2",
            AsyncMock(),
        )
        gate, instance_repository = self._gate(EXEMPTABLE, "pass", condition)

        await gate.request_or_pass(self._request(EXEMPTABLE))

        created = instance_repository.create_instance.await_args.args[0]
        assert created.status == ApprovalInstanceStatus.APPROVED
        instance_repository.create_outbox.assert_awaited()

    async def test_retry_rejects_an_existing_default_role_exemption(self, scenario_db, monkeypatch):
        scenario = await _scenario(MANDATORY)
        await ApprovalScenarioRepository.create_route_rule(
            ApprovalRouteRule(tenant_id=1, scenario_id=scenario.id, **_route_payload("pass", DEFAULT_ROLE))
        )
        monkeypatch.setattr(
            "bisheng.approval.domain.services.approval_gate._get_user_role_labels",
            AsyncMock(return_value=frozenset({"regular_user", "role_2"})),
        )
        repo = AsyncMock()
        instance = SimpleNamespace(id=11, **self._request(MANDATORY).model_dump())
        with pytest.raises(ApprovalRetryNoFlowRouteError):
            await ApprovalExceptionService(instance_repository=repo)._retry_route_missing(
                SimpleNamespace(id=12), instance, operator_user_id=1
            )
        repo.update_instance.assert_not_awaited()
        repo.create_outbox.assert_not_awaited()

    async def test_a_named_pass_route_approves_a_release_and_holds_the_outbox_when_asked(self, monkeypatch):
        monkeypatch.setattr(
            "bisheng.approval.domain.services.approval_gate.AuditLogDao.ainsert_v2",
            AsyncMock(),
        )
        dispatched = []
        monkeypatch.setattr(ApprovalGate, "_dispatch_outbox_task", staticmethod(dispatched.append))
        gate, instance_repository = self._gate(MANDATORY, "pass", ADMINS)

        result = await gate.request_or_pass(self._request(MANDATORY, defer_dispatch=True))

        created = instance_repository.create_instance.await_args.args[0]
        assert created.status == ApprovalInstanceStatus.APPROVED
        assert (result.decision, result.outbox_id, result.route_name) == ("pass", 13, "默认分支")
        assert dispatched == [], "defer_dispatch leaves the outbox to the caller"

    async def test_without_defer_dispatch_a_pass_route_dispatches_at_once(self, monkeypatch):
        monkeypatch.setattr(
            "bisheng.approval.domain.services.approval_gate.AuditLogDao.ainsert_v2",
            AsyncMock(),
        )
        dispatched = []
        monkeypatch.setattr(ApprovalGate, "_dispatch_outbox_task", staticmethod(dispatched.append))
        gate, _ = self._gate(EXEMPTABLE, "pass")

        await gate.request_or_pass(self._request(EXEMPTABLE))

        assert dispatched == [13]
