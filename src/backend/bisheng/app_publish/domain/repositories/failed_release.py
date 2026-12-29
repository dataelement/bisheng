"""Close the deployment and discard only its own pending pointer under the admission lock."""

from bisheng.app_publish.domain.models.app_deployment import (
    STAGE_PUBLISHING,
    STAGE_WORKBENCH_REGISTRATION,
    STATUS_FAILED,
    STATUS_WAITING_APPROVAL,
    AppDeployment,
)
from bisheng.app_runtime.application.approved_release import discard_failed_release
from bisheng.common.errcode.app_factory import AppStateConflictError
from bisheng.database.models.app import App


async def locked_release(session, *, app_id, tenant_id, deployment_id, version_id, instance_id):
    app = await session.get(App, app_id, with_for_update=True, populate_existing=True)
    deployment = await session.get(AppDeployment, deployment_id, with_for_update=True, populate_existing=True)
    if (
        not app
        or not deployment
        or not version_id
        or app.tenant_id != tenant_id
        or app.state == "deleted"
        or app.owner_user_id != deployment.owner_user_id
        or (deployment.tenant_id, deployment.app_id, deployment.version_id, deployment.approval_instance_id)
        != (tenant_id, app_id, version_id, instance_id)
    ):
        raise AppStateConflictError(action="release_binding_changed")
    return app, deployment


async def close_failed_iteration(session, *, result, failure_builder, **target):
    app, deployment = await locked_release(session, **target)
    if (
        deployment.status != STATUS_WAITING_APPROVAL
        or app.state != "online"
        or not app.current_version_id
        or app.current_version_id == deployment.version_id
        or app.pending_version_id != deployment.version_id
    ):
        raise AppStateConflictError(action="iteration_changed")
    result.detail.update(
        await discard_failed_release(session, app, deployment, operation_id=result.detail["operation_id"])
    )
    failure = failure_builder(result)
    failure["details"].update(
        iteration_closed=True,
        runtime_reason=result.detail["runtime_reason"],
        runtime_stage=result.detail["runtime_stage"],
    )
    deployment.status = STATUS_FAILED
    deployment.stage = STAGE_PUBLISHING
    deployment.failure = failure
    session.add(deployment)


async def resolve_release_exception(session, instance, *, cancel):
    """Runs under the approval lock, before cancellation or manual completion commits."""
    payload = instance.payload_snapshot or {}
    if (
        instance.business_resource_type != "app"
        or payload.get("tenant_id") != instance.tenant_id
        or payload.get("app_id") != instance.business_resource_id
        or payload.get("deployment_id") != instance.business_key
    ):
        raise AppStateConflictError(action="release_binding_changed")
    app, deployment = await locked_release(
        session,
        app_id=instance.business_resource_id,
        tenant_id=instance.tenant_id,
        deployment_id=instance.business_key,
        version_id=payload.get("version_id"),
        instance_id=instance.id,
    )
    if not cancel:
        if (
            deployment.stage != STAGE_WORKBENCH_REGISTRATION
            or deployment.status != STATUS_FAILED
            or app.current_version_id != deployment.version_id
        ):
            raise AppStateConflictError(action="release_not_online")
        return
    if (
        app.current_version_id == deployment.version_id
        or deployment.status not in {STATUS_FAILED, STATUS_WAITING_APPROVAL}
        or app.pending_version_id not in {None, deployment.version_id}
    ):
        raise AppStateConflictError(action="release_changed")
    if app.pending_version_id:
        await discard_failed_release(session, app, deployment)
    if deployment.status == STATUS_WAITING_APPROVAL:
        deployment.status = STATUS_FAILED
        deployment.stage = STAGE_PUBLISHING
        deployment.failure = {
            "stage": STAGE_PUBLISHING,
            "code": None,
            "message": "管理员已取消本次发布",
            "details": {"reason": "approval_cancelled"},
            "hints": ["修改后可重新提交发布"],
        }
        session.add(deployment)
