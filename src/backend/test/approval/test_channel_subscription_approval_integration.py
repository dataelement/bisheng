from types import SimpleNamespace
from unittest.mock import AsyncMock, call, patch

import pytest


@pytest.fixture(autouse=True)
def no_business_subscription_by_default(monkeypatch):
    monkeypatch.setattr(
        "bisheng.channel.domain.services.channel_service.batch_check_business_visible",
        AsyncMock(return_value={"channel-1": False}),
    )


@pytest.mark.asyncio
async def test_review_channel_subscription_uses_approval_gate_pending():
    from bisheng.channel.domain.models.channel import ChannelVisibilityEnum
    from bisheng.channel.domain.schemas.channel_manager_schema import (
        SubscribeChannelRequest,
        SubscriptionStatusEnum,
    )
    from bisheng.channel.domain.services.channel_service import ChannelService
    from bisheng.common.models.space_channel_member import (
        BusinessTypeEnum,
        MembershipStatusEnum,
        UserRoleEnum,
    )

    channel = SimpleNamespace(id="channel-1", tenant_id=7, name="资讯频道", visibility=ChannelVisibilityEnum.REVIEW)
    channel_repository = SimpleNamespace(find_channels_by_ids=AsyncMock(return_value=[channel]))
    member_repository = SimpleNamespace(
        find_membership=AsyncMock(return_value=None),
        add_member=AsyncMock(),
        update=AsyncMock(),
    )
    approval_gate = SimpleNamespace(
        request_or_pass=AsyncMock(return_value=SimpleNamespace(decision="pending", instance_id=11, task_ids=[]))
    )
    message_service = SimpleNamespace(send_generic_approval=AsyncMock())
    service = ChannelService(
        channel_repository=channel_repository,
        space_channel_member_repository=member_repository,
        channel_info_source_repository=SimpleNamespace(),
        message_service=message_service,
        approval_gate=approval_gate,
    )
    service._get_channel_actions = AsyncMock(return_value=set())
    login_user = SimpleNamespace(user_id=42, user_name="alice", tenant_id=7, is_admin=lambda: False)

    with (
        patch(
            "bisheng.channel.domain.services.channel_service.QuotaService.check_quota",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "bisheng.database.models.department.UserDepartmentDao.aget_user_primary_department",
            new=AsyncMock(return_value=None),
        ),
    ):
        status = await service.subscribe_channel(
            SubscribeChannelRequest(channel_id="channel-1"),
            login_user,
        )

    assert status == SubscriptionStatusEnum.PENDING
    member_repository.add_member.assert_awaited_once_with(
        business_id="channel-1",
        business_type=BusinessTypeEnum.CHANNEL,
        user_id=42,
        role=UserRoleEnum.MEMBER,
        status=MembershipStatusEnum.PENDING,
    )
    approval_gate.request_or_pass.assert_awaited_once()
    assert approval_gate.request_or_pass.await_args.args[0].tenant_id == channel.tenant_id
    message_service.send_generic_approval.assert_not_awaited()


@pytest.mark.asyncio
async def test_review_channel_subscription_direct_pass_waits_for_outbox_activation():
    from bisheng.channel.domain.models.channel import ChannelVisibilityEnum
    from bisheng.channel.domain.schemas.channel_manager_schema import (
        SubscribeChannelRequest,
        SubscriptionStatusEnum,
    )
    from bisheng.channel.domain.services.channel_service import ChannelService
    from bisheng.common.models.space_channel_member import MembershipStatusEnum

    channel = SimpleNamespace(id="channel-1", tenant_id=7, name="资讯频道", visibility=ChannelVisibilityEnum.REVIEW)
    membership = SimpleNamespace(id=99, status=MembershipStatusEnum.REJECTED, user_role="member")
    channel_repository = SimpleNamespace(find_channels_by_ids=AsyncMock(return_value=[channel]))
    member_repository = SimpleNamespace(
        find_membership=AsyncMock(return_value=membership),
        add_member=AsyncMock(),
        update=AsyncMock(),
    )
    approval_gate = SimpleNamespace(
        request_or_pass=AsyncMock(return_value=SimpleNamespace(decision="pass", instance_id=12))
    )
    service = ChannelService(
        channel_repository=channel_repository,
        space_channel_member_repository=member_repository,
        channel_info_source_repository=SimpleNamespace(),
        message_service=SimpleNamespace(send_generic_approval=AsyncMock()),
        approval_gate=approval_gate,
    )
    service._get_channel_actions = AsyncMock(return_value=set())
    login_user = SimpleNamespace(user_id=42, user_name="alice", tenant_id=7, is_admin=lambda: False)

    with (
        patch(
            "bisheng.channel.domain.services.channel_service.QuotaService.check_quota",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "bisheng.database.models.department.UserDepartmentDao.aget_user_primary_department",
            new=AsyncMock(return_value=None),
        ),
        patch.object(
            ChannelService,
            "sync_direct_channel_user_permissions",
            new_callable=AsyncMock,
        ) as mock_sync_permissions,
    ):
        status = await service.subscribe_channel(
            SubscribeChannelRequest(channel_id="channel-1"),
            login_user,
        )

    assert status == SubscriptionStatusEnum.PENDING
    assert membership.status == MembershipStatusEnum.PENDING
    member_repository.update.assert_awaited()
    mock_sync_permissions.assert_not_awaited()


