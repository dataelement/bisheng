"""MOVE MIXED recovery through real SQL Owner transactions and a strict FGA transport."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.errcode.permission import PermissionProjectionFailedError, PermissionPublishNotReadyError
from bisheng.core.context.tenant import (
    bypass_tenant_filter,
    exact_tenant_filter,
    get_current_tenant_id,
    is_tenant_filter_bypassed,
)
from bisheng.core.openfga.client import FGAClient
from bisheng.core.openfga.exceptions import FGAClientError, FGAWriteError
from bisheng.database.models.audit_log import AuditLog
from bisheng.database.models.department import Department, UserDepartment
from bisheng.department.domain.services import department_projection_scope as scope_module
from bisheng.department.domain.services.department_projection_recovery import DepartmentProjectionExecutor
from bisheng.department.domain.services.department_projection_scope import SqlDepartmentProjectionScope
from bisheng.permission.application.sql_runtime import FGAProjectionAdapter
from bisheng.permission.domain.repositories.projection_repository import ProjectionRepository
from bisheng.permission.domain.services.department_change_handler import (
    DepartmentProjectionContext,
    F048DepartmentChangeHandler,
)
from bisheng.permission.domain.services.projection_service import ProjectionService
from test.permission.test_f048_projection_service import FakeRecentMarker, FakeScopeGuard


@pytest.fixture
async def move_runtime(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    metadata = sa.MetaData()
    sa.Table("user", metadata, sa.Column("user_id", sa.Integer, primary_key=True))
    for name in (
        "department",
        "user_department",
        "permission_projection_operation",
        "permission_projection_tuple",
        "auditlog",
    ):
        table = SQLModel.metadata.tables[name].to_metadata(metadata)
        if name != "auditlog":
            table.c.id.type = sa.Integer()
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all)

    @asynccontextmanager
    async def factory():
        async with AsyncSession(engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(scope_module, "get_async_db_session", factory)
    context = DepartmentProjectionContext(
        tenant_id=7,
        department_id=7119,
        expected_version=16,
        store_id="s",
        model_id="m",
        operator_id=0,
        idempotency_key="move-mixed",
    )
    plan = F048DepartmentChangeHandler(projection=None).build_moved_plan(
        context=context,
        old_parent_id=100,
        new_parent_id=198,
    )
    old = {d.key for d in plan.deltas if d.action == "DELETE"}
    new = {d.key for d in plan.deltas if d.action == "WRITE"}
    members = {("user:33", "member", "department:7119")}
    h = SimpleNamespace(
        factory=factory,
        plan=plan,
        old=old,
        new=new,
        members=members,
        present=set(members),
        requests=[],
        leases=0,
        gates=[],
        observed=0,
        recovery_environment=0,
        write_gates=0,
        after_failure=None,
        after_correction=None,
        model=("s", "m"),
        fail_recovery_write=False,
        fail_audit=False,
        lose_lease=False,
    )
    client = FGAClient(api_url="http://unused.invalid", store_id="s", model_id="m")

    async def post(path, body):
        h.requests.append(body)
        writes = {(d["user"], d["relation"], d["object"]) for d in body.get("writes", {}).get("tuple_keys", [])}
        deletes = {(d["user"], d["relation"], d["object"]) for d in body.get("deletes", {}).get("tuple_keys", [])}
        if deletes - h.present:
            raise FGAClientError("cannot delete a tuple which does not exist")
        if writes & h.present:
            raise FGAClientError("cannot write a tuple which already exists")
        if h.fail_recovery_write and len(h.requests) > 1:
            raise FGAClientError("injected recovery transport failure")
        h.present.difference_update(deletes)
        h.present.update(writes)
        if len(h.requests) > 1 and h.after_correction is not None:
            await h.after_correction()
        return {}

    async def read_tuples(*, user, relation, object, consistency):
        assert consistency == "HIGHER_CONSISTENCY"
        return [{"user": user, "relation": relation, "object": object}] if (user, relation, object) in h.present else []

    monkeypatch.setattr(client, "_post", post)
    monkeypatch.setattr(client, "read_tuples", read_tuples)
    scope = SqlDepartmentProjectionScope()
    repo = ProjectionRepository(factory)
    ledger = ProjectionService(
        repository=repo,
        marker=FakeRecentMarker(),
        scope_guard=FakeScopeGuard(),
        fga=FGAProjectionAdapter(client),
        finalizer=SimpleNamespace(finalize=scope.finalize),
    )

    @asynccontextmanager
    async def lease_factory(*args):
        h.leases += 1

        async def verify_owned():
            if h.lose_lease and h.leases > 1:
                raise PermissionPublishNotReadyError(msg="injected lease loss")

        yield SimpleNamespace(verify_owned=verify_owned)

    async def observed(*args, **kwargs):
        h.observed += 1
        return frozenset(h.present)

    async def environment(session):
        assert get_current_tenant_id() == 7 and not is_tenant_filter_bypassed()
        h.recovery_environment += 1
        return h.model

    async def business_environment(session):
        return ("s", "m")

    async def write_gate():
        h.write_gates += 1

    async def audit(session, plan, opid, stage, reason):
        if h.fail_audit:
            raise RuntimeError("injected recovery SQL audit failure")
        if await session.get(AuditLog, f"move-{opid}") is not None:
            return
        session.add(
            AuditLog(
                id=f"move-{opid}",
                tenant_id=7,
                operator_id=0,
                action="recovery.finalized",
                target_type="department_projection",
                target_id="7119",
                audit_metadata={"op": opid},
            )
        )
        await session.flush()

    async def dispatch(*args):
        # This read occurs after the failed attempt has rolled back and its
        # separate failure transaction has durably closed the department.
        async with factory() as db:
            row = await db.get(Department, 7119)
            h.gates.append((row.permission_projection_state, row.permission_projection_version))
        if h.after_failure is not None:
            await h.after_failure()

    executor = DepartmentProjectionExecutor(
        ledger=ledger,
        scope=scope,
        lease_factory=lease_factory,
        observed=observed,
        environment=environment,
        business_environment=business_environment,
        write_gate=write_gate,
        audit=audit,
        dispatch=dispatch,
        session_factory=factory,
    )
    h.executor, h.repo = executor, repo
    try:
        with exact_tenant_filter(7):
            operation = await ledger.prepare(plan)
            h.operation_id = int(operation.id)
            async with factory() as db:
                for identity in (100, 198):
                    db.add(
                        Department(id=identity, tenant_id=7, dept_id=str(identity), name="parent", path=f"/{identity}/")
                    )
                db.add(
                    Department(
                        id=7119,
                        tenant_id=7,
                        dept_id="7119",
                        name="moving",
                        path="/198/7119/",
                        parent_id=198,
                        permission_projection_version=16,
                        permission_projection_state="PROJECTING",
                        permission_projection_operation_id=operation.id,
                    )
                )
                db.add(UserDepartment(id=1, user_id=33, department_id=7119))
                await db.commit()
            yield h
    finally:
        await engine.dispose()


@pytest.mark.parametrize("state", ["healthy", "old_missing", "one_old_missing", "new_duplicate", "half_applied"])
async def test_move_recovers_original_effects_before_returning_and_keeps_healthy_path_fast(move_runtime, state):
    h = move_runtime
    if state in {"healthy", "new_duplicate"}:
        h.present.update(h.old)
    elif state == "one_old_missing":
        h.present.add(sorted(h.old)[0])
    if state in {"new_duplicate", "half_applied"}:
        h.present.add(sorted(h.new)[0])
    before = set(h.present)
    outcome = await h.executor.execute(h.operation_id, h.plan)
    assert outcome.status == "FINALIZED" and outcome.target_version == 17
    assert h.present == h.new | h.members
    async with h.factory() as db:
        row = await db.get(Department, 7119)
        assert row.permission_projection_state == "CURRENT" and row.permission_projection_version == 17
        assert row.permission_projection_operation_id == h.operation_id
        assert await db.get(AuditLog, f"move-{h.operation_id}") is not None
    assert (await h.repo.aget_operation(h.operation_id)).status == "FINALIZED"
    if state == "healthy":
        assert len(h.requests) == h.leases == 1
        assert h.observed == h.recovery_environment == h.write_gates == 0
        assert h.gates == []
    else:
        assert len(h.requests) == h.leases == 2
        assert h.gates == [("FAILED_CLOSED", 16)]
        assert h.observed >= 2 and h.write_gates == 1
        correction = h.requests[-1]
        assert len(correction.get("writes", {}).get("tuple_keys", [])) == len(h.new - before)
        assert len(correction.get("deletes", {}).get("tuple_keys", [])) == len(h.old & before)
        # A subsequent automatic entry does not write or increment the version again.
        await h.executor.execute(h.operation_id)
        assert len(h.requests) == 2
        async with h.factory() as db:
            assert (await db.get(Department, 7119)).permission_projection_version == 17


@pytest.mark.parametrize(
    "drift",
    [
        "missing_member",
        "extra_parent",
        "parent_changed",
        "ancestor_failed",
        "binding_changed",
        "version_changed",
        "model_changed",
        "lease_lost",
    ],
)
async def test_inline_recovery_rejects_unproven_business_and_leaves_gate(move_runtime, drift):
    h = move_runtime
    expected_message = {
        "missing_member": "DRIFT_OUTSIDE_ORIGINAL_EFFECTS",
        "extra_parent": "DRIFT_OUTSIDE_ORIGINAL_EFFECTS",
        "parent_changed": "ORIGINAL_TARGET_NO_LONGER_CURRENT",
        "ancestor_failed": "ANCESTOR_NOT_CURRENT",
        "binding_changed": "Department binding changed",
        "version_changed": "Department version changed",
        "model_changed": "OPERATION_MODEL_PIN_MISMATCH",
        "lease_lost": "injected lease loss",
    }[drift]
    if drift == "missing_member":
        h.present -= h.members
    elif drift == "extra_parent":
        h.present.add(("department:999", "parent", "department:7119"))
    before = set(h.present)

    async def change_facts():
        h.after_failure = None
        if drift == "model_changed":
            h.model = ("s", "new-model")
        elif drift == "lease_lost":
            h.lose_lease = True
        else:
            async with h.factory() as db:
                row = await db.get(Department, 198 if drift == "ancestor_failed" else 7119)
                if drift == "parent_changed":
                    row.parent_id, row.path = 100, "/100/7119/"
                elif drift == "ancestor_failed":
                    row.permission_projection_state = "FAILED_CLOSED"
                elif drift == "binding_changed":
                    row.permission_projection_operation_id = h.operation_id + 1
                elif drift == "version_changed":
                    row.permission_projection_version = 18
                db.add(row)
                await db.commit()

    h.after_failure = change_facts
    with pytest.raises((ValueError, PermissionPublishNotReadyError), match=expected_message):
        await h.executor.execute(h.operation_id, h.plan)
    assert h.leases == 2 and len(h.requests) == 1
    assert h.present == before
    async with h.factory() as db:
        row = await db.get(Department, 7119)
        assert row.permission_projection_state == "FAILED_CLOSED"
        assert row.permission_projection_version == (18 if drift == "version_changed" else 16)
        assert row.permission_projection_operation_id == h.operation_id + (drift == "binding_changed")
        assert await db.get(AuditLog, f"move-{h.operation_id}") is None
    assert (await h.repo.aget_operation(h.operation_id)).status == "PREPARED"


async def test_recovery_transport_failure_is_not_retried_in_a_loop(move_runtime):
    h = move_runtime
    h.fail_recovery_write = True
    with pytest.raises(FGAWriteError, match="injected recovery transport failure"):
        await h.executor.execute(h.operation_id, h.plan)
    assert h.leases == len(h.requests) == 2
    assert h.present == h.members
    async with h.factory() as db:
        row = await db.get(Department, 7119)
        assert row.permission_projection_state == "FAILED_CLOSED" and row.permission_projection_version == 16


async def test_sql_failure_after_inline_correction_keeps_gate_and_resumes_without_rewrite(move_runtime):
    h = move_runtime
    h.fail_audit = True
    with pytest.raises(RuntimeError, match="injected recovery SQL audit failure"):
        await h.executor.execute(h.operation_id, h.plan)
    assert h.present == h.new | h.members
    assert h.leases == len(h.requests) == 2
    async with h.factory() as db:
        row = await db.get(Department, 7119)
        assert row.permission_projection_state == "FAILED_CLOSED" and row.permission_projection_version == 16
        assert await db.get(AuditLog, f"move-{h.operation_id}") is None
    assert (await h.repo.aget_operation(h.operation_id)).status == "PREPARED"
    h.fail_audit = False
    await h.executor.execute(h.operation_id)
    assert len(h.requests) == 2
    async with h.factory() as db:
        row = await db.get(Department, 7119)
        assert row.permission_projection_state == "CURRENT" and row.permission_projection_version == 17


async def test_post_write_owner_verification_keeps_gate_on_new_drift(move_runtime):
    h = move_runtime
    extra = ("department:999", "parent", "department:7119")

    async def introduce_drift():
        h.present.add(extra)

    h.after_correction = introduce_drift
    with pytest.raises(ValueError, match="DRIFT_OUTSIDE_ORIGINAL_EFFECTS"):
        await h.executor.execute(h.operation_id, h.plan)
    assert len(h.requests) == 2 and h.present == h.new | h.members | {extra}
    async with h.factory() as db:
        row = await db.get(Department, 7119)
        assert row.permission_projection_state == "FAILED_CLOSED" and row.permission_projection_version == 16
        assert await db.get(AuditLog, f"move-{h.operation_id}") is None


async def test_sync_bypass_context_is_narrowed_for_inline_recovery(move_runtime):
    h = move_runtime
    with bypass_tenant_filter():
        await h.executor.execute(h.operation_id, h.plan)
        assert is_tenant_filter_bypassed()
    assert h.present == h.new | h.members and h.leases == 2


async def test_hint_worker_can_finish_between_failure_and_inline_recovery(move_runtime):
    h = move_runtime

    async def worker_finishes():
        h.after_failure = None
        await h.executor.execute(h.operation_id)

    h.after_failure = worker_finishes
    outcome = await h.executor.execute(h.operation_id, h.plan)
    assert outcome.status == "FINALIZED" and outcome.idempotent
    assert h.leases == 3 and len(h.requests) == 2
    async with h.factory() as db:
        assert (await db.get(Department, 7119)).permission_projection_version == 17


@pytest.mark.parametrize("mode", ["automatic", "other_operation", "other_failure"])
async def test_only_explicit_move_mixed_failure_gets_inline_recovery(monkeypatch, mode):
    executor = DepartmentProjectionExecutor(
        ledger=None,
        scope=None,
        lease_factory=None,
        observed=None,
        environment=None,
        audit=None,
    )
    error = PermissionProjectionFailedError(
        msg="other failure" if mode == "other_failure" else "projection commit state is MIXED"
    )
    run = AsyncMock(side_effect=error)
    monkeypatch.setattr(executor, "_execute", run)
    plan = (
        None
        if mode == "automatic"
        else SimpleNamespace(operation_type="DEPARTMENT_CREATE" if mode == "other_operation" else "DEPARTMENT_MOVE")
    )
    with pytest.raises(PermissionProjectionFailedError) as caught:
        await executor.execute(1, plan)
    assert caught.value is error and run.await_count == 1
