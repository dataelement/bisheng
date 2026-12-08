"""Shared model visibility and personal credit rules for Chat and Work."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

TOKENS_PER_CREDIT = 1_000_000
MAX_MONTHLY_CREDITS = 1_000_000
MAX_TOKEN_LIMIT = 9_223_372_036_854_775_807
# A user no enabled credit rule reaches is not capped. The ledger compares
# counters as int64 strings, so the int64 ceiling admits every call while every
# int-typed consumer keeps working unchanged.
UNLIMITED_TOKEN_LIMIT = MAX_TOKEN_LIMIT


def credits_from_tokens(tokens: int, *, allow_negative: bool = False) -> str:
    """Keep accounting exact, including consumption below one credit."""
    if type(tokens) is not int or (not allow_negative and tokens < 0):
        raise ValueError("Token amounts must be integers" if allow_negative else "Token amounts must be nonnegative integers")
    return format(Decimal(tokens) / TOKENS_PER_CREDIT, "f")


class PolicySubject(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    # F030: ROLE was retired; legacy ROLE rows stay in storage but are never read.
    kind: Literal["DEPARTMENT", "GROUP", "USER"]
    id: int = Field(gt=0, le=MAX_TOKEN_LIMIT)


class ModelVisibilityInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=0)
    # F016: the per-model multiplier was removed; older admin pages still send it on every save,
    # so it is accepted and ignored instead of being rejected by extra="forbid".
    credit_multiplier: str | None = Field(default=None, max_length=16)
    everyone: bool = False
    subjects: list[PolicySubject] = Field(default_factory=list, max_length=10000)

    @model_validator(mode="after")
    def validate_scope(self):
        if self.everyone and self.subjects:
            raise ValueError("Everyone visibility has an empty subject list")
        if len(set(self.subjects)) != len(self.subjects):
            raise ValueError("Visibility subjects must be unique")
        return self

    def permits(self, *, user_id: int, departments: set[int], groups: set[int]) -> bool:
        memberships = {"USER": {user_id}, "DEPARTMENT": departments, "GROUP": groups}
        return self.everyone or any(subject.id in memberships[subject.kind] for subject in self.subjects)


class CreditRuleValue(BaseModel):
    """Exact stored allowance, including values imported from legacy policies."""

    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=0)
    monthly_credits: str = Field(pattern=r"^(0|[1-9][0-9]{0,12})(\.[0-9]{1,6})?$")

    @model_validator(mode="after")
    def validate_limit(self):
        if self.monthly_token_limit > MAX_TOKEN_LIMIT:
            raise ValueError("Credit limit exceeds the accounting range")
        return self

    enabled: bool = True

    @property
    def monthly_token_limit(self) -> int:
        return int(Decimal(self.monthly_credits) * TOKENS_PER_CREDIT)


class CreditRuleInput(CreditRuleValue):
    """Business limits for administrator-created or edited allowances."""

    monthly_credits: str = Field(pattern=r"^(0|[1-9][0-9]{0,6})(\.[0-9])?$")

    @model_validator(mode="after")
    def validate_monthly_allowance(self):
        if self.monthly_token_limit > MAX_MONTHLY_CREDITS * TOKENS_PER_CREDIT:
            raise ValueError("Monthly credits must be between 0 and 1000000 with up to 1 decimal place")
        return self


def effective_token_limit(*, user_id: int, departments: set[int], groups: set[int], rules: list[dict]) -> int:
    """Use the highest enabled allowance across matching users, departments and user groups.

    No matching enabled rule means no cap: enabling the client module must not
    cut off daily chat and task mode for everyone the admin has not configured.
    Once any rule matches it applies as written, including an explicit zero.
    """
    memberships = {"USER": {user_id}, "DEPARTMENT": departments, "GROUP": groups}
    matching = [
        rule for rule in rules if rule["enabled"] and rule["subject_id"] in memberships.get(rule["subject_type"], set())
    ]
    return max((rule["monthly_token_limit"] for rule in matching), default=UNLIMITED_TOKEN_LIMIT)


def credit_balance(*, limit: int, used: int | None) -> dict:
    return {
        "limit": credits_from_tokens(limit),
        "used": credits_from_tokens(used) if used is not None else None,
        # 剩余积分允许为负数，如实反映透支差额
        "remaining": credits_from_tokens(limit - used, allow_negative=True) if used is not None else None,
        "tokens_per_credit": TOKENS_PER_CREDIT,
        # limit/remaining stay numeric strings for existing clients; a client that
        # knows this flag shows "unlimited" instead of the int64 ceiling.
        "unlimited": limit == UNLIMITED_TOKEN_LIMIT,
    }
