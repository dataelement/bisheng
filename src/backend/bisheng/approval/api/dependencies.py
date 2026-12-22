from __future__ import annotations

from collections.abc import Callable

from bisheng.approval.dependencies import (
    get_approval_decision_application_service,
    get_approval_status_read_port,
)
from bisheng.approval.domain.ports.scenario_policy import ApprovalSubmissionPort

_submission_port_factory: Callable[[], ApprovalSubmissionPort] | None = None


def configure_approval_submission_port_factory(factory: Callable[[], ApprovalSubmissionPort]) -> None:
    global _submission_port_factory
    _submission_port_factory = factory


def get_approval_submission_port() -> ApprovalSubmissionPort:
    if _submission_port_factory is None:
        raise RuntimeError("approval submission port is not configured")
    return _submission_port_factory()


__all__ = [
    "configure_approval_submission_port_factory",
    "get_approval_decision_application_service",
    "get_approval_status_read_port",
    "get_approval_submission_port",
]
