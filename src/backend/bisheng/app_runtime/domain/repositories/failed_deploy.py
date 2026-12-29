"""Verify the last writer before dropping a staged release in the caller's transaction."""

from sqlmodel import select

from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeAssignment, RuntimeOperation, RuntimeRoute
from bisheng.app_runtime.domain.services.runtime_public_diagnostics import runtime_failure_error
from bisheng.common.errcode.app_factory import AppStateConflictError
from bisheng.common.errcode.app_publish import AppStartupProbeFailedError


async def discard_failed_deploy(session, app, deployment, *, operation_id=None):
    assignment = (
        await session.exec(select(RuntimeAssignment).where(RuntimeAssignment.app_id == app.id).with_for_update())
    ).first()
    if not assignment or assignment.tenant_id != app.tenant_id or assignment.data_operation_id:
        raise AppStateConflictError(action="runtime_assignment_changed")
    op = await session.get(
        RuntimeOperation, assignment.active_operation_id, with_for_update=True, populate_existing=True
    )
    if (
        not op
        or (operation_id is not None and op.id != operation_id)
        or (op.tenant_id, op.app_id, op.version_id, op.kind) != (app.tenant_id, app.id, deployment.version_id, "deploy")
        or (op.deployment_id and op.deployment_id != deployment.id)
        or (op.node_id, op.generation, op.owner_epoch)
        != (assignment.node_id, assignment.generation, assignment.owner_epoch)
        or op.status != "failed"
        or op.cleanup_status != "complete"
        or op.payload.get("expected_current_version_id") != app.current_version_id
        or op.payload.get("expected_pending_version_id") != deployment.version_id
        or op.payload.get("expected_app_state") != app.state
        or op.failure.get("data_may_have_changed") is not False
        or not isinstance(runtime_failure_error(op), AppStartupProbeFailedError)
    ):
        raise AppStateConflictError(action="failed_deploy_unconfirmed")
    route = (
        await session.exec(select(RuntimeRoute).where(RuntimeRoute.route_key == f"app:{app.id}").with_for_update())
    ).first()
    if (
        not route
        or (route.tenant_id, route.app_id, route.version_id) != (app.tenant_id, app.id, app.current_version_id)
        or route.node_id != op.node_id
        or route.owner_epoch != op.owner_epoch
        or route.operation_id == op.id
        or route.status not in {"serving", "maintenance"}
        or (route.status == "serving" and op.failure.get("maintenance"))
    ):
        raise AppStateConflictError(action="release_route_changed")
    app.pending_version_id = None
    session.add(app)
    return {
        "operation_id": op.id,
        "runtime_stage": op.failure["failed_stage"],
        "runtime_reason": op.failure["reason"],
        "maintenance": route.status == "maintenance",
        "data_may_have_changed": False,
        "data_unchanged": op.failure.get("data_unchanged") is True and not op.payload.get("migration_plan"),
    }
