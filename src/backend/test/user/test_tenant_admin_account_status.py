"""Account management follows verified Home, even when departments are stored in Root."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from sqlmodel import delete, select
from starlette.responses import JSONResponse

from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.admin_scope import AdminScopeUnavailableError
from bisheng.common.errcode.role import RolePolicyUnavailableError
from bisheng.common.request_scope import admitted_request_scope
from bisheng.core.context.tenant import bypass_tenant_filter, get_current_tenant_id, tenant_execution_scope
from bisheng.database.models.department import Department
from bisheng.database.models.tenant import Tenant, UserTenant
from bisheng.database.models.user_role import UserRole
from bisheng.permission.application.identity import reset_current_permission_actor, set_current_permission_actor
from bisheng.permission.domain.services.permission_action_service import PermissionActor
from bisheng.user.domain.models.user import User
from test.fixtures.managed_tenant import managed_db as managed_db
from test.role.test_effective_roles import policy_db as policy_db


@pytest.fixture
async def accounts(policy_db, monkeypatch):
    from bisheng.core import database
    from bisheng.core.cache import redis_manager
    from bisheng.database.models import tenant as tenant_models
    from bisheng.permission import application
    from bisheng.permission.application import relation_api
    from bisheng.user.api import user as api
    from bisheng.user.domain.models import user as user_models

    with bypass_tenant_filter():
        async with policy_db.sessions() as session:
            await session.exec(delete(UserRole).where(UserRole.user_id == 77, UserRole.role_id == 1))
            await session.commit()
    for module in (database, api, user_models):
        monkeypatch.setattr(module, "get_sync_db_session", policy_db.sync_sessions)
    monkeypatch.setattr(tenant_models, "get_async_db_session", policy_db.sessions)
    monkeypatch.setattr(api.DepartmentDao, "aget_user_admin_departments", AsyncMock(return_value=[]))
    monkeypatch.setattr(api.UserGroupDao, "get_user_group", Mock(return_value=[]))
    clear = Mock()
    audit = Mock()
    invalidate = AsyncMock()
    monkeypatch.setattr(api, "clear_error_password_key", clear)
    monkeypatch.setattr(api, "update_user_delete_hook", audit)
    monkeypatch.setattr(api.UserService, "ainvalidate_jwt_after_account_disabled", invalidate)
    actor = SimpleNamespace(
        user_id=9,
        user_name="tenant-admin",
        tenant_id=2,
        is_global_super=False,
        is_admin=lambda: False,
        check_groups_admin=lambda groups: False,
    )
    state = SimpleNamespace(
        db=policy_db,
        actor=actor,
        tenant_admin=True,
        target_super=False,
        super_failure=None,
        permission_actor=None,
        clear=clear,
        audit=audit,
        invalidate=invalidate,
    )

    async def check(**query):
        if query["relation"] == "super_admin":
            if state.super_failure:
                raise state.super_failure
            return state.target_super
        return state.tenant_admin and query["resource"].resource_id == str(actor.tenant_id)

    relations = SimpleNamespace(check=AsyncMock(side_effect=check))
    for module in (application, relation_api):
        monkeypatch.setattr(module, "get_permission_relation_api", AsyncMock(return_value=relations))
    monkeypatch.setattr(
        redis_manager,
        "get_redis_client",
        AsyncMock(return_value=SimpleNamespace(aget=AsyncMock(return_value=0), aset=AsyncMock())),
    )
    app = FastAPI()
    app.include_router(api.router, prefix="/api/v1")
    app.dependency_overrides[api.LoginUser.get_login_user] = lambda: actor

    @app.exception_handler(BaseErrorCode)
    async def business_error(_request, error):
        return JSONResponse(jsonable_encoder(error.return_resp_instance()))

    state.app = app
    return state


async def post(state, *, user_id=77, status=1, **fields):
    admitted = SimpleNamespace(
        kind="tenant", tenant_id=state.actor.tenant_id, user_id=state.actor.user_id, is_super=state.actor.is_admin()
    )
    scope_token = admitted_request_scope.set(admitted)
    actor_token = set_current_permission_actor(state.permission_actor)
    try:
        with tenant_execution_scope(state.actor.tenant_id):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=state.app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/v1/user/update", json={"user_id": user_id, "delete": status, **fields}
                )
            assert get_current_tenant_id() == state.actor.tenant_id
            return response
    finally:
        reset_current_permission_actor(actor_token)
        admitted_request_scope.reset(scope_token)


def member(state, user_id=77):
    with state.db.sync_sessions() as session:
        return session.get(User, user_id)


async def test_tenant_admin_can_disable_and_reenable_a_home_member_with_root_stored_departments(accounts):
    state = accounts
    with tenant_execution_scope(2):
        async with state.db.sessions() as session:
            assert (await session.exec(select(Department).where(Department.id == 20))).first() is None
    disabled = await post(state, status=1)
    assert disabled.status_code == 201, disabled.text
    assert disabled.json()["status_code"] == 200
    assert member(state).delete == 1
    state.invalidate.assert_awaited_once_with(77)
    from bisheng.role.application.effective_roles import load_effective_roles

    with pytest.raises(RolePolicyUnavailableError):
        await load_effective_roles(77)
    enabled = await post(state, status=0)
    assert enabled.status_code == 201, enabled.text
    assert enabled.json()["status_code"] == 200
    assert member(state).delete == 0
    state.clear.assert_called_once_with(77)
    assert state.audit.call_count == 2
    assert state.invalidate.await_count == 1


async def test_ordinary_user_cannot_toggle_accounts(accounts):
    accounts.tenant_admin = False
    response = await post(accounts)
    assert response.status_code == 403
    assert member(accounts).delete == 0
    accounts.invalidate.assert_not_awaited()
    accounts.audit.assert_not_called()


@pytest.mark.parametrize("foreign_home", [1, 3])
async def test_tenant_admin_cannot_toggle_a_foreign_home_member(accounts, foreign_home):
    with bypass_tenant_filter():
        async with accounts.db.sessions() as session:
            home = (await session.exec(select(UserTenant).where(UserTenant.user_id == 78))).one()
            home.tenant_id = foreign_home
            await session.commit()
    response = await post(accounts, user_id=78)
    assert response.json()["status_code"] != 200
    assert member(accounts, 78).delete == 0
    accounts.audit.assert_not_called()


async def test_descendant_tenant_is_not_part_of_the_parent_account_management_scope(accounts):
    with bypass_tenant_filter():
        async with accounts.db.sessions() as session:
            (await session.get(Tenant, 3)).parent_tenant_id = 2
            home = (await session.exec(select(UserTenant).where(UserTenant.user_id == 78))).one()
            home.tenant_id = 3
            await session.commit()
    assert (await post(accounts, user_id=78)).json()["status_code"] != 200
    assert member(accounts, 78).delete == 0


@pytest.mark.parametrize("case", ["missing_home", "inactive_membership", "inactive_tenant"])
async def test_unproven_home_cannot_be_used_to_enable_a_disabled_account(accounts, case):
    with bypass_tenant_filter():
        async with accounts.db.sessions() as session:
            (await session.get(User, 77)).delete = 1
            if case == "missing_home":
                await session.exec(delete(UserTenant).where(UserTenant.user_id == 77))
            elif case == "inactive_membership":
                home = (await session.exec(select(UserTenant).where(UserTenant.user_id == 77))).one()
                home.status = "disabled"
            else:
                (await session.get(Tenant, 2)).status = "disabled"
            await session.commit()
    assert (await post(accounts, status=0)).json()["status_code"] != 200
    assert member(accounts).delete == 1
    accounts.audit.assert_not_called()


@pytest.mark.parametrize("data_scope,tenant_id", [("personal", 2), ("all", 3)])
async def test_narrowed_or_foreign_permission_identity_cannot_administer_accounts(accounts, data_scope, tenant_id):
    accounts.permission_actor = PermissionActor(
        subject_id=9, tenant_id=tenant_id, tenant_admin_tenant_ids=frozenset({2}), data_scope=data_scope
    )
    assert (await post(accounts)).status_code == 403
    assert member(accounts).delete == 0


@pytest.mark.parametrize("target_status", [0, 1])
async def test_org_sync_disabled_account_still_requires_a_super_to_reenable(accounts, target_status):
    with bypass_tenant_filter():
        async with accounts.db.sessions() as session:
            target = await session.get(User, 77)
            target.delete, target.disable_source = 1, "ldap"
            await session.commit()
    response = await post(accounts, status=target_status)
    if target_status == 0:
        assert response.status_code == 403
    else:
        assert response.json()["status_code"] == 200
    assert member(accounts).delete == 1 and member(accounts).disable_source == "ldap"
    accounts.audit.assert_not_called()


@pytest.mark.parametrize("role_binding", [False, True])
async def test_super_account_is_protected_even_if_its_binding_is_stored_in_root(accounts, role_binding):
    if role_binding:
        with bypass_tenant_filter():
            async with accounts.db.sessions() as session:
                session.add(UserRole(user_id=77, role_id=1, tenant_id=1))
                await session.commit()
    else:
        accounts.target_super = True
    assert (await post(accounts)).status_code == 403
    assert member(accounts).delete == 0
    accounts.invalidate.assert_not_awaited()


async def test_unavailable_super_qualification_does_not_allow_a_status_write(accounts):
    accounts.super_failure = RuntimeError("permission service unavailable")
    assert (await post(accounts)).json()["status_code"] == AdminScopeUnavailableError.Code
    assert member(accounts).delete == 0


async def test_tenant_status_permission_does_not_grant_profile_editing(accounts):
    assert (await post(accounts, avatar="other-avatar")).status_code == 403
    assert member(accounts).delete == 0
    accounts.audit.assert_not_called()
