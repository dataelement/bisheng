"""Management preview rechecks the current viewer without elevating its app principal."""

from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.app_publish.application import preview_access
from bisheng.app_publish.application.reference_read_identity import AppSourceReadIdentity
from bisheng.app_publish.application.reference_source_owner import HostedAppReferenceSourceOwner
from bisheng.app_publish.domain.services import capability_bus_service, preview_access_service
from bisheng.app_publish.domain.services.preview_access_service import PreviewQualification
from bisheng.app_runtime.application import preview_operations
from bisheng.app_runtime.domain.services import app_authorization_service
from bisheng.common.errcode.app_publish import AppPreviewForbiddenError
from bisheng.common.errcode.knowledge import ResourceReferenceInvalidError
from bisheng.common.errcode.open_api import OpenApiCredentialInvalidError
from bisheng.common.errcode.permission import PermissionDeniedError
from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
from bisheng.llm.domain.services.model_catalog import CallableModel
from bisheng.open_api.domain.context import (
    OpenApiPrincipal,
    get_current_open_api_principal,
    reset_current_open_api_principal,
    set_current_open_api_principal,
)
from bisheng.open_api.domain.services import model_gateway_service, model_range_policy, preview_context
from bisheng.open_api.domain.services.model_range_policy import AccessSubject
from bisheng.permission.application.identity import (
    PermissionActor,
    get_current_permission_actor,
    reset_current_permission_actor,
    set_current_permission_actor,
)


@pytest.fixture
def management_preview(monkeypatch):
    app = SimpleNamespace(id="child-app", tenant_id=69, owner_user_id=42, state="online")
    viewer = SimpleNamespace(user_id=191, tenant_id=1, is_global_super=True, can_edit=False)
    row = SimpleNamespace(
        session_id="preview",
        tenant_id=69,
        app_id=app.id,
        version_id="pending",
        viewer_user_id=191,
        purpose="management",
        approval_instance_id=None,
        approval_task_id=None,
        credential_id=569,
        operation_id="operation",
        status="running",
        expires_at=datetime.utcnow() + timedelta(hours=1),
    )
    principal = OpenApiPrincipal(
        credential_id=569,
        actor_kind="hosted_app",
        actor_id=7,
        actor_name="child app",
        subject_ref=app.id,
        tenant_id=69,
        resource_owner_user_id=42,
        scopes=frozenset({"model:invoke"}),
        authorization_subject_type="user",
        authorization_subject_id=191,
        effective_user_id=None,
        preview_session_id="preview",
        preview_version_id="pending",
        preview_purpose="management",
        preview_viewer_user_id=191,
        preview_capability_user_id=191,
        preview_obo_expires_at=9999999999,
    )
    actor = PermissionActor(subject_type="user", subject_id=191, tenant_id=69)
    read = AsyncMock(return_value=row)
    monkeypatch.setattr(preview_access, "by_reference", read)
    monkeypatch.setattr(preview_access_service, "load_app", AsyncMock(return_value=app))
    monkeypatch.setattr(preview_access_service, "resolve_preview_person", AsyncMock(return_value=viewer))
    monkeypatch.setattr(preview_operations, "verify_preview_execution", AsyncMock(return_value=True))
    monkeypatch.setattr(preview_access_service, "preview_credential_is_live", AsyncMock(return_value=True))
    monkeypatch.setattr(app_authorization_service.AppAuthorizationService, "load_app", AsyncMock(return_value=app))

    async def person_actor(identity):
        assert identity is viewer
        return PermissionActor(
            subject_type="user", subject_id=191, tenant_id=viewer.tenant_id, super_admin=viewer.is_global_super
        )

    async def check(identity, *, resource_type, resource_id, action, actor):
        assert (resource_type, resource_id, action) == ("app", app.id, "edit")
        return actor.super_admin or (actor.tenant_id == app.tenant_id and viewer.can_edit)

    checks = AsyncMock(side_effect=check)
    monkeypatch.setattr(app_authorization_service, "resolve_permission_actor", person_actor)
    monkeypatch.setattr(app_authorization_service, "check_business_action", checks)
    monkeypatch.setattr(preview_context, "_provider", preview_access.PreviewCapabilityProvider())
    qualification = PreviewQualification(69, app.id, "pending", 191, "management")
    with tenant_execution_scope(69):
        principal_token = set_current_open_api_principal(principal)
        actor_token = set_current_permission_actor(actor)
        try:
            yield SimpleNamespace(
                app=app,
                viewer=viewer,
                row=row,
                principal=principal,
                actor=actor,
                qualification=qualification,
                checks=checks,
                read=read,
            )
        finally:
            reset_current_permission_actor(actor_token)
            reset_current_open_api_principal(principal_token)


