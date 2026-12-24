"""Read-only editor preflight input; no execution or persistence fields."""

from typing import Any

from pydantic import BaseModel, Field


class WorkflowReferencePreflight(BaseModel):
    version_id: int | None = Field(default=None, gt=0, strict=True)
    workflow_id: str = Field(min_length=1, max_length=64)
    data: dict[str, Any]
