"""Session ownership projection for an already admitted workflow execution."""

from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.common.errcode.assistant import AssistantWorkspaceUnavailableError
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.database.models.session import MessageSessionDao
from bisheng.permission.application.identity import get_current_permission_actor


async def workflow_runtime_subject(*, chat_id, workflow_id, user_id, allow_public=False):
    tenant = get_current_tenant_id()
    if not chat_id:
        return SessionSubject.natural_person(tenant_id=tenant, user_id=user_id)
    row = await MessageSessionDao.async_get_one(chat_id=chat_id)
    if row is None or row.is_delete or row.tenant_id != tenant or row.flow_id != workflow_id:
        raise AssistantWorkspaceUnavailableError()
    actor = get_current_permission_actor()
    if actor is not None and actor.subject_type == "service_account":
        if row.api_subject_type != "service_account" or row.api_subject_id != actor.subject_id:
            raise AssistantWorkspaceUnavailableError()
        return SessionSubject.service_account(
            tenant_id=tenant,
            service_account_id=actor.subject_id,
            resource_owner_user_id=row.user_id,
            external_user_id=row.external_user_id,
        )
    if row.api_subject_type == "public_v3" and allow_public and row.user_id == user_id:
        return SessionSubject.public_v3(tenant_id=tenant, operator_user_id=user_id, resource_id=workflow_id)
    subject = SessionSubject.natural_person(tenant_id=tenant, user_id=user_id)
    if not subject.matches(row):
        raise AssistantWorkspaceUnavailableError()
    return subject
