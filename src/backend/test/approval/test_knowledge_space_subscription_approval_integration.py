from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest

from test.knowledge.test_knowledge_space_service import _load_service_class


@pytest.mark.asyncio
async def test_approval_space_subscription_uses_approval_gate_pending():
    from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum, KnowledgeTypeEnum

    service = _load_service_class()(None, SimpleNamespace(user_id=42, user_name="alice", tenant_id=7))
    service.message_service = SimpleNamespace(send_generic_approval=AsyncMock())
    transaction = object()

    async def submit(_req, *, prepare_instance, pass_executor):
        await prepare_instance(transaction)
        return SimpleNamespace(decision="pending", instance_id=21, task_ids=[])

    service.approval_gate = SimpleNamespace(request_or_pass=AsyncMock(side_effect=submit))

    space = SimpleNamespace(
        id=12,
        tenant_id=7,
        user_id=1,
        name="研发知识空间",
        type=KnowledgeTypeEnum.SPACE.value,
        auth_type=AuthTypeEnum.APPROVAL,
    )

    with (
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.aquery_by_id",
            new_callable=AsyncMock,
            return_value=space,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.UserDepartmentDao.aget_user_primary_department",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.SpaceChannelMemberDao.async_find_member",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.QuotaService.check_quota",
            new_callable=AsyncMock,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.stage_space_subscription",
            new_callable=AsyncMock,
        ) as stage,
    ):
        result = await service.subscribe_space(12)

    assert result == {"status": "pending", "space_id": 12}
    stage.assert_awaited_once_with(transaction, tenant_id=7, space_id=12, user_id=42, previous_status=None)
    service.approval_gate.request_or_pass.assert_awaited_once()
    service.message_service.send_generic_approval.assert_not_awaited()


@pytest.mark.asyncio
async def test_approval_space_subscription_gate_failure_leaves_no_membership():
    """When the approval scenario is missing/disabled the gate raises; the
    membership must NOT be persisted.

    Otherwise the leftover PENDING membership makes the early "already pending"
    return short-circuit before the gate on the next click, masking the error
    ("first click errors, second click succeeds"). With no scenario configured,
    every click must fail consistently.
    """
    from bisheng.common.errcode.approval import ApprovalScenarioDisabledError
    from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum, KnowledgeTypeEnum

    service = _load_service_class()(None, SimpleNamespace(user_id=42, user_name="alice", tenant_id=7))
    service.approval_gate = SimpleNamespace(request_or_pass=AsyncMock(side_effect=ApprovalScenarioDisabledError()))

    space = SimpleNamespace(
        id=12,
        tenant_id=7,
        user_id=1,
        name="研发知识空间",
        type=KnowledgeTypeEnum.SPACE.value,
        auth_type=AuthTypeEnum.APPROVAL,
    )

    with (
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.aquery_by_id",
            new_callable=AsyncMock,
            return_value=space,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.UserDepartmentDao.aget_user_primary_department",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.SpaceChannelMemberDao.async_find_member",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.QuotaService.check_quota",
            new_callable=AsyncMock,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.SpaceChannelMemberDao.async_upsert_space_member_status",
            new_callable=AsyncMock,
        ) as mock_upsert,
    ):
        with pytest.raises(ApprovalScenarioDisabledError):
            await service.subscribe_space(12)

    service.approval_gate.request_or_pass.assert_awaited_once()
    mock_upsert.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("sync_fails", [False, True])
