"""Issue172: real repository -> executor preparation -> worker coordination RED."""

import inspect
import os
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

if os.environ.get("BISHENG_RUN_N20_DB_TESTS") != "1":
    pytest.skip("Real DB tests require explicit opt-in", allow_module_level=True)

from sqlmodel import select
from test_real_mysql_rename import seed


@asynccontextmanager
async def approval_tables(db):
    from bisheng.approval.domain.models.approval_instance import ApprovalInstance
    from bisheng.knowledge.domain.models.knowledge_space_file_change_execution_step import (
        KnowledgeSpaceFileChangeExecutionStep,
    )
    from bisheng.knowledge.domain.models.knowledge_space_file_change_request import KnowledgeSpaceFileChangeRequest

    tables = [
        ApprovalInstance.__table__,
        KnowledgeSpaceFileChangeRequest.__table__,
        KnowledgeSpaceFileChangeExecutionStep.__table__,
    ]
    async with db.engine.begin() as connection:
        for table in tables:
            await connection.run_sync(table.create, checkfirst=True)
    try:
        yield ApprovalInstance, KnowledgeSpaceFileChangeRequest, KnowledgeSpaceFileChangeExecutionStep
    finally:
        async with db.engine.begin() as connection:
            for table in reversed(tables):
                await connection.run_sync(table.drop, checkfirst=True)


async def seed_approved(db, Approval, Request, kind, conflict):
    await seed(db, kind)
    old = "n20-original-111.txt" if kind == "file" else "n20-original-111"
    target = "n21-approved.txt" if kind == "file" else "n21-approved"
    async with db.factory() as session:
        first = (await session.exec(select(db.File).where(db.File.id == 111))).one()
        second = (await session.exec(select(db.File).where(db.File.id == 112))).one()
        if conflict == "source_changed":
            first.file_name = "n21-changed.txt" if kind == "file" else "n21-changed"
        elif conflict == "target_occupied":
            second.file_name = target
        session.add(
            Approval(
                id=501,
                tenant_id=1,
                scenario_code="knowledge_space_file_change_request",
                scenario_name="synthetic",
                handler_key="synthetic",
                business_key="n21-synthetic",
                business_resource_type="knowledge_space",
                business_resource_id="101",
                business_name="synthetic",
                applicant_user_id=20,
                applicant_user_name="synthetic",
                status="approved",
            )
        )
        session.add(
            Request(
                id=601,
                tenant_id=1,
                space_id=101,
                action="rename",
                resource_type="knowledge_file" if kind == "file" else "folder",
                resource_id=111,
                applicant_user_id=20,
                business_key="n21-synthetic",
                request_fingerprint="n21-synthetic",
                approval_instance_id=501,
                file_name=old,
                execution_state="queued",
                action_snapshot={"old_name": old, "new_name": target},
            )
        )
        await session.commit()


async def resource_snapshot(db):
    async with db.factory() as session:
        rows = (await session.exec(select(db.File).order_by(db.File.id))).all()
        return [(r.id, r.tenant_id, r.knowledge_id, r.file_type, r.file_name, r.file_level_path) for r in rows]


def real_worker_chain(db, monkeypatch, validator):
    from bisheng.knowledge.domain.services.knowledge_space_file_change_execution_coordinator import (
        KnowledgeSpaceFileChangeExecutionCoordinator,
    )
    from bisheng.knowledge.domain.services.knowledge_space_mutation_executor import KnowledgeSpaceMutationExecutor
    from bisheng.worker.knowledge import file_change_tasks as worker

    backend = Path(__file__).resolve().parents[3]
    assert Path(inspect.getfile(worker._coordinate_execution_async)).resolve() == (
        backend / "bisheng/worker/knowledge/file_change_tasks.py"
    )
    executor = KnowledgeSpaceMutationExecutor(
        session_factory=db.factory,
        mutation_execution_validator=validator,
        execution_token_factory=lambda: "n21-synthetic-token",
    )
    coordinator = KnowledgeSpaceFileChangeExecutionCoordinator(session_factory=db.factory)
    monkeypatch.setattr(worker, "_build_mutation_executor", lambda: executor)
    monkeypatch.setattr(worker, "_build_execution_coordinator", lambda: coordinator)
    dispatch = AsyncMock(side_effect=AssertionError("No external step may be dispatched"))
    submission = Mock(side_effect=AssertionError("No repeated approval submission"))
    monkeypatch.setattr(worker, "_dispatch_file_change_step", dispatch)
    monkeypatch.setattr(worker, "_build_file_change_service", submission)
    return worker, dispatch, submission


