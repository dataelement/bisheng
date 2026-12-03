"""Register an approved cloud workbench release as an enterprise workbench (v3.1.0 F005, plan §4.3).

Runs on the approval outbox right after the hosted app came online (or was
staged). The workbench package stored at receive time goes through the
enterprise workbench import transaction -- same package name, same record, a
new version that must be higher -- and the record is bound to the hosted app
with the publisher as its protected owner. No all-members grant: the publisher
alone sees it until they grant it (F003).
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool

from bisheng.app_publish.domain.services import package_service
from bisheng.app_publish.domain.services.cloud_workbench_project import workbench_package_key
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.dsh_market.domain import permission as market_permission
from bisheng.dsh_market.domain.workbench_bundle import WorkbenchBundleError, validate_workbench_bundle
from bisheng.dsh_market.domain.workbench_repository import WorkbenchConflictError
from bisheng.dsh_market.infrastructure import get_workbench_service


class CloudWorkbenchRegistrationError(RuntimeError):
    """The release is online but its enterprise workbench could not be registered."""


async def register_release(*, tenant_id: int, app_id: str, version_id: str, publisher_user_id: int, display_name: str):
    data = await package_service.fetch_package(workbench_package_key(app_id, version_id))
    if data is None:
        raise CloudWorkbenchRegistrationError("workbench package missing for this release")
    service = get_workbench_service()
    repository = service.repository
    with tenant_execution_scope(int(tenant_id)):
        try:
            package_name = validate_workbench_bundle(data)["package_name"]
        except WorkbenchBundleError as exc:
            raise CloudWorkbenchRegistrationError(str(exc)) from exc
        existing = await run_in_threadpool(repository.by_package_name, int(tenant_id), package_name)
        if existing is not None:
            # An administrator import keeps its identity: a cloud workbench with
            # the same package name is a conflict, not a takeover (plan §4.3).
            if existing.get("source") != "cloud":
                raise CloudWorkbenchRegistrationError(
                    f"WB-08: An imported workbench already uses the package name {package_name}"
                )
            if existing.get("app_id") not in (None, app_id):
                raise CloudWorkbenchRegistrationError(
                    f"WB-08: The package name {package_name} belongs to another cloud workbench"
                )
        try:
            task = await run_in_threadpool(
                service.import_bundle, int(tenant_id), int(publisher_user_id), data, display_name
            )
        except WorkbenchBundleError as exc:
            raise CloudWorkbenchRegistrationError(str(exc)) from exc
        if task.get("status") != "completed" or not task.get("version_id"):
            raise CloudWorkbenchRegistrationError(task.get("error") or "workbench import did not complete")
        workbench_id = await run_in_threadpool(repository.item_for_version, int(tenant_id), task["version_id"])
        if workbench_id is None:
            raise CloudWorkbenchRegistrationError("imported workbench not found")
        try:
            record = await run_in_threadpool(
                repository.bind_cloud,
                int(tenant_id),
                workbench_id,
                app_id=app_id,
                publisher_user_id=int(publisher_user_id),
            )
        except WorkbenchConflictError as exc:
            raise CloudWorkbenchRegistrationError(str(exc)) from exc
        await market_permission.ensure_owned_registered(
            market_permission.WORKBENCH_RESOURCE_TYPE,
            tenant_id=int(tenant_id),
            resource_id=workbench_id,
            owner_user_id=int(publisher_user_id),
        )
    return record
