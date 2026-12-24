"""F009 AC-01, AC-02, AC-03: definition and menu writes retain owner scope."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlmodel import select

from bisheng.common.errcode.role import (
    QuotaConfigInvalidError,
    RoleNameDuplicateError,
    RoleNotFoundError,
    RolePermissionDeniedError,
)
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.database.models.department import DepartmentDao
from bisheng.database.models.role import Role
from bisheng.database.models.role_access import AccessType, RoleAccess
from bisheng.role.domain.schemas.role_schema import RoleCreateRequest, RoleUpdateRequest
from bisheng.role.domain.services.role_service import RoleService
from test.fixtures.managed_tenant import managed_db as managed_db
from test.fixtures.managed_tenant import management_scope
from test.role.test_effective_roles import policy_db as policy_db


async def test_child_tenant_admin_with_department_manages_only_home_roles(policy_db, monkeypatch):
    """Both child tenants' directories are stored in Root, but the role and its menu belong to A."""
    from bisheng.database.models import role as role_module
    from bisheng.role.domain.repositories import role_definition_repository
    from bisheng.role.domain.services import role_service

    for module in (role_module, role_definition_repository, role_service):
        monkeypatch.setattr(module, "get_async_db_session", policy_db.sessions)
    actor = SimpleNamespace(user_id=77, tenant_id=2, is_global_super=False, is_admin=lambda: False)
    tenant_admin = AsyncMock(return_value=True)
    monkeypatch.setattr("bisheng.permission.application.is_tenant_admin", tenant_admin)
    departments = AsyncMock(return_value=[SimpleNamespace(id=20, path="/10/20/")])
    monkeypatch.setattr(DepartmentDao, "aget_user_admin_departments", departments)

    with management_scope(home=2, target=2):
        created = await RoleService.create_role_with_menu(
            RoleCreateRequest(role_name="scoped", department_id=20, menu_ids=["build"]), actor
        )
        tenant_admin.assert_awaited_once_with(77, 2)
        departments.assert_not_awaited()
        assert (created.tenant_id, created.department_id) == (2, 20)
        unscoped = await RoleService.create_role(RoleCreateRequest(role_name="unscoped"), actor)
        assert (unscoped.tenant_id, unscoped.department_id) == (2, None)
        await RoleService.update_role(3, RoleUpdateRequest(department_id=30), actor)

        for foreign_department in (10, 40):
            with pytest.raises(QuotaConfigInvalidError):
                await RoleService.create_role_with_menu(
                    RoleCreateRequest(role_name="foreign", department_id=foreign_department, menu_ids=["build"]), actor
                )
        with pytest.raises(RolePermissionDeniedError):
            await RoleService.create_role(RoleCreateRequest(role_name="shared", role_type="global"), actor)
        with pytest.raises(RolePermissionDeniedError):
            await RoleService.update_menu(2, ["build"], actor)
        with pytest.raises(RoleNotFoundError):
            await RoleService.update_role(4, RoleUpdateRequest(remark="forbidden"), actor)
        with pytest.raises(RoleNotFoundError):
            await RoleService.get_menu(4, actor)

    # A non-platform actor cannot combine A's admin identity with B's management view.
    with management_scope(home=2, target=3):
        with pytest.raises(RolePermissionDeniedError):
            await RoleService.get_menu(4, actor)
        with pytest.raises(RolePermissionDeniedError):
            await RoleService.create_role(RoleCreateRequest(role_name="wrong-view"), actor)

    with bypass_tenant_filter(), policy_db.sync_sessions() as session:
        menus = session.exec(select(RoleAccess).where(RoleAccess.role_id == created.id)).all()
        assert [(row.tenant_id, row.third_id) for row in menus] == [(2, "build")]
        assert session.get(Role, 3).department_id == 30
        assert session.get(Role, 4).remark is None
        assert not session.exec(select(Role).where(Role.role_name.in_(["foreign", "shared", "wrong-view"]))).all()