async def test_approval_space_subscription_direct_pass_activates_member(sync_fails):
    from bisheng.common.models.space_channel_member import MembershipStatusEnum
    from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum, KnowledgeTypeEnum

    login_user = SimpleNamespace(user_id=42, user_name="alice", tenant_id=7)
    service = _load_service_class()(None, login_user)
    from bisheng.common.errcode.approval import ApprovalExecutionFailedError

    # Exercise the real route and claim/finalize boundary. The queue must not
    # race the immediate projection or grant a second time after revocation.
    gate = service._build_space_approval_gate()
    service.approval_gate = gate
    outbox = SimpleNamespace(id=31, instance_id=22, payload_snapshot={})
    instance = SimpleNamespace(
        id=22,
        tenant_id=7,
        scenario_code="knowledge_space_subscribe_request",
        business_name="研发知识空间",
        scenario_name="知识空间加入审批",
        applicant_user_id=42,
        handler_key="knowledge_space_subscribe_request",
    )
    gate.scenario_repository = SimpleNamespace(
        get_scenario_by_code=AsyncMock(
            return_value=SimpleNamespace(id=1, enabled=True, scenario_name="知识空间加入审批")
        ),
        list_route_rules=AsyncMock(return_value=[SimpleNamespace(id=2, route_type="pass", match_config={})]),
    )
    transaction = object()

    @asynccontextmanager
    async def submission_transaction(row, *, prepare):
        await prepare(transaction)
        yield instance, gate.instance_repository

    gate.instance_repository = SimpleNamespace(
        find_duplicate_active_instance=AsyncMock(return_value=None),
        submission_transaction=submission_transaction,
        create_outbox=AsyncMock(return_value=outbox),
        claim_outbox=AsyncMock(return_value=outbox),
        finish_outbox=AsyncMock(return_value=(outbox, instance, True)),
    )
    gate._dispatch_outbox_task = Mock()
    space = SimpleNamespace(
        id=12,
        tenant_id=7,
        user_id=1,
        name="研发知识空间",
        type=KnowledgeTypeEnum.SPACE.value,
        auth_type=AuthTypeEnum.APPROVAL,
    )
    previous = SimpleNamespace(
        id=9, business_id="12", user_id=42, user_role="member", status=MembershipStatusEnum.REJECTED
    )
    membership = SimpleNamespace(
        id=9, business_id="12", user_id=42, user_role="member", status=MembershipStatusEnum.PENDING
    )

    with (
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeDao.aquery_by_id",
            new_callable=AsyncMock,
            return_value=space,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.UserDepartmentDao.aget_user_primary_department",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.SpaceChannelMemberDao.async_find_member",
            new_callable=AsyncMock,
            side_effect=[previous, membership],
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.QuotaService.check_quota",
            new_callable=AsyncMock,
        ),
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.stage_space_subscription",
            new_callable=AsyncMock,
        ) as stage,
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.KnowledgeSpaceService.sync_direct_space_user_permissions",
            new_callable=AsyncMock,
        ) as mock_sync,
        patch(
            "bisheng.knowledge.domain.services.knowledge_space_service.SpaceChannelMemberDao.update",
            new_callable=AsyncMock,
        ) as save,
        patch("bisheng.database.models.audit_log.AuditLogDao.ainsert_v2", new_callable=AsyncMock) as audit,
        patch(
            "bisheng.approval.domain.services.approval_notification_service.ApprovalNotificationService.notify_admins",
            new_callable=AsyncMock,
        ) as notify,
    ):
        if sync_fails:
            mock_sync.side_effect = RuntimeError("projection failed")
            with pytest.raises(ApprovalExecutionFailedError):
                await service.subscribe_space(12)
            notify.assert_awaited_once()
            save.assert_not_awaited()
            assert membership.status == MembershipStatusEnum.PENDING
        else:
            assert await service.subscribe_space(12) == {"status": "subscribed", "space_id": 12}
            save.assert_awaited_once_with(membership)
            assert membership.status == MembershipStatusEnum.ACTIVE

    stage.assert_awaited_once_with(
        transaction, tenant_id=7, space_id=12, user_id=42, previous_status=MembershipStatusEnum.REJECTED
    )
    route = next(c for c in audit.await_args_list if c.kwargs["action"] == "approval.route.pass")
    assert route.kwargs["metadata"]["execution"] == ("failed" if sync_fails else "succeeded")
    mock_sync.assert_awaited_once_with(12, 42, "member", is_active=True, operator_user_id=42)
    gate._dispatch_outbox_task.assert_not_called()
    gate.instance_repository.claim_outbox.assert_awaited_once_with(31, retry=False)
    gate.instance_repository.finish_outbox.assert_awaited_once_with(
        outbox, success=not sync_fails, error_summary="projection failed" if sync_fails else None
    )