async def qualify(case):
    return await HostedAppReferenceSourceOwner()._qualification(
        None,
        vars(case.app),
        {"id": "pending", "terminal_state": None},
        case.principal,
        case.qualification,
        viewer_id=191,
        for_update=False,
    )


@pytest.mark.parametrize("root_super", [True, False])
async def test_current_viewer_is_reauthorized_without_elevating_app_actor(management_preview, root_super):
    case = management_preview
    if not root_super:
        case.viewer.tenant_id, case.viewer.is_global_super, case.viewer.can_edit = 69, False, True
    before = await AppSourceReadIdentity().acapture(case.principal)
    assert await qualify(case) == 191
    assert case.checks.await_args.args[0] is case.viewer
    assert get_current_open_api_principal() is case.principal
    assert get_current_permission_actor() is case.actor and not case.actor.super_admin
    assert get_current_tenant_id() == 69
    assert await AppSourceReadIdentity().acapture(case.principal) == before


@pytest.mark.parametrize("revoked", ["super_role", "edit_permission", "credential", "session"])
async def test_management_rechecks_current_authority_each_time(management_preview, revoked):
    case = management_preview
    assert await qualify(case) == 191
    if revoked == "super_role":
        case.viewer.is_global_super = False
    elif revoked == "edit_permission":
        case.viewer.tenant_id, case.viewer.is_global_super, case.viewer.can_edit = 69, False, False
    elif revoked == "credential":
        preview_access_service.preview_credential_is_live.return_value = False
    else:
        case.row.status = "reclaimed"
    with pytest.raises((AppPreviewForbiddenError, PermissionDeniedError)):
        await qualify(case)
    assert get_current_open_api_principal() is case.principal
    assert get_current_permission_actor() is case.actor


@pytest.mark.parametrize("field,value", [("session_id", "other"), ("version_id", "other")])
async def test_preview_binding_cannot_change_between_admission_and_source_read(management_preview, field, value):
    case = management_preview
    setattr(case.row, field, value)
    with pytest.raises(ResourceReferenceInvalidError):
        await qualify(case)


async def test_model_list_keeps_declared_child_range_for_root_preview(management_preview, monkeypatch):
    case = management_preview

    async def declaration(app_id, *, purpose):
        assert app_id == case.app.id and purpose == "inspect"
        assert await qualify(case) == 191
        return capability_bus_service.EffectiveDeclaration(app_id, 69, "pending", models=("allowed",))

    monkeypatch.setattr(capability_bus_service, "load_effective_declaration", declaration)
    monkeypatch.setattr(model_range_policy, "_declaration_port", capability_bus_service.HostedAppDeclarationAdapter())
    monkeypatch.setattr(
        model_range_policy,
        "_access_subject_verifier",
        SimpleNamespace(verify=lambda *args, **kwargs: AccessSubject(191, "preview", 9999999999)),
    )
    catalog = AsyncMock(
        return_value=[
            CallableModel(1, "allowed", 1, "shared-provider", "openai", True),
            CallableModel(2, "undeclared", 1, "shared-provider", "openai", True),
        ]
    )
    monkeypatch.setattr(model_gateway_service, "list_callable_chat_models", catalog)
    headers = {model_range_policy.ACCESS_TOKEN_HEADER: "verified-by-test-port"}
    result = await model_gateway_service.ModelGatewayService.list_models(case.principal, headers)
    assert [model.id for model in result.data] == ["allowed"]
    catalog.assert_awaited_once_with(69)
    assert get_current_permission_actor() is case.actor and not case.actor.super_admin
    case.viewer.is_global_super = False
    with pytest.raises(OpenApiCredentialInvalidError):
        await model_gateway_service.ModelGatewayService.list_models(case.principal, headers)