@pytest.fixture
async def role_db(managed_db, monkeypatch):
    import bisheng.database.models.role as role_module
    import bisheng.role.domain.services.role_service as service_module

    await managed_db.create(Role, RoleAccess)
    for module in (role_module, service_module):
        monkeypatch.setattr(module, "get_async_db_session", managed_db.sessions)
    # A repository added by the implementation must also use the same real DB.
    try:
        import bisheng.role.domain.repositories.role_definition_repository as repository
    except ModuleNotFoundError as exc:
        if exc.name != "bisheng.role.domain.repositories" and not exc.name.endswith("role_definition_repository"):
            raise
    else:
        monkeypatch.setattr(repository, "get_async_db_session", managed_db.sessions)
    with bypass_tenant_filter():
        async with managed_db.sessions() as session:
            session.add_all(
                [
                    Role(id=20, role_name="global", role_type="global", tenant_id=1),
                    Role(id=21, role_name="taken", role_type="global", tenant_id=1),
                    Role(id=22, role_name="child", role_type="tenant", tenant_id=2),
                    RoleAccess(id=1, role_id=20, type=AccessType.WEB_MENU.value, third_id="build", tenant_id=1),
                ]
            )
            await session.commit()
    monkeypatch.setattr(RoleService, "_check_role_permission", AsyncMock())
    monkeypatch.setattr(RoleService, "_ensure_role_mutation_access", AsyncMock())
    return managed_db


@pytest.mark.parametrize("operation", ["update_role", "update_role_with_menu", "update_menu"])
async def test_global_update_keeps_definition_and_menu_owner(role_db, operation):
    """AC-02: all save paths work when H=Root, M=Child and O=Root."""
    actor = SimpleNamespace(user_id=7, user_name="admin", tenant_id=1, is_admin=lambda: True)
    with management_scope():
        if operation == "update_menu":
            await RoleService.update_menu(20, ["tool", "tool"], actor)
        else:
            await getattr(RoleService, operation)(20, RoleUpdateRequest(remark="saved", menu_ids=["tool"]), actor)
    with bypass_tenant_filter():
        async with role_db.sessions() as session:
            role = (await session.exec(select(Role).where(Role.id == 20))).one()
            menus = (await session.exec(select(RoleAccess).where(RoleAccess.role_id == 20))).all()
            assert role.tenant_id == 1
            if operation != "update_menu":
                assert role.remark == "saved"
            assert all(row.tenant_id == 1 for row in menus)
            assert {row.third_id for row in menus} == ({"build"} if operation == "update_role" else {"tool"})


async def test_duplicate_name_is_checked_in_definition_owner(role_db):
    """AC-03: owner-scope duplicate cannot disappear behind M."""
    actor = SimpleNamespace(user_id=7, tenant_id=2, is_admin=lambda: True)
    with management_scope(home=2, target=2), pytest.raises(RoleNameDuplicateError):
        await RoleService.update_role_with_menu(20, RoleUpdateRequest(role_name="taken", menu_ids=[]), actor)
    with bypass_tenant_filter():
        async with role_db.sessions() as session:
            role = (await session.exec(select(Role).where(Role.id == 20))).one()
            assert role.role_name == "global"
            assert (await session.exec(select(RoleAccess).where(RoleAccess.role_id == 20))).one().third_id == "build"


async def test_tenant_admin_cannot_update_global_definition(role_db):
    """AC-02: visibility of a global definition does not grant mutation."""
    actor = SimpleNamespace(user_id=8, tenant_id=2, is_admin=lambda: False)
    with management_scope(home=2), pytest.raises(RolePermissionDeniedError):
        await RoleService.update_menu(20, [], actor)


async def test_global_menu_read_uses_definition_owner(role_db, monkeypatch):
    """AC-02: the menu read after a save cannot hide Root associations."""
    monkeypatch.setattr(RoleService, "_ensure_role_scope_access", AsyncMock())
    actor = SimpleNamespace(user_id=7, tenant_id=1, is_admin=lambda: True)
    with management_scope():
        assert await RoleService.get_menu(20, actor) == ["build"]


