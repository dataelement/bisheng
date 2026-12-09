"""Fixed submission-detail contract. Request identity is always server-owned."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from bisheng.common.schemas.api import PageData
from bisheng.common.schemas.telemetry.base_telemetry_schema import UserDepartmentInfo
from bisheng.common.schemas.telemetry.client_usage import Identifier, TimeMs, UserSubmissionEventData
from bisheng.telemetry_search.domain.schemas.usage_analytics import DAY_MS, STAT_ZONE, PositiveId, epoch_ms


class SubmissionDetailsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_at: AwareDatetime
    end_at: AwareDatetime
    user_ids: list[PositiveId] = Field(default_factory=list, max_length=1000)
    submission_id: Identifier | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 50
    cursor: Annotated[str, Field(strict=True, min_length=1, max_length=4096)] | None = None

    @field_validator("start_at", "end_at", mode="before")
    @classmethod
    def explicit_datetime(cls, value):
        if not isinstance(value, (datetime, str)):
            raise ValueError("An ISO datetime with an explicit timezone is required")
        return value

    @field_validator("user_ids")
    @classmethod
    def canonical_users(cls, value):
        return sorted(set(value))

    @model_validator(mode="after")
    def supported_range(self):
        try:
            start, end = self.start_ms, self.end_ms
            for value in (self.start_at, self.end_at):
                value.astimezone(UTC).astimezone(STAT_ZONE)
            today = datetime.now(STAT_ZONE).replace(hour=0, minute=0, second=0, microsecond=0)
            if not 0 <= start < end or end - start > 31 * DAY_MS or end > epoch_ms(today):
                raise ValueError("A finished range of at most 31 days is required")
        except (OverflowError, OSError):
            raise ValueError("Query range is outside the supported calendar") from None
        return self

    @property
    def start_ms(self) -> int:
        return epoch_ms(self.start_at)

    @property
    def end_ms(self) -> int:
        return epoch_ms(self.end_at)


class SubmissionDetail(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    submission_id: Identifier
    tenant_id: PositiveId
    user_id: Annotated[str, Field(min_length=1, max_length=19)]
    user_name: str
    accepted_at_ms: TimeMs
    accepted_at: str
    agent_session_id: Identifier
    root_session_id: Identifier | None
    query_text: str | None
    has_attachment: bool
    user_department_infos: list[UserDepartmentInfo] = Field(default_factory=list)
    org_basis: Literal["captured_at_ingest"]
    stat_date: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    processed_at_ms: TimeMs

    @field_validator("query_text")
    @classmethod
    def query_is_bounded_utf8(cls, value):
        return UserSubmissionEventData.query_is_bounded_utf8(value)


class SubmissionSync(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["success", "unknown"]
    data_through: str | None
    last_sync_at: str | None


class SubmissionDetailsPage(PageData[SubmissionDetail]):
    model_config = ConfigDict(extra="forbid")

    has_more: bool
    next_cursor: str | None
    start_at: str
    end_at: str
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"
    sync: SubmissionSync
