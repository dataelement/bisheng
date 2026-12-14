from typing import Literal

from pydantic import BaseModel, Field


class OnboardingStateBody(BaseModel):
    status: Literal["pending", "skipped", "completed"]
    current_step: str | None = Field(default=None, max_length=64)
