"""The body of a data rule: who it is for, which rows, which columns (spec §2.4)."""

from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

UserAttribute = Literal["employee_id", "user_name", "department_name", "department_code", "group_name"]
# Several values per user, so only membership comparisons make sense (AC-24).
MULTI_VALUE_ATTRIBUTES = frozenset({"department_name", "department_code", "group_name"})


class RuleSubject(BaseModel):
    type: Literal["everyone", "user", "department", "user_group"]
    id: int | None = None
    include_children: bool = True

    @model_validator(mode="after")
    def _needs_id(self):
        if self.type != "everyone" and self.id is None:
            raise ValueError("subject id is required")
        return self


class RuleCondition(BaseModel):
    column: str
    operator: Literal["eq", "ne", "in", "not_in", "gt", "ge", "lt", "le", "is_null", "not_null"]
    values: list[Any] = Field(default_factory=list)
    attribute: UserAttribute | None = None

    @model_validator(mode="after")
    def _shape(self):
        if self.operator in ("is_null", "not_null"):
            if self.values or self.attribute:
                raise ValueError("this comparison takes no value")
        elif self.attribute:
            if self.values:
                raise ValueError("use a fixed value or an attribute, not both")
            if self.attribute in MULTI_VALUE_ATTRIBUTES and self.operator not in ("in", "not_in"):
                raise ValueError("this attribute can only be used with in and not_in")
        elif not self.values or (self.operator not in ("in", "not_in") and len(self.values) != 1):
            raise ValueError("wrong number of values")
        return self


class RuleBody(BaseModel):
    subjects: list[RuleSubject] = Field(min_length=1)
    all_rows: bool = True
    match: Literal["all", "any"] = "all"
    conditions: list[RuleCondition] = Field(default_factory=list)
    # A column that is not listed is hidden, so a new column starts hidden (AC-12).
    columns: dict[str, Literal["visible", "masked", "hidden"]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _rows(self):
        if self.all_rows and self.conditions:
            raise ValueError("all rows and conditions exclude each other")
        if not self.all_rows and not self.conditions:
            raise ValueError("at least one condition is required")
        return self
