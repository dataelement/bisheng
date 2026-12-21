"""A rejected first workbench submission leaves no draft or reserved slug."""

from unittest.mock import AsyncMock

import pytest
from sqlmodel import select

from bisheng.app_publish.domain.services import publish_pipeline_service as pipeline
from bisheng.app_runtime.domain.services import app_provision_service
from bisheng.app_runtime.domain.services.app_authorization_service import AppAuthorizationService
from bisheng.common.errcode.app_publish import AppPackageInvalidError
from bisheng.core.context.tenant import set_current_tenant_id
from bisheng.database.models.app import App
from bisheng.permission.application.identity import PermissionActor
from test.app_publish.conftest import OWNER_USER_ID


async def test_rejected_workbench_package_does_not_reserve_its_slug(
    publish_db,
    tier_seed,
    tarball_factory,
    service_account_principal,
    app_runtime_settings,
    monkeypatch,
):
    app_runtime_settings(enabled=True)
    set_current_tenant_id(1)
    principal = service_account_principal()
    monkeypatch.setattr(pipeline, "revalidate_service_account", AsyncMock(return_value=principal))
    monkeypatch.setattr(pipeline, "require_owner_tenant", AsyncMock())
    monkeypatch.setattr(
        pipeline, "resolve_app_actor", AsyncMock(return_value=PermissionActor(subject_id=OWNER_USER_ID, tenant_id=1))
    )
    monkeypatch.setattr(app_provision_service, "get_async_db_session", publish_db)
    monkeypatch.setattr(app_provision_service.AppProvisionService, "_project_owner", AsyncMock())
    monkeypatch.setattr(AppAuthorizationService, "authorize_app", AsyncMock())
    monkeypatch.setattr(
        "bisheng.app_runtime.application.runtime_authorization.capture_user_authorization", AsyncMock(return_value={})
    )
    package = tarball_factory(
        manifest="name: review-first-publish\nslug: review-first-publish\nruntime: python3.11\nport: 8080\nkind: workbench\nworkbench: {}\n"
    )
    with pytest.raises(AppPackageInvalidError):
        await pipeline.PublishPipelineService.accept(package_path=package, principal=principal)
    async with publish_db() as session:
        drafts = (await session.exec(select(App).where(App.slug == "review-first-publish"))).all()
    assert drafts == []
