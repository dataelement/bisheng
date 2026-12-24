"""F030: user groups replace roles in credit allowances and model visibility."""

import pytest
from sqlmodel import Session, select

from bisheng.common.errcode.dsh import DshInvalidRequestError
from bisheng.database.models.group import Group
from bisheng.database.models.user_group import UserGroup
from bisheng.dsh.domain.models.unified_policy import CreditRule, ModelVisibility
from bisheng.dsh.domain.repositories.unified_policy import UnifiedPolicyRepository
from bisheng.dsh.domain.schemas.unified_policy import (
    UNLIMITED_TOKEN_LIMIT,
    CreditRuleInput,
    ModelVisibilityInput,
    PolicySubject,
)
from test.dsh.test_subject_policy import subject_store as subject_store
from test.dsh.test_unified_policy_repository import store as store

GROUP = PolicySubject(kind="GROUP", id=51)


@pytest.fixture
def grouped(store):
    """User 20 is an ordinary member of group 51; user 21 only administers it. Group 52 is another tenant's."""
    with Session(store) as session, session.begin():
        session.add_all(
            [
                Group(id=51, group_name="试点组", tenant_id=2),
                Group(id=52, group_name="别家的组", tenant_id=3),
                UserGroup(user_id=20, group_id=51, is_group_admin=False, tenant_id=2),
                UserGroup(user_id=21, group_id=51, is_group_admin=True, tenant_id=2),
            ]
        )
    return store


def _legacy_role_rows(session, *, model_id=7):
    # Rows written before F030 can no longer be created through the API.
    session.add(CreditRule(tenant_id=2, subject_type="ROLE", subject_id=41, monthly_token_limit=50, updated_by=20))
    session.add(
        ModelVisibility(
            tenant_id=2, model_id=model_id, everyone=False, subjects=[{"kind": "ROLE", "id": 41}], updated_by=20
        )
    )
    session.flush()


def test_group_allowance_applies_to_ordinary_members_only(grouped):
    with Session(grouped) as session, session.begin():
        repo = UnifiedPolicyRepository(session)
        repo.save_rule(GROUP, 20, CreditRuleInput(version=0, monthly_credits="100"))
        assert repo.effective(20).monthly_token_limit == 100_000_000
        assert repo.effective(21).monthly_token_limit == UNLIMITED_TOKEN_LIMIT
        assert repo.preview_user_limit(20, CreditRuleInput(version=0, monthly_credits="300")) == 300_000_000
        assert repo.preview_user_limit(20, CreditRuleInput(version=0, monthly_credits="30")) == 100_000_000


def test_leaving_or_deleting_the_group_drops_its_allowance_and_grant(grouped):
    """AC-29, AC-37."""
    with Session(grouped) as session, session.begin():
        repo = UnifiedPolicyRepository(session)
        repo.save_rule(GROUP, 20, CreditRuleInput(version=0, monthly_credits="100"))
        repo.save_visibility(7, 20, ModelVisibilityInput(version=0, subjects=[GROUP]))
        assert repo.visible_model_ids(20, [7]) == {7}
        assert repo.visible_model_ids(21, [7]) == set()
        session.delete(session.get(Group, 51))
        session.flush()
        # A residual membership row of a deleted group must not count.
        assert repo.effective(20).monthly_token_limit == UNLIMITED_TOKEN_LIMIT
        assert repo.visible_model_ids(20, [7]) == set()
        rule = next(item for item in repo.rules() if item["subject_type"] == "GROUP")
        assert rule["name"] is None
        # AC-29: the administrator can still disable it, but cannot revive or change it.
        disabled = repo.save_rule(GROUP, 20, CreditRuleInput(version=1, enabled=False, monthly_credits="100"))
        assert disabled["enabled"] is False
        with pytest.raises(DshInvalidRequestError):
            repo.save_rule(GROUP, 20, CreditRuleInput(version=2, enabled=True, monthly_credits="100"))


def test_groups_of_another_tenant_or_unknown_ids_are_rejected(grouped):
    """AC-28."""
    with Session(grouped) as session, session.begin():
        repo = UnifiedPolicyRepository(session)
        for group_id in (52, 999):
            with pytest.raises(DshInvalidRequestError):
                repo.save_rule(
                    PolicySubject(kind="GROUP", id=group_id), 20, CreditRuleInput(version=0, monthly_credits="1")
                )
            with pytest.raises(DshInvalidRequestError):
                repo.save_visibility(
                    7, 20, ModelVisibilityInput(version=0, subjects=[PolicySubject(kind="GROUP", id=group_id)])
                )


def test_subject_options_offer_groups_instead_of_roles(grouped):
    with Session(grouped) as session:
        options = UnifiedPolicyRepository(session).subject_options()
    kinds = {item["kind"] for item in options}
    assert kinds == {"DEPARTMENT", "GROUP"}
    assert [item for item in options if item["kind"] == "GROUP"] == [
        {"kind": "GROUP", "id": 51, "name": "试点组", "depth": 0}
    ]


def test_legacy_role_rows_are_ignored_hidden_and_do_not_break_parsing(grouped):
    with Session(grouped) as session, session.begin():
        _legacy_role_rows(session)
        repo = UnifiedPolicyRepository(session)
        # User 20 holds role 41 (see subject_store) but neither the allowance nor the grant applies.
        assert repo.effective(20).monthly_token_limit == UNLIMITED_TOKEN_LIMIT
        assert repo.effective(20).allowed_model_ids == []
        assert repo.visible_model_ids(20, [7, 8]) == {8}
        assert repo.rules() == []
        assert repo.visibility(7)["subjects"] == []
        # Saving the model again clears the stored role grant.
        repo.save_visibility(7, 20, ModelVisibilityInput(version=1, subjects=[GROUP]))
        stored = session.exec(select(ModelVisibility).where(ModelVisibility.model_id == 7)).one()
        assert stored.subjects == [{"kind": "GROUP", "id": 51}]
