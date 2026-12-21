"""Route condition ``applicant_user``: match the applicant against a list of accounts (v3.2 F004)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateRequest
from bisheng.approval.domain.services.approval_gate import ApprovalGate, pass_route_is_unconditional
from bisheng.approval.domain.services.approval_scenario_admin_service import ApprovalScenarioAdminService
from bisheng.common.errcode.approval import ApprovalRouteConditionInvalidError


def _route(route_id: int, match_config: dict) -> SimpleNamespace:
    return SimpleNamespace(id=route_id, enabled=True, match_config=match_config)


def _request(applicant_user_id: int) -> ApprovalGateRequest:
    return ApprovalGateRequest(
        tenant_id=1,
        scenario_code="app_publish_request",
        business_key="1",
        business_resource_type="app",
        business_resource_id="app-1",
        business_name="某应用",
        applicant_user_id=applicant_user_id,
        applicant_user_name="u",
    )


LISTED = {"field": "applicant_user", "user_ids": [7, 8], "user_names": ["alice", "bob"]}


class TestTheGateMatchesTheList:
    async def test_a_listed_applicant_takes_the_route(self):
        routes = [_route(1, LISTED), _route(2, {})]

        assert (await ApprovalGate(registry=None)._match_first_route(routes, _request(8))).id == 1

    async def test_an_unlisted_applicant_falls_through_to_the_next_route(self):
        routes = [_route(1, LISTED), _route(2, {})]

        assert (await ApprovalGate(registry=None)._match_first_route(routes, _request(9))).id == 2

    async def test_an_empty_list_matches_nobody(self):
        routes = [_route(1, {"field": "applicant_user", "user_ids": []})]

        assert await ApprovalGate(registry=None)._match_first_route(routes, _request(7)) is None

    def test_an_empty_list_counts_as_unconditional_for_pass(self):
        assert pass_route_is_unconditional({"field": "applicant_user", "user_ids": []})
        assert not pass_route_is_unconditional(LISTED)


class TestTheAdminSurfaceChecksTheList:
    @pytest.fixture(autouse=True)
    def eligible(self, monkeypatch):
        async def _eligible(tenant_id, user_ids):
            return tuple(uid for uid in user_ids if tenant_id == 1 and uid in {7, 8})

        monkeypatch.setattr(
            "bisheng.approval.domain.services.approval_scenario_admin_service.AppCandidateRepository.eligible_ids",
            _eligible,
        )

    async def test_valid_users_are_saved_once_each(self):
        config = await ApprovalScenarioAdminService._normalize_match_config(
            1, {"field": "applicant_user", "user_ids": [7, "8", 7], "user_names": ["alice", "bob"]}
        )

        assert config["user_ids"] == [7, 8]

    @pytest.mark.parametrize(
        "user_ids",
        [[], None, [7, 99], ["x"]],
        ids=["empty", "missing", "user-of-another-tenant-or-deleted", "not-an-id"],
    )
    async def test_an_invalid_list_is_refused(self, user_ids):
        with pytest.raises(ApprovalRouteConditionInvalidError):
            await ApprovalScenarioAdminService._normalize_match_config(
                1, {"field": "applicant_user", "user_ids": user_ids}
            )

    async def test_other_conditions_are_stored_as_given(self):
        config = {"field": "applicant_role", "value": "admin"}

        assert await ApprovalScenarioAdminService._normalize_match_config(1, config) == config