@pytest.mark.asyncio
async def test_knowledge_space_subscribe_scenario_handler_updates_membership_states():
    from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
        KnowledgeSpaceSubscribeScenarioHandler,
    )
    from bisheng.common.models.space_channel_member import MembershipStatusEnum

    membership = SimpleNamespace(id=1, status=MembershipStatusEnum.PENDING, user_id=42, user_role="member")
    handler = KnowledgeSpaceSubscribeScenarioHandler(
        find_member=AsyncMock(return_value=membership),
        update_member=AsyncMock(side_effect=lambda row: row),
        sync_permissions=AsyncMock(),
    )

    payload = {"space_id": 12, "space_name": "研发知识空间", "applicant_user_id": 42}
    await handler.on_approved(instance_id=1, payload_snapshot=payload)
    assert membership.status == MembershipStatusEnum.ACTIVE
    handler.sync_permissions.assert_awaited_once()

    membership.status = MembershipStatusEnum.PENDING
    await handler.on_rejected(instance_id=1, payload_snapshot=payload, reason="reject")
    assert membership.status == MembershipStatusEnum.REJECTED


async def test_approval_sync_failure_leaves_membership_pending_until_successful_retry():
    from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
        KnowledgeSpaceSubscribeScenarioHandler,
    )
    from bisheng.common.models.space_channel_member import MembershipStatusEnum, UserRoleEnum

    member = SimpleNamespace(status=MembershipStatusEnum.PENDING, user_id=42, user_role=UserRoleEnum.MEMBER)
    handler = KnowledgeSpaceSubscribeScenarioHandler(
        find_member=AsyncMock(return_value=member),
        update_member=AsyncMock(),
        sync_permissions=AsyncMock(side_effect=[RuntimeError("projection failed"), None]),
    )
    payload = {"space_id": 12, "applicant_user_id": 42}
    with pytest.raises(RuntimeError, match="projection failed"):
        await handler.on_approved(1, payload)
    handler.update_member.assert_not_awaited()
    assert member.status == MembershipStatusEnum.PENDING

    result = await handler.on_approved(1, payload)
    assert result == {"status": MembershipStatusEnum.ACTIVE.value}
    handler.sync_permissions.assert_awaited_with(12, 42, UserRoleEnum.MEMBER, is_active=True)
    handler.update_member.assert_awaited_once_with(member)
    assert member.status == MembershipStatusEnum.ACTIVE


async def test_approval_retry_repairs_previously_active_member_without_rewriting_role():
    from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
        KnowledgeSpaceSubscribeScenarioHandler,
    )
    from bisheng.common.models.space_channel_member import MembershipStatusEnum, UserRoleEnum

    member = SimpleNamespace(status=MembershipStatusEnum.ACTIVE, user_id=42, user_role=UserRoleEnum.MEMBER)
    handler = KnowledgeSpaceSubscribeScenarioHandler(
        find_member=AsyncMock(return_value=member),
        update_member=AsyncMock(),
        sync_permissions=AsyncMock(),
    )
    await handler.on_approved(1, {"space_id": 12, "applicant_user_id": 42})
    handler.sync_permissions.assert_awaited_once_with(12, 42, UserRoleEnum.MEMBER, is_active=True)
    handler.update_member.assert_not_awaited()


@pytest.mark.parametrize("missing", [False, True])
async def test_approval_cannot_grant_missing_or_rejected_membership(missing):
    from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
        KnowledgeSpaceSubscribeScenarioHandler,
    )
    from bisheng.common.models.space_channel_member import MembershipStatusEnum, UserRoleEnum

    member = SimpleNamespace(status=MembershipStatusEnum.REJECTED, user_id=42, user_role=UserRoleEnum.MEMBER)
    handler = KnowledgeSpaceSubscribeScenarioHandler(
        find_member=AsyncMock(return_value=None if missing else member),
        update_member=AsyncMock(),
        sync_permissions=AsyncMock(),
    )
    with pytest.raises(RuntimeError, match="membership"):
        await handler.on_approved(1, {"space_id": 12, "applicant_user_id": 42})
    handler.sync_permissions.assert_not_awaited()
    handler.update_member.assert_not_awaited()


