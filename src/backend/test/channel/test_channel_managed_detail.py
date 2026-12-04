"""Channel detail follows the verified management tenant, retaining the real actor."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from bisheng.channel.api.dependencies import get_channel_service
from bisheng.channel.api.endpoints.channel_manager import router
from bisheng.channel.domain.models.channel import Channel
from bisheng.channel.domain.repositories.implementations.channel_repository_impl import ChannelRepositoryImpl
from bisheng.channel.domain.schemas.channel_manager_schema import MyChannelQueryRequest, QueryTypeEnum
from bisheng.channel.domain.services import channel_service as module
from bisheng.channel.domain.services.channel_service import ChannelService
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.channel import ChannelAccessDeniedError, ChannelNotFoundError
from bisheng.common.models.space_channel_member import SpaceChannelMember
from bisheng.common.repositories.implementations.space_channel_member_repository_impl import (
    SpaceChannelMemberRepositoryImpl,
)
from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import tenant_filter
from test.fixtures.managed_tenant import managed_db as managed_db
from test.fixtures.managed_tenant import management_scope


@pytest.fixture
async def channels(monkeypatch, managed_db):
    monkeypatch.setattr(
        tenant_filter, "_tenant_aware_tables", tenant_filter._tenant_aware_tables | {Channel.__tablename__}
    )
    await managed_db.create(Channel, SpaceChannelMember)
    with bypass_tenant_filter():
        async with managed_db.sessions() as session, session.begin():
            session.add_all(
                Channel(
                    id=f"channel-{tenant}", tenant_id=tenant, user_id=3, name=f"Tenant {tenant}", visibility="private"
                )
                for tenant in (1, 60, 61)
            )
    monkeypatch.setattr(module.ArticleCountCache, "get_main_count", AsyncMock(return_value=0))
    monkeypatch.setattr(module.ChannelUserPinDao, "list_pinned_channel_ids", AsyncMock(return_value=set()))
    async with managed_db.sessions() as session:
        service = ChannelService(
            channel_repository=ChannelRepositoryImpl(session),
            space_channel_member_repository=SpaceChannelMemberRepositoryImpl(session),
            channel_info_source_repository=SimpleNamespace(),
            article_es_service=SimpleNamespace(count_articles=AsyncMock()),
        )
        service._channel_creator_display = AsyncMock(return_value=({}, {}))
        service._get_channel_actions = AsyncMock(return_value={"visible"})
        service._has_channel_subscription_access = AsyncMock(return_value=False)
        yield service


@pytest.mark.parametrize("home,target", [(1, 1), (1, 60), (60, 60)])
async def test_created_channel_opens_via_http_in_selected_tenant(channels, home, target):
    user = UserPayload(user_id=3, tenant_id=home, user_role=[], is_global_super=home == 1)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1/channel")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    app.dependency_overrides[get_channel_service] = lambda: channels
    with management_scope(home=home, target=target):
        listed = await channels.get_my_channels(MyChannelQueryRequest(query_type=QueryTypeEnum.CREATED), user)
        assert [item.id for item in listed] == [f"channel-{target}"]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(f"/api/v1/channel/manager/{listed[0].id}")
        assert response.status_code == 200
        body = response.json()
        assert body["status_code"] == 200
        assert body["data"]["id"] == f"channel-{target}"
        assert body["data"]["actions"] == ["visible"]
        assert body["data"]["subscription_status"] == "not_subscribed"
        assert body["data"]["knowledge_sync"] is None
        assert user.tenant_id == home
        channels._get_channel_actions.assert_awaited_once_with(f"channel-{target}", user)


@pytest.mark.parametrize("home,target,foreign", [(1, 60, 1), (1, 60, 61), (60, 60, 1), (61, 61, 60)])
async def test_foreign_channel_is_rejected_before_members_or_permissions(channels, home, target, foreign, monkeypatch):
    members = AsyncMock(side_effect=AssertionError("Foreign channel members must not be loaded"))
    monkeypatch.setattr(channels.space_channel_member_repository, "find_membership_split", members)
    user = UserPayload(user_id=3, tenant_id=home, user_role=[], is_global_super=home == 1)
    # A broad SQL candidate scope must not turn a stale/foreign id into a valid target.
    with management_scope(home=home, target=target), bypass_tenant_filter(), pytest.raises(ChannelNotFoundError):
        await channels.get_channel_detail(f"channel-{foreign}", user)
    members.assert_not_awaited()
    channels._get_channel_actions.assert_not_awaited()


async def test_selected_tenant_does_not_replace_private_channel_permission(channels):
    channels._get_channel_actions.return_value = set()
    user = UserPayload(user_id=7, tenant_id=60, user_role=[])
    with management_scope(home=60, target=60), pytest.raises(ChannelAccessDeniedError):
        await channels.get_channel_detail("channel-60", user)
    channels._get_channel_actions.assert_awaited_once_with("channel-60", user)
