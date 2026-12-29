"""Approved deployments that exit on real data must release the submission gate."""

from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from sqlmodel import select

from bisheng.app_publish.domain.models.app_deployment import AppDeployment
from bisheng.app_publish.domain.services import publish_approval_service
from bisheng.app_publish.domain.services import publish_online_service as online
from bisheng.app_publish.domain.services.app_publish_scenario_handler import AppPublishScenarioHandler
from bisheng.app_publish.domain.services.release_tenancy_service import ApprovedReleaseSource
from bisheng.app_runtime.domain.models.runtime_delivery import RuntimeAssignment, RuntimeOperation, RuntimeRoute
from bisheng.app_runtime.domain.services.app_state_service import AppStateService
from bisheng.app_runtime.domain.services.runtime_authorization_service import RuntimeAuthorizationService
from bisheng.app_runtime.domain.services.runtime_delivery_coordinator import RuntimeDeliveryCoordinator
from bisheng.app_runtime.domain.services.runtime_public_diagnostics import runtime_failure_error
from bisheng.approval.domain.models.approval_instance import (
    ApprovalException,
    ApprovalInstance,
    ApprovalOutbox,
)
from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository
from bisheng.approval.domain.services.approval_outbox_service import ApprovalOutboxService
from bisheng.database.models.app import App
from bisheng.database.models.app_version import AppVersion

pytestmark = pytest.mark.asyncio
_deploy = RuntimeDeliveryCoordinator.deploy


@pytest.fixture
async def release(
    publish_db, publish_engine, app_factory, deployment_factory, monkeypatch, audit_sink, approval_notifications
):
    async with publish_engine.begin() as conn:
        for model in (RuntimeOperation, RuntimeAssignment, RuntimeRoute):
            await conn.run_sync(lambda db, model=model: model.__table__.create(db, checkfirst=True))
    app, old = await app_factory(state="online", terminal_state="online")
    new = AppVersion(
        **{
            **old.model_dump(exclude={"create_time", "update_time", "submitted_at"}),
            "submitted_at": datetime.now(),
            "id": "v5",
            "version_no": 5,
            "kind": "iteration",
            "terminal_state": None,
        }
    )
    dep = await deployment_factory(
        app_id=app.id, version_id=new.id, approval_instance_id=171, status="waiting_approval", stage="approval_created"
    )
    scope = {"tenant_id": app.tenant_id, "app_id": app.id}
    payload = dict(
        **scope,
        deployment_id=dep.id,
        version_id=new.id,
        owner_user_id=app.owner_user_id,
        version_no=5,
        release_kind="iteration",
    )
    scenario = "app_publish_request"
    instance = ApprovalInstance(
        id=171,
        tenant_id=app.tenant_id,
        scenario_code=scenario,
        handler_key=scenario,
        scenario_name=scenario,
        business_resource_id=app.id,
        business_resource_type="app",
        business_name=app.name,
        business_key=dep.id,
        applicant_user_id=app.owner_user_id,
        applicant_user_name="owner",
        payload_snapshot=payload,
        status="approved",
    )
    outbox = ApprovalOutbox(
        id=66, instance_id=171, tenant_id=app.tenant_id, handler_key=scenario, payload_snapshot=payload
    )
    op = RuntimeOperation(
        **scope,
        node_id="node",
        scope_key=app.id,
        idempotency_key="deploy",
        request_digest="hash",
        kind="deploy",
        version_id=new.id,
        stage="failed",
        status="failed",
        cleanup_status="complete",
        deadline=datetime.utcnow(),
        payload={
            "expected_app_state": "online",
            "expected_current_version_id": old.id,
            "expected_pending_version_id": new.id,
            "uses_sqlite": True,
            "migration_plan": [],
        },
        failure={
            "reason": "startup_exited",
            "failed_stage": "starting",
            "maintenance": True,
            "data_may_have_changed": False,
            "diagnostic_tail": "private logs",
        },
    )
    owner = RuntimeAssignment(**scope, node_id="node", active_operation_id=op.id, generation=op.generation)
    route = RuntimeRoute(
        **scope,
        route_key=f"app:{app.id}",
        version_id=old.id,
        node_id="node",
        exec_ref="old",
        generation=0,
        owner_epoch=1,
        status="maintenance",
        operation_id="old",
    )
    async with publish_db() as session:
        session.add_all([new, instance, outbox, op, owner, route])
        await session.commit()
    monkeypatch.setattr(online.publish_notification_service, "notify_pending_online", AsyncMock())
    source = ApprovedReleaseSource(171, dep.id, app.id, new.id, app.tenant_id, app.owner_user_id)
    monkeypatch.setattr(online, "qualify_approved_release", AsyncMock(return_value=source))
    monkeypatch.setattr(online.PreviewInstanceService, "reclaim_on_release_terminal", AsyncMock())
    monkeypatch.setattr(AppStateService, "_resolve_tier", AsyncMock(return_value={}))
    monkeypatch.setattr(AppStateService, "_admit_start_reference_source", AsyncMock())
    monkeypatch.setattr(RuntimeAuthorizationService, "validate_user", AsyncMock())
    monkeypatch.setattr(RuntimeDeliveryCoordinator, "deploy", AsyncMock(side_effect=runtime_failure_error(op)))
    return app, old, dep, op, instance


