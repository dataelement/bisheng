"""Department audit policy; covers AC-01..AC-13 and AC-20."""

from dataclasses import dataclass

import pytest
from pydantic import ValidationError
from sqlmodel import select

from bisheng.common.errcode.dsh import DshOperationConflictError
from bisheng.common.errcode.dsh_audit import DshAuditQueryInvalidError
from bisheng.dsh.domain.models.model_audit_setting import DshModelAuditDepartmentSetting as Override
from bisheng.dsh.domain.models.model_audit_setting import DshModelAuditPolicyBatch as Batch
from bisheng.dsh.domain.repositories.model_audit_setting import DshModelAuditSettingRepository as Repository
from bisheng.dsh.domain.schemas.model_audit import AuditModeCommand
from test.dsh.model_audit_fixtures import audit_database, audit_session


@dataclass
class Dept:
    id: int
    parent_id: int | None
    name: str
    path: str


DEPTS = [
    Dept(1, None, "root", "/1/"),
    Dept(42, 1, "Finance", "/1/42/"),
    Dept(43, 42, "Accounting", "/1/42/43/"),
    Dept(44, 42, "Salary", "/1/42/44/"),
    Dept(45, 1, "Research", "/1/45/"),
]


@pytest.fixture
def directory(monkeypatch):
    from bisheng.department.application import business_scope
    from bisheng.department.domain.repositories.policy_scope_repository import (
        DepartmentPolicyFacts,
        PrimaryDepartmentPolicyFacts,
    )

    monkeypatch.setattr(business_scope, "business_departments_sync", lambda tenant, session: DEPTS)

    def primary(user_id, tenant, session):
        ids = {20: (1, 42, 43), 21: (1, 42, 44)}.get(user_id)
        facts = (
            DepartmentPolicyFacts(ids[-1], tenant, tenant, ids, "/" + "/".join(map(str, ids)) + "/", (1,) * len(ids))
            if ids
            else None
        )
        return PrimaryDepartmentPolicyFacts(user_id if ids else None, ids[-1] if ids else None, facts)

    monkeypatch.setattr(business_scope, "primary_membership_policy_facts_sync", primary)


def command(version, changes=(), mode=None, key=None):
    data = {
        "operation_id": key or f"operation-{version}",
        "expected_version": version,
        "department_changes": [{"department_id": id, "mode": value} for id, value in changes],
    }
    if mode is not None:
        data["mode"] = mode
    return AuditModeCommand(**data)


def test_sparse_inheritance_no_cap_root_off_restore_and_same_value(directory):
    """AC-01..AC-06: independent override, inherit deletion, root override, no department fallback."""
    with audit_database() as engine, audit_session(engine) as session:
        repo = Repository(session)
        repo.change(
            command(0, [(42, "METADATA"), (43, "CONTENT"), (44, "OFF")], "CONTENT"),
            actor_user_id=1,
            content_available=True,
        )
        session.commit()
        assert repo.read_effective(20).mode == "CONTENT"
        assert repo.read_effective(21).mode == "OFF"
        assert repo.read_effective(99).mode == "CONTENT"
        repo.change(command(1, [(42, "OFF")]), actor_user_id=1)
        session.commit()
        assert repo.read_effective(20).mode == "CONTENT"
        repo.change(command(2, mode="OFF"), actor_user_id=1)
        session.commit()
        assert repo.read_effective(20).mode == "OFF"
        assert len(session.exec(select(Override)).all()) == 3
        repo.change(command(3, mode="METADATA"), actor_user_id=1)
        session.commit()
        assert repo.read_effective(20).mode == "CONTENT"
        repo.change(command(4, [(43, "INHERIT")]), actor_user_id=1)
        session.commit()
        assert repo.read_effective(20).mode == "OFF"


