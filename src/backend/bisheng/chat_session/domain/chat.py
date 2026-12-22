import asyncio
import json
import re
from typing import TYPE_CHECKING

from loguru import logger
from sqlmodel import col, select

from bisheng.api.services.audit_log import AuditLogService
from bisheng.api.services.workflow import WorkFlowService
from bisheng.api.v1.schema.base_schema import PageList
from bisheng.api.v1.schema.chat_schema import AppChatList
from bisheng.api.v1.schema.workflow import WorkflowEventType
from bisheng.api.v1.schemas import ChatList
from bisheng.chat_session.domain.repositories.workflow_file_repository import WorkflowFileRepository
from bisheng.chat_session.domain.services.chat_message_service import _resolve_leaf_tenant_id
from bisheng.chat_session.domain.services.workflow_file_service import WorkflowFileService
from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.chat_session.utils import get_session_app_type
from bisheng.common.constants.enums.telemetry import BaseTelemetryTypeEnum
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import NotFoundError, UnAuthorizedError
from bisheng.common.schemas.telemetry.event_data_schema import DeleteMessageSessionEventData, NewMessageSessionEventData
from bisheng.common.services import telemetry_service
from bisheng.common.services.base import BaseService
from bisheng.core.context.tenant import bypass_tenant_filter, bypass_tenant_filter_if
from bisheng.core.logger import trace_id_var
from bisheng.core.storage.chat_attachment import chat_object_prefix
from bisheng.core.storage.minio.minio_manager import get_minio_storage
from bisheng.database.models.assistant import AssistantDao
from bisheng.database.models.flow import FlowDao, FlowType
from bisheng.database.models.mark_record import MarkRecordDao, MarkRecordStatus
from bisheng.database.models.message import ChatMessage, ChatMessageDao
from bisheng.database.models.session import MessageSession, MessageSessionDao, SensitiveStatus
from bisheng.database.models.user_group import UserGroupDao
from bisheng.user.application.avatar import read_visible_user_avatar_urls
from bisheng.user.application.runtime_identity import read_current_person_facts
from bisheng.user.domain.models.user import UserDao
from bisheng.workflow.domain.repositories.history_repository import WorkflowHistoryRepository

if TYPE_CHECKING:
    from bisheng.api.v1.schema.chat_schema import ChatMessageHistoryResponse
    from bisheng.workstation.domain.schemas.workstation_schema import WorkstationMessage


def _message_author(message: ChatMessage) -> tuple[int, int] | None:
    if message.is_bot or not message.tenant_id or not message.user_id:
        return None
    return message.tenant_id, message.user_id


def slides_preview_key(object_name: str) -> str:
    """Where the PDF preview of a kept slide deck is cached: next to the deck."""
    return f"{object_name}.preview.pdf"


