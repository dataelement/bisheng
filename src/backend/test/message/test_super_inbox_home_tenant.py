"""F007: a global super reads its inbox across tenants and acts in the notification's tenant."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.core.context.tenant import (
    get_current_tenant_id,
    get_visible_tenant_ids,
    is_tenant_filter_bypassed,
    tenant_execution_scope,
)
from bisheng.message.domain.models.inbox_message import InboxMessage, MessageStatusEnum, MessageTypeEnum
from bisheng.message.domain.schemas.message_schema import ApprovalActionEnum
from bisheng.message.domain.services.message_service import MessageService


def _user(is_super: bool):
    return SimpleNamespace(user_id=40, user_name="u", tenant_id=1, is_global_super=is_super)


@pytest.mark.parametrize("is_super", [True, False])
async def test_unread_count_widens_only_for_global_super(is_super):
    seen = []

    async def probe(*args, **kwargs):
        seen.append(is_tenant_filter_bypassed())
        return 0

    repository = SimpleNamespace(count_unread_by_receiver=AsyncMock(side_effect=probe))
    reads = SimpleNamespace(get_read_message_ids=AsyncMock(side_effect=probe))
    with tenant_execution_scope(1):
        await MessageService(repository, reads).get_unread_count(_user(is_super))
        assert not is_tenant_filter_bypassed()
    assert len(seen) == 4 and all(value is is_super for value in seen)


async def test_super_approval_runs_in_the_notification_tenant():
    message = InboxMessage(
        id=7,
        tenant_id=5,
        sender=3,
        receiver=[40],
        message_type=MessageTypeEnum.APPROVE,
        status=MessageStatusEnum.WAIT_APPROVE,
        action_code="request_channel",
        content=[],
    )
    lookups = []

    async def find_by_id(_):
        lookups.append(is_tenant_filter_bypassed())
        return message

    contexts = []

    class Handler:
        def get_action_code(self):
            return "request_channel"

        async def on_approved(self, *_):
            contexts.append((get_current_tenant_id(), get_visible_tenant_ids(), is_tenant_filter_bypassed()))

    repository = SimpleNamespace(
        find_by_id=AsyncMock(side_effect=find_by_id), update_message_after_approval=AsyncMock(return_value=message)
    )
    reads = SimpleNamespace(mark_as_read=AsyncMock())
    with tenant_execution_scope(1):
        await MessageService(repository, reads, [Handler()]).handle_approval(7, ApprovalActionEnum.AGREE, _user(True))
        assert get_current_tenant_id() == 1
    assert lookups[0] is True
    assert contexts == [(5, frozenset({5}), False)]
