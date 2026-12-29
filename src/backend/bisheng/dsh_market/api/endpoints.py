from dataclasses import replace
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from bisheng.common.errcode.dsh_market import (
    MarketBundleError,
    MarketConflictError,
    MarketNotFoundError,
    MarketWorkbenchArtifactError,
    MarketWorkbenchBundleError,
    MarketWorkbenchConflictError,
    MarketWorkbenchDisableRequiredError,
    MarketWorkbenchNotFoundError,
)
from bisheng.common.request_scope import RequestScope, request_scope
from bisheng.common.schemas.api import resp_200
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.dsh_market.domain import cloud_workbench_transition
from bisheng.dsh_market.domain import permission as market_permission
from bisheng.dsh_market.domain.bundle import MAX_UPLOAD_BYTES, BundleError
from bisheng.dsh_market.domain.repository import ConflictError
from bisheng.dsh_market.domain.workbench_bundle import (
    MAX_WORKBENCH_UPLOAD_BYTES,
    WorkbenchBundleError,
)
from bisheng.dsh_market.domain.workbench_repository import WorkbenchConflictError, WorkbenchDisableRequiredError
from bisheng.dsh_market.domain.workbench_service import WorkbenchArtifactError
from bisheng.dsh_market.infrastructure import get_market_service, get_workbench_service

from .auth import MarketActor, market_actor, market_admin, market_read_tenant, market_tenant_admin

router = APIRouter(prefix="/dsh/market", tags=["DSH enterprise plugin market"])


async def call(function, *args, **kwargs):
    try:
        return await run_in_threadpool(function, *args, **kwargs)
    except BundleError as exc:
        raise MarketBundleError(msg=str(exc)) from exc
    except ConflictError as exc:
        raise MarketConflictError() from exc
    except LookupError as exc:
        raise MarketNotFoundError() from exc


async def call_workbench(function, *args, **kwargs):
    try:
        return await run_in_threadpool(function, *args, **kwargs)
    except WorkbenchBundleError as exc:
        raise MarketWorkbenchBundleError(msg=str(exc), validation_error=exc.details()) from exc
    except WorkbenchConflictError as exc:
        raise MarketWorkbenchConflictError(msg=str(exc)) from exc
    except WorkbenchDisableRequiredError as exc:
        raise MarketWorkbenchDisableRequiredError(msg=str(exc)) from exc
    except WorkbenchArtifactError as exc:
        raise MarketWorkbenchArtifactError(msg=str(exc)) from exc
    except LookupError as exc:
        raise MarketWorkbenchNotFoundError() from exc


async def employee_call(awaitable, not_found):
    """Map an authorization flow's domain errors the way ``call`` does.

    A hidden item raises the same not-found as a missing one (F022 design 6).
    """
    try:
        return await awaitable
    except BundleError as exc:
        raise MarketBundleError(msg=str(exc)) from exc
    except WorkbenchBundleError as exc:
        raise MarketWorkbenchBundleError(msg=str(exc), validation_error=exc.details()) from exc
    except WorkbenchArtifactError as exc:
        raise MarketWorkbenchArtifactError(msg=str(exc)) from exc
    except LookupError as exc:
        raise not_found() from exc


def _not_found(resource_type):
    return (
        MarketNotFoundError if resource_type == market_permission.PLUGIN_RESOURCE_TYPE else MarketWorkbenchNotFoundError
    )


async def import_options(resource_type, service, actor, data=None, *, task_id=None):
    if not actor.admin and task_id is not None:
        task = await run_in_threadpool(service.repository.get_import, actor.tenant_id, task_id)
        if task is None or task["actor_id"] != actor.user_id:
            raise _not_found(resource_type)()
        data = await run_in_threadpool(service.storage.get, actor.tenant_id, task["digest"])
    allowed = await employee_call(
        market_permission.importable_ids(actor, resource_type, service.repository, data), _not_found(resource_type)
    )
    return {"review_required": not actor.admin, "allowed_resource_ids": allowed}


async def registered_import(resource_type, repository, actor, task):
    """Register a completed import's item, once.

    An administrator's import is system-owned and visible to all members
    (F022). A menu holder's import is recorded as pending and raises an
    approval request; approval makes the holder its owner, visible to nobody
    else until granted (F003 / F008).
    """
    if not actor.admin:
        from bisheng.dsh_market.domain import import_approval

        return await employee_call(
            import_approval.submit_import_request(resource_type, repository, actor, task), _not_found(resource_type)
        )
    await employee_call(
        market_permission.ensure_import_registered(
            resource_type,
            repository,
            actor.tenant_id,
            task,
            operator_id=actor.user_id,
            owner_user_id=None if actor.admin else actor.user_id,
        ),
        _not_found(resource_type),
    )
    return task


