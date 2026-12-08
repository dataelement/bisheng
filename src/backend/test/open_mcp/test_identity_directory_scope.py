"""MCP directory reads follow business mounts and person-bound role policy."""

import importlib
from contextlib import contextmanager
from unittest.mock import AsyncMock

import pytest
from mcp import types

from bisheng.common.errcode.department import DepartmentPermissionDeniedError
from bisheng.common.errcode.mcp_face import McpIdentityNotFoundError
from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    get_current_tenant_id,
    tenant_execution_scope,
    visible_tenant_ids,
)
from bisheng.database.models.department import Department, UserDepartment
from bisheng.database.models.tenant import Tenant, UserTenant
from bisheng.database.models.user_role import UserRole
from bisheng.department.domain.repositories.directory_repository import DirectoryRepository
from bisheng.open_api.domain.context import OpenApiPrincipal
from bisheng.open_mcp.tools import execute_tool
from bisheng.user.domain.models.user import User
from test.fixtures.managed_tenant import managed_db as managed_db
from test.role.test_effective_roles import policy_db as policy_db


@pytest.fixture
async def directory(policy_db, monkeypatch):
    for module_name in (
        "bisheng.database.models.department",
        "bisheng.database.models.tenant",
        "bisheng.user.domain.models.user",
        "bisheng.user.domain.models.user_role",
        "bisheng.department.domain.repositories.directory_repository",
    ):
        monkeypatch.setattr(importlib.import_module(module_name), "get_async_db_session", policy_db.sessions)
    with bypass_tenant_filter():
        async with policy_db.sessions() as session:
            session.add_all(
                [
                    UserDepartment(id=10, user_id=78, department_id=10, is_primary=1),
                    UserDepartment(id=11, user_id=78, department_id=30, is_primary=0),
                    Tenant(id=4, tenant_code="nested", tenant_name="Nested", parent_tenant_id=2, root_dept_id=50),
                    Tenant(
                        id=5,
                        tenant_code="disabled",
                        tenant_name="Disabled",
                        parent_tenant_id=2,
                        root_dept_id=60,
                        status="disabled",
                    ),
                    Department(
                        id=50,
                        dept_id="nested",
                        name="Nested",
                        tenant_id=1,
                        parent_id=30,
                        path="/10/20/30/50/",
                        is_tenant_root=1,
                        mounted_tenant_id=4,
                    ),
                    Department(
                        id=51,
                        dept_id="nested-leaf",
                        name="Nested leaf",
                        tenant_id=1,
                        parent_id=50,
                        path="/10/20/30/50/51/",
                    ),
                    Department(
                        id=60,
                        dept_id="disabled-mount",
                        name="Disabled mount",
                        tenant_id=1,
                        parent_id=30,
                        path="/10/20/30/60/",
                        is_tenant_root=1,
                        mounted_tenant_id=5,
                    ),
                    Department(
                        id=61,
                        dept_id="disabled-leaf",
                        name="Disabled leaf",
                        tenant_id=1,
                        parent_id=60,
                        path="/10/20/30/60/61/",
                    ),
                    Department(
                        id=70,
                        dept_id="archived",
                        name="Archived",
                        tenant_id=1,
                        parent_id=20,
                        path="/10/20/70/",
                        status="archived",
                    ),
                    Department(
                        id=71,
                        dept_id="deleted",
                        name="Deleted",
                        tenant_id=1,
                        parent_id=20,
                        path="/10/20/71/",
                        is_deleted=1,
                    ),
                    User(user_id=79, user_name="Foreign", password="x"),
                    UserTenant(id=3, user_id=79, tenant_id=3, is_active=1),
                    UserDepartment(id=12, user_id=79, department_id=40, is_primary=1),
                ]
            )
            await session.commit()
    return policy_db


@contextmanager
def credential_tenant(tenant_id):
    with tenant_execution_scope(tenant_id):
        token = visible_tenant_ids.set(frozenset({1, tenant_id}))
        try:
            yield
        finally:
            visible_tenant_ids.reset(token)


def flatten(nodes):
    return [dept for node in nodes for dept in [node.dept_id, *flatten(node.children)]]