def test_atomic_validation_hidden_settings_and_full_payload_idempotency(directory):
    """AC-10..AC-13: no partial save, full request replay, old API preserves hidden overrides."""
    with audit_database() as engine, audit_session(engine) as session:
        repo = Repository(session)
        original = command(0, [(42, "METADATA")], "CONTENT", "first")
        result = repo.change(original, actor_user_id=1, content_available=True)
        session.commit()
        assert repo.change(original, actor_user_id=1) == result
        with pytest.raises(DshOperationConflictError):
            repo.change(command(0, [(43, "OFF")], "CONTENT", "first"), actor_user_id=1, content_available=True)
        with pytest.raises(DshAuditQueryInvalidError):
            repo.change(command(1, [(42, "OFF"), (999, "OFF")]), actor_user_id=1)
        assert repo.read().version == 1
        assert repo.read_effective(20).mode == "METADATA"
        repo.change(command(1, mode="METADATA"), actor_user_id=1)
        session.commit()
        assert session.exec(select(Override)).one().mode == "METADATA"
        assert len(session.exec(select(Batch)).all()) == 2
        with pytest.raises(DshAuditQueryInvalidError):
            repo.change(command(2, [(1, "OFF")]), actor_user_id=1)


def test_directory_lazy_search_and_root_mapping(directory):
    """AC-09: root is corporate row, lazy hierarchy and literal search."""
    with audit_database() as engine, audit_session(engine) as session:
        repo = Repository(session)
        repo.change(command(0, [(42, "METADATA")], "CONTENT"), actor_user_id=1, content_available=True)
        session.commit()
        page = repo.departments(limit=1)
        assert page["items"][0]["department_id"] == 42
        assert page["items"][0]["parent_id"] is None
        assert page["next_cursor"]
        assert [i["department_id"] for i in repo.departments(cursor=page["next_cursor"])["items"]] == [45]
        children = repo.departments(parent_id=42)["items"]
        assert children[0]["effective_mode"] == "METADATA"
        assert children[0]["inherited_from"] == {"type": "DEPARTMENT", "id": 42}
        assert repo.departments(keyword="%")["items"] == []
        with pytest.raises(DshAuditQueryInvalidError):
            repo.departments(parent_id=999)


@pytest.mark.parametrize(
    "extra", [{}, {"mode": None}, {"mode": "OFF", "department_changes": [{"department_id": 42, "mode": "OFF"}] * 2}]
)
def test_invalid_batch_dto(extra):
    with pytest.raises(ValidationError):
        AuditModeCommand(operation_id="invalid", expected_version=0, **extra)


def test_primary_facts_use_business_mount_and_ignore_affiliations():
    """AC-05/06/11: actual SQL primary facts cross storage and business tenants safely."""
    from sqlmodel import SQLModel

    from bisheng.common.errcode.role import RolePolicyUnavailableError
    from bisheng.core.context.tenant import bypass_tenant_filter
    from bisheng.database.models.department import Department, UserDepartment
    from bisheng.database.models.tenant import Tenant
    from bisheng.department.application.business_scope import primary_membership_policy_facts_sync

    with audit_database() as engine, audit_session(engine) as session:
        SQLModel.metadata.create_all(engine, tables=[Department.__table__, Tenant.__table__])
        with bypass_tenant_filter():
            session.add_all(
                [
                    Tenant(id=1, tenant_code="root", tenant_name="Root", root_dept_id=10),
                    Tenant(id=2, tenant_code="child", tenant_name="Child", root_dept_id=20),
                    Department(id=10, dept_id="root", name="root", tenant_id=1, path="/10/"),
                    Department(
                        id=20,
                        dept_id="mount",
                        name="mount",
                        tenant_id=1,
                        path="/10/20/",
                        parent_id=10,
                        is_tenant_root=1,
                        mounted_tenant_id=2,
                    ),
                    Department(id=30, dept_id="leaf", name="leaf", tenant_id=1, path="/10/20/30/", parent_id=20),
                    UserDepartment(id=1, user_id=20, department_id=30, is_primary=1),
                    UserDepartment(id=2, user_id=20, department_id=10, is_primary=0),
                ]
            )
            session.commit()
        facts = primary_membership_policy_facts_sync(20, 2, session=session)
        assert facts.facts.ancestor_ids == (20, 30)
        assert facts.facts.business_tenant_id == 2 and facts.facts.storage_tenant_id == 1
        assert primary_membership_policy_facts_sync(20, 1, session=session).facts is None
        with bypass_tenant_filter():
            leaf = session.get(Department, 30)
            leaf.permission_projection_state = "PROJECTING"
            session.add(leaf)
            session.commit()
        with pytest.raises(RolePolicyUnavailableError):
            primary_membership_policy_facts_sync(20, 2, session=session)
        with bypass_tenant_filter():
            leaf.status = "archived"
            session.add(leaf)
            session.commit()
        assert primary_membership_policy_facts_sync(20, 2, session=session).facts is None


