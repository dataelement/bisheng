"""Deleting an empty Child must not invalidate another user's model catalog."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import MetaData, event, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import Session, create_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
from bisheng.database.models import tenant as tenant_models
from bisheng.database.models.department import Department, UserDepartment
from bisheng.database.models.group import Group
from bisheng.database.models.role import Role
from bisheng.database.models.tenant import Tenant, TenantDao, UserTenant
from bisheng.database.models.user_group import UserGroup
from bisheng.database.models.user_role import UserRole
from bisheng.dsh.domain.models.unified_policy import ModelVisibility
from bisheng.dsh.domain.repositories.unified_policy import UnifiedPolicyRepository
from bisheng.tenant.domain.services import tenant_service
from bisheng.user.domain.models.user import User


@pytest.fixture
async def deletion_store(tmp_path, monkeypatch):
    path = tmp_path / "tenant-delete.db"
    sync_engine = create_engine(f"sqlite:///{path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    metadata = MetaData()
    for model in (
        Tenant,
        UserTenant,
        Department,
        UserDepartment,
        User,
        Role,
        UserRole,
        Group,
        UserGroup,
        ModelVisibility,
    ):
        table = model.__table__.to_metadata(metadata)
        for column in table.primary_key:
            column.autoincrement = False
    metadata.create_all(sync_engine)

    @asynccontextmanager
    async def sessions():
        async with AsyncSession(async_engine, expire_on_commit=False) as session:
            yield session

    monkeypatch.setattr(tenant_models, "get_async_db_session", sessions)
    monkeypatch.setattr(tenant_service.UserDepartmentDao, "acount_users_by_tenant_subtree", AsyncMock(return_value=0))
    monkeypatch.setattr(tenant_service, "get_redis_client", AsyncMock(return_value=AsyncMock()))
    monkeypatch.setattr(tenant_service.TenantService, "_apply_tenant_permissions", AsyncMock())
    audit = AsyncMock()
    monkeypatch.setattr(tenant_service.AuditLogDao, "ainsert_v2", audit)
    with tenant_execution_scope(1):
        with Session(sync_engine) as session, session.begin():
            session.add_all(
                [
                    Tenant(id=1, tenant_code="root", tenant_name="Root", root_dept_id=1),
                    Tenant(id=2, tenant_code="deleted", tenant_name="Deleted", root_dept_id=10, parent_tenant_id=1),
                    Tenant(id=3, tenant_code="other", tenant_name="Other", root_dept_id=20, parent_tenant_id=1),
                    Department(id=1, dept_id="root", name="Root", tenant_id=1, path="/1/"),
                    Department(
                        id=10,
                        dept_id="mounted",
                        name="Mounted",
                        tenant_id=1,
                        parent_id=1,
                        path="/1/10/",
                        is_tenant_root=1,
                        mounted_tenant_id=2,
                    ),
                    Department(
                        id=11, dept_id="descendant", name="Descendant", tenant_id=1, parent_id=10, path="/1/10/11/"
                    ),
                    Department(
                        id=20,
                        dept_id="other",
                        name="Other",
                        tenant_id=1,
                        parent_id=1,
                        path="/1/20/",
                        is_tenant_root=1,
                        mounted_tenant_id=3,
                    ),
                    User(user_id=7, user_name="ordinary", password="unused"),
                    UserTenant(id=1, user_id=7, tenant_id=1, is_active=1),
                    UserTenant(id=2, user_id=7, tenant_id=2, is_active=None),
                    UserTenant(id=3, user_id=8, tenant_id=3, is_active=1),
                    UserDepartment(id=1, user_id=7, department_id=1, is_primary=1),
                    ModelVisibility(
                        id=1,
                        tenant_id=1,
                        model_id=7,
                        everyone=False,
                        subjects=[{"kind": "USER", "id": 7}],
                        updated_by=1,
                    ),
                    ModelVisibility(
                        id=2,
                        tenant_id=1,
                        model_id=8,
                        everyone=False,
                        subjects=[{"kind": "USER", "id": 8}],
                        updated_by=1,
                    ),
                ]
            )
        yield SimpleNamespace(sync=sync_engine, async_engine=async_engine, audit=audit)
    await async_engine.dispose()
    sync_engine.dispose()


async def delete_child():
    await tenant_service.TenantService.adelete_tenant(2, SimpleNamespace(user_id=99, user_name="operator", tenant_id=1))


def assert_catalog_and_other_tenant_intact(store):
    with Session(store.sync) as session:
        # The account is an ordinary user with no AdminRole fallback. A private
        # model still stays hidden after the unrelated Child is deleted.
        assert UnifiedPolicyRepository(session).visible_model_ids(7, [7, 8]) == {7}
        assert session.get(Tenant, 3) is not None
        other = session.get(Department, 20)
        assert (other.is_tenant_root, other.mounted_tenant_id, other.tenant_id) == (1, 3, 1)
        assert session.get(UserTenant, 1).tenant_id == 1
        assert session.get(UserTenant, 3).tenant_id == 3
        descendant = session.get(Department, 11)
        assert (descendant.parent_id, descendant.path, descendant.tenant_id) == (10, "/1/10/11/", 1)


async def test_delete_clears_root_stored_mount_and_preserves_workbench_catalog(deletion_store):
    with tenant_execution_scope(3):
        await delete_child()
        assert get_current_tenant_id() == 3
    with Session(deletion_store.sync) as session:
        assert session.get(Tenant, 2) is None
        assert session.get(UserTenant, 2) is None
        department = session.get(Department, 10)
        assert (department.is_tenant_root, department.mounted_tenant_id) == (0, None)
        assert (department.name, department.parent_id, department.path, department.tenant_id) == (
            "Mounted",
            1,
            "/1/10/",
            1,
        )
    assert_catalog_and_other_tenant_intact(deletion_store)
    deletion_store.audit.assert_awaited_once()
    assert deletion_store.audit.await_args.kwargs["action"] == "tenant.delete"
    await TenantDao.adelete_tenant(2)
    assert_catalog_and_other_tenant_intact(deletion_store)


@pytest.mark.parametrize("failed_write", ["update department", "delete from user_tenant", "delete from tenant"])
async def test_cleanup_failure_rolls_back_the_entire_delete(deletion_store, failed_write):
    def fail_write(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lower().startswith(failed_write):
            raise RuntimeError("injected write failure")

    event.listen(deletion_store.async_engine.sync_engine, "before_cursor_execute", fail_write)
    try:
        with pytest.raises(RuntimeError, match="injected write failure"):
            await delete_child()
    finally:
        event.remove(deletion_store.async_engine.sync_engine, "before_cursor_execute", fail_write)
    with Session(deletion_store.sync) as session:
        assert session.get(Tenant, 2) is not None
        assert session.get(UserTenant, 2) is not None
        department = session.get(Department, 10)
        assert (department.is_tenant_root, department.mounted_tenant_id) == (1, 2)
    deletion_store.audit.assert_not_awaited()
    assert_catalog_and_other_tenant_intact(deletion_store)


async def test_delete_archived_tenant_preserves_a_new_mount_at_its_former_department(deletion_store):
    with Session(deletion_store.sync) as session, session.begin():
        session.get(Tenant, 2).status = "archived"
        session.add(Tenant(id=4, tenant_code="remounted", tenant_name="Remounted", root_dept_id=10, parent_tenant_id=1))
        session.execute(update(Department).where(Department.id == 10).values(mounted_tenant_id=4))
    await delete_child()
    with Session(deletion_store.sync) as session:
        assert session.get(Tenant, 2) is None
        assert session.get(Tenant, 4) is not None
        department = session.get(Department, 10)
        assert (department.is_tenant_root, department.mounted_tenant_id) == (1, 4)
    assert_catalog_and_other_tenant_intact(deletion_store)