@pytest.mark.parametrize(
    "tenant_id,expected", [(1, ["root"]), (2, ["a", "a-leaf"]), (3, ["b"]), (4, ["nested", "nested-leaf"])]
)
async def test_tree_uses_the_mounted_business_directory_without_management_roles(directory, tenant_id, expected):
    with credential_tenant(tenant_id):
        tree = await execute_tool("bisheng_org_tree", {})
        assert flatten(tree.departments) == expected
        assert tree.departments[0].parent_id is None
        assert get_current_tenant_id() == tenant_id


@pytest.mark.parametrize(
    "dept_id",
    ["root", "b", "nested", "nested-leaf", "disabled-mount", "disabled-leaf", "archived", "deleted", "missing"],
)
async def test_foreign_nested_and_unavailable_departments_share_the_missing_response(directory, dept_id):
    with credential_tenant(2), pytest.raises(McpIdentityNotFoundError) as error:
        await execute_tool("bisheng_dept_members", {"dept_id": dept_id})
    assert error.value.code == 26306


async def test_members_can_be_looked_up_in_the_same_directory_without_foreign_home_roles(directory):
    with credential_tenant(2):
        first = await execute_tool("bisheng_dept_members", {"dept_id": "a-leaf", "page": 1, "size": 1})
        second = await execute_tool("bisheng_dept_members", {"dept_id": "a-leaf", "page": 2, "size": 1})
        assert first.total == second.total == 2
        assert {member.user_id for page in (first, second) for member in page.members} == {77, 78}
        for page in (first, second):
            for member in page.members:
                person = await execute_tool("bisheng_identity_get_user", {"target_user_id": member.user_id})
                assert person.user_name == member.user_name
                assert [dept.dept_id for dept in person.departments] == ["a-leaf"]
                if member.user_id == 78:
                    assert person.roles == []
        filtered = await execute_tool("bisheng_dept_members", {"dept_id": "a-leaf", "keyword": "empty"})
        assert filtered.total == 1 and filtered.members[0].user_id == 78


async def test_home_detail_retains_all_effective_roles_across_storage_and_definition_scopes(directory):
    with credential_tenant(2):
        person = await execute_tool("bisheng_identity_get_user", {"target_user_id": 77})
    assert person.roles == ["global", "A", "B", "global B scoped"]
    assert [dept.dept_id for dept in person.departments] == ["a-leaf"]
    assert set(person.model_dump()) == {"user_id", "user_name", "status", "departments", "roles"}


async def test_storage_owner_need_not_be_root_or_the_credential_tenant(directory):
    with bypass_tenant_filter():
        async with directory.sessions() as session:
            session.add_all(
                [
                    Tenant(id=9, tenant_code="storage", tenant_name="Storage", root_dept_id=90),
                    Tenant(id=10, tenant_code="business", tenant_name="Business", parent_tenant_id=9, root_dept_id=100),
                    Department(id=90, dept_id="storage-root", name="Storage root", tenant_id=9, path="/90/"),
                    Department(
                        id=100,
                        dept_id="business-root",
                        name="Business root",
                        tenant_id=9,
                        parent_id=90,
                        path="/90/100/",
                        is_tenant_root=1,
                        mounted_tenant_id=10,
                    ),
                    User(user_id=84, user_name="Mounted", password="x"),
                    UserTenant(id=4, user_id=84, tenant_id=10, is_active=1),
                    UserDepartment(id=13, user_id=84, department_id=100, is_primary=1),
                    UserRole(id=80, user_id=84, role_id=2, tenant_id=9),
                ]
            )
            await session.commit()
    with credential_tenant(10):
        tree = await execute_tool("bisheng_org_tree", {})
        members = await execute_tool("bisheng_dept_members", {"dept_id": "business-root"})
        person = await execute_tool("bisheng_identity_get_user", {"target_user_id": 84})
    assert flatten(tree.departments) == ["business-root"]
    assert members.members[0].user_id == person.user_id == 84
    assert person.departments[0].dept_id == "business-root" and person.roles == ["global"]
    with credential_tenant(9):
        assert flatten((await execute_tool("bisheng_org_tree", {})).departments) == ["storage-root"]


