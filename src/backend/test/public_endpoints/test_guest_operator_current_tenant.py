"""Guest operators belong to the application's current tenant, including pinned defaults."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.errcode.public_endpoints import PublicGuestAccessDisabledError
from bisheng.common.services.config_service import settings
from bisheng.core.context.tenant import bypass_tenant_filter, tenant_execution_scope
from bisheng.database.models import tenant as tenant_models
from bisheng.database.models.tenant import Tenant, UserTenant
from bisheng.public_endpoints.domain.services import guest_link, guest_policy
from bisheng.public_endpoints.domain.services.guest_link import AppGuestLink, GuestLinkPatchRequest
from bisheng.user.domain.models import user as user_models
from bisheng.user.domain.models.user import User
from bisheng.user.domain.repositories import runtime_identity


@pytest.fixture
async def people(monkeypatch):
    monkeypatch.setattr(settings.multi_tenant, "enabled", True)
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        for model in (User, Tenant, UserTenant):
            await connection.run_sync(model.__table__.create)

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(engine, expire_on_commit=False) as session:
            yield session

    for module in (tenant_models, user_models, runtime_identity):
        monkeypatch.setattr(module, "get_async_db_session", sessions)
    with bypass_tenant_filter():
        async with sessions() as session, session.begin():
            for tenant_id in (1, 69, 70):
                session.add(
                    Tenant(
                        id=tenant_id,
                        tenant_code=f"tenant-{tenant_id}",
                        tenant_name=f"Tenant {tenant_id}",
                        status="active",
                    )
                )
            for user_id, name, deleted in [
                (1, "root-super", 0),
                (2, "foreign-member", 0),
                (7, "child-admin", 0),
                (8, "child-member", 0),
                (9, "deleted", 1),
            ]:
                session.add(User(user_id=user_id, user_name=name, password="", delete=deleted))
            for user_id, tenant_id in [(1, 1), (2, 70), (7, 69), (8, 69), (9, 69)]:
                session.add(UserTenant(user_id=user_id, tenant_id=tenant_id, is_active=1, status="active"))
            # Historical membership is not the account's current execution identity.
            for user_id in (1, 2):
                session.add(UserTenant(user_id=user_id, tenant_id=69, is_active=None, status="active"))
    state = SimpleNamespace(link=AppGuestLink(), tenant_id=69)

    async def resource(_kind, resource_id):
        return SimpleNamespace(tenant_id=state.tenant_id), state.tenant_id, "Application", resource_id

    async def config(_key):
        return {"enable_guest_access": True, "user": 1}

    monkeypatch.setattr(guest_link, "_load_resource", resource)
    monkeypatch.setattr(guest_link, "load_app_guest_link", AsyncMock(side_effect=lambda *a, **kw: state.link))
    monkeypatch.setattr(guest_link, "save_app_guest_link", AsyncMock())
    monkeypatch.setattr(guest_link, "check_business_action", AsyncMock(return_value=True))
    monkeypatch.setattr(guest_link, "_system_default_operator", AsyncMock(return_value=(True, 1)))
    monkeypatch.setattr(guest_link.UserRoleDao, "aget_roles_user", AsyncMock(return_value=[SimpleNamespace(user_id=1)]))
    monkeypatch.setattr(
        "bisheng.utils.http_middleware._check_is_global_super", AsyncMock(side_effect=lambda uid, **kw: uid == 1)
    )
    monkeypatch.setattr(
        "bisheng.permission.application.relation_api.is_tenant_admin",
        AsyncMock(side_effect=lambda uid, tid: uid == 7 and tid == 69),
    )
    monkeypatch.setattr(guest_policy, "settings", SimpleNamespace(aget_from_db=config))
    monkeypatch.setattr(guest_policy, "load_app_guest_link", AsyncMock(side_effect=lambda *a, **kw: state.link))
    payload = AsyncMock(side_effect=lambda **kw: SimpleNamespace(**kw, is_global_super=kw["user_id"] == 1))
    monkeypatch.setattr(guest_policy.UserPayload, "init_login_user", payload)
    state.payload = payload
    try:
        with tenant_execution_scope(69):
            yield state
    finally:
        await engine.dispose()


@pytest.mark.parametrize("keyword", [None, "root", "foreign"])
async def test_foreign_default_and_stored_accounts_never_become_candidates(people, keyword):
    rows = await guest_link._candidate_users(69, pinned_ids={1, 2, 8, 9}, keyword=keyword)
    assert {row["user_id"] for row in rows} == ({7, 8} if keyword is None else {8})


@pytest.mark.parametrize("kind", ["assistant", "workflow"])
@pytest.mark.parametrize("change", ["same_user", "restore_default", "enable"])
async def test_patch_cannot_keep_or_restore_a_cross_tenant_super(people, kind, change):
    people.link = AppGuestLink(user_id=8 if change == "restore_default" else 1)
    patch = (
        GuestLinkPatchRequest(user_id=None if change == "restore_default" else 1)
        if change != "enable"
        else GuestLinkPatchRequest(enabled=True)
    )
    with pytest.raises(UnAuthorizedError):
        await guest_link.patch_guest_link_settings(SimpleNamespace(user_id=7), kind, "app", patch)
    guest_link.save_app_guest_link.assert_not_awaited()


async def test_new_operator_rejects_an_old_membership_in_the_application_tenant(people):
    with pytest.raises(UnAuthorizedError):
        await guest_link._validate_new_operator(2, 69)


@pytest.mark.parametrize("kind", ["assistant", "workflow"])
@pytest.mark.parametrize("stored", [None, 1])
async def test_public_execution_refuses_cross_tenant_super_even_with_old_membership(people, kind, stored):
    people.link = AppGuestLink(user_id=stored)
    with pytest.raises(PublicGuestAccessDisabledError):
        await guest_policy._load_default_operator(69, kind, "app")
    people.payload.assert_not_awaited()


async def test_valid_child_admin_and_member_remain_usable(people):
    for user_id in (7, 8):
        await guest_link._validate_new_operator(user_id, 69)
        operator = await guest_policy._load_operator_payload(69, user_id)
        assert operator.user_id == user_id and operator.tenant_id == 69


async def test_invalid_saved_identity_can_still_be_disabled(people):
    people.link = AppGuestLink(user_id=1)
    await guest_link.patch_guest_link_settings(
        SimpleNamespace(user_id=7), "workflow", "app", GuestLinkPatchRequest(enabled=False)
    )
    assert guest_link.save_app_guest_link.await_args.args[2].enabled is False


async def test_root_keeps_its_existing_same_tenant_default(people):
    people.tenant_id, people.link = 1, AppGuestLink(user_id=1)
    data = await guest_link.patch_guest_link_settings(
        SimpleNamespace(user_id=7), "workflow", "app", GuestLinkPatchRequest(user_id=1)
    )
    assert data["default_operator_in_tenant"] is True
    assert {row["user_id"] for row in data["candidates"]} == {1}
    assert (await guest_policy._load_operator_payload(1, 1)).user_id == 1