class ChatSessionService:
    """Chat session lifecycle services."""

    @staticmethod
    async def get_chat_history(
        chat_id: str,
        flow_id: str,
        message_id: str | None = None,
        page_size: int | None = 20,
        *,
        read_scope=None,
        include_audit_avatars: bool = False,
    ) -> list["ChatMessageHistoryResponse"]:
        """Retrieve chat history for a user."""
        if read_scope is not None:
            with read_scope:
                return await ChatSessionService.get_chat_history(
                    chat_id, flow_id, message_id, page_size, include_audit_avatars=include_audit_avatars
                )
        from bisheng.api.v1.schema.chat_schema import ChatMessageHistoryResponse

        if not chat_id or not flow_id:
            return []
        session_info = await MessageSessionDao.async_get_one(chat_id=chat_id)
        if not session_info or session_info.is_delete or session_info.flow_id != flow_id:
            return []

        history = await ChatMessageDao.afilter_message_by_chat_id(
            chat_id=chat_id, flow_id=flow_id, message_id=message_id, page_size=page_size
        )
        if history:
            from bisheng.citation.domain.repositories.implementations.message_citation_repository_impl import (
                MessageCitationRepositoryImpl,
            )
            from bisheng.citation.domain.services.citation_prompt_helper import serialize_citation_items_for_page
            from bisheng.citation.domain.services.citation_registry_service import CitationRegistryService
            from bisheng.core.database import get_async_db_session

            user_info = await UserDao.aget_user(user_id=session_info.user_id)
            response = ChatMessageHistoryResponse.from_chat_message_objs(history, user_info, session_info)
            async with get_async_db_session() as session:
                registry = CitationRegistryService(MessageCitationRepositoryImpl(session))
                citations = await registry.list_message_citations_grouped([message.id for message in history])
            for entry in response:
                entry.citations = serialize_citation_items_for_page(citations.get(entry.id, []))
            if include_audit_avatars:
                authors = [
                    _message_author(message) if message.tenant_id == session_info.tenant_id else None
                    for message in history
                ]
                avatars = await read_visible_user_avatar_urls(author for author in authors if author)
                other_ids = {author[1] for author in authors if author and author[1] != session_info.user_id}
                other_facts = await read_current_person_facts(other_ids) if other_ids else {}
                other_names = {
                    user_id: facts["name"]
                    for user_id, facts in other_facts.items()
                    if facts["state"] == "active" and facts["tenant_id"] == session_info.tenant_id
                }
                for entry, message, author in zip(response, history, authors, strict=True):
                    if not message.is_bot and message.user_id and message.user_id != session_info.user_id:
                        entry.user_name = other_names.get(message.user_id) if author else None
                    if author:
                        entry.user_avatar = avatars.get(author)
            return response
        return []

    @staticmethod
    async def get_audit_workstation_messages(chat_id: str) -> list["WorkstationMessage"]:
        from bisheng.workstation.domain.schemas.workstation_schema import WorkstationMessage

        messages = await ChatMessageDao.aget_messages_by_chat_id(chat_id=chat_id, limit=1000)
        if not messages:
            # The audit endpoint already verifies that this session exists and is in scope.
            return []
        authors = [_message_author(message) for message in messages]
        avatars = await read_visible_user_avatar_urls(author for author in authors if author)
        return [
            await WorkstationMessage.from_chat_message(message, user_avatar=avatars.get(author) if author else None)
            for message, author in zip(messages, authors, strict=True)
        ]

    @staticmethod
    async def get_session_info(
        chat_id: str,
        subject: SessionSubject | None = None,
        *,
        read_scope=None,
    ) -> MessageSession | None:
        """Get session details with logo URL resolved."""
        if read_scope is not None:
            with read_scope:
                return await ChatSessionService.get_session_info(chat_id, subject)
        res = await MessageSessionDao.async_get_one(chat_id)
        if res and res.is_delete:
            res = None
        if subject is not None and (res is None or not subject.matches(res)):
            raise NotFoundError.http_exception()
        if res:
            res.flow_logo = WorkFlowService.get_logo_share_link(res.flow_logo)
        return res

    @staticmethod
    async def get_subject_session(chat_id: str, subject: SessionSubject) -> MessageSession:
        session = await MessageSessionDao.async_get_one(chat_id)
        if session is None or not subject.matches(session):
            raise NotFoundError.http_exception()
        return session

    @staticmethod
    async def get_subject_session_if_exists(
        chat_id: str,
        subject: SessionSubject,
    ) -> MessageSession | None:
        session = await MessageSessionDao.async_get_one(chat_id)
        if session is not None and not subject.matches(session):
            raise NotFoundError.http_exception()
        return session

    @staticmethod
    async def get_public_session_for_resolution(chat_id: str) -> MessageSession | None:
        """Resolve a public-v3 row, allowing an unpersisted draft to have no title."""

        with bypass_tenant_filter():
            session = await MessageSessionDao.async_get_one(chat_id)
        if session is None:
            return None
        if session.is_delete or session.api_subject_type != "public_v3":
            raise NotFoundError.http_exception()
        return session

    @staticmethod
    async def create_subject_session(
        session: MessageSession,
        subject: SessionSubject,
    ) -> MessageSession:
        return await MessageSessionDao.async_insert_one(subject.stamp(session))

    @staticmethod
    async def rename_session(conversation_id: str, name: str, login_user: UserPayload) -> None:
        """Rename a chat session."""
        await ChatSessionService._own_conversation_or_raise(conversation_id, login_user)
        await MessageSessionDao.update_session_name(conversation_id, name)

    @staticmethod
    async def create_owned_project_session(session, login_user, project_id):
        """Insert a new natural-person session and its project membership atomically."""
        from bisheng.chat_session.domain.repositories.project_session_repository import ProjectSessionRepository
        from bisheng.chat_session.domain.schemas.projects import ProjectActor
        from bisheng.common.errcode.chat import ProjectInputError
        from bisheng.database.models.org_snapshot import astamp_session

        actor = ProjectActor(tenant_id=login_user.tenant_id, user_id=login_user.user_id)
        if session.api_subject_type is not None:
            raise ProjectInputError()
        session = SessionSubject.natural_person(tenant_id=actor.tenant_id, user_id=actor.user_id).stamp(session)
        # Preserve the preparation otherwise done by async_insert_one before
        # entering the atomic project/session transaction.
        if not session.group_ids:
            session.group_ids = [group.group_id for group in await UserGroupDao.aget_user_group(actor.user_id)]
        await astamp_session(session)
        await asyncio.to_thread(ProjectSessionRepository.create, actor, session, str(project_id))
        return session

    @staticmethod
    async def _own_conversation_or_raise(chat_id: str, login_user: UserPayload) -> MessageSession:
        """Load a conversation, refusing anyone who doesn't own it."""
        subject = SessionSubject.natural_person(
            tenant_id=_resolve_leaf_tenant_id(login_user),
            user_id=login_user.user_id,
        )
        return await ChatSessionService.get_subject_session(chat_id, subject)

    @staticmethod
    def _attachments_of(messages: list) -> list[dict]:
        """Every attachment recorded across a conversation's messages."""
        attachments = []
        for message in messages:
            if not message.files:
                continue
            try:
                files = json.loads(message.files)
            except (TypeError, ValueError):
                logger.warning("unparsable files payload on message of chat {}", getattr(message, "chat_id", "?"))
                continue
            attachments.extend(f for f in files or [] if isinstance(f, dict))
        return attachments

    @staticmethod
    def owns_attachment_key(key: object, owner) -> bool:
        """Only permanent uploads and answer copies in the session owner's partition."""
        if not isinstance(key, str):
            return False
        kind = getattr(owner, "api_subject_type", None)
        if kind is None:
            partition = str(owner.user_id)
        elif kind == "service_account" and owner.api_subject_id:
            partition = SessionSubject.service_account(
                tenant_id=owner.tenant_id,
                service_account_id=owner.api_subject_id,
                resource_owner_user_id=owner.user_id,
                external_user_id=owner.external_user_id,
            ).storage_partition
        elif kind == "public_v3" and owner.flow_id:
            partition = SessionSubject.public_v3(
                tenant_id=owner.tenant_id, operator_user_id=owner.user_id, resource_id=owner.flow_id
            ).storage_partition
        else:
            return False
        prefix = chat_object_prefix(partition)
        # Accept tenant-qualified answers without treating chat/{tenant}/{other_user}/ as our uploads.
        tenant_prefix = chat_object_prefix(f"{owner.tenant_id}/{partition}")
        if key.startswith(f"{tenant_prefix}answers/"):
            prefix = tenant_prefix
        return key.startswith(prefix) and bool(
            re.fullmatch(r"(?:answers/[\w-]+/)?[\w-]+(?:\.\w+)?", key[len(prefix) :])
        )

    @staticmethod
    def _attachment_objects(messages: list, owner) -> list[dict]:
        attachments = ChatSessionService._attachments_of(messages)
        return [
            *[item for item in attachments if ChatSessionService.owns_attachment_key(item.get("object_name"), owner)],
            *[
                {**asset, "_workflow_image": True}
                for attachment in attachments
                for asset in (attachment.get("derived_assets") or [])
                if isinstance(asset, dict)
                and not getattr(owner, "api_subject_type", None)
                and WorkflowFileService.is_owned_image(asset, owner.tenant_id, owner.user_id)
            ],
        ]

    @staticmethod
    async def _remove_attachments(chat_id: str) -> None:
        """Drop the files a deleted conversation was holding.

        Deletion is a soft delete with no way back, so the files have no reader
        left. Best-effort on purpose: failing to reach storage must not leave
        the user staring at a conversation that refuses to disappear.
        """
        try:
            messages = await WorkflowFileRepository.attachment_messages(chat_id)
            owner = await MessageSessionDao.async_get_one(chat_id)
            if owner is None:
                return
            object_names = {
                f["object_name"]
                for f in ChatSessionService._attachment_objects(messages, owner)
                if f.get("object_name")
            }
            if not object_names:
                return
            minio_client = await get_minio_storage()
            # A deck may also hold the PDF its preview was converted to.
            object_names |= {slides_preview_key(n) for n in object_names if n.lower().endswith((".ppt", ".pptx"))}
            for object_name in object_names:
                try:
                    await minio_client.remove_object(object_name=object_name)
                except Exception:
                    logger.exception("failed to remove attachment {} of chat {}", object_name, chat_id)
        except Exception:
            logger.exception("failed to clean up attachments of chat {}", chat_id)

    @staticmethod
    async def resolve_attachment_url(
        chat_id: str, file_id: str, login_user: UserPayload, *, alias_key: str | None = None
    ) -> str:
        """Issue a fresh link for one attachment of one conversation.

        The link handed out at upload time expires, so the client comes back
        here when it renders. The object name is read from what we stored on the
        conversation's messages and never taken from the caller -- signing a
        caller-supplied name would open the whole bucket to anyone with an
        account.

        ``alias_key`` (F004): when no stored attachment has this ``file_id``, the
        newest one whose ``alias_key`` field equals it is signed instead. The
        unified runtime passes ``workspace_file_id``: the id a generated file had
        in the live events of its run, kept on the answer's copy.
        """
        owner = await ChatSessionService._own_conversation_or_raise(chat_id, login_user)
        return await ChatSessionService._sign_attachment(chat_id, file_id, owner, alias_key=alias_key)

    @staticmethod
    async def resolve_audit_attachment_url(chat_id: str, file_id: str) -> str:
        """Sign a code-interpreter file of a conversation for an auditor.

        The caller has already checked the audit scope. User uploads are not
        part of what an auditor may download, so only generated files are found.
        """
        owner = await MessageSessionDao.async_get_one(chat_id)
        if owner is None:
            raise NotFoundError.http_exception()
        return await ChatSessionService._sign_attachment(chat_id, file_id, owner, only_source="code_interpreter")

    @staticmethod
    async def _sign_attachment(
        chat_id: str, file_id: str, owner, *, only_source: str | None = None, alias_key: str | None = None
    ) -> str:
        object_name = await ChatSessionService._attachment_object_name(
            chat_id, file_id, owner, only_source=only_source, alias_key=alias_key
        )
        minio_client = await get_minio_storage()
        return await minio_client.get_share_link(object_name)

    @staticmethod
    async def _attachment_object_name(
        chat_id: str, file_id: str, owner, *, only_source: str | None = None, alias_key: str | None = None
    ) -> str:
        """Object name of one attachment, read from the conversation's own rows, or NotFound."""
        messages = await WorkflowFileRepository.attachment_messages(chat_id)
        attachments = ChatSessionService._attachment_objects(messages, owner)
        for attachment in attachments:
            if str(attachment.get("file_id")) != str(file_id):
                continue
            if only_source is not None and attachment.get("source") != only_source:
                continue
            object_name = attachment.get("object_name")
            if attachment.get("_workflow_image") and attachment.get("state") != "ready":
                raise NotFoundError.http_exception()
            if not object_name:
                # Written before attachments were made permanent: the file is
                # gone with the temp bucket. Say so rather than guess.
                break
            return object_name
        else:
            if alias_key:
                # No attachment has this id. Rows are in insertion order, so the
                # last match is the newest answer that kept a copy of that file.
                for attachment in reversed(attachments):
                    if str(attachment.get(alias_key) or "") != str(file_id) or attachment.get("_workflow_image"):
                        continue
                    if only_source is not None and attachment.get("source") != only_source:
                        continue
                    if not attachment.get("object_name"):
                        continue
                    return attachment["object_name"]

        raise NotFoundError.http_exception()

    @staticmethod
    async def slides_preview(
        chat_id: str, file_id: str, login_user: UserPayload, share_link=None, *, alias_key: str | None = None
    ) -> dict:
        """PDF preview of a ``.ppt``/``.pptx`` kept on a conversation.

        The reader is the conversation owner, or anyone holding a share link to
        this conversation -- the same rule as reading its messages. The deck is
        found on the conversation's own rows, never taken from the caller.
        """
        from bisheng.linsight.domain.services.artifact_preview_service import is_slide_key, preview_slides_as_pdf

        shared = share_link is not None and share_link.resource_id == chat_id
        if shared:
            with bypass_tenant_filter():
                owner = await MessageSessionDao.async_get_one(chat_id)
            if owner is None or owner.is_delete:
                raise NotFoundError.http_exception()
        else:
            owner = await ChatSessionService._own_conversation_or_raise(chat_id, login_user)
        with bypass_tenant_filter_if(shared):
            object_name = await ChatSessionService._attachment_object_name(chat_id, file_id, owner, alias_key=alias_key)
        if not is_slide_key(object_name):
            raise NotFoundError.http_exception()
        return await preview_slides_as_pdf(
            object_name,
            preview_key=slides_preview_key(object_name),
            lock_id=f"chat:{chat_id}:{file_id}",
            log_tag=f"chat_id={chat_id} file_id={file_id}",
        )

    @staticmethod
    async def delete_session(chat_id: str, login_user: UserPayload, request_ip: str) -> None:
        """Delete a session with audit logging and telemetry."""
        session_chat = await MessageSessionDao.async_get_one(chat_id)

        if not session_chat:
            return
        if (
            session_chat.user_id != login_user.user_id
            or session_chat.tenant_id != _resolve_leaf_tenant_id(login_user)
            or session_chat.api_subject_type is not None
        ):
            raise NotFoundError.http_exception()
        if session_chat.is_delete:
            # Keep manifests after soft deletion so a failed object removal can be retried.
            await ChatSessionService._remove_attachments(chat_id)
            return

        if session_chat.flow_type == FlowType.ASSISTANT.value:
            assistant_info = await AssistantDao.aget_one_assistant(session_chat.flow_id)
            if assistant_info:
                await AuditLogService.delete_chat_assistant(login_user, request_ip, assistant_info)
        elif session_chat.flow_type == FlowType.WORKSTATION.value:
            await AuditLogService.delete_chat_message(login_user, request_ip, session_chat)
        else:
            flow_info = next(iter(await WorkflowHistoryRepository.aget_by_ids([session_chat.flow_id])), None)
            if flow_info and flow_info.flow_type == FlowType.WORKFLOW.value:
                await AuditLogService.delete_chat_workflow(login_user, request_ip, flow_info)

        await WorkflowFileRepository.soft_delete_owned_session(
            chat_id, user_id=login_user.user_id, tenant_id=session_chat.tenant_id
        )
        from bisheng.assistant.application.runtime import AssistantRuntimeApplication

        try:
            await AssistantRuntimeApplication().close_chat(chat_id)
        except Exception:
            # The committed parent tombstone already revokes every file request
            # and publication. The periodic owner retries workspace reclamation.
            logger.exception("assistant workspace close deferred chat={}", chat_id)
        await ChatSessionService._remove_attachments(chat_id)

        await telemetry_service.log_event(
            user_id=login_user.user_id,
            event_type=BaseTelemetryTypeEnum.DELETE_MESSAGE_SESSION,
            trace_id=trace_id_var.get(),
            event_data=DeleteMessageSessionEventData(session_id=chat_id),
        )

    @staticmethod
    def get_app_chat_list(
        *,
        login_user: UserPayload,
        keyword: str | None = None,
        mark_user: str | None = None,
        mark_status: int | None = None,
        task_id: int | None = None,
        flow_type: int | None = None,
        page_num: int = 1,
        page_size: int = 20,
    ) -> PageList:
        """Get app chat list with mark/annotation filtering for admin tasks."""
        group_flow_ids: list = []
        flow_ids: list = []
        user_ids: list = []

        from bisheng.utils.async_utils import run_async_safe

        if task_id:
            from bisheng.chat_session.domain.services.mark_read_authorization import require_mark_task_reader

            task = run_async_safe(require_mark_task_reader(task_id, login_user))
            group_flow_ids = [value.strip() for value in task.app_id.split(",") if value.strip()]
            if not group_flow_ids:
                return PageList(list=[], total=0)

        if keyword:
            flows = WorkflowHistoryRepository.search_by_name(keyword)
            assistants, _ = AssistantDao.get_all_assistants(name=keyword, page=0, limit=0)
            users = UserDao.search_user_by_name(user_name=keyword)
            if flows:
                flow_ids = [flow.id for flow in flows]
            if assistants:
                flow_ids.extend([assistant.id for assistant in assistants])
            if user_ids:
                user_ids = [user.user_id for user in users]
            if not flow_ids and not user_ids:
                return PageList(list=[], total=0)

        if group_flow_ids:
            if flow_ids and keyword:
                flow_ids = sorted(set(flow_ids) & set(group_flow_ids))
                if not flow_ids:
                    return PageList(list=[], total=0)
            else:
                flow_ids = group_flow_ids

        res = MessageSessionDao.filter_session(flow_ids=flow_ids, user_ids=user_ids, include_delete=False)
        from bisheng.chat_session.domain.services.session_read_authorization import require_session_read

        authorized = []
        for session in res:
            if task_id:
                if session.is_delete or session.tenant_id != task.tenant_id or session.flow_id not in group_flow_ids:
                    continue
            else:
                try:
                    run_async_safe(require_session_read(session, login_user))
                except UnAuthorizedError:
                    continue
            if flow_type is None or session.flow_type == flow_type:
                authorized.append(session)
        res = authorized
        total = len(res)

        chat_status_ids = [one.chat_id for one in res]
        chat_status_ids = MarkRecordDao.filter_records(task_id=task_id, chat_ids=chat_status_ids)
        chat_status_ids = {one.session_id: one for one in chat_status_ids}

        result = []
        for one in res:
            tmp = AppChatList(
                chat_id=one.chat_id,
                flow_id=one.flow_id,
                flow_name=one.flow_name,
                flow_type=one.flow_type,
                user_id=one.user_id,
                user_name=str(one.user_id),
                create_time=one.create_time,
                like_count=one.like,
                dislike_count=one.dislike,
                copied_count=one.copied,
                mark_status=MarkRecordStatus.DEFAULT.value,
                mark_user=None,
            )
            if mark_info := chat_status_ids.get(one.chat_id):
                tmp.mark_id = mark_info.create_id
                tmp.mark_status = mark_info.status if mark_info.status is not None else 1
                tmp.mark_user = mark_info.create_user
            if mark_status:
                if mark_status != tmp.mark_status:
                    continue
            if mark_user:
                users = [int(u) for u in mark_user.split(",")]
                if tmp.mark_id not in users:
                    continue
            result.append(tmp)

        total = len(result)
        result = result[(page_num - 1) * page_size : page_num * page_size]
        return PageList(list=result, total=total)

    @staticmethod
    def get_subject_session_list(
        subject: SessionSubject,
        page: int = 1,
        limit: int = 10,
    ) -> list[ChatList]:
        """List daily chat and linsight sessions for a user, sorted by update_time descending."""
        allowed_flow_types = [FlowType.WORKSTATION.value, FlowType.LINSIGHT.value]
        statement = subject.filter_statement(select(MessageSession)).where(
            col(MessageSession.flow_type).in_(allowed_flow_types)
        )
        statement = statement.order_by(col(MessageSession.update_time).desc())
        res = MessageSessionDao.get_statement_results_sync(statement, page=page, limit=limit)

        if not res:
            return []

        chat_ids = [one.chat_id for one in res]
        latest_messages = ChatMessageDao.get_latest_message_by_chat_ids(
            chat_ids,
            exclude_category=WorkflowEventType.UserInput.value,
        )
        latest_messages = {one.chat_id: one for one in latest_messages}

        return [
            ChatList(
                chat_id=one.chat_id,
                flow_id=one.flow_id,
                flow_name=one.flow_name,
                flow_type=one.flow_type,
                name=one.name,
                logo=BaseService.get_logo_share_link(one.flow_logo) if one.flow_logo else "",
                latest_message=latest_messages.get(one.chat_id, None),
                create_time=one.create_time,
                update_time=one.update_time,
            )
            for one in res
        ]

    @staticmethod
    def get_user_session_list(
        login_user: UserPayload,
        page: int = 1,
        limit: int = 10,
    ) -> list[ChatList]:
        subject = SessionSubject.natural_person(
            tenant_id=_resolve_leaf_tenant_id(login_user),
            user_id=login_user.user_id,
        )
        return ChatSessionService.get_subject_session_list(subject, page, limit)

    @staticmethod
    def get_or_create_session(
        chat_id: str,
        flow_id: str,
        login_user: UserPayload,
        request_ip: str,
        *,
        resource=None,
    ) -> MessageSession | None:
        """Get or create a session for Gateway's violation-message logging.

        Called by ``ChatMessageService.add_qa_messages`` when Gateway persists a
        violation Q&A record. New sessions are intentionally marked as
        ``SensitiveStatus.VIOLATIONS``; existing sessions are returned unchanged.

        F017 §5.4: new MessageSession rows carry ``tenant_id = user's leaf
        tenant`` (NOT the resource tenant) per INV-T13. Refuse to persist
        a session if neither the ContextVar nor login_user carries a
        tenant — that is AC-11's guard against NULL-tenant derived data.
        """
        session_info = MessageSessionDao.get_one(chat_id=chat_id)
        if session_info:
            if (
                session_info.user_id != login_user.user_id
                or session_info.tenant_id != _resolve_leaf_tenant_id(login_user)
                or session_info.flow_id != flow_id
                or session_info.is_delete
                or session_info.api_subject_type is not None
            ):
                raise NotFoundError.http_exception()
            return session_info

        # F017 AC-11: resolve leaf tenant; raise 19504 if unavailable.
        leaf_tenant_id = _resolve_leaf_tenant_id(login_user)

        flow_info = (
            resource
            if getattr(resource, "flow_type", None) == FlowType.WORKFLOW.value
            else FlowDao.get_flow_by_id(flow_id)
            if resource is None
            else None
        )
        if flow_info:
            session_info = MessageSessionDao.insert_one(
                MessageSession(
                    chat_id=chat_id,
                    flow_id=flow_id,
                    flow_type=flow_info.flow_type,
                    flow_name=flow_info.name,
                    user_id=login_user.user_id,
                    sensitive_status=SensitiveStatus.VIOLATIONS.value,
                    tenant_id=leaf_tenant_id,
                )
            )
            if flow_info.flow_type == FlowType.WORKFLOW.value:
                AuditLogService.create_chat_workflow(login_user, request_ip, flow_id, flow_info)
        else:
            assistant_info = resource if resource is not None else AssistantDao.get_one_assistant(flow_id)
            if assistant_info:
                session_info = MessageSessionDao.insert_one(
                    MessageSession(
                        chat_id=chat_id,
                        flow_id=flow_id,
                        flow_type=FlowType.ASSISTANT.value,
                        flow_name=assistant_info.name,
                        user_id=login_user.user_id,
                        sensitive_status=SensitiveStatus.VIOLATIONS.value,
                        tenant_id=leaf_tenant_id,
                    )
                )
                AuditLogService.create_chat_assistant(login_user, request_ip, flow_id, assistant_info)

        if session_info:
            telemetry_service.log_event_sync(
                user_id=login_user.user_id,
                event_type=BaseTelemetryTypeEnum.NEW_MESSAGE_SESSION,
                trace_id=trace_id_var.get(),
                event_data=NewMessageSessionEventData(
                    session_id=session_info.chat_id,
                    app_id=flow_id,
                    source="platform",
                    app_name=session_info.flow_name,
                    app_type=get_session_app_type(session_info.flow_type),
                ),
            )

        return session_info