async def deliver():
    async def execute(row):
        await AppPublishScenarioHandler().on_approved(row.instance_id, row.payload_snapshot)
        return True, None

    return await ApprovalOutboxService(instance_repository=ApprovalInstanceRepository).execute_outbox(
        outbox_id=66, executor=execute
    )


async def test_exit_after_approval_releases_gate(release, publish_db):
    app, old, dep, op, instance = release
    assert await deliver()
    async with publish_db() as session:
        saved = await session.get(App, app.id)
        attempt = await session.get(AppDeployment, dep.id)
        assert (saved.current_version_id, saved.pending_version_id) == (old.id, None)
        assert (attempt.status, attempt.stage) == ("failed", "publishing")
        assert attempt.failure["code"] == 16228
        assert attempt.failure["details"]["operation_id"] == op.id
        assert attempt.failure["details"]["maintenance"] is True
        assert "private logs" not in str(attempt.failure)
        assert (await session.get(ApprovalInstance, 171)).status == "executed"
        assert (await session.get(ApprovalOutbox, 66)).status == "success"
        assert not (await session.exec(select(ApprovalException))).all()
    await publish_approval_service.assert_submittable(app.id)
    await AppPublishScenarioHandler().on_approved(instance.id, instance.payload_snapshot)
    RuntimeDeliveryCoordinator.deploy.assert_awaited_once()


@pytest.mark.parametrize(
    "change",
    ["pending", "newer", "tenant", "data", "stopped", "serving_new", "timeout", "active_writer", "wrong_version"],
)
async def test_no_release_on_uncertain_or_stale_result(release, publish_db, change):
    app, _old, dep, op, _instance = release
    async with publish_db() as session:
        if change == "pending":
            op.cleanup_status = "pending"
        elif change == "newer":
            op.generation += 1
        elif change == "tenant":
            op.tenant_id += 1
        elif change == "data":
            op.failure = {**op.failure, "data_may_have_changed": True}
        elif change == "stopped":
            op.payload = {**op.payload, "expected_app_state": "stopped"}
        elif change == "wrong_version":
            op.version_id = "different"
        elif change == "serving_new":
            route = (await session.exec(select(RuntimeRoute))).one()
            route.status = "serving"
            route.version_id = "v5"
        elif change == "active_writer":
            assignment = (await session.exec(select(RuntimeAssignment))).one()
            assignment.data_operation_id = "import"
        elif change == "timeout":
            op.status = "running"
            from bisheng.common.errcode.app_factory import AppProbeFailedError

            RuntimeDeliveryCoordinator.deploy.side_effect = AppProbeFailedError(
                operation_id=op.id, reason="operation_timeout"
            )
        session.add(op)
        await session.commit()
    assert not await deliver()
    async with publish_db() as session:
        assert (await session.get(ApprovalInstance, 171)).status == "execute_failed"
        assert (await session.get(AppDeployment, dep.id)).status == "waiting_approval"
        assert (await session.get(App, app.id)).pending_version_id == "v5"
    from bisheng.common.errcode.app_publish import AppApprovalInFlightError

    with pytest.raises(AppApprovalInFlightError) as exc:
        await publish_approval_service.assert_submittable(app.id)
    assert exc.value.kwargs["details"]["reason"] == "approval_execution_failed"


@pytest.fixture
async def failed_approval(release, publish_db, monkeypatch):
    from bisheng.approval.domain.services.approval_exception_service import ApprovalExceptionService

    app, _old, _dep, _op, instance = release
    async with publish_db() as session:
        instance.status = "execute_failed"
        app.pending_version_id = "v5"
        (await session.get(ApprovalOutbox, 66)).status = "failed"
        session.add_all(
            [
                app,
                instance,
                ApprovalException(id=11, instance_id=171, tenant_id=app.tenant_id, exception_type="execute_failed"),
            ]
        )
        await session.commit()
    monkeypatch.setattr(ApprovalExceptionService, "_lookup_user_name", AsyncMock(return_value="admin"))
    monkeypatch.setattr(ApprovalExceptionService, "_write_audit_log", AsyncMock())
    return ApprovalExceptionService


