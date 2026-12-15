"""Desktop publishing follows the current delayed runtime authorization contract."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.app_publish.domain.services.desktop_publish_service import publish_identity
from bisheng.common.errcode.dsh import DshSessionRevokedError
from bisheng.common.errcode.permission import PermissionDeniedError
from bisheng.dsh.domain.services.access import DshPrincipal
from bisheng.permission.application.identity import resolve_permission_actor
from test.app_runtime.test_f114_execution_authorization import origin as origin


@pytest.fixture
def desktop_reference():
    principal = DshPrincipal(tenant_id="3", user_id="42", session_id="desktop-device", session_version=2)
    return {"kind": "dsh_session", "principal": principal.model_dump()}


async def test_publish_identity_retains_current_actor_and_session(desktop_reference):
    principal = DshPrincipal.model_validate(desktop_reference["principal"])
    actor = SimpleNamespace(user_id=42, tenant_id=3, user_name="editor", is_global_super=True)
    identity = publish_identity(actor, 81, principal)
    permission_actor = await resolve_permission_actor(identity)
    assert permission_actor.subject_id == 42 and permission_actor.super_admin
    assert identity.resource_owner_user_id == 81
    assert identity._runtime_credential_reference == desktop_reference
    assert identity.credential_id is None


async def test_desktop_origin_is_revalidated_before_runtime_effect(origin, desktop_reference, monkeypatch):
    module, app, identity = origin
    identity._runtime_credential_reference = desktop_reference
    context = await module.RuntimeAuthorizationService.capture_user(identity, app, "release_submit", version_id="v2")
    assert context["credential_ref"] == desktop_reference
    assert context["self_review_user_id"] == 42
    resolved = AsyncMock(return_value=identity)
    monkeypatch.setattr(module, "resolve_desktop_runtime_identity", resolved)
    await module.RuntimeAuthorizationService.validate_user(context, app, version_id="v2")
    resolved.assert_awaited_once_with(desktop_reference)
    resolved.side_effect = DshSessionRevokedError()
    with pytest.raises(DshSessionRevokedError):
        await module.RuntimeAuthorizationService.validate_user(context, app, version_id="v2")


async def test_desktop_runtime_rechecks_the_person_and_restores_the_reference(desktop_reference, monkeypatch):
    """F005: the person is rechecked (not the client session) and the identity carries the reference."""
    from bisheng.dsh.application import runtime_identity as module

    person = AsyncMock(return_value=(SimpleNamespace(user_id=42, user_name="current-name", token_version=5), 3))
    monkeypatch.setattr(module, "current_runtime_person", person)
    restored = SimpleNamespace(user_id=42, tenant_id=3)
    login = AsyncMock(return_value=restored)
    monkeypatch.setattr(module.UserPayload, "init_login_user", login)
    identity = await module.resolve_desktop_runtime_identity(desktop_reference)
    assert identity is restored
    assert identity._runtime_credential_reference == desktop_reference
    assert identity._runtime_credential_reference is not desktop_reference
    person.assert_awaited_once_with(42)
    login.assert_awaited_once_with(user_id=42, user_name="current-name", tenant_id=3, token_version=5)


async def test_desktop_runtime_refuses_a_departed_or_moved_person(desktop_reference, monkeypatch):
    from bisheng.dsh.application import runtime_identity as module

    person = AsyncMock(return_value=None)
    monkeypatch.setattr(module, "current_runtime_person", person)
    login = AsyncMock()
    monkeypatch.setattr(module.UserPayload, "init_login_user", login)
    with pytest.raises(PermissionDeniedError) as denied:
        await module.resolve_desktop_runtime_identity(desktop_reference)
    assert denied.value.kwargs["reason"] == "runtime_desktop_person_unavailable"
    person.return_value = (SimpleNamespace(user_id=42, user_name="n", token_version=1), 9)
    with pytest.raises(PermissionDeniedError) as moved:
        await module.resolve_desktop_runtime_identity(desktop_reference)
    assert moved.value.kwargs["reason"] == "runtime_desktop_identity_changed"
    login.assert_not_awaited()
    with pytest.raises(PermissionDeniedError):
        await module.resolve_desktop_runtime_identity({"kind": "web_session"})
