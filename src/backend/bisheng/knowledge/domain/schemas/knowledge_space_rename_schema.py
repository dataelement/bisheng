"""Transport-independent rename contract; identity is always supplied by the server."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class KnowledgeSpaceRenameInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_id: int = Field(gt=0, strict=True, description="Target knowledge space ID (type=3).")
    resource_id: int = Field(gt=0, strict=True, description="Confirmed file or folder ID; never a space root.")
    resource_type: Literal["file", "folder"] = Field(description="Explicit resource kind; folders may contain dots.")
    name: str = Field(
        min_length=1, max_length=500, description="Confirmed complete new name; preserve an ordinary file's extension."
    )
    expected_name: str = Field(description="Original full name shown to the user before confirmation.")
    expected_parent_id: int | None = Field(
        description="Confirmed parent folder ID; null means the space root.", gt=0, strict=True
    )
    confirmed: bool = Field(
        default=False,
        strict=True,
        description="True only after the user confirms this object and full new name. False never submits.",
    )

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value: str) -> str:
        if not isinstance(value, str):
            return value
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class KnowledgeSpaceRenameData(BaseModel):
    model_config = ConfigDict(extra="forbid")

    knowledge_id: int = Field(description="Target knowledge space ID.")
    resource_id: int = Field(description="Original resource ID; rename never creates a replacement.")
    resource_type: Literal["file", "folder"] = Field(description="The confirmed resource kind.")
    status: Literal["not_submitted", "unchanged", "completed", "pending", "queued", "unknown"] = Field(
        description="Only completed proves this call returned a completed rename; pending/queued/unknown must not be reported as renamed."
    )
    old_name: str | None = Field(default=None, description="Authorized original name, absent when not submitted.")
    requested_name: str = Field(description="Normalized requested full name; not proof of the current name.")
    current_name: str | None = Field(
        default=None, description="Name returned by direct execution, absent when not proven."
    )
    approval_instance_id: int | None = Field(
        default=None, description="Existing approval instance ID, if submitted for approval."
    )
    change_request_id: int | None = Field(
        default=None, description="Existing file-change request ID, if available for GUI follow-up."
    )
    approval_status: str | None = Field(
        default=None, description="Approval state returned by the shared service; not completion evidence."
    )
    message: str = Field(
        description="Outcome and follow-up guidance; never treats chat cancellation as backend withdrawal."
    )
