from decimal import Decimal

import pytest
from pydantic import ValidationError

from bisheng.dsh.domain.schemas.unified_policy import (
    UNLIMITED_TOKEN_LIMIT,
    CreditRuleInput,
    ModelVisibilityInput,
    PolicySubject,
    credit_balance,
    credits_from_tokens,
    effective_token_limit,
)


def test_visibility_is_independent_of_credit_balance():
    visibility = ModelVisibilityInput(version=0, subjects=[PolicySubject(kind="GROUP", id=8)])
    assert visibility.permits(user_id=3, departments=set(), groups={8})
    assert effective_token_limit(user_id=3, departments=set(), groups={8}, rules=[]) == UNLIMITED_TOKEN_LIMIT
    assert not visibility.permits(user_id=3, departments={8}, groups=set())


def test_membership_changes_and_everyone():
    policy = ModelVisibilityInput(version=2, subjects=[PolicySubject(kind="DEPARTMENT", id=4)])
    assert policy.permits(user_id=3, departments={4, 5}, groups=set())
    assert not policy.permits(user_id=3, departments={6}, groups=set())
    assert ModelVisibilityInput(version=0, everyone=True).permits(user_id=3, departments=set(), groups=set())


def test_role_subjects_are_retired():
    """AC-32: role subjects can no longer be created or changed."""
    # F030: role-based credits and model grants no longer exist; only legacy rows remain in storage.
    with pytest.raises(ValidationError):
        PolicySubject(kind="ROLE", id=8)


@pytest.mark.parametrize(
    "personal,department,group,expected",
    [
        (10000, 5000, 8000, 10000),
        (1000, 5000, 8000, 8000),
        (1000, 5000, 2000, 5000),
        (0, 5000, 8000, 8000),
        (5000, 5000, 5000, 5000),
    ],
)
def test_matching_credit_allowances_use_maximum(personal, department, group, expected):
    rules = [
        {"subject_type": "USER", "subject_id": 3, "enabled": True, "monthly_token_limit": personal * 1_000_000},
        {"subject_type": "DEPARTMENT", "subject_id": 4, "enabled": True, "monthly_token_limit": department * 1_000_000},
        {"subject_type": "GROUP", "subject_id": 8, "enabled": True, "monthly_token_limit": group * 1_000_000},
    ]
    assert effective_token_limit(user_id=3, departments={4}, groups={8}, rules=rules) == expected * 1_000_000


def test_only_enabled_matching_allowances_contribute():
    rules = [
        {"subject_type": "USER", "subject_id": 3, "enabled": False, "monthly_token_limit": 10000},
        {"subject_type": "USER", "subject_id": 9, "enabled": True, "monthly_token_limit": 20000},
        {"subject_type": "DEPARTMENT", "subject_id": 4, "enabled": True, "monthly_token_limit": 5000},
        {"subject_type": "GROUP", "subject_id": 8, "enabled": True, "monthly_token_limit": 8000},
    ]
    assert effective_token_limit(user_id=3, departments={4}, groups={8}, rules=rules) == 8000
    assert effective_token_limit(user_id=3, departments={4}, groups=set(), rules=rules) == 5000
    assert effective_token_limit(user_id=3, departments=set(), groups=set(), rules=rules) == UNLIMITED_TOKEN_LIMIT


def test_legacy_role_rules_never_match():
    # A stored ROLE rule with the same id as the user's group must not leak into the group's allowance.
    rules = [{"subject_type": "ROLE", "subject_id": 8, "enabled": True, "monthly_token_limit": 8000}]
    assert effective_token_limit(user_id=3, departments=set(), groups={8}, rules=rules) == UNLIMITED_TOKEN_LIMIT


def test_unconfigured_user_is_uncapped_but_a_matching_zero_still_denies():
    zero = [{"subject_type": "USER", "subject_id": 3, "enabled": True, "monthly_token_limit": 0}]
    assert effective_token_limit(user_id=3, departments=set(), groups=set(), rules=zero) == 0
    disabled = [{**zero[0], "enabled": False}]
    assert effective_token_limit(user_id=3, departments=set(), groups=set(), rules=disabled) == UNLIMITED_TOKEN_LIMIT


def test_conversion_preserves_small_usage_and_allows_negative_remaining():
    assert CreditRuleInput(version=0, monthly_credits="500").monthly_token_limit == 500_000_000
    assert Decimal(credits_from_tokens(1)) == Decimal("0.000001")
    with pytest.raises(ValueError):
        credits_from_tokens(-1)
    assert credit_balance(limit=500_000_000, used=499_000_001)["remaining"] == "0.999999"
    assert credit_balance(limit=0, used=1)["remaining"] == "-0.000001"
    assert credit_balance(limit=1_000_000_000, used=1_284_754_515)["remaining"] == "-284.754515"
    assert credit_balance(limit=100, used=None)["remaining"] is None
    assert credit_balance(limit=100, used=1)["unlimited"] is False
    assert credit_balance(limit=UNLIMITED_TOKEN_LIMIT, used=1)["unlimited"] is True


def test_ambiguous_or_duplicate_scope_is_rejected():
    subject = PolicySubject(kind="USER", id=3)
    with pytest.raises(ValidationError):
        ModelVisibilityInput(version=0, everyone=True, subjects=[subject])
    with pytest.raises(ValidationError):
        ModelVisibilityInput(version=0, subjects=[subject, subject])
    with pytest.raises(ValidationError):
        CreditRuleInput(version=0, monthly_credits=True)


@pytest.mark.parametrize(
    "credits",
    ["-1", "1e3", "0.01", "1.00", "1000000.1", "1000001", "0.0000001", "9223372036854.775808", "NaN", "01", 500, True],
)
def test_credit_input_preserves_exact_decimal_contract(credits):
    with pytest.raises(ValidationError):
        CreditRuleInput(version=0, monthly_credits=credits)


def test_credit_input_accepts_smallest_allowance_increment():
    assert CreditRuleInput(version=0, monthly_credits="0.1").monthly_token_limit == 100_000


@pytest.mark.parametrize("multiplier", ["1", "1.25", "0", "1000.01", None])
def test_removed_model_multiplier_is_accepted_and_ignored(multiplier):
    # F016: older admin pages still send it; it no longer affects billing.
    value = ModelVisibilityInput(version=0, credit_multiplier=multiplier)
    assert not hasattr(value, "credit_rate")


@pytest.mark.parametrize("multiplier", [True, 1.25, "1" * 17])
def test_removed_model_multiplier_must_still_be_a_short_string(multiplier):
    with pytest.raises(ValidationError):
        ModelVisibilityInput(version=0, credit_multiplier=multiplier)


@pytest.mark.parametrize(
    "credits,tokens",
    [("0", 0), ("999999.9", 999999900000), ("1000000", 1000000000000), ("1000000.0", 1000000000000)],
)
def test_credit_allowance_accepts_business_boundaries(credits, tokens):
    assert CreditRuleInput(version=0, monthly_credits=credits).monthly_token_limit == tokens