async def require_manager_action(resource_type, repository, actor, resource_id, action):
    """Administrators manage everything; menu holders need the item-level action (F003)."""
    if actor.admin:
        return
    await employee_call(
        market_permission.require_action(actor, resource_type, repository, resource_id, action),
        _not_found(resource_type),
    )


class ChangeRequest(BaseModel):
    revision: int = Field(ge=1)
    action: Literal["publish", "unpublish", "disable"]
    version_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")


class WorkbenchChangeRequest(BaseModel):
    """F005: ``disable`` hides the workbench (and stops a cloud one); ``enable`` reverses it."""

    revision: int = Field(ge=1)
    action: Literal["disable", "enable"]


#: F048 action a workbench transition requires of a menu holder (F003).
WORKBENCH_TRANSITION_ACTIONS = {
    "disable": market_permission.DISABLE_ACTION,
    "enable": market_permission.ENABLE_ACTION,
}


class InstalledPlugin(BaseModel):
    plugin_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    version_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    status: Literal["enabled", "disabled", "pending_restart", "failed", "uninstalled"]
    revision: int = Field(ge=0)


class DeviceReport(BaseModel):
    device_id: str = Field(pattern=r"^[a-zA-Z0-9-]{1,64}$")
    plugins: list[InstalledPlugin] = Field(max_length=500)


class WorkbenchAccessRequest(BaseModel):
    workbench_ids: list[Annotated[str, Field(max_length=64)]] = Field(max_length=market_permission.MAX_ACCESS_IDS)


class WorkbenchStarRequest(BaseModel):
    starred: bool


class InstallPolicyChange(BaseModel):
    field: Literal["allow_third_party_plugins", "allow_third_party_workbenches"]
    allowed: bool


@router.get("/capabilities")
async def capabilities(
    response: Response, actor: MarketActor = Depends(market_actor), service=Depends(get_market_service)
):
    response.headers["Cache-Control"] = "no-store"
    policy = await call(service.install_policy, actor.tenant_id)
    return resp_200(
        {
            "enabled": True,
            "contract_version": 2,
            "tenant_id": str(actor.tenant_id),
            "max_upload_bytes": MAX_UPLOAD_BYTES,
            "sync_seconds": 60,
            "allow_third_party_plugins": policy["allow_third_party_plugins"],
            "allow_third_party_workbenches": policy["allow_third_party_workbenches"],
        }
    )


@router.get("/admin/install-policy")
async def read_install_policy(actor: MarketActor = Depends(market_tenant_admin), service=Depends(get_market_service)):
    return resp_200(await call(service.install_policy, actor.tenant_id))


@router.patch("/admin/install-policy")
async def change_install_policy(
    body: InstallPolicyChange, actor: MarketActor = Depends(market_tenant_admin), service=Depends(get_market_service)
):
    return resp_200(await call(service.set_install_policy, actor.tenant_id, body.field, body.allowed))


@router.get("/catalog")
async def catalog(
    response: Response,
    q: str = Query(default="", max_length=200),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    actor: MarketActor = Depends(market_actor),
    service=Depends(get_market_service),
):
    response.headers["Cache-Control"] = "no-store"
    return resp_200(
        await employee_call(
            market_permission.employee_plugins(actor, service.repository, q.strip(), page=page, size=size),
            MarketNotFoundError,
        )
    )


