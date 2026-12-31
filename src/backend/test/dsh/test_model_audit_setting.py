"""覆盖 AC: AC-18, AC-22, AC-29, AC-31."""

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import CheckConstraint
from sqlmodel import select

from bisheng.common.errcode.dsh import DshOperationConflictError
from bisheng.common.errcode.permission import PermissionDeniedError
from bisheng.dsh.domain.models.model_audit_setting import DshModelAuditSetting
from bisheng.dsh.domain.repositories.model_audit_setting import DshModelAuditSettingRepository
from bisheng.dsh.domain.schemas.model_audit import AuditModeCommand
from bisheng.dsh.domain.services.model_audit_setting import DshModelAuditSettingService
from test.dsh.model_audit_fixtures import AUDIT_MODELS, audit_database, audit_session


def test_tables_have_tenant_and_lifecycle_without_plaintext():
    for model in AUDIT_MODELS:
        columns = model.__table__.c
        assert {"tenant_id", "create_time", "update_time"} <= set(columns.keys())
        assert columns.tenant_id.index
        assert not {"messages", "input_body", "output_body", "prompt", "response"} & set(columns.keys())
    assert any(isinstance(c, CheckConstraint) for c in DshModelAuditSetting.__table__.constraints)


def test_mode_and_change_history_rollback_together():
    from bisheng.dsh.domain.models.model_audit_setting import DshModelAuditSettingChange

    with audit_database() as engine:
        with audit_session(engine) as session:
            DshModelAuditSettingRepository(session).change(
                AuditModeCommand(operation_id="rollback", expected_version=0, mode="CONTENT"),
                actor_user_id=20,
                content_available=True,
            )
            session.rollback()
        with audit_session(engine) as session:
            assert DshModelAuditSettingRepository(session).read().mode == "OFF"
            assert list(session.exec(select(DshModelAuditSettingChange))) == []


def test_off_default_atomic_changes_idempotency_and_tenant_isolation():
    with audit_database() as engine:
        with audit_session(engine) as session:
            repo = DshModelAuditSettingRepository(session)
            assert repo.read().mode == "OFF"
            cmd = AuditModeCommand(operation_id="operation-1", expected_version=0, mode="CONTENT")
            changed = repo.change(cmd, actor_user_id=20, content_available=True)
            session.commit()
            assert changed.version == 1 and changed.mode == "CONTENT"
            assert repo.change(cmd, actor_user_id=20) == changed
            with pytest.raises(DshOperationConflictError):
                repo.change(cmd.model_copy(update={"mode": "OFF"}), actor_user_id=20)
            with pytest.raises(DshOperationConflictError):
                repo.change(cmd.model_copy(update={"operation_id": "operation-2"}), actor_user_id=20)
        with audit_session(engine, 3) as session:
            assert DshModelAuditSettingRepository(session).read().mode == "OFF"
            assert list(session.exec(select(DshModelAuditSetting))) == []


async def test_failed_and_timed_out_mode_reads_are_off_without_stale_cache():
    async def fail(user_id):
        raise OSError("synthetic unavailable")

    service = DshModelAuditSettingService(fail, timeout_seconds=0.01)
    assert (await service.read_effective(20)).mode == "OFF"
    assert (await service.read_effective(20)).read_failed

    async def wait(user_id):
        await asyncio.sleep(1)

    service = DshModelAuditSettingService(wait, timeout_seconds=0.01)
    assert (await service.read_effective(20)).mode == "OFF"


async def test_returned_mode_snapshot_is_independent_of_later_changes():
    from bisheng.dsh.domain.schemas.model_audit import AuditModeSnapshot

    current = ["CONTENT"]

    async def read(user_id):
        return AuditModeSnapshot(mode=current[0])

    service = DshModelAuditSettingService(read, timeout_seconds=0.01)
    first = await service.read_effective(20)
    current[0] = "OFF"
    assert first.mode == "CONTENT"
    assert (await service.read_effective(20)).mode == "OFF"


@pytest.mark.parametrize("tenant_id", [1, 2])
async def test_audit_writes_require_super_in_selected_tenant(monkeypatch, tenant_id):
    from fastapi import HTTPException

    from bisheng.admin.application.request_admission import AdmittedRequest, bind_admitted_scope
    from bisheng.common.request_scope import RequestScope
    from bisheng.database.models.tenant import UserTenantDao
    from bisheng.dsh.admin_runtime import authorize_admin
    from bisheng.permission import application
    from bisheng.user.domain.models.user import UserDao
    from bisheng.user.domain.models.user_role import UserRoleDao

    permissions = SimpleNamespace(check=AsyncMock(return_value=True))
    monkeypatch.setattr(application, "get_permission_relation_api", AsyncMock(return_value=permissions))
    monkeypatch.setattr(application, "is_tenant_admin", AsyncMock(return_value=True))
    monkeypatch.setattr(UserDao, "aget_user", AsyncMock(return_value=SimpleNamespace(delete=0)))
    monkeypatch.setattr(UserTenantDao, "aget_active_user_tenant", AsyncMock(return_value=SimpleNamespace(tenant_id=1)))
    monkeypatch.setattr(UserRoleDao, "aget_user_roles", AsyncMock(return_value=[]))

    with audit_database() as engine:

        @contextmanager
        def repositories():
            from sqlmodel import Session

            with Session(engine, expire_on_commit=False) as session:
                yield DshModelAuditSettingRepository(session)
                session.commit()

        service = DshModelAuditSettingService(
            None, timeout_seconds=0.01, authorize_admin=authorize_admin, repository_scope=repositories
        )
        command = AuditModeCommand(operation_id="super-operation", expected_version=0, mode="METADATA")
        with bind_admitted_scope(AdmittedRequest(1, 1, tenant_id, RequestScope.TENANT, True)):
            with pytest.raises(HTTPException) as denied:
                await service.change_admin(1, 3, command)
            assert denied.value.status_code == 403
            saved = await service.change_admin(1, tenant_id, command)
            assert (saved.mode, saved.version) == ("METADATA", 1)
            assert await service.read_admin(1, tenant_id) == saved

        with bind_admitted_scope(AdmittedRequest(1, 1, 3, RequestScope.TENANT, True)):
            assert (await service.read_admin(1, 3)).mode == "OFF"

        permissions.check.return_value = False
        with bind_admitted_scope(AdmittedRequest(20, tenant_id, tenant_id, RequestScope.TENANT, False)):
            assert await service.read_admin(20, tenant_id) == saved
            with pytest.raises(PermissionDeniedError):
                await service.change_admin(20, tenant_id, command)
            with pytest.raises(HTTPException) as denied:
                await service.read_admin(20, 3)
            assert denied.value.status_code == 403

        application.is_tenant_admin.return_value = False
        with bind_admitted_scope(AdmittedRequest(30, tenant_id, tenant_id, RequestScope.TENANT, False)):
            with pytest.raises(HTTPException) as denied:
                await service.change_admin(30, tenant_id, command)
            assert denied.value.status_code == 403
