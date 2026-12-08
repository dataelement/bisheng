"""Existing grants stay visible and are revoked only by explicit authorized edits."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlmodel import select

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.department import DepartmentInvalidRolesError, DepartmentPermissionDeniedError
from bisheng.common.request_scope import admitted_request_scope
from bisheng.core.context.tenant import bypass_tenant_filter, tenant_execution_scope
from bisheng.database.models.audit_log import AuditLog
from bisheng.database.models.department import Department, UserDepartment
from bisheng.database.models.role import Role
from bisheng.database.models.user_group import UserGroupDao
from bisheng.database.models.user_role import UserRole
from bisheng.department.api.endpoints.department_member import router
from bisheng.department.domain.schemas.department_schema import DepartmentMemberEditApply
from bisheng.department.domain.services.department_service import DepartmentService
from bisheng.department.domain.services.directory_scope import (
    directory_business_data_scope,
    organization_directory_scope,
)
from bisheng.role.application.effective_roles import load_effective_roles
from bisheng.role.application.member_role_display import read_member_role_display
from bisheng.user.domain.models.user import User
from test.department.test_managed_tenant_members import member_db as member_db
from test.fixtures.managed_tenant import managed_db as managed_db
from test.role.test_effective_roles import policy_db as policy_db


@pytest.fixture
async def existing_roles(member_db, monkeypatch):
    from bisheng.department.domain.repositories import directory_repository
    from bisheng.permission import application

    monkeypatch.setattr(directory_repository, "get_async_db_session", member_db.sessions)
    await member_db.create(AuditLog)
    with bypass_tenant_filter():
        async with member_db.sessions() as session:
            session.add_all(
                [
                    UserRole(id=60, user_id=77, role_id=7, tenant_id=1),
                    UserRole(id=61, user_id=77, role_id=7, tenant_id=2),
                    UserDepartment(id=60, user_id=77, department_id=20, is_primary=0),
                ]
            )
            await session.commit()
    monkeypatch.setattr(UserGroupDao, "aget_user_group", AsyncMock(return_value=[]))
    monkeypatch.setattr(UserGroupDao, "aget_user_admin_group", AsyncMock(return_value=[]))
    monkeypatch.setattr(DepartmentService, "_manageable_group_options", AsyncMock(return_value=[]))
    # Exercise the real department checks with a non-super actor through the public permission port.
    relation = SimpleNamespace(check=AsyncMock(side_effect=lambda **kw: kw["resource"].resource_id in {"20", "30"}))
    monkeypatch.setattr(application, "get_permission_relation_api", AsyncMock(return_value=relation))
    monkeypatch.setattr(application, "is_tenant_admin", AsyncMock(return_value=False))
    return member_db


def actor():
    return SimpleNamespace(user_id=8, user_name="department-admin", tenant_id=2, user_role=[2])


@asynccontextmanager
async def organization_view(tenant_id=2):
    token = admitted_request_scope.set(SimpleNamespace(user_id=8, is_super=False, tenant_id=tenant_id, kind="tenant"))
    try:
        with tenant_execution_scope(tenant_id):
            async with organization_directory_scope():
                yield
    finally:
        admitted_request_scope.reset(token)


async def bindings(database):
    with bypass_tenant_filter():
        async with database.sessions() as session:
            return [
                row.model_dump()
                for row in (
                    await session.exec(select(UserRole).where(UserRole.user_id == 77).order_by(UserRole.id))
                ).all()
            ]


async def test_form_includes_the_same_existing_grants_as_the_list(existing_roles):
    """AC-01: an original Root grant is visible without becoming an assignment candidate."""
    async with organization_view():
        form = await DepartmentService.aget_member_edit_form("a-leaf", 77, actor())
        with directory_business_data_scope():
            displayed = await read_member_role_display({77}, tenant_id=2)
    granted = {role["id"]: role for role in form["assigned_roles"]}
    assert set(granted) == {row["id"] for row in displayed[77]["roles"]} == {2, 3, 4, 5, 7}
    assert granted[7] == {
        "id": 7,
        "role_name": "Root custom",
        "scope": "other_tenant",
        "department_scoped": False,
        "assignable": False,
        "revocable": True,
    }
    assert granted[2]["scope"] == "global" and granted[2]["assignable"]
    assert granted[3]["scope"] == "tenant" and granted[3]["department_scoped"]
    assert form["primary_department"]["role_ids"] == [2, 3]
    assert 7 not in {role["id"] for options in form["assignable_roles_catalog"].values() for role in options}


async def test_ordinary_save_preserves_the_original_binding_rows(existing_roles):
    """AC-02: submitting the unchanged assignable selection does not revoke unseen grants."""
    before = await bindings(existing_roles)
    async with organization_view():
        await DepartmentService.aapply_member_edit(
            "a-leaf", 77, DepartmentMemberEditApply(primary_role_ids=[2, 3]), actor()
        )
    assert await bindings(existing_roles) == before


@pytest.mark.parametrize("department", ["a-leaf", "a"])
async def test_revoke_only_removes_all_copies_and_preserves_unsubmitted_roles(existing_roles, department):
    """AC-03: primary and same-Home affiliate forms can explicitly revoke an original grant."""
    before = await bindings(existing_roles)
    async with organization_view():
        await DepartmentService.aapply_member_edit(
            department, 77, DepartmentMemberEditApply(revoke_role_ids=[7]), actor()
        )
        effective = await load_effective_roles(77)
    assert await bindings(existing_roles) == [row for row in before if row["role_id"] != 7]
    assert effective.role_ids == (2, 3, 4, 5)
    with bypass_tenant_filter():
        async with existing_roles.sessions() as session:
            event = (await session.exec(select(AuditLog).where(AuditLog.target_id == "77"))).one()
            assert event.tenant_id == 2 and event.operator_id == 8
            assert event.audit_metadata["removed"] == [7] and event.audit_metadata["added"] == []


@pytest.mark.parametrize("revoke_ids,selected", [([999], None), ([1], None), ([7, 999], None), ([2], [2])])
async def test_invalid_or_conflicting_revocations_fail_before_other_writes(
    existing_roles, monkeypatch, revoke_ids, selected
):
    """AC-04: forged revocations and contradictory grants cannot change groups or bindings."""
    from bisheng.user_group.domain.services.user_group_service import UserGroupService

    groups = AsyncMock()
    monkeypatch.setattr(UserGroupService, "areplace_user_memberships", groups)
    before = await bindings(existing_roles)
    async with organization_view():
        with pytest.raises(DepartmentInvalidRolesError):
            await DepartmentService.aapply_member_edit(
                "a-leaf",
                77,
                DepartmentMemberEditApply(
                    revoke_role_ids=revoke_ids, primary_role_ids=selected, group_ids=[], user_name="ShouldNotCommit"
                ),
                actor(),
            )
    assert await bindings(existing_roles) == before
    groups.assert_not_awaited()
    with bypass_tenant_filter():
        async with existing_roles.sessions() as session:
            assert (await session.get(User, 77)).user_name == "policy"


async def test_protected_admin_identity_cannot_be_edited_through_revocation(existing_roles):
    """AC-04: the new request field never bypasses the protected-identity check."""
    with bypass_tenant_filter():
        async with existing_roles.sessions() as session:
            session.add(UserRole(id=62, user_id=77, role_id=1, tenant_id=1))
            await session.commit()
    before = await bindings(existing_roles)
    async with organization_view():
        with pytest.raises(DepartmentPermissionDeniedError):
            await DepartmentService.aapply_member_edit(
                "a-leaf", 77, DepartmentMemberEditApply(revoke_role_ids=[7]), actor()
            )
    assert await bindings(existing_roles) == before


async def test_original_private_role_cannot_be_granted_again_after_revocation(existing_roles):
    """AC-04: exposing an original grant never expands the assignment catalog."""
    async with organization_view():
        await DepartmentService.aapply_member_edit(
            "a-leaf", 77, DepartmentMemberEditApply(revoke_role_ids=[7]), actor()
        )
        with pytest.raises(DepartmentInvalidRolesError):
            await DepartmentService.aapply_member_edit(
                "a-leaf", 77, DepartmentMemberEditApply(primary_role_ids=[7]), actor()
            )
        assert 7 not in (await load_effective_roles(77)).role_ids


async def test_affiliate_form_marks_grants_outside_its_visible_catalog(existing_roles):
    """AC-01: an assignable primary-department grant must still be shown in another edit context."""
    with bypass_tenant_filter():
        async with existing_roles.sessions() as session:
            session.add(Role(id=8, role_name="primary scoped", role_type="tenant", tenant_id=2, department_id=30))
            session.add(UserRole(id=63, user_id=77, role_id=8, tenant_id=2))
            await session.commit()
    async with organization_view():
        form = await DepartmentService.aget_member_edit_form("a", 77, actor())
    granted = {role["id"]: role for role in form["assigned_roles"]}
    assert granted[8]["assignable"] is False and granted[8]["revocable"] is True


async def test_affiliate_only_manager_cannot_revoke_roles_outside_their_scope(existing_roles, monkeypatch):
    """AC-04: read visibility of existing grants does not grant primary-department management."""
    from bisheng.permission import application

    with bypass_tenant_filter():
        async with existing_roles.sessions() as session:
            session.add(
                Department(id=35, dept_id="a-sibling", name="affiliate", tenant_id=1, parent_id=20, path="/10/20/35/")
            )
            session.add(UserDepartment(id=61, user_id=77, department_id=35, is_primary=0))
            await session.commit()
    monkeypatch.setattr(
        application,
        "get_permission_relation_api",
        AsyncMock(
            return_value=SimpleNamespace(check=AsyncMock(side_effect=lambda **kw: kw["resource"].resource_id == "35"))
        ),
    )
    before = await bindings(existing_roles)
    async with organization_view():
        form = await DepartmentService.aget_member_edit_form("a-sibling", 77, actor())
        granted = {role["id"]: role for role in form["assigned_roles"]}
        assert granted[7]["assignable"] is False and granted[7]["revocable"] is False
        assert granted[2]["revocable"] is True
        with pytest.raises(DepartmentPermissionDeniedError):
            await DepartmentService.aapply_member_edit(
                "a-sibling", 77, DepartmentMemberEditApply(revoke_role_ids=[7]), actor()
            )
        assert await bindings(existing_roles) == before
        await DepartmentService.aapply_member_edit(
            "a-sibling", 77, DepartmentMemberEditApply(revoke_role_ids=[2]), actor()
        )
    assert await bindings(existing_roles) == [row for row in before if row["role_id"] != 2]


async def test_foreign_affiliate_does_not_disclose_or_revoke_home_roles(existing_roles, monkeypatch):
    """AC-04: even an authorized manager of the foreign department cannot revoke Home grants."""
    from bisheng.permission import application

    # This actor manages B too; foreign-Home policy must still deny the mutation.
    monkeypatch.setattr(
        application,
        "get_permission_relation_api",
        AsyncMock(
            return_value=SimpleNamespace(check=AsyncMock(side_effect=lambda **query: query["relation"] == "admin"))
        ),
    )
    before = await bindings(existing_roles)
    async with organization_view(3):
        form = await DepartmentService.aget_member_edit_form("b", 77, actor())
        assert form["assigned_roles"] == [] and form["policy_editable"] is False
        with pytest.raises(DepartmentInvalidRolesError):
            await DepartmentService.aapply_member_edit("b", 77, DepartmentMemberEditApply(revoke_role_ids=[7]), actor())
    assert await bindings(existing_roles) == before


async def test_http_edit_requires_management_and_round_trips_revocation(existing_roles, monkeypatch):
    """AC-01/03/04: the existing HTTP contract preserves grants, then explicitly revokes them."""
    from bisheng.permission import application

    app = FastAPI()
    app.include_router(router, prefix="/departments")
    app.dependency_overrides[UserPayload.get_login_user] = actor
    endpoint = "/departments/a-leaf/members/77"
    async with organization_view():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            form = (await client.get(endpoint + "/edit-form")).json()
            assert form["status_code"] == 200 and 7 in {role["id"] for role in form["data"]["assigned_roles"]}
            before = await bindings(existing_roles)
            response = (await client.post(endpoint + "/apply-edit", json={"primary_role_ids": [2, 3]})).json()
            assert response["status_code"] == 200 and await bindings(existing_roles) == before
            # A normal user is denied by the real management check.
            monkeypatch.setattr(
                application,
                "get_permission_relation_api",
                AsyncMock(return_value=SimpleNamespace(check=AsyncMock(return_value=False))),
            )
            denied = (await client.post(endpoint + "/apply-edit", json={"revoke_role_ids": [7]})).json()
            assert denied["status_code"] == DepartmentPermissionDeniedError.Code
            assert await bindings(existing_roles) == before
            monkeypatch.setattr(
                application,
                "get_permission_relation_api",
                AsyncMock(
                    return_value=SimpleNamespace(
                        check=AsyncMock(side_effect=lambda **query: query["relation"] == "admin")
                    )
                ),
            )
            response = (await client.post(endpoint + "/apply-edit", json={"revoke_role_ids": [7]})).json()
            assert response["status_code"] == 200
            form = (await client.get(endpoint + "/edit-form")).json()
            assert form["status_code"] == 200 and 7 not in {role["id"] for role in form["data"]["assigned_roles"]}
