"""The fixed usage-analysis contract. Tenant scope is intentionally absent."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

MODEL_CALL_INDEX = "mid_dsh_model_call_dtl_v1"
ACTIVITY_INDEX = "mid_dsh_client_activity_dtl_v1"
INTERVAL_INDEX = "mid_dsh_active_interval_v1"
USAGE_INDICES = frozenset({MODEL_CALL_INDEX, ACTIVITY_INDEX, INTERVAL_INDEX})
STAT_ZONE = ZoneInfo("Asia/Shanghai")
DAY_MS = 86_400_000
HOUR_MS = 3_600_000
MAX_SAFE_INTEGER = 2**53 - 1

MetricName = Literal["tokens", "active_submissions", "absolute_active_seconds", "relative_active_seconds"]
PositiveId = Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]


class DepartmentScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: PositiveId
    mode: Literal["DIRECT", "SUBTREE"]


class UsageSort(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metric: MetricName
    direction: Literal["asc", "desc"]


def epoch_ms(value: datetime) -> int:
    delta = value.astimezone(UTC) - datetime(1970, 1, 1, tzinfo=UTC)
    return delta.days * DAY_MS + delta.seconds * 1000 + delta.microseconds // 1000


def timestamp_text(value: int) -> str:
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=value)).astimezone(STAT_ZONE).isoformat()


class UsageAnalyticsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_at: AwareDatetime
    end_at: AwareDatetime
    timezone: Literal["Asia/Shanghai"] = "Asia/Shanghai"
    granularity: Literal["day", "hour"] = "day"
    department_scopes: list[DepartmentScope] = Field(default_factory=list, max_length=200)
    user_ids: list[PositiveId] = Field(default_factory=list, max_length=1000)
    token_model_ids: list[PositiveId] = Field(default_factory=list, max_length=1000)
    metrics: list[MetricName] = Field(min_length=1, max_length=4)
    group_by: Literal["none", "member", "department", "model"] = "none"
    include_zero_members: StrictBool = False
    include_previous: StrictBool = False
    per_capita: StrictBool = False
    sort: UsageSort | None = None
    offset: Annotated[int, Field(strict=True, ge=0)] = 0
    limit: Annotated[int, Field(strict=True, ge=1, le=500)] = 100

    @field_validator("start_at", "end_at", mode="before")
    @classmethod
    def explicit_datetime(cls, value):
        if not isinstance(value, (datetime, str)):
            raise ValueError("An ISO datetime with an explicit timezone is required")
        return value

    @field_validator("metrics")
    @classmethod
    def unique_metrics(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Metrics must be unique")
        return value

    @model_validator(mode="after")
    def supported_combination(self):
        # Validate UTC and Shanghai calendar conversion, including the complete
        # statistic days needed by repositories and reducers, before any I/O.
        try:
            start_ms, end_ms = self.start_ms, self.end_ms
            epoch = datetime(1970, 1, 1, tzinfo=UTC)
            (epoch + timedelta(milliseconds=end_ms)).astimezone(STAT_ZONE)
            points = [start_ms, end_ms - 1]
            if self.include_previous:
                points.append(start_ms - (end_ms - start_ms))
            for point in points:
                local = (epoch + timedelta(milliseconds=point)).astimezone(STAT_ZONE)
                midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
                epoch_ms(midnight)
                epoch_ms(midnight + timedelta(days=1))
        except (OverflowError, ValueError):
            raise ValueError("Query range is outside the supported statistic calendar") from None
        if start_ms >= end_ms:
            raise ValueError("start_at must be earlier than end_at at millisecond precision")
        if self.group_by == "model" and self.metrics != ["tokens"]:
            raise ValueError("Model grouping is available for tokens only")
        if self.per_capita and self.group_by != "department":
            raise ValueError("Per-capita metrics require department grouping")
        if self.sort is not None and self.sort.metric not in self.metrics:
            raise ValueError("Sort metric must be included in metrics")
        selections = [(one.department_id, one.mode) for one in self.department_scopes]
        if len(set(selections)) != len(selections):
            raise ValueError("Department selections must be unique")
        return self

    @property
    def start_ms(self) -> int:
        return epoch_ms(self.start_at)

    @property
    def end_ms(self) -> int:
        return epoch_ms(self.end_at)


class MetricValue(BaseModel):
    model_config = ConfigDict(frozen=True)

    value: int | float | None
    unit: Literal["tokens", "rounds", "seconds"]
    availability: Literal["complete", "partial", "unavailable"] = "complete"
    reasons: list[str] = Field(default_factory=list)
