"""Route conditions ``publish_app`` and ``all_of`` (v3.2 F009)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from bisheng.approval.api.endpoints import approval_admin
from bisheng.approval.domain.models.approval_scenario import ApprovalRouteRule, ApprovalScenario
from bisheng.approval.domain.repositories import approval_scenario_repository, publish_app_repository
from bisheng.approval.domain.repositories.approval_scenario_repository import ApprovalScenarioRepository
from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateRequest
from bisheng.approval.domain.services.approval_exception_service import ApprovalExceptionService
from bisheng.approval.domain.services.approval_gate import ApprovalGate, pass_route_is_unconditional
from bisheng.approval.domain.services.approval_registry import ApprovalRegistry
from bisheng.approval.domain.services.approval_scenario_admin_service import ApprovalScenarioAdminService
from bisheng.common.errcode.approval import (
    ApprovalRetryNoFlowRouteError,
    ApprovalRouteConditionIncompleteError,
    ApprovalRouteConditionInvalidError,
    ApprovalScenarioForbidsPassRouteError,
)
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.app import App
from test.fixtures.managed_tenant import managed_db as managed_db
from test.fixtures.managed_tenant import management_scope

APPS = {"field": "publish_app", "app_ids": ["app-1", "app-2"], "app_names": ["One", "Two"]}
ALICE = {"field": "applicant_user", "user_ids": [7], "user_names": ["alice"]}
DEFAULT_ROLE = {"field": "applicant_role", "value": "role_2"}
EVERYONE = {"field": "applicant_role", "value": "regular_user"}


def _all(*conditions) -> dict:
    return {"field": "all_of", "conditions": list(conditions)}


def _request(app_id: str = "app-1", user_id: int = 7, resource_type: str = "app") -> ApprovalGateRequest:
    return ApprovalGateRequest(
        tenant_id=1,
        scenario_code="app_publish_request",
        business_key="1",
        business_resource_type=resource_type,
        business_resource_id=app_id,
        business_name="One",
        applicant_user_id=user_id,
        applicant_user_name="u",
        payload_snapshot={"source": "cli"},
    )


async def _matched(config: dict, request: ApprovalGateRequest) -> bool:
    routes = [SimpleNamespace(id=1, enabled=True, match_config=config), SimpleNamespace(id=2, match_config={})]
    return (await ApprovalGate(registry=None)._match_first_route(routes, request)).id == 1


class TestMatching:
    async def test_only_a_listed_app_matches(self):
        assert await _matched(APPS, _request("app-2"))
        assert not await _matched(APPS, _request("app-3"))
        assert not await _matched(APPS, _request("app-1", resource_type="channel"))
        assert not await _matched({"field": "publish_app", "app_ids": []}, _request())

    async def test_every_condition_must_hold(self):
        config = _all(APPS, ALICE)

        assert await _matched(config, _request("app-1", 7))
        assert not await _matched(config, _request("app-1", 8))
        assert not await _matched(config, _request("app-3", 7))

    async def test_identity_and_payload_conditions_combine_too(self, monkeypatch):
        labels = AsyncMock(return_value=frozenset({"regular_user", "role_2"}))
        monkeypatch.setattr("bisheng.approval.domain.services.approval_gate._get_user_role_labels", labels)

        assert await _matched(_all(DEFAULT_ROLE, {"field": "source", "value": "cli"}), _request())
        assert not await _matched(_all(DEFAULT_ROLE, {"field": "source", "value": "desktop"}), _request())

    @pytest.mark.parametrize(
        "conditions",
        [None, [], "x", [APPS, {}], [APPS, "x"], [APPS, {"field": ["x"]}], [APPS, _all(APPS, ALICE)]],
        ids=repr,
    )
    async def test_a_damaged_combination_matches_nothing(self, conditions):
        config = {"field": "all_of", "conditions": conditions}

        assert not await _matched(config, _request())
        assert pass_route_is_unconditional(config)


@pytest.mark.parametrize(
    ("config", "allowed"),
    [
        (APPS, True),
        (_all(APPS, ALICE), True),
        (_all(DEFAULT_ROLE, APPS), True),
        ({"field": "publish_app", "app_ids": []}, False),
        (_all(DEFAULT_ROLE, {"field": "menu_key", "value": "board"}), False),
        (_all(EVERYONE, DEFAULT_ROLE), False),
    ],
)
def test_one_limiting_condition_is_enough_for_an_exemption(config, allowed):
    assert pass_route_is_unconditional(config) is not allowed


@pytest.fixture
async def db(managed_db, monkeypatch):
    await managed_db.create(App, ApprovalScenario, ApprovalRouteRule)
    for module in (publish_app_repository, approval_scenario_repository):
        monkeypatch.setattr(module, "get_async_db_session", managed_db.sessions)
    monkeypatch.setattr(
        "bisheng.approval.domain.services.approval_scenario_admin_service.AppCandidateRepository.eligible_ids",
        AsyncMock(side_effect=lambda _tenant, ids: tuple(uid for uid in ids if uid == 7)),
    )
    monkeypatch.setattr(ApprovalScenarioAdminService, "_audit", AsyncMock())
    rows = [
        ("app-1", "Sales 100%", "sales", 1, "online", "app"),
        ("app-2", "Two", "second", 1, "draft", "workbench"),
        ("gone", "Gone", "gone", 1, "deleted", "app"),
        ("foreign", "Foreign", "foreign", 2, "online", "app"),
    ]
    with tenant_execution_scope(1):
        async with managed_db.sessions() as session:
            for app_id, name, slug, tenant_id, state, kind in rows:
                with tenant_execution_scope(tenant_id):
                    session.add(
                        App(
                            id=app_id,
                            name=name,
                            slug=slug,
                            tenant_id=tenant_id,
                            state=state,
                            kind=kind,
                            owner_user_id=7,
                        )
                    )
                    await session.commit()
        yield managed_db


async def _scenario(code: str = "app_publish_request") -> ApprovalScenario:
    return await ApprovalScenarioRepository.create_scenario(
        ApprovalScenario(tenant_id=1, scenario_code=code, scenario_name=code, enabled=True)
    )


async def _create(scenario, config: dict, route_type: str = "pass") -> dict:
    return await ApprovalScenarioAdminService.create_route(
        tenant_id=1,
        scenario_id=scenario.id,
        payload={"route_name": "Auto", "route_type": route_type, "match_config": config},
    )


class TestSaving:
    async def test_app_only_exemption_is_saved_with_current_names(self, db):
        row = await _create(await _scenario(), {**APPS, "app_names": ["forged", "forged"]})

        assert row["match_config"] == {**APPS, "app_names": ["Sales 100%", "Two"]}

    async def test_a_deleted_app_keeps_the_branch_editable(self, db):
        row = await _create(await _scenario(), {"field": "publish_app", "app_ids": ["app-1", "gone"]})

        assert row["match_config"]["app_names"] == ["Sales 100%", "Gone"]

    async def test_a_combination_is_saved(self, db):
        row = await _create(await _scenario(), _all(APPS, ALICE))

        assert [c["field"] for c in row["match_config"]["conditions"]] == ["publish_app", "applicant_user"]

    @pytest.mark.parametrize(
        "config",
        [
            {"field": "publish_app", "app_ids": []},
            {"field": "publish_app", "app_ids": ["app-1", "foreign"]},
            {"field": "publish_app", "app_ids": ["missing"]},
            {"field": "publish_app", "app_ids": "app-1"},
            {"field": "applicant_role", "value": ""},
            _all(APPS),
            _all(APPS, APPS),
            _all(APPS, _all(APPS, ALICE)),
            _all(APPS, {"field": "applicant_role"}),
            {"field": "all_of"},
        ],
        ids=repr,
    )
    async def test_incomplete_or_foreign_conditions_are_refused(self, db, config):
        scenario = await _scenario()

        with pytest.raises(ApprovalRouteConditionIncompleteError):
            await _create(scenario, config, "flow")
        assert await ApprovalScenarioRepository.list_route_rules(1, scenario.id) == []

    async def test_accounts_inside_a_combination_are_still_checked(self, db):
        with pytest.raises(ApprovalRouteConditionInvalidError):
            await _create(await _scenario(), _all(APPS, {"field": "applicant_user", "user_ids": [99]}))

    async def test_a_combination_that_exempts_everyone_is_refused(self, db):
        scenario = await _scenario()
        config = _all(DEFAULT_ROLE, {"field": "menu_key", "value": "board"})

        with pytest.raises(ApprovalScenarioForbidsPassRouteError):
            await _create(scenario, config)
        created = await _create(scenario, _all(APPS, ALICE))
        with pytest.raises(ApprovalScenarioForbidsPassRouteError):
            await ApprovalScenarioAdminService.update_route(
                tenant_id=1, route_rule_id=created["id"], payload={"match_config": config}
            )
        toggled = await ApprovalScenarioAdminService.update_route(
            tenant_id=1, route_rule_id=created["id"], payload={"enabled": False}
        )
        assert toggled["match_config"] == created["match_config"]

    async def test_other_scenarios_may_combine_without_a_limiting_condition(self, db):
        config = _all(DEFAULT_ROLE, {"field": "menu_key", "value": "board"})

        assert (await _create(await _scenario("menu_access_request"), config))["match_config"] == config


async def test_retry_uses_the_same_app_rule(db, monkeypatch):
    scenario = await _scenario()
    await _create(scenario, APPS)
    monkeypatch.setattr(ApprovalGate, "_dispatch_outbox_task", staticmethod(lambda _id: None))
    repo = AsyncMock()
    repo.create_outbox.return_value = SimpleNamespace(id=3)
    service = ApprovalExceptionService(instance_repository=repo)
    monkeypatch.setattr(service, "_resolve_exception", AsyncMock())

    def instance(app_id):
        return SimpleNamespace(id=11, handler_key="app_publish_request", **_request(app_id).model_dump())

    with pytest.raises(ApprovalRetryNoFlowRouteError):
        await service._retry_route_missing(SimpleNamespace(id=1), instance("app-3"), operator_user_id=1)
    repo.create_outbox.assert_not_awaited()
    await service._retry_route_missing(SimpleNamespace(id=1), instance("app-1"), operator_user_id=1)
    repo.create_outbox.assert_awaited_once()


def test_only_app_publish_offers_the_app_condition():
    offering = [
        p.scenario_code
        for p in ApprovalRegistry.with_default_presets().list_presets()
        if "publish_app" in p.condition_fields
    ]

    assert offering == ["app_publish_request"]


class TestOptions:
    @staticmethod
    async def _ids(user, **query):
        params = {"keyword": "", "page": 1, "limit": 50, **query}
        response = await approval_admin.list_app_options(**params, login_user=user)
        return [row["id"] for row in response.data["data"]], response.data["total"]

    async def test_lists_live_apps_of_the_managed_tenant(self, db, monkeypatch):
        monkeypatch.setattr("bisheng.permission.application.is_tenant_admin", AsyncMock(return_value=True))
        admin = SimpleNamespace(user_id=7, tenant_id=1, is_global_super=False)

        ids, total = await self._ids(admin)
        assert (set(ids), total) == ({"app-1", "app-2"}, 2)
        assert await self._ids(admin, keyword="0%") == (["app-1"], 1)
        assert await self._ids(admin, keyword="%") == (["app-1"], 1)
        assert await self._ids(admin, keyword="second") == (["app-2"], 1)
        first, second = await self._ids(admin, limit=1), await self._ids(admin, limit=1, page=2)
        assert {first[0][0], second[0][0]} == {"app-1", "app-2"}

    async def test_a_super_admin_sees_the_selected_tenant(self, db):
        root = SimpleNamespace(user_id=1, tenant_id=1, is_global_super=True)
        with management_scope(home=1, target=2):
            assert await self._ids(root) == (["foreign"], 1)

    async def test_an_ordinary_user_is_refused(self, db, monkeypatch):
        monkeypatch.setattr("bisheng.permission.application.is_tenant_admin", AsyncMock(return_value=False))
        with pytest.raises(HTTPException) as refused:
            await self._ids(SimpleNamespace(user_id=9, tenant_id=1, is_global_super=False))
        assert refused.value.status_code == 403
