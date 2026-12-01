from __future__ import annotations

from typing import Any

from bisheng.approval.domain.services.channel_subscribe_scenario_handler import ChannelSubscribeScenarioHandler
from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
    KnowledgeSpaceSubscribeScenarioHandler,
)
from bisheng.approval.domain.services.menu_access_handler import MenuAccessApprovalHandler
from bisheng.common.models.space_channel_member import BusinessTypeEnum, SpaceChannelMemberDao
from bisheng.common.repositories.implementations.space_channel_member_repository_impl import (
    SpaceChannelMemberRepositoryImpl,
)
from bisheng.core.database import get_async_db_session


async def build_runtime_handler(scenario_code: str) -> Any:
    if scenario_code == "menu_access_request":
        return MenuAccessApprovalHandler()
    if scenario_code == "channel_subscribe_request":
        from bisheng.channel.domain.services.channel_service import ChannelService

        return ChannelSubscribeScenarioHandler(
            _AsyncSpaceChannelMembershipAdapter(),
            sync_permissions=ChannelService.sync_direct_channel_user_permissions,
        )
    if scenario_code == "knowledge_space_subscribe_request":
        from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService

        return KnowledgeSpaceSubscribeScenarioHandler(
            find_member=SpaceChannelMemberDao.async_find_member,
            update_member=SpaceChannelMemberDao.update,
            sync_permissions=KnowledgeSpaceService.sync_direct_space_user_permissions,
        )
    if scenario_code == "knowledge_space_upload_request":
        # F027: the handler carries no request state; the batch it acts on is
        # looked up by instance id, so one instance per call is enough.
        from bisheng.approval.domain.services.knowledge_space_upload_scenario_handler import (
            KnowledgeSpaceUploadScenarioHandler,
        )

        return KnowledgeSpaceUploadScenarioHandler()
    if scenario_code == "app_publish_request":
        # Imported inside the branch: the factory is reached from the API
        # process, the Celery worker and the withdraw path, and only one of
        # those has any reason to pull in the publish pipeline.
        #
        # A **new instance every call** is load bearing, not tidiness: the
        # handler carries the self-approval flag of the request it resolved
        # (F055 design D7), and a shared instance would leak it between two
        # concurrent releases.
        from bisheng.app_publish.domain.services.app_publish_scenario_handler import AppPublishScenarioHandler

        return AppPublishScenarioHandler()
    raise KeyError(f"handler not registered for scenario_code={scenario_code}")


async def read_current_scenario_detail(instance, login_user, *, management: bool = False) -> dict:
    """Optional current decoration, called only after the existing read guards."""
    if instance.scenario_code != "app_publish_request":
        return {}
    handler = await build_runtime_handler(instance.scenario_code)
    return {
        "current_visibility": await handler.read_current_detail(
            instance=instance, login_user=login_user, management=management
        )
    }


class _AsyncSpaceChannelMembershipAdapter:
    async def find_membership(self, business_id: str, business_type: BusinessTypeEnum, user_id: int):
        async with get_async_db_session() as session:
            repository = SpaceChannelMemberRepositoryImpl(session)
            # Activation must locate the PENDING membership (not just ACTIVE) to flip it to ACTIVE.
            return await repository.find_membership(
                business_id=business_id,
                business_type=business_type,
                user_id=user_id,
                include_inactive=True,
            )

    async def update(self, membership):
        return await SpaceChannelMemberDao.update(membership)

    async def delete(self, membership_id: int) -> bool:
        async with get_async_db_session() as session:
            repository = SpaceChannelMemberRepositoryImpl(session)
            return await repository.delete(membership_id)


async def eligible_scenario_candidates(instance, candidate_ids):
    if instance.scenario_code != "app_publish_request":
        return list(candidate_ids)
    from types import SimpleNamespace

    handler = await build_runtime_handler(instance.handler_key or instance.scenario_code)
    req = SimpleNamespace(
        instance_id=instance.id,
        tenant_id=instance.tenant_id,
        applicant_user_id=instance.applicant_user_id,
        business_key=instance.business_key,
        payload_snapshot=instance.payload_snapshot or {},
        business_resource_id=instance.business_resource_id,
    )
    result = await handler.validate_approver_candidates(req, candidate_ids)
    return result


async def manual_candidate_policy(instance):
    """Use the same application policy as submission; no candidate-specific FGA calls."""
    if instance.scenario_code != "app_publish_request":
        return None
    from types import SimpleNamespace

    handler = await build_runtime_handler(instance.handler_key or instance.scenario_code)
    return await handler.approver_candidate_policy(
        SimpleNamespace(
            instance_id=instance.id,
            tenant_id=instance.tenant_id,
            applicant_user_id=instance.applicant_user_id,
            business_resource_id=instance.business_resource_id,
            payload_snapshot=instance.payload_snapshot or {},
        )
    )


async def validate_scenario_candidates(instance, candidate_ids):
    from bisheng.common.errcode.approval import ApprovalRequestPermissionDeniedError

    result = await eligible_scenario_candidates(instance, candidate_ids)
    if set(result) != set(candidate_ids):
        raise ApprovalRequestPermissionDeniedError()
    return result