@pytest.mark.asyncio
async def test_knowledge_space_approver_sources_keep_owner_and_manager_distinct():
    from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
        KnowledgeSpaceSubscribeScenarioHandler,
    )

    handler = KnowledgeSpaceSubscribeScenarioHandler(
        find_member=AsyncMock(),
        update_member=AsyncMock(),
        sync_permissions=AsyncMock(),
    )
    req = SimpleNamespace(
        tenant_id=7,
        applicant_user_id=42,
        business_resource_id="12",
        payload_snapshot={"space_id": 12},
    )

    with patch(
        "bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler._resolve_space_permission_roles",
        new=AsyncMock(return_value=([11], [22])),
    ):
        owners = await handler.resolve_approvers(
            {"sources": [{"type": "knowledge_space_owner"}]},
            req,
        )
        managers = await handler.resolve_approvers(
            {"sources": [{"type": "knowledge_space_manager"}]},
            req,
        )
        combined = await handler.resolve_approvers(
            {
                "sources": [
                    {"type": "knowledge_space_owner"},
                    {"type": "knowledge_space_manager"},
                ]
            },
            req,
        )

    assert owners == [11]
    assert managers == [22]
    assert combined == [11, 22]


@pytest.mark.asyncio
async def test_resource_role_resolver_reads_f048_effective_grants():
    from bisheng.approval.domain.services.approver_resolver import (
        resolve_resource_permission_role_users,
    )

    req = SimpleNamespace(tenant_id=7, applicant_user_id=42)
    with patch(
        "bisheng.permission.application.business_authorization.list_business_effective_direct_user_ids_by_model",
        new=AsyncMock(
            return_value={
                "owner": ("11", "service-account"),
                "manager": ("22", "11"),
            }
        ),
    ) as mock_list:
        owner_ids, manager_ids = await resolve_resource_permission_role_users(
            req=req,
            resource_type="knowledge_space",
            resource_id=12,
        )

    assert owner_ids == [11]
    assert manager_ids == [22, 11]
    call_args = mock_list.await_args.kwargs
    assert call_args["resource_type"] == "knowledge_space"
    assert call_args["resource_id"] == 12
    assert call_args["model_keys"] == ("owner", "manager")
    assert call_args["actor"].user_id == 42
    assert call_args["actor"].current_tenant_id == 7


@pytest.mark.parametrize(
    "outcome",
    [
        "approve",
        "reject",
        "rollback",
        "duplicate",
        "exception",
        "race",
        "stale",
        "tenant_change",
        "task_failure",
        "outbox_failure",
        "exception_failure",
        "before_claim",
        "claimed",
        "wrong_receipt",
    ],
)
async def test_subscription_member_is_committed_before_the_first_decision(
    tmp_path, monkeypatch, outcome, isolated_tenant_events
):
    from bisheng.core.context.tenant import tenant_execution_scope

    with tenant_execution_scope(7):
        await _exercise_subscription(tmp_path, monkeypatch, outcome)


