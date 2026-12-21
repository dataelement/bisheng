"""Request bodies of the self-check endpoints (F001 T013b)."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from bisheng.selfcheck.domain import checklist


class StartRunBody(BaseModel):
    # Required checks always run; this picks the optional groups.
    groups: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("groups")
    @classmethod
    def _known_groups(cls, value: list[str]) -> list[str]:
        unknown = sorted(set(value) - checklist.group_keys())
        if unknown:
            raise ValueError(f"unknown check groups: {unknown}")
        return list(dict.fromkeys(value))


class BrowserResultBody(BaseModel):
    item_id: str = Field(max_length=64)
    status: Literal["pass", "fail"]
    reason: str | None = Field(default=None, max_length=2000)
