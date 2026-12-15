"""F113 uses a natural-person adapter without changing the CLI credential contract."""

import io
import tarfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.dsh.domain.services.access import DshPrincipal

pytestmark = pytest.mark.asyncio


def app_service():
    actor = SimpleNamespace(user_id=31, tenant_id=2, user_name="editor")
    app = SimpleNamespace(owner_user_id=10, current_version_id="v1")
    return SimpleNamespace(require=AsyncMock(return_value=(actor, app)), actor=AsyncMock(return_value=actor))


async def test_ac01_desktop_submit_records_person_without_issuing_key(monkeypatch, tmp_path):
    from bisheng.app_publish.domain.services import desktop_publish_service as module

    accepted = AsyncMock(return_value=SimpleNamespace(app_id="app", version_id="v2", deployment_id="deploy"))
    monkeypatch.setattr(module.PublishPipelineService, "accept", accepted)
    service = app_service()
    principal = DshPrincipal(tenant_id="2", user_id="31", session_id="device")
    result = await module.DesktopPublishService(service).accept(
        principal, tmp_path / "package.tgz", app_id="app", base_version_id="v1"
    )
    assert result.deployment_id == "deploy"
    identity = accepted.await_args.kwargs["principal"]
    assert identity.actor_kind == "natural_person"
    assert identity.effective_user_id == 31
    assert identity.resource_owner_user_id == 10
    assert identity.credential_id is None and identity.source == "desktop"
    service.require.assert_awaited_once_with(principal, "app", "edit", "publish")
    assert accepted.await_args.kwargs["check_base_version"] is True


async def test_ac05_stale_source_never_enters_publish_pipeline(monkeypatch, tmp_path):
    from bisheng.app_publish.domain.services import desktop_publish_service as module
    from bisheng.common.errcode.app_factory import AppStateConflictError

    accepted = AsyncMock()
    monkeypatch.setattr(module.PublishPipelineService, "accept", accepted)
    with pytest.raises(AppStateConflictError):
        await module.DesktopPublishService(app_service()).accept(
            DshPrincipal(tenant_id="2", user_id="31", session_id="device"),
            tmp_path / "package.tgz",
            app_id="app",
            base_version_id="older",
        )
    accepted.assert_not_called()


def tar_bytes(files):
    result = io.BytesIO()
    with tarfile.open(fileobj=result, mode="w:gz") as archive:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return result.getvalue()


