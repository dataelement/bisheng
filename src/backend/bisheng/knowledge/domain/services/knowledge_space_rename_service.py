"""Trusted-identity rename adapter shared by MCP and explicit assistant integrations.

No endpoint calls, SQL mutations, replacement uploads, or new locking protocol.
The GUI owner/change services remain authoritative for permissions and approval.
"""

from dataclasses import replace

from fastapi import Request
from loguru import logger

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.knowledge_space import (
    SpaceFileChangeConflictError,
    SpaceFileChangeInvalidStateError,
    SpaceNotFoundError,
)
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.knowledge.domain.repositories.knowledge_space_file_change_repository import (
    KnowledgeSpaceFileChangeRepository,
)
from bisheng.knowledge.domain.schemas.knowledge_space_rename_schema import (
    KnowledgeSpaceRenameData,
    KnowledgeSpaceRenameInput,
)
from bisheng.knowledge.domain.services.knowledge_space_service import KnowledgeSpaceService


class KnowledgeSpaceRenameService:
    def __init__(
        self,
        *,
        request: Request,
        login_user: UserPayload,
        change_service_factory,
        knowledge_file_repo=None,
        version_repo=None,
        doc_repo=None,
        supports_approval=True,
        session_factory=get_async_db_session,
    ):
        # These are trusted server arguments, never model/tool input fields.
        self.login_user = login_user
        self.owner = KnowledgeSpaceService(
            request=request, login_user=login_user, knowledge_file_repo=knowledge_file_repo
        )
        self.owner.version_repo = version_repo
        self.owner.doc_repo = doc_repo
        self.changes = change_service_factory(self.owner)
        self.supports_approval = supports_approval
        self.session_factory = session_factory

    async def rename(self, command: KnowledgeSpaceRenameInput) -> KnowledgeSpaceRenameData:
        base = {
            "knowledge_id": command.knowledge_id,
            "resource_id": command.resource_id,
            "resource_type": command.resource_type,
            "requested_name": command.name,
        }
        tenant_id = get_current_tenant_id()
        if tenant_id is None or self.login_user.tenant_id != tenant_id:
            raise SpaceNotFoundError()
        if not command.confirmed:
            return KnowledgeSpaceRenameData(
                **base,
                status="not_submitted",
                message="No rename was submitted. Confirm the object, location and complete new name before calling again.",
            )
        async with self.session_factory() as session:
            space = await KnowledgeSpaceFileChangeRepository(session).get_space(
                tenant_id=tenant_id,
                space_id=command.knowledge_id,
            )
        if space is None or space.type != 3:
            raise SpaceNotFoundError()

        change = await self.owner.build_file_change_command(
            action="rename",
            space_id=command.knowledge_id,
            resource_id=command.resource_id,
            resource_type=command.resource_type,
            name=command.name,
        )
        change = replace(change, supports_approval=self.supports_approval)
        # Authorize even no-op calls before returning a stored name or comparing it.
        await self.owner.authorize_file_change(change)
        old_name = change.action_snapshot.get("old_name")
        path = str(change.action_snapshot.get("source_path") or "")
        parents = [part for part in path.split("/") if part]
        parent_id = int(parents[-1]) if parents else None
        if old_name != command.expected_name or parent_id != command.expected_parent_id:
            raise SpaceFileChangeConflictError(
                msg="The target changed after confirmation. Locate and confirm it again."
            )
        base["old_name"] = old_name
        if command.name == old_name:
            return KnowledgeSpaceRenameData(
                **base,
                status="unchanged",
                current_name=old_name,
                message="The normalized name is unchanged; no rename or approval was submitted.",
            )
        try:
            result = await self.changes.request_change(change)
        except BaseErrorCode:
            raise
        except Exception:
            # The direct executor may commit before scheduling/index/notification fails.
            # An exception after submission does not prove rollback. Never retry here.
            logger.exception("Shared rename returned no conclusive result")
            return self._unknown(base)

        linked = {
            key: getattr(result, key, None) for key in ("approval_instance_id", "change_request_id", "approval_status")
        }
        decision = getattr(result, "decision", None)
        if decision in {"pending", "queued"} and not getattr(result, "outcome_unknown", False):
            return KnowledgeSpaceRenameData(
                **base,
                **linked,
                status=decision,
                message="The rename request is awaiting approval or processing; the name is not confirmed changed. Follow the existing GUI approval entry for status or withdrawal; chat cancellation does not withdraw it.",
            )
        if decision == "invalid" and not getattr(result, "outcome_unknown", False):
            raise SpaceFileChangeInvalidStateError(code=getattr(result, "error_code", None))
        resource = getattr(result, "resource", None)
        values = (
            resource
            if isinstance(resource, dict)
            else {key: getattr(resource, key, None) for key in ("id", "knowledge_id", "file_type", "file_name")}
        )
        if (
            decision == "direct"
            and not getattr(result, "outcome_unknown", False)
            and values.get("id") == command.resource_id
            and values.get("knowledge_id") == command.knowledge_id
            and values.get("file_type") == (0 if command.resource_type == "folder" else 1)
            and values.get("file_name") == command.name
        ):
            return KnowledgeSpaceRenameData(
                **base,
                **linked,
                status="completed",
                current_name=values["file_name"],
                message="The shared service completed this rename. Existing resource identity and parent relationships are retained.",
            )
        return self._unknown(base, **linked)

    @staticmethod
    def _unknown(base, **linked):
        return KnowledgeSpaceRenameData(
            **base,
            **linked,
            status="unknown",
            message="The result is unknown. Do not resubmit automatically or infer this request succeeded from a matching name. Check the existing GUI resource/approval entry; if this request cannot be correlated, keep it unverified. Chat cancellation cannot undo a submitted operation.",
        )
