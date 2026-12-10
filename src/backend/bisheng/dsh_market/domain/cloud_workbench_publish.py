"""Register an approved cloud workbench release as an enterprise workbench (v3.1.0 F005, plan §4.3).

Runs on the approval outbox right after the hosted app came online (or was
staged). The workbench package stored at receive time goes through the
enterprise workbench import transaction -- same package name, same record, a
new version that must be higher -- and the record is bound to the hosted app
with the publisher as its protected owner. No all-members grant: the publisher
alone sees it until they grant it (F003).
"""

from __future__ import annotations

from functools import partial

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


async def package_name_conflict(
    *, tenant_id: int, app_id: str | None, package_name: str, identity_key: str | None = None
) -> str | None:
    """Why this package cannot become (or stay) the enterprise face of ``app_id``, or ``None``.

    A workbench has two identities every employee's client relies on: the package
    name (what is installed) and the identity key (``package.json`` repository, or
    the legacy id). Each maps to one enterprise workbench: an administrator
    import keeps its identity (plan §4.3) and another cloud workbench keeps its
    own. Asked at submit time (F009) so the employee hears it before approval,
    and again at registration, which is the only place that can be sure.
    """
    repository = get_workbench_service().repository
    with tenant_execution_scope(int(tenant_id)):
        binding = await run_in_threadpool(repository.cloud_binding, int(tenant_id), app_id) if app_id else None
        if binding:
            if binding["package_name"] != package_name:
                return f"WB-08: This cloud workbench is registered as {binding['package_name']}; the package name cannot change"
            if identity_key and binding["identity_key"] != identity_key:
                return "WB-09: This cloud workbench's repository identity cannot change"
        rows = (
            await run_in_threadpool(repository.by_identity_or_package_name, int(tenant_id), identity_key, package_name)
            if identity_key
            else [
                row
                for row in [await run_in_threadpool(repository.by_package_name, int(tenant_id), package_name)]
                if row
            ]
        )
    for row in rows:
        own = row.get("source") == "cloud" and app_id is not None and row.get("app_id") == app_id
        if own:
            if row.get("package_name") != package_name:
                return f"WB-08: This cloud workbench is registered as {row.get('package_name')}; the package name cannot change"
            if identity_key and row.get("identity_key") != identity_key:
                return "WB-09: This cloud workbench's repository identity cannot change"
            continue
        if row.get("package_name") == package_name:
            if row.get("source") != "cloud":
                return f"WB-08: An imported workbench already uses the package name {package_name}"
            return f"WB-08: The package name {package_name} belongs to another cloud workbench"
        if identity_key and row.get("identity_key") == identity_key:
            return f"WB-09: The repository identity {identity_key} already belongs to the workbench {row.get('package_name')}"
    return None


async def register_release(*, tenant_id: int, app_id: str, version_id: str, publisher_user_id: int, display_name: str):
    data = await package_service.fetch_package(workbench_package_key(app_id, version_id))
    if data is None:
        raise CloudWorkbenchRegistrationError("workbench package missing for this release")
    service = get_workbench_service()
    repository = service.repository
    with tenant_execution_scope(int(tenant_id)):
        try:
            bundle = validate_workbench_bundle(data, allow_package_identity=True)
            package_name = bundle["package_name"]
        except WorkbenchBundleError as exc:
            raise CloudWorkbenchRegistrationError(str(exc)) from exc
        conflict = await package_name_conflict(
            tenant_id=int(tenant_id), app_id=app_id, package_name=package_name, identity_key=bundle.get("identity_key")
        )
        if conflict:
            raise CloudWorkbenchRegistrationError(conflict)
        try:
            task = await run_in_threadpool(
                partial(service.import_bundle, allow_package_identity=True),
                int(tenant_id),
                int(publisher_user_id),
                data,
                display_name,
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
