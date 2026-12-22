"""Public approval dependencies shared by the business modules."""

from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService
from bisheng.approval.domain.services.approval_status_read_service import ApprovalStatusReadService


def get_approval_decision_application_service() -> ApprovalCenterService:
    """Compose the public decision application service inside Approval."""

    from bisheng.bootstrap.approval_scenarios import get_approval_scenario_registry

    return ApprovalCenterService(
        instance_repository=ApprovalInstanceRepository,
        registry=get_approval_scenario_registry(),
    )


def get_approval_status_read_port() -> ApprovalStatusReadService:
    """Return the Approval-owned minimal status reader."""

    return ApprovalStatusReadService()