def test_cross_tenant_overrides_are_not_used(directory):
    """AC-11: identical department references cannot expose another tenant's audit mode."""
    with audit_database() as engine:
        with audit_session(engine, 2) as session:
            Repository(session).change(command(0, [(43, "OFF")], "CONTENT"), actor_user_id=1, content_available=True)
            session.commit()
        with audit_session(engine, 3) as session:
            repo = Repository(session)
            repo.change(command(0, mode="METADATA", key="other-tenant"), actor_user_id=1)
            session.commit()
            assert repo.read_effective(20).mode == "METADATA"
            assert session.exec(select(Override)).all() == []


def test_read_detects_changed_organization_instead_of_using_mixed_snapshot(directory, monkeypatch):
    """AC-06/20: unstable organization cannot silently enable corporate CONTENT."""
    from dataclasses import replace

    from bisheng.department.application import business_scope
    from bisheng.dsh.domain.repositories.model_audit_setting import AuditPolicyChangedError

    original = business_scope.primary_membership_policy_facts_sync
    count = 0

    def unstable(user, tenant, session):
        nonlocal count
        count += 1
        facts = original(user, tenant, session)
        return replace(facts, membership_id=count)

    with audit_database() as engine, audit_session(engine) as session:
        repo = Repository(session)
        repo.change(command(0, mode="CONTENT"), actor_user_id=1, content_available=True)
        session.commit()
        monkeypatch.setattr(business_scope, "primary_membership_policy_facts_sync", unstable)
        with pytest.raises(AuditPolicyChangedError):
            repo.read_effective(20)


def test_new_tables_are_discovered_for_schema_and_tenant_filter():
    """AC-11/13: runtime isolation and schema bootstrap both discover new tables."""
    from bisheng.core.database import tenant_filter
    from bisheng.core.database.model_discovery import discover_sqlmodel_module_names

    assert "bisheng.dsh.domain.models.model_audit_setting" in discover_sqlmodel_module_names()
    assert "bisheng.dsh.domain.models.model_audit_setting" in tenant_filter._TENANT_AWARE_MODEL_MODULES
    discovered = tenant_filter._discover_tenant_aware_tables()
    assert {Override.__tablename__, Batch.__tablename__} <= discovered


def test_first_setting_creation_collision_is_an_operation_conflict(monkeypatch):
    """AC-12: competing first-time saves cannot leak an internal database error."""
    from sqlalchemy.exc import IntegrityError

    with audit_database() as engine, audit_session(engine) as session:
        repo = Repository(session)

        def collision():
            raise IntegrityError("synthetic unique collision", {}, None)

        monkeypatch.setattr(repo, "lock_retention", collision)
        with pytest.raises(DshOperationConflictError):
            repo.change(command(0, mode="METADATA"), actor_user_id=1)


async def test_changed_snapshot_retries_in_fresh_transaction(monkeypatch):
    """AC-06/20: unstable reads retry once with a new repository scope."""
    from contextlib import contextmanager

    from bisheng.dsh import audit_policy_runtime
    from bisheng.dsh.domain.repositories.model_audit_setting import AuditPolicyChangedError
    from bisheng.dsh.domain.schemas.model_audit import AuditModeSnapshot

    attempts = []

    class RepositoryStub:
        def read_effective(self, user_id):
            assert user_id == 20
            if len(attempts) == 1:
                raise AuditPolicyChangedError()
            return AuditModeSnapshot(mode="METADATA", version=3)

    @contextmanager
    def scope(_type):
        attempts.append(object())
        yield RepositoryStub()

    monkeypatch.setattr(audit_policy_runtime, "repository_scope", scope)
    assert (await audit_policy_runtime.read_user_audit_snapshot(20)).mode == "METADATA"
    assert len(attempts) == 2
