from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class DurationRange(BaseModel):
    min: int
    max: int


class CompletionRange(BaseModel):
    earliest: datetime
    latest: datetime


class PdfParseEta(BaseModel):
    phase: Literal["staged", "queued", "processing", "terminal"]
    observed_at: datetime
    page_count: int | None = None
    estimate_seconds: DurationRange | None = None
    estimated_completion_at: CompletionRange | None = None
    enqueued_at: datetime | None = None
    started_at: datetime | None = None
    elapsed_seconds: int | None = None
    remaining_seconds: DurationRange | None = None
    over_estimate: bool = False
    is_long_estimate: bool = False