@pytest.mark.parametrize("user_id", [79, 99999])
async def test_unrelated_foreign_people_and_missing_people_share_the_missing_response(directory, user_id):
    with credential_tenant(2), pytest.raises(McpIdentityNotFoundError) as error:
        await execute_tool("bisheng_identity_get_user", {"target_user_id": user_id})
    assert error.value.code == 26306


async def test_root_cannot_point_read_a_child_person_without_a_root_affiliation(directory):
    with credential_tenant(1), pytest.raises(McpIdentityNotFoundError):
        await execute_tool("bisheng_identity_get_user", {"target_user_id": 77})


async def test_foreign_affiliate_never_resolves_or_returns_private_home_roles(directory, monkeypatch):
    from bisheng.department.domain.services import org_directory_service as module

    policy = AsyncMock(side_effect=AssertionError("Foreign Home policy must not be read"))
    monkeypatch.setattr(module, "load_effective_roles", policy, raising=False)
    with credential_tenant(3):
        person = await execute_tool("bisheng_identity_get_user", {"target_user_id": 77})
    assert [dept.dept_id for dept in person.departments] == ["b"] and person.roles == []
    policy.assert_not_awaited()


async def test_disabled_people_keep_identity_and_membership_without_effective_roles(directory):
    with bypass_tenant_filter():
        async with directory.sessions() as session:
            user = await session.get(User, 77)
            user.delete = 1
            await session.commit()
    with credential_tenant(2):
        person = await execute_tool("bisheng_identity_get_user", {"target_user_id": 77})
        members = await execute_tool("bisheng_dept_members", {"dept_id": "a-leaf"})
    assert person.status == "disabled" and person.roles == []
    assert [dept.dept_id for dept in person.departments] == ["a-leaf"]
    assert next(member.status for member in members.members if member.user_id == 77) == "disabled"


async def test_invalid_business_directory_does_not_fall_back_to_storage_root(directory):
    with credential_tenant(99), pytest.raises(DepartmentPermissionDeniedError):
        await execute_tool("bisheng_org_tree", {})
    with credential_tenant(5), pytest.raises(DepartmentPermissionDeniedError):
        await execute_tool("bisheng_org_tree", {})


async def test_active_department_id_filter_keeps_empty_selection_and_excludes_mounts(directory):
    assert await DirectoryRepository.active_departments(2, []) == []
    rows = await DirectoryRepository.active_departments(2, [10, 20, 30, 40, 50, 60, 70, 71])
    assert {row.id for row in rows} == {20, 30}


async def test_tool_dispatch_uses_fresh_credential_tenant_and_restores_ambient_context(directory, monkeypatch):
    from bisheng.open_mcp import server
    from bisheng.open_mcp.auth import current_mcp_scope

    principal = OpenApiPrincipal(
        credential_id=7,
        actor_kind="service_account",
        actor_id=31,
        actor_name="directory",
        tenant_id=2,
        resource_owner_user_id=77,
        scopes=frozenset({"identity:read"}),
        authorization_subject_type="service_account",
        authorization_subject_id=31,
        effective_user_id=None,
    )
    monkeypatch.setattr(server, "validate_bearer", AsyncMock(return_value=principal))
    monkeypatch.setattr(server.open_api_call_audit_service, "enqueue", lambda _record: None)
    scope_token = current_mcp_scope.set(
        {"type": "http", "headers": [(b"authorization", b"Bearer fixture-only"), (b"x-management-tenant", b"3")]}
    )
    try:
        with credential_tenant(1):
            runtime = server.create_open_mcp_runtime()
            result = await runtime.manager.app.request_handlers[types.CallToolRequest](
                types.CallToolRequest(params=types.CallToolRequestParams(name="bisheng_org_tree", arguments={}))
            )
            assert not result.root.isError
            assert get_current_tenant_id() == 1
            assert result.root.structuredContent["departments"][0]["dept_id"] == "a"
    finally:
        current_mcp_scope.reset(scope_token)
