"""API schemas for the Linsight skill module (F035 Track D, contract C3 + 2026-06-12 increment)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from bisheng.linsight.domain.models.linsight_skill import LinsightSkill

SkillProvider = Literal["personal", "platform"]


def skill_provider(skill: LinsightSkill) -> SkillProvider:
    """Whether a user uploaded the skill for themselves or the tenant provides it."""
    return "personal" if skill.source == "personal" or skill.owner_user_id else "platform"


class SkillBrief(BaseModel):
    """Management list item. UI shows display_name/description/enabled only;
    name (skill ID) is detail-level, source is internal provenance."""

    id: int
    name: str
    display_name: str
    description: str
    enabled: bool
    default_checked: bool = False
    # F005: hidden from end-user pickers and always available while enabled.
    auto_enabled: bool = False
    recommended: bool = False
    source: str
    create_time: datetime | None = None
    update_time: datetime | None = None

    @classmethod
    def from_model(cls, skill: LinsightSkill) -> SkillBrief:
        return cls(
            id=skill.id,
            name=skill.name,
            display_name=skill.display_name or skill.name,
            description=skill.description,
            enabled=bool(skill.enabled),
            default_checked=bool(skill.default_checked),
            recommended=bool(getattr(skill, "recommended", False)),
            auto_enabled=bool(getattr(skill, "auto_enabled", False)),
            source=skill.source,
            create_time=skill.create_time,
            # never-edited skills report their creation time as the modified time
            update_time=skill.update_time or skill.create_time,
        )


class SkillSelectable(BaseModel):
    """End-user picker item: an opened skill, or a recommended one the user has not opened (``enabled=False``)."""

    id: int | None = None
    name: str
    display_name: str
    description: str
    # Usage mode "on by default": the picker preselects it the first time the user sees it.
    default_checked: bool = False
    recommended: bool = False
    enabled: bool = True


class SkillRuntimeEntry(SkillSelectable):
    """Stable identity and bundle revision for authenticated runtime consumers."""

    id: int
    auto_enabled: bool
    content_hash: str
    # Lets clients group a user's own uploads apart from the skills the tenant provides.
    source: SkillProvider


class SkillFileEntry(BaseModel):
    path: str
    size: int


class SkillDetail(SkillBrief):
    """Detail view: SKILL.md body preview/source + bundle file tree."""

    preview: str = ""
    source_text: str = ""
    files: list[SkillFileEntry] = Field(default_factory=list)
    # Import-time only: original frontmatter name when it was auto-normalized
    # to a spec-legal skill ID (e.g. "Presentations" -> "presentations").
    normalized_from: str | None = None


class SkillFileContent(BaseModel):
    """Read-only content of a bundle asset (GET /skill/{name}/file)."""

    path: str
    content: str


class SkillStatusUpdate(BaseModel):
    enabled: bool


class SkillDefaultCheckedUpdate(BaseModel):
    default_checked: bool


class SkillRecommendationUpdate(BaseModel):
    recommended: bool


class SkillAutoEnabledUpdate(BaseModel):
    auto_enabled: bool


class SkillUsageModeUpdate(BaseModel):
    usage_mode: Literal["optional", "default", "auto"]


class SkillCreateForm(BaseModel):
    """Form-create payload (the multipart upload path uses a file instead)."""

    display_name: str = Field(..., max_length=255, description="Human-readable name (Chinese OK)")
    name: str = Field(..., max_length=64, description="Skill ID: lowercase alnum + single hyphens")
    description: str = Field(..., max_length=1024)
    content: str = Field(..., description="SKILL.md markdown body (frontmatter is generated)")


class SkillGitHubImportRequest(BaseModel):
    """Import-from-GitHub payload: a public github.com URL pointing at a skill directory."""

    url: str = Field(..., max_length=2048, description="https://github.com/{owner}/{repo}/tree/{branch}/{path}")


class SkillGiteeImportRequest(BaseModel):
    """Import-from-Gitee payload: a public gitee.com URL pointing at a skill directory."""

    url: str = Field(..., max_length=2048, description="https://gitee.com/{owner}/{repo}/tree/{branch}/{path}")
