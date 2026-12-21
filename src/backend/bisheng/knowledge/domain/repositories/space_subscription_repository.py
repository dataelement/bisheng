"""Stage the pending member in the transaction that creates the approval."""

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.errcode.approval import ApprovalRequestAlreadyProcessedError
from bisheng.common.errcode.knowledge_space import SpaceNotFoundError
from bisheng.common.models.space_channel_member import (
    BusinessTypeEnum,
    MembershipStatusEnum,
    SpaceChannelMember,
    UserRoleEnum,
)
from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum, Knowledge, KnowledgeTypeEnum


async def stage_space_subscription(
    session: AsyncSession, *, tenant_id: int, space_id: int, user_id: int, previous_status: MembershipStatusEnum | None
) -> None:
    # A first subscription has no member to lock. The space also establishes
    # tenant ownership because the membership row has no tenant column.
    space = (
        select(Knowledge.id)
        .where(
            Knowledge.id == space_id,
            Knowledge.tenant_id == tenant_id,
            Knowledge.type == KnowledgeTypeEnum.SPACE.value,
            Knowledge.auth_type == AuthTypeEnum.APPROVAL,
            Knowledge.user_id != user_id,
        )
        .with_for_update()
    )
    if (await session.exec(space)).first() is None:
        raise SpaceNotFoundError()
    query = (
        select(SpaceChannelMember)
        .where(
            SpaceChannelMember.business_id == str(space_id),
            SpaceChannelMember.business_type == BusinessTypeEnum.SPACE,
            SpaceChannelMember.user_id == user_id,
        )
        .with_for_update()
    )
    member = (await session.exec(query)).one_or_none()
    if member is None:
        member = SpaceChannelMember(business_id=str(space_id), business_type=BusinessTypeEnum.SPACE, user_id=user_id)
    elif member.status != previous_status and member.status != MembershipStatusEnum.PENDING:
        # An approval, withdrawal or rejection won the race. A stale click
        # must not demote an active member or reopen a completed application.
        raise ApprovalRequestAlreadyProcessedError()
    member.status = MembershipStatusEnum.PENDING
    member.user_role = UserRoleEnum.MEMBER
    session.add(member)