async def test_admin_cancel_closes_both_and_preserves_approval_history(failed_approval, release, publish_db):
    app, old, dep, _op, _instance = release
    await failed_approval.cancel_exception_api(
        exception_id=11, operator_user_id=2, tenant_id=app.tenant_id, reason="repair"
    )
    async with publish_db() as session:
        assert (await session.get(ApprovalInstance, 171)).status == "cancelled"
        assert (await session.get(ApprovalException, 11)).resolved_action == "cancel"
        saved = await session.get(App, app.id)
        assert saved.pending_version_id is None and saved.current_version_id == old.id
        attempt = await session.get(AppDeployment, dep.id)
        assert attempt.status == "failed" and attempt.failure["details"]["reason"] == "approval_cancelled"
    await publish_approval_service.assert_submittable(app.id)
    assert not await ApprovalInstanceRepository.claim_outbox(66, retry=True)


@pytest.mark.parametrize("case", ["claim", "manual", "tenant", "cleanup", "newer", "online"])
async def test_admin_conflicts_are_atomic(failed_approval, release, publish_db, case):
    from bisheng.common.errcode.base import BaseErrorCode

    app, _old, dep, op, _instance = release
    async with publish_db() as session:
        if case == "claim":
            (await session.get(ApprovalOutbox, 66)).status = "executing"
        if case == "cleanup":
            (await session.get(RuntimeOperation, op.id)).cleanup_status = "pending"
        if case == "newer":
            (await session.get(App, app.id)).pending_version_id = "v6"
        if case == "online":
            (await session.get(App, app.id)).current_version_id = "v5"
        await session.commit()
    with pytest.raises(BaseErrorCode):
        if case == "manual":
            await failed_approval.retry_exception_api(
                exception_id=11, operator_user_id=2, tenant_id=app.tenant_id, action="mark_manually_completed"
            )
        else:
            await failed_approval.cancel_exception_api(
                exception_id=11, operator_user_id=2, tenant_id=app.tenant_id + int(case == "tenant"), reason="repair"
            )
    async with publish_db() as session:
        assert (await session.get(ApprovalInstance, 171)).status == "execute_failed"
        assert (await session.get(ApprovalException, 11)).status == "open"
        assert (await session.get(AppDeployment, dep.id)).status == "waiting_approval"
        assert (await session.get(App, app.id)).pending_version_id == ("v6" if case == "newer" else "v5")


async def test_healthy_route_remains_serving_and_workbench_is_not_registered(release, publish_db, monkeypatch):
    app, _old, _dep, op, instance = release
    async with publish_db() as session:
        route = (await session.exec(select(RuntimeRoute))).one()
        route.status = "serving"
        op.failure = {**op.failure, "maintenance": False}
        session.add(op)
        await session.commit()
    online.publish_notification_service.notify_pending_online.side_effect = RuntimeError("message failed")
    result = await AppPublishScenarioHandler().on_approved(171, {**instance.payload_snapshot, "kind": "workbench"})
    assert result["status"] == "iteration_failed"
    async with publish_db() as session:
        assert (await session.exec(select(RuntimeRoute))).one().status == "serving"
        assert (await session.get(App, app.id)).pending_version_id is None