@pytest.mark.parametrize("kind", ["file", "folder"])
@pytest.mark.parametrize("conflict", ["source_changed", "target_occupied"])
async def test_issue172_permanent_rename_precondition_must_terminally_fail(real_db, monkeypatch, kind, conflict):
    db = real_db
    async with approval_tables(db) as (Approval, Request, Step):
        await seed_approved(db, Approval, Request, kind, conflict)
        before = await resource_snapshot(db)
        validations = []

        async def external_permission(**kwargs):
            validations.append(True)

        worker, dispatch, submission = real_worker_chain(db, monkeypatch, external_permission)
        root_calls = []
        original = db.Repository.build_rename_manifest

        async def observe_real_manifest(repository, **kwargs):
            root_calls.append(True)
            return await original(repository, **kwargs)

        monkeypatch.setattr(db.Repository, "build_rename_manifest", observe_real_manifest)
        caught = None
        result = None
        source_trace = []
        try:
            result = await worker._coordinate_execution_async(tenant_id=1, request_id=601, execution_token=None)
        except ValueError as error:
            # Diagnostic capture only: the failing contract below is persisted terminal state.
            caught = type(error).__name__
            tb = error.__traceback__
            while tb:
                source_trace.append(tb.tb_frame.f_code.co_name)
                tb = tb.tb_next
            expected = (
                "F046 rename source name changed after approval"
                if conflict == "source_changed"
                else ("F046 rename target name conflicts with an existing resource")
            )
            assert str(error) == expected
        async with db.factory() as session:
            requests = (await session.exec(select(Request))).all()
            approvals = (await session.exec(select(Approval))).all()
            steps = (await session.exec(select(Step))).all()
        assert len(requests) == len(approvals) == 1
        request = requests[0]
        assert request.approval_instance_id == approvals[0].id and approvals[0].status == "approved"
        assert await resource_snapshot(db) == before
        assert request.execution_token is None and not steps
        assert root_calls == [True] and validations == []
        dispatch.assert_not_awaited()
        submission.assert_not_called()
        if caught:
            assert {"build_rename_manifest", "prepare_execution", "_coordinate_execution_async"} <= set(source_trace)
        db.evidence(
            {
                "event": "issue172_terminal_contract",
                "kind": kind,
                "conflict": conflict,
                "real_repository_executor_worker": True,
                "root_calls": len(root_calls),
                "uncaught_type": caught,
                "request_state": request.execution_state,
                "no_token": request.execution_token is None,
                "step_count": len(steps),
                "resource_readback_equal": True,
                "approval_count": len(approvals),
                "approval_still_approved": approvals[0].status == "approved",
                "source_frames": source_trace,
            }
        )
        assert request.execution_state == "failed", "Issue172 RED: permanent rename conflict stayed queued"
        assert request.execution_checkpoint.get("failure_reason")
        assert result and result["status"] == "failed" and caught is None


@pytest.mark.parametrize("failure", ["permission_unavailable", "publish_not_ready", "untyped_value_error"])
async def test_issue172_transient_or_untyped_failure_stays_retryable(real_db, monkeypatch, failure):
    from bisheng.common.errcode.permission import PermissionPublishNotReadyError, PermissionServiceUnavailableError

    db = real_db
    errors = {
        "permission_unavailable": PermissionServiceUnavailableError,
        "publish_not_ready": PermissionPublishNotReadyError,
        "untyped_value_error": ValueError,
    }
    error = errors[failure]()
    async with approval_tables(db) as (Approval, Request, Step):
        await seed_approved(db, Approval, Request, "file", None)
        before = await resource_snapshot(db)
        validations = []

        async def unavailable_permission(**kwargs):
            validations.append(True)
            raise error

        worker, dispatch, submission = real_worker_chain(db, monkeypatch, unavailable_permission)
        with pytest.raises(type(error)) as caught:
            await worker._coordinate_execution_async(tenant_id=1, request_id=601, execution_token=None)
        assert caught.value is error and validations == [True]
        async with db.factory() as session:
            request = (await session.exec(select(Request))).one()
            assert request.execution_state == "queued" and request.execution_token is None
            assert not (await session.exec(select(Step))).all()
            assert len((await session.exec(select(Approval))).all()) == 1
        assert await resource_snapshot(db) == before
        dispatch.assert_not_awaited()
        submission.assert_not_called()
        db.evidence(
            {
                "event": "issue172_retry_control",
                "failure": failure,
                "real_manifest_succeeded": True,
                "same_exception_propagated": True,
                "request_stays_queued": True,
                "resource_readback_equal": True,
            }
        )


@pytest.mark.parametrize("kind", ["file", "folder"])
async def test_issue172_applying_generation_must_not_be_overwritten(real_db, monkeypatch, kind):
    db = real_db
    async with approval_tables(db) as (Approval, Request, Step):
        await seed_approved(db, Approval, Request, kind, "target_occupied")
        async with db.factory() as session:
            request = (await session.exec(select(Request))).one()
            request.execution_state = "applying"
            request.execution_token = "n21-existing-generation"
            request.execution_checkpoint = {"synthetic_generation": "preserve"}
            session.add(request)
            session.add(
                Step(
                    id=701,
                    tenant_id=1,
                    request_id=601,
                    step_code="rename.index_shadow",
                    attempt_token="n21-existing-generation",
                    idempotency_key="n21-existing-step",
                    state="dispatched",
                    attempt_count=1,
                )
            )
            await session.commit()
        before = await resource_snapshot(db)

        async def permission(**kwargs):
            raise AssertionError("The actual conflict must precede external permission")

        worker, dispatch, submission = real_worker_chain(db, monkeypatch, permission)
        escaped = None
        try:
            await worker._coordinate_execution_async(tenant_id=1, request_id=601, execution_token=None)
        except ValueError as error:
            assert str(error) == "F046 rename target name conflicts with an existing resource"
            escaped = type(error).__name__
        executor = worker._build_mutation_executor()
        assert not await executor.fail_unstarted_request(request_id=601, failure_reason="synthetic-must-not-replace")
        async with db.factory() as session:
            request = (await session.exec(select(Request))).one()
            step = (await session.exec(select(Step))).one()
            assert request.execution_state == "applying"
            assert request.execution_token == "n21-existing-generation"
            assert request.execution_checkpoint == {"synthetic_generation": "preserve"}
            assert (step.state, step.attempt_token, step.attempt_count) == ("dispatched", "n21-existing-generation", 1)
            assert (await session.exec(select(Approval))).one().status == "approved"
        assert await resource_snapshot(db) == before
        dispatch.assert_not_awaited()
        submission.assert_not_called()
        db.evidence(
            {
                "event": "issue172_applying_guard",
                "kind": kind,
                "uncaught_type": escaped,
                "existing_generation_preserved": True,
                "step_preserved": True,
                "resource_readback_equal": True,
                "fail_unstarted_returned_false": True,
            }
        )
