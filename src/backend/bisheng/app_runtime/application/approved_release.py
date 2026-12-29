"""Internal approved-release execution; no HTTP route or human-identity fallback."""

from bisheng.app_publish.application.release_tenancy import ApprovedReleaseSource
from bisheng.app_runtime.domain.services.app_state_service import ActionResult, AppStateService


async def start_approved_release(source: ApprovedReleaseSource) -> ActionResult:
    return await AppStateService.publish_approved(source)


async def discard_failed_release(session, app, deployment, *, operation_id=None):
    from bisheng.app_runtime.domain.repositories.failed_deploy import discard_failed_deploy

    return await discard_failed_deploy(session, app, deployment, operation_id=operation_id)


async def recover_previous_release(app_id, operation_id):
    from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeRoute
    from bisheng.app_runtime.domain.services.runtime_delivery_coordinator import RuntimeDeliveryCoordinator

    coordinator = RuntimeDeliveryCoordinator()
    app = await coordinator.repo.get_application(app_id)
    routes = await coordinator.repo.find(RuntimeRoute, route_key=f"app:{app_id}")
    if app and routes and routes[0].status == "maintenance" and app.current_version_id == routes[0].version_id:
        await coordinator.recover(app, routes[0], running=False, failed_iteration_id=operation_id)