async def test_v6_requires_a_separate_approval(release, publish_db, monkeypatch, deployment_factory):
    from types import SimpleNamespace

    from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateRequest
    from bisheng.approval.domain.services.approval_gate import ApprovalGate

    app, old, _dep, _op, instance = release
    assert await deliver()
    await publish_approval_service.assert_submittable(app.id)
    monkeypatch.setattr("bisheng.core.database.get_async_db_session", publish_db)
    closed = await ApprovalInstanceRepository.get_instance(171)
    assert await AppPublishScenarioHandler.release_outcome(closed) == {"release_outcome": "maintenance"}
    next_dep = await deployment_factory(app_id=app.id, version_id="v6")
    handler = SimpleNamespace(
        build_detail=AsyncMock(return_value={}),
        build_title=AsyncMock(return_value="v6"),
        resolve_approvers=AsyncMock(return_value=[2]),
    )
    node = SimpleNamespace(
        node_code="owner", node_name="owner approval", node_order=1, node_mode="or", approver_config={}
    )
    scenarios = SimpleNamespace(
        get_scenario_by_code=AsyncMock(return_value=SimpleNamespace(id=2, enabled=True, scenario_name="publish")),
        list_route_rules=AsyncMock(return_value=[]),
        get_active_flow_version=AsyncMock(return_value=SimpleNamespace(id=2)),
        list_node_definitions=AsyncMock(return_value=[node]),
    )
    gate = ApprovalGate(
        registry=SimpleNamespace(get_handler=AsyncMock(return_value=handler)),
        scenario_repository=scenarios,
        route_matcher=AsyncMock(return_value=SimpleNamespace(id=2, route_type="flow", flow_definition_id=2)),
    )
    monkeypatch.setattr("bisheng.approval.domain.services.approval_gate.AuditLogDao.ainsert_v2", AsyncMock())
    result = await gate.request_or_pass(
        ApprovalGateRequest(
            tenant_id=app.tenant_id,
            scenario_code=instance.scenario_code,
            business_key=next_dep.id,
            business_resource_type="app",
            business_resource_id=app.id,
            business_name=app.name,
            applicant_user_id=app.owner_user_id,
            applicant_user_name="owner",
            defer_dispatch=True,
            payload_snapshot={
                **instance.payload_snapshot,
                "deployment_id": next_dep.id,
                "version_id": "v6",
                "version_no": 6,
            },
        )
    )
    assert result.decision == "pending" and result.instance_id != 171
    tasks = await ApprovalInstanceRepository.list_tasks(result.instance_id)
    assert len(tasks) == 1 and tasks[0].status == "pending"
    async with publish_db() as session:
        assert (await session.get(App, app.id)).current_version_id == old.id
    RuntimeDeliveryCoordinator.deploy.assert_awaited_once()


@pytest.mark.parametrize("case", ["safe", "data", "migration", "route", "auth", "pending", "already_maintenance"])
async def test_safe_fallback_is_fenced_to_old_version(release, publish_db, monkeypatch, case):
    from types import SimpleNamespace

    from bisheng.app_runtime.domain.services.runtime_delivery_coordinator import RuntimeDeliveryRepository

    app, old, _dep, op, _instance = release
    assert await deliver()
    content = {"artifact": "original"}
    async with publish_db() as session:
        saved = await session.get(App, app.id)
        route = (await session.exec(select(RuntimeRoute))).one()
        route.route_epoch = 2
        snapshot = RuntimeAuthorizationService.route_snapshot(route)
        op.failure = {**op.failure, "data_unchanged": case != "data"}
        op.payload = {
            **op.payload,
            "maintenance_transition": {
                "operation_id": op.id,
                "generation": op.generation,
                "owner_epoch": op.owner_epoch,
                "before": {
                    **snapshot,
                    "route_epoch": 1,
                    "status": "maintenance" if case == "already_maintenance" else "serving",
                },
                "after": snapshot,
            },
            "migration_plan": [1] if case == "migration" else [],
        }
        if case == "route":
            route.route_epoch += 1
        if case == "pending":
            saved.pending_version_id = "v6"
        origin = RuntimeOperation(
            id="old",
            app_id=app.id,
            tenant_id=app.tenant_id,
            node_id="node",
            scope_key=app.id,
            kind="deploy",
            idempotency_key="old",
            request_digest="old",
            version_id=old.id,
            status="completed",
            payload={"resolved_delivery": content},
            deadline=datetime.utcnow(),
        )
        session.add_all([op, origin])
        await session.commit()
    coordinator = RuntimeDeliveryCoordinator(RuntimeDeliveryRepository(publish_db))
    coordinator.delivery = AsyncMock(return_value=SimpleNamespace(content=content))
    coordinator.submit = AsyncMock()
    coordinator.repo.release = AsyncMock()
    coordinator.inject_environment = AsyncMock()
    coordinator.wake = AsyncMock()
    AppStateService._resolve_tier.return_value = {"mem": 512, "cpu": 1}
    records = SimpleNamespace(
        deployment=SimpleNamespace(authorization_context=None if case == "auth" else {"purpose": "release_submit"})
    )
    monkeypatch.setattr(
        "bisheng.app_publish.application.release_tenancy.require_release_eligible", AsyncMock(return_value=records)
    )
    await coordinator.recover(saved, route, running=False, failed_iteration_id=op.id)
    if case != "safe":
        coordinator.submit.assert_not_awaited()
        coordinator.repo.release.assert_not_awaited()
        return
    args = coordinator.submit.await_args.kwargs
    assert args["version_id"] == old.id and args["payload"]["auto_commit"]
    assert args["payload"]["migration_plan"] == []
    coordinator.wake.assert_awaited_once()


