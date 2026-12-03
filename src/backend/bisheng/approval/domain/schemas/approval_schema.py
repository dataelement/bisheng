from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field


class ApprovalDecisionActionEnum(str, Enum):
    APPROVE = 'approve'
    REJECT = 'reject'


class DepartmentKnowledgeSpaceApprovalSettings(BaseModel):
    approval_enabled: bool = Field(default=True)
    sensitive_check_enabled: bool = Field(default=False)


class ApprovalRequestDecisionReq(BaseModel):
    action: ApprovalDecisionActionEnum
    reason: str | None = Field(default=None, max_length=2000)


class ApprovalRequestResp(BaseModel):
    id: int
    request_type: str
    status: str
    review_mode: str
    space_id: int
    department_id: int
    parent_folder_id: int | None = None
    applicant_user_id: int
    applicant_user_name: str
    reviewer_user_ids: list[int] = Field(default_factory=list)
    file_count: int
    payload_json: dict
    safety_status: str
    safety_reason: str | None = None
    decision_reason: str | None = None
    decided_by: int | None = None
    message_id: int | None = None
    create_time: str | None = None
    update_time: str | None = None


class ApprovalRequestListResp(BaseModel):
    data: list[ApprovalRequestResp] = Field(default_factory=list)
    total: int = 0
