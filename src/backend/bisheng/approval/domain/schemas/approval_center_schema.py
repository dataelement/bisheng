from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ApprovalGateDecision(str, Enum):
    PASS = "pass"
    PENDING = "pending"
    EXCEPTION = "exception"


class ApprovalGateRequest(BaseModel):
    # Set only when rebuilding a persisted request, never a new submission.
    instance_id: int | None = None
    tenant_id: int
    scenario_code: str
    business_key: str
    business_resource_type: str
    business_resource_id: str
    business_name: str
    applicant_user_id: int
    applicant_user_name: str
    applicant_department_id: int | None = None
    reason: str | None = None
    payload_snapshot: dict[str, Any] = Field(default_factory=dict)
    detail_snapshot: dict[str, Any] = Field(default_factory=dict)
    ip_address: str | None = None
    #: On a ``pass`` route, create the approved instance and its outbox but do
    #: not hand the outbox to Celery. The caller dispatches it once the business
    #: rows the execution reads are committed (app publish, F004).
    defer_dispatch: bool = False


class ApprovalGateResult(BaseModel):
    decision: ApprovalGateDecision
    instance_id: int
    task_ids: list[int] = Field(default_factory=list)
    exception_type: str | None = None
    #: Filled on ``pass`` only.
    outbox_id: int | None = None
    route_name: str | None = None


class ApprovalScenarioPreset(BaseModel):
    scenario_code: str
    scenario_name: str
    handler_key: str
    condition_fields: list[str] = Field(default_factory=list)
    approver_source_types: list[str] = Field(default_factory=list)
    #: A ``pass`` route must name who is exempt: a catch-all ``pass`` (or
    #: ``applicant_role=regular_user``, which every user has) is refused.
    #: Declared per scenario rather than hardcoded in the engine. Enforced twice:
    #: the admin surface refuses to save such a route (18119), and the gate
    #: treats one that reached the table anyway as "no usable route".
    pass_requires_condition: bool = False
