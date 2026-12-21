"""App-publish ports: withdrawal, and dispatching an outbox the gate was told to hold back."""


def dispatch_approved_outbox(outbox_id: int) -> None:
    """Hand a ``pass`` outbox created with ``defer_dispatch=True`` to Celery. Raises on failure."""
    from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService

    ApprovalCenterService._dispatch_outbox(outbox_id)


async def withdraw_app_publish(expected, *, operator_user_id, operator_user_name, reason, actor_metadata):
    from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService

    return await ApprovalCenterService.withdraw_app_publish(
        expected,
        operator_user_id=operator_user_id,
        operator_user_name=operator_user_name,
        reason=reason,
        actor_metadata=actor_metadata,
    )