@router.get("/plugins/{plugin_id}/versions/{version_id}/artifact")
async def artifact(
    plugin_id: str, version_id: str, actor: MarketActor = Depends(market_actor), service=Depends(get_market_service)
):
    if not actor.admin:
        await employee_call(
            market_permission.require_visible(
                actor, market_permission.PLUGIN_RESOURCE_TYPE, service.repository, plugin_id
            ),
            MarketNotFoundError,
        )
    data, digest = await call(service.download, actor.tenant_id, plugin_id, version_id)
    gzip_archive = data.startswith(b"\x1f\x8b")
    return Response(
        data,
        media_type="application/gzip" if gzip_archive else "application/zip",
        headers={
            "ETag": f'"{digest}"',
            "Cache-Control": "no-store",
            "Content-Disposition": 'attachment; filename="plugin.tgz"'
            if gzip_archive
            else 'attachment; filename="plugin.zip"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/sync")
async def sync(
    report: DeviceReport,
    response: Response,
    actor: MarketActor = Depends(market_actor),
    service=Depends(get_market_service),
):
    response.headers["Cache-Control"] = "no-store"
    receipt = await call(
        service.synchronize,
        actor.tenant_id,
        actor.user_id,
        report.device_id,
        [v.model_dump() for v in report.plugins],
    )
    # A plugin missing from the receipt is stopped and disabled by Desktop.
    receipt["policies"] = await market_permission.visible_policies(actor, receipt["policies"])
    return resp_200(receipt)


def _read_only_list(result, *, workbenches: bool = False):
    """Return only table cells when browsing another tenant."""
    rows = []
    for source in result["data"]:
        row = {key: source[key] for key in ("id", "display_name", "description", "updated_at")}
        if workbenches:
            row.update(
                workbench_key=source["workbench_key"],
                legacy_id=source["legacy_id"],
                current_version={"version": source["current_version"]["version"]},
                star_count=source.get("star_count"),
                download_count=source.get("download_count"),
            )
        else:
            versions = source["versions"]
            version = next(
                (v for v in versions if v["id"] == source["current_version_id"]), versions[0] if versions else None
            )
            row["current_version_id"] = version["id"] if version else None
            row["versions"] = (
                [
                    {
                        "id": version["id"],
                        "version": version["version"],
                        "manifest": {"targets": {platform: {} for platform in version["manifest"]["targets"]}},
                    }
                ]
                if version
                else []
            )
        rows.append(row)
    return {"data": rows, "total": result["total"], "read_only": True}


@router.get("/admin/plugins")
@request_scope(RequestScope.TENANT)
async def plugins(
    q: str = Query(default="", max_length=200),
    status: Literal["all", "published", "unpublished"] = "all",
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    actor: MarketActor = Depends(market_admin),
    service=Depends(get_market_service),
):
    tenant_id = market_read_tenant(actor)
    if not actor.admin:
        return resp_200(
            await market_permission.manager_plugins(actor, service.repository, q.strip(), status, page=page, size=size)
        )
    with tenant_execution_scope(tenant_id):
        result = await call(service.list_plugins, tenant_id, q.strip(), status, page, size)
    return resp_200(_read_only_list(result) if tenant_id != actor.tenant_id else result)


@router.get("/admin/context")
async def admin_context(actor: MarketActor = Depends(market_admin)):
    # ``is_admin`` lets the page keep every management button for administrators;
    # menu holders get their buttons from per-item resource actions (F003).
    return resp_200({"tenant_id": actor.tenant_id, "install_policy_editable": actor.admin, "is_admin": actor.admin})


@router.get("/admin/plugins/{plugin_id}")
@request_scope(RequestScope.TENANT)
async def detail(
    plugin_id: str, response: Response, actor: MarketActor = Depends(market_admin), service=Depends(get_market_service)
):
    response.headers["Cache-Control"] = "no-store"
    tenant_id = market_read_tenant(actor)
    with tenant_execution_scope(tenant_id):
        if not actor.admin:
            await require_manager_action(
                market_permission.PLUGIN_RESOURCE_TYPE,
                service.repository,
                replace(actor, tenant_id=tenant_id),
                plugin_id,
                market_permission.MANAGE_ACTION,
            )
        return resp_200(await call(service.detail, tenant_id, plugin_id))


@router.get("/admin/plugins/{plugin_id}/versions/{version_id}/artifact")
@request_scope(RequestScope.TENANT)
async def admin_artifact(
    plugin_id: str, version_id: str, actor: MarketActor = Depends(market_admin), service=Depends(get_market_service)
):
    tenant_id = market_read_tenant(actor)
    with tenant_execution_scope(tenant_id):
        reader = replace(actor, tenant_id=tenant_id)
        if not actor.admin:
            await require_manager_action(
                market_permission.PLUGIN_RESOURCE_TYPE,
                service.repository,
                reader,
                plugin_id,
                market_permission.MANAGE_ACTION,
            )
        return await artifact(plugin_id, version_id, reader, service)


@router.delete("/admin/plugins/{plugin_id}")
async def delete_plugin(
    plugin_id: str,
    revision: int = Query(ge=1),
    actor: MarketActor = Depends(market_admin),
    service=Depends(get_market_service),
):
    await require_manager_action(
        market_permission.PLUGIN_RESOURCE_TYPE, service.repository, actor, plugin_id, market_permission.DELETE_ACTION
    )
    return resp_200(await call(service.change, actor.tenant_id, actor.user_id, plugin_id, revision, "delete"))


@router.post("/admin/plugins/{plugin_id}/transition")
async def change(
    plugin_id: str, body: ChangeRequest, actor: MarketActor = Depends(market_admin), service=Depends(get_market_service)
):
    await require_manager_action(
        market_permission.PLUGIN_RESOURCE_TYPE,
        service.repository,
        actor,
        plugin_id,
        market_permission.TRANSITION_ACTIONS[body.action],
    )
    return resp_200(
        await call(
            service.change, actor.tenant_id, actor.user_id, plugin_id, body.revision, body.action, body.version_id
        )
    )


@router.post("/admin/imports/preview")
async def preview_bundle(
    file: UploadFile = File(), actor: MarketActor = Depends(market_admin), service=Depends(get_market_service)
):
    try:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise MarketBundleError(msg="Upload exceeds 512 MiB")
        return resp_200(await call(service.preview_bundle, actor.tenant_id, data))
    finally:
        await file.close()


@router.post("/admin/imports")
async def import_bundle(
    file: UploadFile = File(), actor: MarketActor = Depends(market_admin), service=Depends(get_market_service)
):
    try:
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise MarketBundleError(msg="Upload exceeds 512 MiB")
        options = await import_options(market_permission.PLUGIN_RESOURCE_TYPE, service, actor, data)
        task = await call(service.import_bundle, actor.tenant_id, actor.user_id, data, **options)
        return resp_200(
            await registered_import(market_permission.PLUGIN_RESOURCE_TYPE, service.repository, actor, task)
        )
    finally:
        await file.close()


@router.get("/admin/imports")
async def imports(actor: MarketActor = Depends(market_admin), service=Depends(get_market_service)):
    return resp_200(await call(service.imports, actor.tenant_id, None if actor.admin else actor.user_id))


@router.post("/admin/imports/{task_id}/resume")
async def resume_import(task_id: str, actor: MarketActor = Depends(market_admin), service=Depends(get_market_service)):
    options = await import_options(market_permission.PLUGIN_RESOURCE_TYPE, service, actor, task_id=task_id)
    task = await call(service.validate_import, actor.tenant_id, task_id, **options)
    return resp_200(await registered_import(market_permission.PLUGIN_RESOURCE_TYPE, service.repository, actor, task))


@router.get("/admin/devices")
async def devices(actor: MarketActor = Depends(market_tenant_admin), service=Depends(get_market_service)):
    return resp_200(await call(service.devices, actor.tenant_id))


@router.post("/admin/workbenches/imports/preview")
async def preview_workbench(
    file: UploadFile = File(), actor: MarketActor = Depends(market_admin), service=Depends(get_workbench_service)
):
    try:
        data = await file.read(MAX_WORKBENCH_UPLOAD_BYTES + 1)
        return resp_200(await call_workbench(service.preview, actor.tenant_id, data))
    finally:
        await file.close()


@router.post("/admin/workbenches/imports")
async def import_workbench(
    file: UploadFile = File(),
    display_name: str | None = Form(default=None),
    actor: MarketActor = Depends(market_admin),
    service=Depends(get_workbench_service),
):
    try:
        data = await file.read(MAX_WORKBENCH_UPLOAD_BYTES + 1)
        options = await import_options(market_permission.WORKBENCH_RESOURCE_TYPE, service, actor, data)
        task = await call_workbench(
            service.import_bundle, actor.tenant_id, actor.user_id, data, display_name, **options
        )
        return resp_200(
            await registered_import(market_permission.WORKBENCH_RESOURCE_TYPE, service.repository, actor, task)
        )
    finally:
        await file.close()


@router.get("/admin/workbenches/imports")
async def workbench_imports(actor: MarketActor = Depends(market_admin), service=Depends(get_workbench_service)):
    return resp_200(await call_workbench(service.imports, actor.tenant_id, None if actor.admin else actor.user_id))


@router.post("/admin/workbenches/imports/{task_id}/resume")
async def resume_workbench_import(
    task_id: str, actor: MarketActor = Depends(market_admin), service=Depends(get_workbench_service)
):
    options = await import_options(market_permission.WORKBENCH_RESOURCE_TYPE, service, actor, task_id=task_id)
    task = await call_workbench(service.resume, actor.tenant_id, task_id, **options)
    return resp_200(await registered_import(market_permission.WORKBENCH_RESOURCE_TYPE, service.repository, actor, task))


@router.get("/admin/workbenches")
@request_scope(RequestScope.TENANT)
async def admin_workbenches(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    source: Literal["import", "cloud"] | None = Query(default=None),
    actor: MarketActor = Depends(market_admin),
    service=Depends(get_workbench_service),
):
    tenant_id = market_read_tenant(actor)
    if not actor.admin:
        return resp_200(
            await market_permission.manager_workbenches(actor, service.repository, page=page, size=size, source=source)
        )
    with tenant_execution_scope(tenant_id):
        result = await call_workbench(service.list, tenant_id, page, size, source)
    return resp_200(_read_only_list(result, workbenches=True) if tenant_id != actor.tenant_id else result)


@router.post("/admin/workbenches/{workbench_id}/transition")
async def transition_workbench(
    workbench_id: str,
    body: WorkbenchChangeRequest,
    actor: MarketActor = Depends(market_admin),
    service=Depends(get_workbench_service),
):
    await require_manager_action(
        market_permission.WORKBENCH_RESOURCE_TYPE,
        service.repository,
        actor,
        workbench_id,
        WORKBENCH_TRANSITION_ACTIONS[body.action],
    )
    try:
        result = await cloud_workbench_transition.transition(actor, service, workbench_id, body.revision, body.action)
    except WorkbenchConflictError as exc:
        raise MarketWorkbenchConflictError(msg=str(exc)) from exc
    except LookupError as exc:
        raise MarketWorkbenchNotFoundError() from exc
    return resp_200(result)


@router.delete("/admin/workbenches/{workbench_id}")
async def delete_workbench(
    workbench_id: str,
    revision: int = Query(ge=1),
    actor: MarketActor = Depends(market_admin),
    service=Depends(get_workbench_service),
):
    await require_manager_action(
        market_permission.WORKBENCH_RESOURCE_TYPE,
        service.repository,
        actor,
        workbench_id,
        market_permission.DELETE_ACTION,
    )
    return resp_200(await call_workbench(service.delete, actor.tenant_id, actor.user_id, workbench_id, revision))


@router.get("/workbenches")
async def workbenches(
    response: Response,
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    actor: MarketActor = Depends(market_actor),
    service=Depends(get_workbench_service),
):
    response.headers["Cache-Control"] = "no-store"
    return resp_200(
        await employee_call(
            market_permission.employee_workbenches(actor, service.repository, page=page, size=size),
            MarketWorkbenchNotFoundError,
        )
    )


async def require_visible_workbench(actor, service, workbench_id):
    if actor.admin:
        return
    await employee_call(
        market_permission.require_visible(
            actor, market_permission.WORKBENCH_RESOURCE_TYPE, service.repository, workbench_id
        ),
        MarketWorkbenchNotFoundError,
    )


@router.post("/workbenches/access")
async def workbench_access(
    body: WorkbenchAccessRequest,
    response: Response,
    actor: MarketActor = Depends(market_actor),
    service=Depends(get_workbench_service),
):
    """Which installed workbenches the caller may still use (F022 design 9)."""
    response.headers["Cache-Control"] = "no-store"
    return resp_200(await market_permission.workbench_access(actor, service.repository, body.workbench_ids))


@router.get("/workbenches/{workbench_id}")
async def workbench_detail(
    workbench_id: str,
    response: Response,
    actor: MarketActor = Depends(market_actor),
    service=Depends(get_workbench_service),
):
    response.headers["Cache-Control"] = "no-store"
    await require_visible_workbench(actor, service, workbench_id)
    return resp_200(await call_workbench(service.detail, actor.tenant_id, workbench_id, actor.user_id))


@router.post("/workbenches/{workbench_id}/star")
async def workbench_star(
    workbench_id: str,
    body: WorkbenchStarRequest,
    response: Response,
    actor: MarketActor = Depends(market_actor),
    service=Depends(get_workbench_service),
):
    response.headers["Cache-Control"] = "no-store"
    await employee_call(
        market_permission.require_visible(
            actor, market_permission.WORKBENCH_RESOURCE_TYPE, service.repository, workbench_id
        ),
        MarketWorkbenchNotFoundError,
    )
    return resp_200(
        await employee_call(
            call_workbench(service.set_starred, actor.tenant_id, workbench_id, actor.user_id, body.starred),
            MarketWorkbenchNotFoundError,
        )
    )


@router.get("/admin/workbenches/{workbench_id}")
@request_scope(RequestScope.TENANT)
async def admin_workbench_detail(
    workbench_id: str,
    response: Response,
    actor: MarketActor = Depends(market_admin),
    service=Depends(get_workbench_service),
):
    tenant_id = market_read_tenant(actor)
    response.headers["Cache-Control"] = "no-store"
    with tenant_execution_scope(tenant_id):
        if not actor.admin:
            await require_manager_action(
                market_permission.WORKBENCH_RESOURCE_TYPE,
                service.repository,
                replace(actor, tenant_id=tenant_id),
                workbench_id,
                market_permission.MANAGE_ACTION,
            )
        result = await call_workbench(service.detail, tenant_id, workbench_id)
    version = result["current_version"]
    version_base = f"/api/v1/dsh/market/admin/workbenches/{workbench_id}/versions/{version['id']}"
    version["artifact_url"] = f"{version_base}/artifact?management_tenant_id={tenant_id}"
    for image in [*result.get("screenshots", []), result.get("cover")]:
        if image:
            image["url"] = f"{version_base}/screenshots/{image['id']}?management_tenant_id={tenant_id}"
    return resp_200(result)


@router.get("/workbenches/{workbench_id}/versions/{version_id}/screenshots/{image_id}")
async def workbench_screenshot(
    workbench_id: str,
    version_id: str,
    image_id: str,
    actor: MarketActor = Depends(market_actor),
    service=Depends(get_workbench_service),
):
    await require_visible_workbench(actor, service, workbench_id)
    data, metadata = await call_workbench(service.screenshot, actor.tenant_id, workbench_id, version_id, image_id)
    return Response(
        data,
        media_type=metadata["media_type"],
        headers={
            "ETag": f'"{metadata["sha256"]}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


async def _workbench_artifact(
    workbench_id: str,
    version_id: str,
    actor: MarketActor,
    service,
    *,
    count_download: bool,
):
    await require_visible_workbench(actor, service, workbench_id)
    download_args = (actor.tenant_id, workbench_id, version_id)
    if count_download:
        data, digest = await call_workbench(service.download, *download_args, count_download=True)
    else:
        data, digest = await call_workbench(service.download, *download_args)
    return Response(
        data,
        media_type="application/gzip",
        headers={
            "ETag": f'"{digest}"',
            "Cache-Control": "no-store",
            "Content-Disposition": 'attachment; filename="workbench.tgz"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/workbenches/{workbench_id}/versions/{version_id}/artifact")
async def workbench_artifact(
    workbench_id: str,
    version_id: str,
    actor: MarketActor = Depends(market_actor),
    service=Depends(get_workbench_service),
):
    return await _workbench_artifact(workbench_id, version_id, actor, service, count_download=True)


@router.get("/admin/workbenches/{workbench_id}/versions/{version_id}/artifact")
@request_scope(RequestScope.TENANT)
async def admin_workbench_artifact(
    workbench_id: str,
    version_id: str,
    actor: MarketActor = Depends(market_admin),
    service=Depends(get_workbench_service),
):
    tenant_id = market_read_tenant(actor)
    with tenant_execution_scope(tenant_id):
        reader = replace(actor, tenant_id=tenant_id)
        if not actor.admin:
            await require_manager_action(
                market_permission.WORKBENCH_RESOURCE_TYPE,
                service.repository,
                reader,
                workbench_id,
                market_permission.MANAGE_ACTION,
            )
        return await _workbench_artifact(workbench_id, version_id, reader, service, count_download=False)


@router.get("/admin/workbenches/{workbench_id}/versions/{version_id}/screenshots/{image_id}")
@request_scope(RequestScope.TENANT)
async def admin_workbench_screenshot(
    workbench_id: str,
    version_id: str,
    image_id: str,
    actor: MarketActor = Depends(market_admin),
    service=Depends(get_workbench_service),
):
    tenant_id = market_read_tenant(actor)
    with tenant_execution_scope(tenant_id):
        reader = replace(actor, tenant_id=tenant_id)
        if not actor.admin:
            await require_manager_action(
                market_permission.WORKBENCH_RESOURCE_TYPE,
                service.repository,
                reader,
                workbench_id,
                market_permission.MANAGE_ACTION,
            )
        return await workbench_screenshot(workbench_id, version_id, image_id, reader, service)