async def _exercise_subscription(tmp_path, monkeypatch, outcome):
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlmodel import select
    from sqlmodel.ext.asyncio.session import AsyncSession

    from bisheng.approval.domain.models.approval_instance import (
        ApprovalActionLog,
        ApprovalException,
        ApprovalInstance,
        ApprovalOutbox,
        ApprovalTask,
    )
    from bisheng.approval.domain.repositories import approval_instance_repository as repo
    from bisheng.common.models import space_channel_member as members
    from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum, KnowledgeTypeEnum
    from bisheng.knowledge.domain.services import knowledge_space_service as ks

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/subscribe.db")
    sessions = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    member = members.SpaceChannelMember
    status = members.MembershipStatusEnum
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE knowledge (id INTEGER PRIMARY KEY, tenant_id INTEGER, user_id INTEGER, type INTEGER, auth_type VARCHAR(30))"
            )
        )
        await conn.execute(text("INSERT INTO knowledge VALUES(12, 7, 1, 3, 'APPROVAL')"))
        for model in [ApprovalInstance, ApprovalTask, ApprovalException, ApprovalOutbox, ApprovalActionLog, member]:
            await conn.run_sync(model.__table__.create)
    monkeypatch.setattr(repo, "get_async_db_session", sessions)
    monkeypatch.setattr(members, "get_async_db_session", sessions)
    service = ks.KnowledgeSpaceService(None, SimpleNamespace(user_id=42, user_name="alice", tenant_id=7))
    service.message_service = SimpleNamespace(send_generic_approval=AsyncMock())
    space = SimpleNamespace(
        id=12, user_id=1, tenant_id=7, name="QA", type=KnowledgeTypeEnum.SPACE.value, auth_type=AuthTypeEnum.APPROVAL
    )
    monkeypatch.setattr(ks.KnowledgeDao, "aquery_by_id", AsyncMock(return_value=space))
    monkeypatch.setattr(ks.UserDepartmentDao, "aget_user_primary_department", AsyncMock(return_value=None))
    monkeypatch.setattr(ks.QuotaService, "check_quota", AsyncMock())
    sync = AsyncMock()
    monkeypatch.setattr(ks.KnowledgeSpaceService, "sync_direct_space_user_permissions", sync)
    gate = service._build_space_approval_gate()
    service.approval_gate = gate
    handler = await gate.registry.get_handler("knowledge_space_subscribe_request")
    handler.resolve_approvers = AsyncMock(return_value=[55, 56] if outcome == "task_failure" else [55])
    node = SimpleNamespace(approver_config={}, node_code="review", node_name="Review", node_order=1, node_mode="or")
    gate.scenario_repository = SimpleNamespace(
        get_scenario_by_code=AsyncMock(return_value=SimpleNamespace(id=1, enabled=True, scenario_name="QA")),
        list_route_rules=AsyncMock(return_value=[]),
        get_active_flow_version=AsyncMock(return_value=SimpleNamespace(id=1)),
        list_node_definitions=AsyncMock(return_value=[node]),
    )
    gate.route_matcher = AsyncMock(
        return_value=None
        if outcome in ("exception", "exception_failure")
        else SimpleNamespace(
            id=1,
            route_type="pass" if outcome in ("outbox_failure", "before_claim", "claimed", "wrong_receipt") else "flow",
            flow_definition_id=1,
        )
    )
    monkeypatch.setattr("bisheng.database.models.audit_log.AuditLogDao.ainsert_v2", AsyncMock())
    monkeypatch.setattr(
        "bisheng.approval.domain.services.approval_notification_service.ApprovalNotificationService.notify_admins",
        AsyncMock(),
    )
    submit = repo.ApprovalInstanceRepository.submission_transaction

    @asynccontextmanager
    async def immediate_decision(row, *, prepare):
        async with submit(row, prepare=prepare) as pair:
            yield pair
        # A separate connection sees the entire submission before notifications.
        async with sessions() as db:
            persisted = (await db.exec(select(member))).one()
            assert persisted.status == status.PENDING
            if outcome in ("approve", "reject"):
                decided = (await db.exec(select(ApprovalTask))).one()
                decided.status = "approved" if outcome == "approve" else "rejected"
                await db.commit()
        if outcome == "approve":
            await handler.on_approved(row.id, row.payload_snapshot)
        elif outcome == "reject":
            await handler.on_rejected(row.id, row.payload_snapshot, "test")

    monkeypatch.setattr(repo.ApprovalInstanceRepository, "submission_transaction", staticmethod(immediate_decision))
    try:
        if outcome in (
            "task_failure",
            "outbox_failure",
            "exception_failure",
            "before_claim",
            "claimed",
            "wrong_receipt",
        ):
            from sqlalchemy import event

            from bisheng.approval.domain.services.approval_outbox_service import ApprovalOutboxService

            if outcome in ("before_claim", "claimed", "wrong_receipt"):
                with monkeypatch.context() as patcher:
                    patcher.setattr(
                        ApprovalOutboxService, "execute_outbox", AsyncMock(side_effect=RuntimeError("interrupted"))
                    )
                    with pytest.raises(RuntimeError, match="interrupted"):
                        await service.subscribe_space(12)
                async with sessions() as db:
                    record = (await db.exec(select(ApprovalOutbox))).one()
                    assert record.status == "pending"
                    if outcome == "claimed":
                        record.status = "executing"
                    elif outcome == "wrong_receipt":
                        record.payload_snapshot = {"space_id": 999}
                    await db.commit()
                if outcome != "before_claim":
                    from bisheng.common.errcode.approval import ApprovalExecutionFailedError

                    with pytest.raises(ApprovalExecutionFailedError):
                        await service.subscribe_space(12)
                    sync.assert_not_awaited()
                    return
            else:
                target = {
                    "task_failure": ApprovalTask,
                    "outbox_failure": ApprovalOutbox,
                    "exception_failure": ApprovalException,
                }[outcome]

                def interrupt(mapper, connection, row):
                    if target != ApprovalTask or row.approver_user_id == 56:
                        raise RuntimeError("interrupted")

                event.listen(target, "before_insert", interrupt)
                try:
                    with pytest.raises(RuntimeError, match="interrupted"):
                        await service.subscribe_space(12)
                finally:
                    event.remove(target, "before_insert", interrupt)
                async with sessions() as db:
                    for model in [
                        member,
                        ApprovalInstance,
                        ApprovalTask,
                        ApprovalException,
                        ApprovalOutbox,
                        ApprovalActionLog,
                    ]:
                        assert not (await db.exec(select(model))).all()
                sync.assert_not_awaited()

            result = await service.subscribe_space(12)
            async with sessions() as db:
                assert len((await db.exec(select(ApprovalInstance))).all()) == 1
                saved = (await db.exec(select(member))).one()
                if outcome in ("outbox_failure", "before_claim", "claimed", "wrong_receipt"):
                    assert result["status"] == "subscribed" and saved.status == status.ACTIVE
                    assert (await db.exec(select(ApprovalOutbox))).one().status == "success"
                    sync.assert_awaited_once()
                elif outcome == "task_failure":
                    assert {t.approver_user_id for t in (await db.exec(select(ApprovalTask))).all()} == {55, 56}
                    assert (await db.exec(select(ApprovalActionLog))).one().action == "submitted"
                else:
                    assert (await db.exec(select(ApprovalException))).one().exception_type == "route_missing"
            return

        if outcome == "rollback":
            from sqlalchemy import event

            def fail_member(*args):
                raise RuntimeError("membership unavailable")

            event.listen(member, "before_insert", fail_member)
            try:
                with pytest.raises(RuntimeError, match="membership unavailable"):
                    await service.subscribe_space(12)
            finally:
                event.remove(member, "before_insert", fail_member)
            async with sessions() as db:
                for model in [member, ApprovalInstance, ApprovalTask]:
                    assert not (await db.exec(select(model))).all()
            return

        if outcome == "tenant_change":
            async with engine.begin() as conn:
                await conn.execute(text("UPDATE knowledge SET tenant_id=8"))
            with pytest.raises(ks.SpaceNotFoundError):
                await service.subscribe_space(12)
            async with sessions() as db:
                assert not (await db.exec(select(member))).all()
                assert not (await db.exec(select(ApprovalInstance))).all()
            return

        if outcome == "stale":
            from bisheng.common.errcode.approval import ApprovalRequestAlreadyProcessedError

            async with sessions() as db:
                db.add(
                    member(
                        business_id="12",
                        business_type=members.BusinessTypeEnum.SPACE,
                        user_id=42,
                        user_role=members.UserRoleEnum.MEMBER,
                        status=status.ACTIVE,
                    )
                )
                await db.commit()
            monkeypatch.setattr(members.SpaceChannelMemberDao, "async_find_member", AsyncMock(return_value=None))
            with pytest.raises(ApprovalRequestAlreadyProcessedError):
                await service.subscribe_space(12)
            async with sessions() as db:
                assert (await db.exec(select(member))).one().status == status.ACTIVE
                assert not (await db.exec(select(ApprovalInstance))).all()
            return

        await service.subscribe_space(12)
        if outcome == "race":
            from bisheng.common.errcode.approval import ApprovalDuplicatePendingError

            # A second request passed the first duplicate check before commit.
            monkeypatch.setattr(
                repo.ApprovalInstanceRepository, "find_duplicate_active_instance", AsyncMock(return_value=None)
            )
            with pytest.raises(ApprovalDuplicatePendingError):
                await service.subscribe_space(12)
        if outcome == "duplicate":
            await service.subscribe_space(12)
        async with sessions() as db:
            saved = (await db.exec(select(member))).one()
            assert saved.status == {"approve": status.ACTIVE, "reject": status.REJECTED}.get(outcome, status.PENDING)
            assert len((await db.exec(select(ApprovalInstance))).all()) == 1
            assert len((await db.exec(select(ApprovalTask))).all()) == (0 if outcome == "exception" else 1)
        assert sync.await_count == (1 if outcome == "approve" else 0)
        assert service.message_service.send_generic_approval.await_count == (
            1 if outcome in ("race", "duplicate") else 0
        )
    finally:
        await engine.dispose()
