"""Strict client usage contract; only user submissions carry their own text."""

import hashlib
import json
from datetime import UTC, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from bisheng.common.constants.enums.telemetry import BaseTelemetryTypeEnum
from bisheng.common.errcode.telemetry import UsageScopeDeniedError
from bisheng.common.schemas.telemetry.event_data_schema import BaseEventData

MAX_SAFE_INTEGER = 2**53 - 1
MAX_QUERY_BYTES = 64 * 1024
STAT_ZONE = ZoneInfo("Asia/Shanghai")


def _representable_time(value: int) -> int:
    try:
        datetime.fromtimestamp(value // 1000, UTC).astimezone(STAT_ZONE)
    except (ValueError, OverflowError, OSError):
        raise ValueError("Timestamp is outside the supported calendar") from None
    return value


TimeMs = Annotated[int, Field(strict=True, ge=0, le=MAX_SAFE_INTEGER), AfterValidator(_representable_time)]
Sequence = Annotated[int, Field(strict=True, ge=0, le=MAX_SAFE_INTEGER)]


def _utf8_identifier(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError("Identifier must be valid UTF-8") from None
    return value


Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^\S+$"), AfterValidator(_utf8_identifier)]
PartialReason = Literal[
    "capture_gap", "missing_start", "missing_end", "root_unresolved", "clock_invalid", "wait_unresolved"
]


class ClientUsageEventData(BaseEventData):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1] = 1
    capture_version: Literal[1] = 1

    @field_validator("schema_version", "capture_version", mode="before")
    @classmethod
    def version_is_integer(cls, value):
        if type(value) is not int:
            raise ValueError("Version must be an integer")
        return value

    @computed_field
    @property
    def event_name(self) -> BaseTelemetryTypeEnum:
        return BaseTelemetryTypeEnum(self.event_type)

    def logical_key(self) -> tuple:
        raise NotImplementedError

    def storage_id(self, tenant_id: int, user_id: int) -> str:
        if any(type(value) is not int or value <= 0 for value in (tenant_id, user_id)):
            raise UsageScopeDeniedError()
        parts = (tenant_id, user_id, self.event_type, self.logical_key())
        return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


class UserSubmissionEventData(ClientUsageEventData):
    event_type: Literal["dsh_user_submission"] = Field(default="dsh_user_submission", exclude=True)
    submission_id: Identifier
    agent_session_id: Identifier
    root_session_id: Identifier | None = None
    root_resolution_reason: Literal["root_unresolved"] | None = None
    accepted_at_ms: TimeMs
    query_text: str | None
    has_attachment: bool

    @field_validator("query_text")
    @classmethod
    def query_is_bounded_utf8(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                size = len(value.encode("utf-8"))
            except UnicodeError:
                raise ValueError("Query must be valid UTF-8") from None
            if size > MAX_QUERY_BYTES:
                raise ValueError("Query exceeds the byte budget")
        return value

    def logical_key(self) -> tuple:
        # A copied message keeps the original request ID across sessions.
        return (self.submission_id,)

    @property
    def occurred_at_ms(self) -> int:
        return self.accepted_at_ms


class AgentSpanEventData(ClientUsageEventData):
    event_type: Literal["dsh_agent_span"] = Field(default="dsh_agent_span", exclude=True)
    span_id: Identifier
    agent_session_id: Identifier
    root_session_id: Identifier | None = None
    parent_session_id: Identifier | None = None
    span_type: Literal["driver", "model", "tool", "wait_user", "retry_backoff"]
    observed_at_ms: TimeMs
    boundary_kind: Literal["closed", "aborted", "day_split", "gap"]
    started_at_ms: TimeMs | None = None
    ended_at_ms: TimeMs | None = None
    turn: Sequence | None = None
    step: Sequence | None = None
    related_call_id: Identifier | None = None
    wait_scope: Literal["call", "agent"] | None = None
    source_start_seq: Sequence | None = None
    source_end_seq: Sequence | None = None
    partial_reason: PartialReason | None = None

    @model_validator(mode="after")
    def validate_boundaries(self):
        if self.boundary_kind == "gap":
            if self.partial_reason is None or self.ended_at_ms is not None:
                raise ValueError("Gap requires a reason and no asserted end")
        elif self.started_at_ms is None or self.ended_at_ms is None or self.ended_at_ms < self.started_at_ms:
            raise ValueError("Closed span requires ordered start and end")
        if self.ended_at_ms is not None and self.ended_at_ms > self.observed_at_ms:
            raise ValueError("Span end is later than its observation")
        if self.wait_scope == "call" and self.related_call_id is None:
            raise ValueError("Call-scoped wait requires a call ID")
        return self

    def logical_key(self) -> tuple:
        return (self.span_id, self.boundary_kind, self.started_at_ms, self.ended_at_ms)

    @property
    def occurred_at_ms(self) -> int:
        return self.observed_at_ms


class ClientCaptureEventData(ClientUsageEventData):
    event_type: Literal["dsh_client_capture"] = Field(default="dsh_client_capture", exclude=True)
    collector_instance_id: Identifier
    observed_at_ms: TimeMs
    runtime: Literal["desktop", "web"]

    def logical_key(self) -> tuple:
        day = datetime.fromtimestamp(self.observed_at_ms // 1000, UTC).astimezone(STAT_ZONE).date().isoformat()
        return (self.collector_instance_id, day)

    @property
    def occurred_at_ms(self) -> int:
        return self.observed_at_ms


UsageEvent = Annotated[
    UserSubmissionEventData | AgentSpanEventData | ClientCaptureEventData, Field(discriminator="event_type")
]


class UsageEventBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: Literal[1]
    events: list[UsageEvent] = Field(min_length=1, max_length=32)

    @field_validator("version", mode="before")
    @classmethod
    def version_is_integer(cls, value):
        if type(value) is not int:
            raise ValueError("Version must be an integer")
        return value