async def test_skill_upload_defaults_per_role_and_survives_menu_replacement(role_db, monkeypatch):
    from bisheng.role.domain.repositories import effective_role_repository as repo

    monkeypatch.setattr(repo, "get_async_db_session", role_db.sessions)
    monkeypatch.setattr(repo, "get_sync_db_session", role_db.sync_sessions)
    monkeypatch.setattr(RoleService, "_ensure_role_scope_access", AsyncMock())
    actor = SimpleNamespace(user_id=7, user_name="admin", tenant_id=1, is_admin=lambda: True)
    upload = "upload_personal_skill"
    parents = ["workstation", "home"]
    roles = [SimpleNamespace(id=20), SimpleNamespace(id=21)]
    with bypass_tenant_filter(), role_db.sync_sessions() as session:
        for role_id, keys in [(20, parents), (21, ["frontend", "home"]), (22, parents)]:
            session.add_all(
                [
                    RoleAccess(role_id=role_id, type=99, third_id=key, tenant_id=2 if role_id == 22 else 1)
                    for key in keys
                ]
            )
        session.commit()
    with management_scope():
        assert set(await RoleService.get_menu(20, actor)) == {"build", *parents, upload}
        await RoleService.update_role_with_menu(20, RoleUpdateRequest(menu_ids=parents), actor)
        await RoleService.update_role_with_menu(20, RoleUpdateRequest(remark="keep"), actor)
        assert set(await RoleService.get_menu(20, actor)) == set(parents)
        assert await repo.EffectiveRoleRepository.menu(roles[:1]) == set(parents)
        assert repo.EffectiveRoleRepository.menu_sync(roles) == {*parents, "frontend", upload}
        await RoleService.update_menu(21, ["home", upload], actor)
        assert await repo.EffectiveRoleRepository.menu(roles) == set(parents)
        assert upload not in await RoleService.get_menu(21, actor)
        await RoleService.update_menu(20, [*parents, upload], actor)
        assert await repo.EffectiveRoleRepository.menu(roles) == {*parents, upload}


async def test_absent_menu_is_preserved_and_explicit_empty_clears(role_db):
    """AC-02: absence and an explicit empty set have different meanings."""
    actor = SimpleNamespace(user_id=7, tenant_id=1, is_admin=lambda: True)
    with management_scope():
        await RoleService.update_role_with_menu(20, RoleUpdateRequest(remark="keep"), actor)
    with bypass_tenant_filter():
        async with role_db.sessions() as session:
            assert (await session.exec(select(RoleAccess).where(RoleAccess.role_id == 20))).one().third_id == "build"
    with management_scope():
        await RoleService.update_role_with_menu(20, RoleUpdateRequest(menu_ids=[]), actor)
    with bypass_tenant_filter():
        async with role_db.sessions() as session:
            assert (await session.exec(select(RoleAccess).where(RoleAccess.role_id == 20))).all() == []


@pytest.mark.parametrize(("kind", "owner"), [("tenant", 2), ("global", 1)])
async def test_create_definition_and_menu_in_exact_owner_without_touching_history(role_db, monkeypatch, kind, owner):
    """AC-44: use real SQL and tenant hooks; legacy rows retain their owners."""
    monkeypatch.setattr(RoleService, "_ensure_create_scope", AsyncMock())
    actor = SimpleNamespace(user_id=7, tenant_id=1, is_admin=lambda: True)
    with management_scope(home=1, target=2):
        created = await RoleService.create_role_with_menu(
            RoleCreateRequest(role_name="new-" + kind, role_type=kind, menu_ids=["build"]), actor
        )
    with bypass_tenant_filter():
        async with role_db.sessions() as session:
            rows = (await session.exec(select(Role).order_by(Role.id))).all()
            menus = (await session.exec(select(RoleAccess).where(RoleAccess.role_id == created.id))).all()
    assert (created.role_type, created.tenant_id, actor.tenant_id) == (kind, owner, 1)
    assert [(row.id, row.tenant_id, row.role_type) for row in rows[:3]] == [
        (20, 1, "global"),
        (21, 1, "global"),
        (22, 2, "tenant"),
    ]
    assert [(row.tenant_id, row.third_id) for row in menus] == [(owner, "build")]


async def test_legacy_shared_definition_outside_root_keeps_menu_owner(role_db):
    """AC-02/44: the new-Root convention never migrates old shared definitions."""
    with bypass_tenant_filter():
        async with role_db.sessions() as session:
            session.add(Role(id=24, role_name="legacy-shared", role_type="global", tenant_id=3))
            session.add(RoleAccess(role_id=24, tenant_id=3, type=AccessType.WEB_MENU.value, third_id="build"))
            await session.commit()
    actor = SimpleNamespace(user_id=7, user_name="admin", tenant_id=1, is_admin=lambda: True)
    with management_scope(home=1, target=2):
        await RoleService.update_menu(24, ["knowledge"], actor)
    with bypass_tenant_filter():
        async with role_db.sessions() as session:
            role = (await session.exec(select(Role).where(Role.id == 24))).one()
            menu = (await session.exec(select(RoleAccess).where(RoleAccess.role_id == 24))).one()
    assert role.tenant_id == menu.tenant_id == 3
    assert menu.third_id == "knowledge"
