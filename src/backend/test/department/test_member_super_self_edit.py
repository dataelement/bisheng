"""The member editor admits self edits and preserves administrator identity."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from sqlmodel import select

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.core.context.tenant import bypass_tenant_filter, tenant_execution_scope
from bisheng.database.models.audit_log import AuditLog
from bisheng.database.models.department import Department
from bisheng.database.models.user_group import UserGroupDao
from bisheng.database.models.user_role import UserRole
from bisheng.department.api.endpoints.department_member import router
from bisheng.department.domain.services.department_service import DepartmentService
from bisheng.user.domain.models.user import User
from test.department.test_managed_tenant_members import member_db as member_db
from test.fixtures.managed_tenant import managed_db as managed_db
from test.role.test_effective_roles import policy_db as policy_db


@pytest.fixture
async def member_editor(member_db, monkeypatch):
    from bisheng.core.cache import redis_manager
    from bisheng.permission import application
    from bisheng.user_group.domain.services.user_group_service import UserGroupService

    await member_db.create(AuditLog)
    with bypass_tenant_filter():
        async with member_db.sessions() as session:
            session.add(UserRole(id=100, user_id=77, role_id=1, tenant_id=1))
            await session.commit()
    monkeypatch.setattr(UserGroupDao, "aget_user_group", AsyncMock(return_value=[]))
    monkeypatch.setattr(UserGroupDao, "aget_user_admin_group", AsyncMock(return_value=[]))
    monkeypatch.setattr(DepartmentService, "_manageable_group_options", AsyncMock(return_value=[]))
    groups = AsyncMock()
    monkeypatch.setattr(UserGroupService, "areplace_user_memberships", groups)
    qualification = SimpleNamespace(super_relation=False, failure=None, manages_department=True)

    async def check(**query):
        if query["relation"] == "super_admin":
            if qualification.failure:
                raise qualification.failure
            return qualification.super_relation
        return qualification.manages_department and query["resource"].resource_id in {"20", "30"}

    monkeypatch.setattr(
        application,
        "get_permission_relation_api",
        AsyncMock(return_value=SimpleNamespace(check=AsyncMock(side_effect=check))),
    )
    monkeypatch.setattr(application, "is_tenant_admin", AsyncMock(return_value=False))
    monkeypatch.setattr(
        redis_manager, "get_redis_client", AsyncMock(return_value=SimpleNamespace(aget=AsyncMock(), aset=AsyncMock()))
    )
    actor = SimpleNamespace(user_id=77, user_name="policy", tenant_id=2, user_role=[1], is_global_super=True)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/departments")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: actor
    return SimpleNamespace(db=member_db, app=app, actor=actor, qualification=qualification, groups=groups)


async def request(case, method, body=None):
    with tenant_execution_scope(1):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=case.app), base_url="http://test") as client:
            suffix = "edit-form" if method == "GET" else "apply-edit"
            response = await client.request(method, f"/api/v1/departments/a-leaf/members/77/{suffix}", json=body)
    assert response.status_code == 200
    return response.json()


async def role_rows(case):
    with bypass_tenant_filter():
        async with case.db.sessions() as session:
            rows = (await session.exec(select(UserRole).where(UserRole.user_id == 77).order_by(UserRole.id))).all()
            return [row.model_dump() for row in rows]


async def drop_legacy_identity(case):
    with bypass_tenant_filter():
        async with case.db.sessions() as session:
            await session.delete((await session.exec(select(UserRole).where(UserRole.id == 100))).one())
            await session.commit()
    case.qualification.super_relation = True


@pytest.mark.parametrize("relation_only", [False, True])
async def test_super_can_load_self_and_change_ordinary_roles_without_changing_identity(member_editor, relation_only):
    case = member_editor
    if relation_only:
        await drop_legacy_identity(case)
    before = await role_rows(case)
    form = await request(case, "GET")
    assert form["status_code"] == 200 and form["data"]["user"]["user_id"] == 77
    assert 1 not in {role["id"] for role in form["data"]["assigned_roles"]}
    assert all(
        1 not in {role["id"] for role in options} for options in form["data"]["assignable_roles_catalog"].values()
    )
    saved = await request(case, "POST", {"primary_role_ids": [3], "group_ids": []})
    assert saved["status_code"] == 200
    after = await role_rows(case)
    assert {row["role_id"] for row in after} == ({3, 4, 5} if relation_only else {1, 3, 4, 5})
    assert [row for row in after if row["role_id"] == 1] == [row for row in before if row["role_id"] == 1]
    assert case.qualification.super_relation is relation_only
    case.groups.assert_awaited_once_with(77, [], case.actor)


@pytest.mark.parametrize("operator_is_super", [False, True])
@pytest.mark.parametrize("relation_only", [False, True])
async def test_other_super_is_rejected_by_both_routes_before_writes(member_editor, operator_is_super, relation_only):
    case = member_editor
    if relation_only:
        await drop_legacy_identity(case)
    case.actor.user_id = 8
    case.actor.is_global_super = operator_is_super
    case.actor.user_role = [1] if operator_is_super else [2]
    before = await role_rows(case)
    assert (await request(case, "GET"))["status_code"] == 21009
    assert (await request(case, "POST", {"user_name": "DoNotRename", "group_ids": [], "primary_role_ids": [3]}))[
        "status_code"
    ] == 21009
    assert await role_rows(case) == before
    case.groups.assert_not_awaited()
    with bypass_tenant_filter():
        async with case.db.sessions() as session:
            assert (await session.get(User, 77)).user_name == "policy"


@pytest.mark.parametrize("payload", [{"primary_role_ids": [1]}, {"revoke_role_ids": [1]}])
async def test_self_edit_cannot_assign_or_revoke_super_identity(member_editor, payload):
    before = await role_rows(member_editor)
    assert (await request(member_editor, "POST", {**payload, "group_ids": []}))["status_code"] == 21011
    assert await role_rows(member_editor) == before
    member_editor.groups.assert_not_awaited()


@pytest.mark.parametrize("archived", [False, True])
async def test_self_does_not_bypass_disabled_or_archived_checks(member_editor, archived):
    with bypass_tenant_filter():
        async with member_editor.db.sessions() as session:
            row = await session.get(Department, 30) if archived else await session.get(User, 77)
            if archived:
                row.status = "archived"
            else:
                row.delete = 1
            await session.commit()
    expected = 21017 if archived else 21008
    assert (await request(member_editor, "GET"))["status_code"] == expected
    assert (await request(member_editor, "POST", {"group_ids": []}))["status_code"] == expected
    member_editor.groups.assert_not_awaited()


async def test_unavailable_target_qualification_rejects_before_writes(member_editor):
    await drop_legacy_identity(member_editor)
    member_editor.actor.user_id = 8
    member_editor.qualification.failure = RuntimeError("qualification unavailable")
    for method in ("GET", "POST"):
        response = await request(member_editor, method, {"group_ids": []} if method == "POST" else None)
        assert response["status_code"] == 19705
    member_editor.groups.assert_not_awaited()


async def test_ordinary_self_does_not_bypass_department_authorization(member_editor):
    await drop_legacy_identity(member_editor)
    member_editor.qualification.super_relation = False
    member_editor.qualification.manages_department = False
    member_editor.actor.user_role = [2]
    member_editor.actor.is_global_super = False
    assert (await request(member_editor, "GET"))["status_code"] == 21009
    assert (await request(member_editor, "POST", {"group_ids": []}))["status_code"] == 21009
    member_editor.groups.assert_not_awaited()