@pytest.mark.asyncio
async def test_channel_subscribe_scenario_handler_updates_membership_states():
    from bisheng.approval.domain.services.channel_subscribe_scenario_handler import (
        ChannelSubscribeScenarioHandler,
    )
    from bisheng.common.models.space_channel_member import MembershipStatusEnum, UserRoleEnum

    membership = SimpleNamespace(id=1, status=MembershipStatusEnum.PENDING, user_id=42, user_role=UserRoleEnum.MEMBER)
    member_repository = SimpleNamespace(
        find_membership=AsyncMock(return_value=membership),
        update=AsyncMock(side_effect=lambda row: row),
        delete=AsyncMock(return_value=True),
    )
    sync_permissions = AsyncMock()
    handler = ChannelSubscribeScenarioHandler(
        space_channel_member_repository=member_repository,
        sync_permissions=sync_permissions,
    )

    payload = {"channel_id": "channel-1", "applicant_user_id": 42}
    await handler.on_approved(instance_id=1, payload_snapshot=payload)
    assert membership.status == MembershipStatusEnum.ACTIVE
    # Approval must mirror the membership into an explicit ReBAC grant.
    sync_permissions.assert_awaited_once_with(
        "channel-1",
        42,
        UserRoleEnum.MEMBER,
        is_active=True,
    )

    membership.status = MembershipStatusEnum.PENDING
    await handler.on_rejected(instance_id=1, payload_snapshot=payload, reason="reject")
    member_repository.delete.assert_awaited_once_with(1)

    await handler.on_withdrawn(instance_id=1, payload_snapshot=payload, reason="withdraw")
    assert member_repository.delete.await_args_list == [call(1), call(1)]
    assert member_repository.update.await_count == 1


@pytest.mark.asyncio
async def test_channel_subscribe_on_approved_raises_when_membership_missing():
    """A missing membership must fail loudly so the outbox is marked FAILED and an
    execute_failed exception is raised — never silently reported as success."""
    from bisheng.approval.domain.services.channel_subscribe_scenario_handler import (
        ChannelSubscribeScenarioHandler,
    )

    member_repository = SimpleNamespace(
        find_membership=AsyncMock(return_value=None),
        update=AsyncMock(),
    )
    sync_permissions = AsyncMock()
    handler = ChannelSubscribeScenarioHandler(
        space_channel_member_repository=member_repository,
        sync_permissions=sync_permissions,
    )

    payload = {"channel_id": "channel-1", "applicant_user_id": 427}
    with pytest.raises(RuntimeError):
        await handler.on_approved(instance_id=99, payload_snapshot=payload)
    sync_permissions.assert_not_awaited()


@pytest.mark.asyncio
async def test_channel_approver_sources_keep_owner_and_manager_distinct():
    from bisheng.approval.domain.services.channel_subscribe_scenario_handler import (
        ChannelSubscribeScenarioHandler,
    )

    member_repository = SimpleNamespace(find_members_by_role=AsyncMock())
    handler = ChannelSubscribeScenarioHandler(member_repository)
    req = SimpleNamespace(
        tenant_id=7,
        applicant_user_id=42,
        business_resource_id="channel-1",
        payload_snapshot={"channel_id": "channel-1"},
    )

    with patch(
        "bisheng.approval.domain.services.channel_subscribe_scenario_handler._resolve_channel_permission_roles",
        new=AsyncMock(return_value=([11], [22])),
    ):
        owners = await handler.resolve_approvers(
            {"sources": [{"type": "channel_owner"}]},
            req,
        )
        managers = await handler.resolve_approvers(
            {"sources": [{"type": "channel_manager"}]},
            req,
        )
        admins = await handler.resolve_approvers(
            {"sources": [{"type": "channel_admin"}]},
            req,
        )
        combined = await handler.resolve_approvers(
            {
                "sources": [
                    {"type": "channel_owner"},
                    {"type": "channel_manager"},
                ]
            },
            req,
        )

    assert owners == [11]
    assert managers == [22]
    assert admins == [22]
    assert combined == [11, 22]
    member_repository.find_members_by_role.assert_not_awaited()