async def test_worker_can_ack_committed_failure_but_cannot_steal_uncertain_claim(release, publish_db):
    claim = await ApprovalInstanceRepository.claim_outbox(66)
    assert claim and not await deliver()
    RuntimeDeliveryCoordinator.deploy.assert_not_awaited()
    await AppPublishScenarioHandler().on_approved(171, claim.payload_snapshot)
    # Simulate worker loss after SQL commit but before finish_outbox.
    assert await deliver()
    assert await deliver()
    RuntimeDeliveryCoordinator.deploy.assert_awaited_once()
    assert (await ApprovalInstanceRepository.get_instance(171)).status == "executed"


@pytest.mark.parametrize("reason", ["startup_exited", "operation_timeout"])
async def test_legacy_error_is_reconciled_only_after_terminal_failure(release, publish_db, reason):
    from bisheng.common.errcode.app_factory import AppProbeFailedError

    app, _old, dep, op, _instance = release
    RuntimeDeliveryCoordinator.deploy.side_effect = AppProbeFailedError(operation_id=op.id, reason=reason)
    assert await deliver()
    async with publish_db() as session:
        assert (await session.get(App, app.id)).pending_version_id is None
        assert (await session.get(AppDeployment, dep.id)).failure["details"]["code"] == 16124


async def test_retry_reconciles_failed_operation_instead_of_relaunching(release, publish_db, monkeypatch):
    from bisheng.app_runtime.domain.services.runtime_delivery_coordinator import RuntimeDeliveryRepository
    from bisheng.common.errcode.app_publish import AppStartupProbeFailedError

    app, _old, dep, _op, _instance = release
    app.pending_version_id = "v5"
    coordinator = RuntimeDeliveryCoordinator(RuntimeDeliveryRepository(publish_db))
    coordinator.submit = AsyncMock()
    async with publish_db() as session:
        version = await session.get(AppVersion, "v5")
    with pytest.raises(AppStartupProbeFailedError):
        await _deploy(coordinator, app, version, {}, authorization_context={}, deployment_id=dep.id)
    coordinator.submit.assert_not_awaited()


async def test_stopped_release_is_staged_without_starting(release, publish_db):
    app, old, _dep, _op, _instance = release
    app.state = "stopped"
    async with publish_db() as session:
        session.add(app)
        await session.commit()
    assert await deliver()
    RuntimeDeliveryCoordinator.deploy.assert_not_awaited()
    async with publish_db() as session:
        saved = await session.get(App, app.id)
        assert (saved.state, saved.current_version_id, saved.pending_version_id) == ("stopped", old.id, "v5")


async def test_initial_release_has_no_iteration_fallback(release, publish_db):
    app, _old, dep, _op, _instance = release
    app.state = "draft"
    app.current_version_id = None
    async with publish_db() as session:
        session.add(app)
        await session.commit()
    assert not await deliver()
    RuntimeDeliveryCoordinator.deploy.assert_awaited_once()
    async with publish_db() as session:
        saved = await session.get(App, app.id)
        assert saved.current_version_id is None and saved.pending_version_id == "v5"
        assert (await session.get(AppDeployment, dep.id)).status == "waiting_approval"


async def test_capacity_is_still_reported_as_capacity(release, publish_db, monkeypatch):
    from bisheng.common.errcode.app_factory import AppCapacityInsufficientError

    app, old, dep, _op, _instance = release
    RuntimeDeliveryCoordinator.deploy.side_effect = AppCapacityInsufficientError()
    monkeypatch.setattr(AppStateService, "_audit", AsyncMock())
    assert await deliver()
    async with publish_db() as session:
        assert (await session.get(AppDeployment, dep.id)).failure["code"] == online.CODE_CAPACITY_INSUFFICIENT
        assert (await session.get(App, app.id)).current_version_id == old.id


async def test_manual_confirmation_preserves_online_workbench(failed_approval, release, publish_db):
    from bisheng.app_publish.domain.models.app_deployment import STAGE_WORKBENCH_REGISTRATION

    app, _old, dep, _op, instance = release
    async with publish_db() as session:
        saved = await session.get(App, app.id)
        saved.current_version_id = "v5"
        saved.pending_version_id = None
        attempt = await session.get(AppDeployment, dep.id)
        attempt.stage = STAGE_WORKBENCH_REGISTRATION
        attempt.status = "failed"
        await session.commit()
    assert await AppPublishScenarioHandler.can_mark_manually_completed(instance)
    await failed_approval.retry_exception_api(
        exception_id=11, operator_user_id=2, tenant_id=app.tenant_id, action="mark_manually_completed"
    )
    async with publish_db() as session:
        assert (await session.get(App, app.id)).current_version_id == "v5"
        assert (await session.get(ApprovalInstance, 171)).status == "executed"
    RuntimeDeliveryCoordinator.deploy.assert_not_awaited()
