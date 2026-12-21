"""Skill-owner value contracts shared with assistant consumers."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel


class SkillBindingSummary(BaseModel):
    skill_id: int
    name: str
    kind: Literal["tenant", "personal"]
    owner_user_id: int | None = None
    status: str = "enabled"


@dataclass(frozen=True, slots=True)
class SkillRuntimeSnapshot:
    skill_id: int
    tenant_id: int
    name: str
    display_name: str
    description: str
    kind: str
    owner_user_id: int
    storage_owner_user_id: int
    content_hash: str

    @property
    def path(self):
        return f"skills/by-id/{self.skill_id}/{self.name}"