async def test_ac01_unauthenticated_upload_is_denied_before_body_read(monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from bisheng.common.errcode.dsh import DshInvalidAccessTokenError
    from bisheng.dsh.api import dependencies
    from bisheng.dsh.api.endpoints import apps

    runtime = SimpleNamespace(access=SimpleNamespace(authenticate=AsyncMock(side_effect=DshInvalidAccessTokenError())))
    monkeypatch.setattr(apps, "get_runtime", AsyncMock(return_value=runtime))
    monkeypatch.setattr(dependencies, "get_settings", lambda: SimpleNamespace(enabled=True))
    app = FastAPI()
    app.include_router(apps.router, prefix="/api/v1")
    body_read = False

    async def body():
        nonlocal body_read
        body_read = True
        yield b"this body must never be parsed"

    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:
        response = await client.post(
            "/api/v1/dsh/apps/deploy", content=body(), headers={"Content-Type": "multipart/form-data; boundary=invalid"}
        )
    assert response.status_code == 401
    assert not body_read


async def test_desktop_submission_persists_revalidatable_origin(
    publish_db,
    tier_seed,
    tarball_factory,
    fake_minio,
    app_factory,
    fake_publish_approval,
    audit_sink,
    app_runtime_settings,
    monkeypatch,
):
    from bisheng.app_publish.domain.models.app_deployment import AppDeploymentDao
    from bisheng.app_publish.domain.services import publish_pipeline_service as pipeline
    from bisheng.app_publish.domain.services.desktop_publish_service import DesktopPublishService
    from bisheng.app_runtime.domain.services.app_authorization_service import AppAuthorizationService
    from bisheng.permission.application.identity import PermissionActor

    app_runtime_settings(enabled=True)
    app, _ = await app_factory(with_version=False)
    principal = DshPrincipal(tenant_id="1", user_id="31", session_id="desktop-device")
    actor = SimpleNamespace(user_id=31, tenant_id=1, user_name="editor", is_global_super=False)
    apps = SimpleNamespace(require=AsyncMock(return_value=(actor, app)))
    monkeypatch.setattr(pipeline, "require_owner_tenant", AsyncMock())
    monkeypatch.setattr(pipeline, "enqueue_pipeline", AsyncMock())
    monkeypatch.setattr(AppAuthorizationService, "load_app", AsyncMock(return_value=app))
    # External permission decisions are controlled, but the pipeline captures
    # and persists the real actor/session reference through its normal entry.
    monkeypatch.setattr(AppAuthorizationService, "authorize_loaded_app", AsyncMock(return_value=app))
    monkeypatch.setattr(
        AppAuthorizationService, "resolve_actor", AsyncMock(return_value=PermissionActor(subject_id=31, tenant_id=1))
    )
    result = await DesktopPublishService(apps).accept(principal, tarball_factory(), app_id=app.id)
    async with publish_db() as session:
        deployment = await AppDeploymentDao.aget(session, result.deployment_id)
        assert deployment.submitted_by_user_id == 31
        assert deployment.authorization_context["credential_ref"] == {
            "kind": "dsh_session",
            "principal": principal.model_dump(),
        }
        assert deployment.authorization_context["actor"] == {"subject_type": "user", "subject_id": 31, "tenant_id": 1}
    pipeline.enqueue_pipeline.assert_awaited_once_with(result.deployment_id)


# ---------------------------------------------------------------------------
# v3.1.0 F005: cloud workbench gate on the Desktop entrance
# ---------------------------------------------------------------------------


def _manifest(kind):
    return SimpleNamespace(is_workbench=(kind == "workbench"), kind=kind)


async def test_desktop_accept_hands_the_pipeline_a_cloud_workbench_gate(monkeypatch, tmp_path):
    from bisheng.app_publish.domain.services import desktop_publish_service as module

    accepted = AsyncMock(return_value=SimpleNamespace(app_id="app", version_id="v2", deployment_id="deploy"))
    monkeypatch.setattr(module.PublishPipelineService, "accept", accepted)
    await module.DesktopPublishService(app_service()).accept(
        DshPrincipal(tenant_id="2", user_id="31", session_id="device"), tmp_path / "package.tgz"
    )
    gate = accepted.await_args.kwargs["manifest_gate"]
    assert callable(gate)
    # A plain hosted app is never gated.
    await gate(_manifest("app"), None)


async def test_first_cloud_workbench_publish_needs_the_cloud_menu(monkeypatch):
    from bisheng.app_publish.domain.services import desktop_publish_service as module
    from bisheng.common.errcode.app_publish import AppCloudWorkbenchPermissionError

    actor = SimpleNamespace(user_id=31, tenant_id=2, user_name="editor", is_global_super=False)
    monkeypatch.setattr(module, "_is_administrator", AsyncMock(return_value=False))
    holds = AsyncMock(return_value=False)
    monkeypatch.setattr(module, "_holds_cloud_menu", holds)
    gate = module.cloud_workbench_gate(actor)
    with pytest.raises(AppCloudWorkbenchPermissionError):
        await gate(_manifest("workbench"), None)
    holds.assert_awaited_once_with(actor)
    holds.return_value = True
    await gate(_manifest("workbench"), None)
    # Administrators never need the menu.
    monkeypatch.setattr(module, "_is_administrator", AsyncMock(return_value=True))
    holds.return_value = False
    await gate(_manifest("workbench"), None)


async def test_cloud_workbench_update_needs_manager_level_on_the_bound_workbench(monkeypatch):
    from bisheng.app_publish.domain.services import desktop_publish_service as module
    from bisheng.common.errcode.app_publish import AppCloudWorkbenchManageRequiredError

    actor = SimpleNamespace(user_id=31, tenant_id=2, user_name="editor", is_global_super=False)
    app = SimpleNamespace(id="app-1", kind="workbench")
    monkeypatch.setattr(module, "_is_administrator", AsyncMock(return_value=False))
    manages = AsyncMock(return_value=False)
    monkeypatch.setattr(module, "_manages_bound_workbench", manages)
    gate = module.cloud_workbench_gate(actor)
    with pytest.raises(AppCloudWorkbenchManageRequiredError):
        await gate(_manifest("workbench"), app)
    manages.assert_awaited_once_with(actor, app)
    manages.return_value = True
    await gate(_manifest("workbench"), app)


async def test_republishing_a_draft_that_never_went_online_is_gated_like_a_first_publish(monkeypatch):
    """F009: a draft whose first attempt failed has no enterprise workbench bound to it, so the
    manager check cannot apply; the owner (the entrance already checked edit + publish on the
    application) needs the cloud menu, exactly as for the first publish."""
    from bisheng.app_publish.domain.services import desktop_publish_service as module
    from bisheng.common.errcode.app_publish import AppCloudWorkbenchPermissionError

    actor = SimpleNamespace(user_id=31, tenant_id=2, user_name="editor", is_global_super=False)
    app = SimpleNamespace(id="app-1", kind="workbench")
    monkeypatch.setattr(module, "_is_administrator", AsyncMock(return_value=False))
    monkeypatch.setattr(module, "_manages_bound_workbench", AsyncMock(return_value=None))
    holds = AsyncMock(return_value=True)
    monkeypatch.setattr(module, "_holds_cloud_menu", holds)
    gate = module.cloud_workbench_gate(actor)
    await gate(_manifest("workbench"), app)
    holds.assert_awaited_once_with(actor)
    holds.return_value = False
    with pytest.raises(AppCloudWorkbenchPermissionError):
        await gate(_manifest("workbench"), app)


async def test_bound_workbench_manager_check_uses_the_market_decision(monkeypatch):
    from bisheng.app_publish.domain.services import desktop_publish_service as module
    from bisheng.dsh_market.domain import permission as market_permission

    actor = SimpleNamespace(user_id=31, tenant_id=2, user_name="editor", is_global_super=False)
    app = SimpleNamespace(id="app-1")
    record = {"id": "w" * 32, "tenant_id": 2, "revision": 3}
    repository = SimpleNamespace(permission_record_for_app=lambda tenant, app_id: record if app_id == "app-1" else None)
    monkeypatch.setattr(module, "get_workbench_service", lambda: SimpleNamespace(repository=repository), raising=False)
    import bisheng.dsh_market.infrastructure as infrastructure

    monkeypatch.setattr(infrastructure, "get_workbench_service", lambda: SimpleNamespace(repository=repository))
    decided = AsyncMock(return_value={record["id"]})
    monkeypatch.setattr(market_permission, "_actionable_ids", decided)
    assert await module._manages_bound_workbench(actor, app) is True
    args = decided.await_args.args
    assert args[1] == market_permission.WORKBENCH_RESOURCE_TYPE and args[3] == market_permission.MANAGE_ACTION
    assert args[0].user_id == 31 and args[0].tenant_id == 2 and args[0].global_super is False
    decided.return_value = set()
    assert await module._manages_bound_workbench(actor, app) is False
    # Nothing bound (a draft that never went online): not a refusal, a different question.
    assert await module._manages_bound_workbench(actor, SimpleNamespace(id="other")) is None


async def test_desktop_app_repository_loads_the_app_for_progress_calls(monkeypatch):
    """F004 kept the Desktop deploy / progress routes; ``DesktopAppsService.require`` reads
    the application through ``DesktopAppRepository.get`` (lost once in the F001 cherry-pick)."""
    from contextlib import asynccontextmanager

    from bisheng.app_runtime.domain.repositories import desktop_app_repository as module

    @asynccontextmanager
    async def session():
        yield "session"

    monkeypatch.setattr(module, "get_async_db_session", session)
    monkeypatch.setattr(module.AppDao, "aget", AsyncMock(return_value="app"))
    assert await module.DesktopAppRepository().get("app-1") == "app"
    module.AppDao.aget.assert_awaited_once_with("session", "app-1")


def test_an_update_cannot_change_the_application_kind():
    """F005 / F007: a cloud workbench's service stays ``kind=workbench`` and vice versa."""
    from bisheng.app_publish.domain.schemas.app_manifest import AppManifest
    from bisheng.app_publish.domain.services.publish_pipeline_service import PublishPipelineService
    from bisheng.common.errcode.app_publish import AppPackageInvalidError

    base = {"name": "notes", "runtime": "python3.11", "port": 8080}
    app_manifest = AppManifest.model_validate(base)
    workbench_manifest = AppManifest.model_validate(
        {
            **base,
            "manifest_version": 2,
            "delivery": {"mode": "bundle"},
            "kind": "workbench",
            "workbench": {"package": "workbench", "service": "service"},
        }
    )
    PublishPipelineService._assert_kind_unchanged(SimpleNamespace(kind="workbench"), workbench_manifest)
    PublishPipelineService._assert_kind_unchanged(SimpleNamespace(kind="app"), app_manifest)
    PublishPipelineService._assert_kind_unchanged(SimpleNamespace(kind=None), app_manifest)  # rows before F005
    with pytest.raises(AppPackageInvalidError) as refused:
        PublishPipelineService._assert_kind_unchanged(SimpleNamespace(kind="workbench"), app_manifest)
    assert refused.value.kwargs["details"] == {"reason": "kind_mismatch", "current": "workbench"}
    with pytest.raises(AppPackageInvalidError):
        PublishPipelineService._assert_kind_unchanged(SimpleNamespace(kind=None), workbench_manifest)


async def test_desktop_detail_names_the_online_version_for_the_owner():
    """F009: the base for the next submission when the local record lost its deployment."""
    from bisheng.app_publish.domain.services import desktop_publish_service as module

    service = app_service()
    service.require.return_value = (
        SimpleNamespace(user_id=31, tenant_id=2),
        SimpleNamespace(
            id="app",
            slug="visits",
            name="客户回访台账",
            kind="workbench",
            state="online",
            current_version_id="v1",
            pending_version_id=None,
            owner_user_id=10,
        ),
    )
    principal = DshPrincipal(tenant_id="2", user_id="31", session_id="device")
    assert await module.DesktopPublishService(service).detail(principal, "app") == {
        "app_id": "app",
        "slug": "visits",
        "name": "客户回访台账",
        "kind": "workbench",
        "state": "online",
        "current_version_id": "v1",
        "pending_version_id": None,
    }
    service.require.assert_awaited_once_with(principal, "app", "edit")
