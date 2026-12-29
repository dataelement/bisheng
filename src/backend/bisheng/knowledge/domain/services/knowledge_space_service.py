import asyncio
import json
import logging
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from fastapi import Request
from loguru import logger
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from bisheng.api.v1.schemas import ExcelRule, FileProcessBase, KnowledgeFileOne
from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateDecision, ApprovalGateRequest
from bisheng.approval.domain.services.approval_gate import ApprovalGate
from bisheng.approval.domain.services.approval_registry import ApprovalRegistry
from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
    KnowledgeSpaceSubscribeScenarioHandler,
)
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.knowledge import KnowledgeSpaceTagLibraryInvalidError
from bisheng.common.errcode.knowledge_space import (
    DepartmentSpacePrivateForbiddenError,
    KnowledgeSpaceInvalidCursorError,
    SpaceCreationRequestConflictError,
    SpaceFileChangeApproverUnavailableError,
    SpaceFileChangeConflictError,
    SpaceFileChangeInvalidStateError,
    SpaceFileChangeRequestNotFoundError,
    SpaceFileDuplicateError,
    SpaceFileExtensionError,
    SpaceFileNameDuplicateError,
    SpaceFileNotFoundError,
    SpaceFileSizeLimitError,
    SpaceFolderDepthError,
    SpaceFolderDuplicateError,
    SpaceFolderNotFoundError,
    SpaceFolderUploadCountExceededError,
    SpaceGrantedNotJoinedError,
    SpaceLimitError,
    SpaceNotFoundError,
    SpacePermissionDeniedError,
    SpaceSubscribeLimitError,
    SpaceSubscribePrivateError,
    SpaceTenantMismatchError,
)
from bisheng.common.errcode.llm import WorkbenchEmbeddingError
from bisheng.common.errcode.permission import PermissionEnumerationIncompleteError
from bisheng.common.models.space_channel_member import (
    BusinessTypeEnum,
    MembershipStatusEnum,
    SpaceChannelMember,
    SpaceChannelMemberDao,
    UserRoleEnum,
)
from bisheng.common.services.metric_log import emit_metric
from bisheng.core.context.tenant import get_current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
from bisheng.database.models.department import DepartmentDao, UserDepartmentDao
from bisheng.database.models.group_resource import ResourceTypeEnum
from bisheng.database.models.tag import Tag, TagBusinessTypeEnum, TagDao
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.department_knowledge_space import (
    DepartmentKnowledgeSpaceDao,
)
from bisheng.knowledge.domain.models.folder_deletion import FolderStatus, ensure_source_unchanged, public_metadata
from bisheng.knowledge.domain.models.knowledge import (
    AuthTypeEnum,
    Knowledge,
    KnowledgeDao,
    KnowledgeRead,
    KnowledgeState,
    KnowledgeTypeEnum,
)
from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
from bisheng.knowledge.domain.models.knowledge_document_version import (
    KnowledgeDocumentVersion,
)
from bisheng.knowledge.domain.models.knowledge_file import (
    OPEN_API_UPLOAD_KEY,
    FileSource,
    FileType,
    KnowledgeFile,
    KnowledgeFileDao,
    KnowledgeFileStatus,
)
from bisheng.knowledge.domain.models.knowledge_space_file import SpaceFileDao
from bisheng.knowledge.domain.models.knowledge_space_tag_library import (
    KnowledgeSpaceTagLibraryDao,
)
from bisheng.knowledge.domain.models.knowledge_space_user_pin import KnowledgeSpaceUserPinDao
from bisheng.knowledge.domain.read_diagnostics import KnowledgeReadTrace, knowledge_list_source
from bisheng.knowledge.domain.repositories.knowledge_space_listing_repository import KnowledgeSpaceListingRepository
from bisheng.knowledge.domain.schemas.folder_deletion import FolderDeletionPage
from bisheng.knowledge.domain.schemas.knowledge_space_schema import (
    FolderUploadItem,
    InitialPermissionApplyResult,
    InitialPermissionsRequest,
    KnowledgeSpaceCreateResp,
    KnowledgeSpaceFileResponse,
    KnowledgeSpaceInfoResp,
    KnowledgeSpaceListItemResp,
    SpaceSubscriptionStatusEnum,
)
from bisheng.knowledge.domain.services.knowledge_audit_telemetry_service import (
    KnowledgeAuditTelemetryService,
)
from bisheng.knowledge.domain.services.knowledge_folder_deletion_service import KnowledgeFolderDeletionService
from bisheng.knowledge.domain.services.knowledge_permission_service import (
    KnowledgeContainerPermissionRecord,
    KnowledgeFilePermissionRecord,
)
from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
from bisheng.knowledge.domain.services.knowledge_space_chat_history_retention_service import (
    build_knowledge_chat_flows,
    dispatch_knowledge_chat_rehome,
)
from bisheng.knowledge.domain.services.knowledge_space_tag_library_service import (
    KnowledgeSpaceTagLibraryService,
)
from bisheng.knowledge.domain.services.knowledge_utils import KnowledgeUtils
from bisheng.knowledge.domain.services.upload_type_policy import require_upload_type
from bisheng.knowledge.domain.services.web_link_import_service import (
    KnowledgeWebLinkImportService,
    is_web_link_non_dedup_markdown,
)
from bisheng.llm.domain import LLMService
from bisheng.message.domain.services.notification_content import build_notify_content
from bisheng.permission.application.access import (
    get_f048_resource_adapter,
    get_f048_runtime,
)
from bisheng.permission.application.business_authorization import (
    batch_check_business_actions,
    batch_check_business_visible,
    batch_check_verified_business_actions,
    batch_check_verified_business_visible,
    check_business_action,
)
from bisheng.permission.application.data_scope import DATA_SCOPE_ALL
from bisheng.permission.application.identity import resolve_permission_actor
from bisheng.permission.application.initial_grant import (
    InitialGrantAddition,
    InitialGrantApplication,
    InitialGrantRequest,
)
from bisheng.permission.application.prospective_grant import ProspectiveGrantApplication
from bisheng.permission.domain.schemas.permission_schema import AuthorizationItemResult
from bisheng.permission.domain.services.permission_action_service import PermissionActor
from bisheng.role.domain.services.quota_service import QuotaResourceType, QuotaService
from bisheng.user.domain.models.user import UserDao
from bisheng.utils import generate_uuid, get_request_ip
from bisheng.workstation.domain.services.workstation_service import WorkStationService

if TYPE_CHECKING:
    from bisheng.common.schemas.api import PageInfiniteCursorData
    from bisheng.knowledge.domain.repositories.interfaces.knowledge_document_repository import (
        KnowledgeDocumentRepository,
    )
    from bisheng.knowledge.domain.repositories.interfaces.knowledge_document_version_repository import (
        KnowledgeDocumentVersionRepository,
    )
    from bisheng.knowledge.domain.repositories.interfaces.knowledge_file_repository import (
        KnowledgeFileRepository,
    )
    from bisheng.message.domain.services.message_service import MessageService

# Folder depth cap: product rule is "10 层". UI 第1层 = level 0, so the deepest
# allowed FOLDER level is 9. Files inside a deepest-level folder don't count as
# a layer. Existing level-10 folders (legacy over-deep data) stay accessible and
# movable; they just can't gain children.
MAX_FOLDER_LEVEL = 9
SPACE_ADMIN_REVOKED_MESSAGE = "revoked_knowledge_space_admin"
SPACE_MEMBER_REMOVED_MESSAGE = "removed_knowledge_space_member"
SPACE_MADE_PRIVATE_MESSAGE = "knowledge_space_made_private"
SPACE_DELETED_MESSAGE = "knowledge_space_deleted"
_SPACE_MEMBER_ROLE_TO_MODEL = {
    UserRoleEnum.ADMIN: "manager",
    UserRoleEnum.MEMBER: "viewer",
}
_RESOURCE_ACTIONS = {
    "knowledge_space": (
        "visible",
        "edit",
        "create_folder",
        "upload_file",
        "delete",
        "share",
        "manage_permission",
    ),
    "folder": (
        "visible",
        "rename",
        "create_folder",
        "upload_file",
        "move",
        "download",
        "delete",
        "manage_permission",
    ),
    "knowledge_file": (
        "visible",
        "rename",
        "move",
        "download",
        "delete",
        "share",
        "manage_permission",
    ),
}
_logger = logging.getLogger(__name__)

_CHILD_PERMISSION_SCAN_BATCH_SIZE = 100
_JOINED_VISIBLE_MAX_RESULTS = 5_000
_JOINED_DB_ID_BATCH_SIZE = 500
_MANAGED_VISIBLE_MAX_RESULTS = 5_000
_MANAGED_PERMISSION_BATCH_SIZE = 100
# F040: keyword-search batch-scan window. A batch shrunk by ReBAC visibility
# filtering is refilled from the next OFFSET window, so this only bounds per-round
# DB fetch + visibility evaluation, not the page size.
_SEARCH_SCAN_BATCH_SIZE = 100
# MySQL caps how many SELECTs a UNION can hold; chunk the per-folder count queries.
_FOLDER_COUNT_UNION_CHUNK_SIZE = 100
# Chinese punctuation is intentionally distinct from ASCII punctuation.
_WEB_LINK_SEPARATORS = ["\n\n", "\n", "。", "\\.", "，", ",", "；", ";", "、", "\\s+", ""]  # noqa: RUF001
_WEB_LINK_SEPARATOR_RULES = ["after"] * len(_WEB_LINK_SEPARATORS)
_AUDIO_FILE_EXTENSIONS = {"mp3", "wav", "m4a", "aac", "flac", "ogg"}
_VIDEO_FILE_EXTENSIONS = {"mp4", "mov", "avi", "mkv", "webm"}


class KnowledgeSpaceService(KnowledgeUtils):
    """Service for Knowledge Space operations.
    Instance-based; each method receives login_user as an argument.
    All business logic is async; DB access is delegated to DAO classes.
    """

    def __init__(
        self,
        request: Request,
        login_user: UserPayload,
        f048_permission_adapter=None,
        f048_file_delivery=None,
        initial_grant_application: InitialGrantApplication | None = None,
        prospective_grant_application: ProspectiveGrantApplication | None = None,
        knowledge_file_repo: "KnowledgeFileRepository | None" = None,
        space_listing_repository: KnowledgeSpaceListingRepository | None = None,
    ):
        self.request = request
        self.login_user = login_user
        self.message_service: MessageService | None = None
        self.approval_gate: ApprovalGate | None = None
        self.f048_permission_adapter = f048_permission_adapter
        self.f048_file_delivery = f048_file_delivery
        self.initial_grant_application = initial_grant_application
        self.prospective_grant_application = prospective_grant_application
        self.knowledge_file_repo = knowledge_file_repo
        self.space_listing_repository = space_listing_repository or KnowledgeSpaceListingRepository()
        # Injected by DI factory after construction (same pattern as message_service).
        # When set, list_space_children will exclude non-primary version files and
        # return version enrichment fields.
        self.version_repo: KnowledgeDocumentVersionRepository | None = None
        # Injected by DI factory alongside version_repo. Used by the version-link
        # cascade during file deletion to clear the logical-document anchor
        # whenever the whole chain (or its primary) gets removed.
        self.doc_repo: KnowledgeDocumentRepository | None = None
        # One service instance is request-scoped. Reuse the resolved actor so a
        # list request does not repeat the tenant-admin OpenFGA check for every
        # single/batch authorization facade call.
        self._permission_actor_cache: PermissionActor | None = None
        self._permission_actor_resolve_count = 0
        self._permission_actor_cache_hits = 0
        self._permission_actor_resolve_elapsed_ms = 0.0

    async def resolve_permission_target(
        self,
        *,
        resource_id: str,
        actor,
        action: str,
    ):
        """Load a space through its business adapter before F048 checks."""

        if self.f048_permission_adapter is None:
            raise RuntimeError("F048 knowledge-space adapter is not configured")
        return await self.f048_permission_adapter.resolve_permission_target(
            resource_type="knowledge_space",
            resource_id=resource_id,
            actor=actor,
            action=action,
        )

    async def _permission_actor(self) -> PermissionActor:
        if self._permission_actor_cache is not None:
            self._permission_actor_cache_hits += 1
            return self._permission_actor_cache

        started_at = perf_counter()
        actor = await resolve_permission_actor(self.login_user)
        self._permission_actor_resolve_elapsed_ms += (perf_counter() - started_at) * 1000
        self._permission_actor_resolve_count += 1
        self._permission_actor_cache = actor
        return actor

    @staticmethod
    async def _resource_adapter(resource_type: str):
        return await get_f048_resource_adapter(resource_type)

    async def _check_action(
        self,
        resource_type: str,
        resource_id: int | str,
        action: str,
    ) -> bool:
        actor = await self._permission_actor()
        return await check_business_action(
            self.login_user,
            resource_type=resource_type,
            resource_id=resource_id,
            action=action,
            actor=actor,
        )

    async def _require_action(
        self,
        resource_type: str,
        resource_id: int | str,
        action: str,
    ) -> None:
        if not await self._check_action(
            resource_type,
            resource_id,
            action,
        ):
            raise SpacePermissionDeniedError()

    async def _batch_actions(
        self,
        resource_type: str,
        resource_ids: list[int | str],
        actions: tuple[str, ...],
    ) -> dict[str, frozenset[str]]:
        return await batch_check_business_actions(
            self.login_user,
            resource_type=resource_type,
            resource_ids=resource_ids,
            actions=actions,
        )

    async def _has_joined_visibility(
        self,
        space_id: int,
        *,
        has_content_permission: bool,
    ) -> bool:
        if not has_content_permission:
            return False

        actor = await self._permission_actor()
        if not actor.super_admin:
            return True

        # A full-scope super admin may open every space without an actual grant.
        # The joined state, unlike access authorization, must reflect OpenFGA
        # visibility so it stays aligned with the square and /joined list.
        visible_map = await batch_check_business_visible(
            self.login_user,
            resource_type="knowledge_space",
            resource_ids=[space_id],
            actor=actor,
        )
        return visible_map.get(str(space_id), False)

    def _ensure_space_async_task_tenant_consistency(self, space: Knowledge, operation: str) -> None:
        current_tid = get_current_tenant_id()
        space_tid = space.tenant_id
        if space_tid is None or current_tid in (None, space_tid):
            return

        logger.warning(
            "reject knowledge space async operation across tenant boundary: "
            "space_id={} space_tenant_id={} current_tenant_id={} user_id={} operation={}",
            space.id,
            space_tid,
            current_tid,
            self.login_user.user_id,
            operation,
        )
        raise SpaceTenantMismatchError.http_exception()

    # ──────────────────────────── Permission helpers ───────────────────────────

    # Roles with write access to a space
    _WRITE_ROLES = {UserRoleEnum.CREATOR, UserRoleEnum.ADMIN}

    @staticmethod
    def _resolve_subscription_status(
        membership: SpaceChannelMember | None,
    ) -> SpaceSubscriptionStatusEnum:
        if membership is None:
            return SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED
        if membership.is_active:
            return SpaceSubscriptionStatusEnum.SUBSCRIBED
        if membership.is_pending:
            return SpaceSubscriptionStatusEnum.PENDING
        if membership.is_recently_rejected():
            return SpaceSubscriptionStatusEnum.REJECTED
        return SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED

    @staticmethod
    def _resolve_subscription_status_from_fields(
        status: str | None,
        update_time: datetime | None,
    ) -> SpaceSubscriptionStatusEnum:
        """Resolve subscription status from raw DB fields (from SQL JOIN result)."""
        if status is None:
            return SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED
        if status == MembershipStatusEnum.ACTIVE:
            return SpaceSubscriptionStatusEnum.SUBSCRIBED
        if status == MembershipStatusEnum.PENDING:
            return SpaceSubscriptionStatusEnum.PENDING
        if status == MembershipStatusEnum.REJECTED:
            from bisheng.common.models.space_channel_member import (
                REJECTED_STATUS_DISPLAY_WINDOW,
            )

            if update_time and update_time >= datetime.now() - REJECTED_STATUS_DISPLAY_WINDOW:
                return SpaceSubscriptionStatusEnum.REJECTED
        return SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED

    @staticmethod
    def _resolve_effective_subscription_status(
        subscription_status: SpaceSubscriptionStatusEnum,
        *,
        has_visible: bool,
    ) -> SpaceSubscriptionStatusEnum:
        """Effective visibility takes precedence over historical application state."""
        if has_visible:
            return SpaceSubscriptionStatusEnum.SUBSCRIBED
        return subscription_status

    @staticmethod
    def _apply_subscription_flags(
        result: KnowledgeSpaceInfoResp,
        subscription_status: SpaceSubscriptionStatusEnum,
    ) -> None:
        result.subscription_status = subscription_status
        result.is_followed = subscription_status == SpaceSubscriptionStatusEnum.SUBSCRIBED
        result.is_pending = subscription_status == SpaceSubscriptionStatusEnum.PENDING

    @staticmethod
    def _permission_level_to_space_user_role(
        permission_level: str | None,
    ) -> UserRoleEnum | None:
        if permission_level in ("owner", "can_manage"):
            # The UI only knows creator/admin/member. A direct owner grant must
            # preserve manage semantics without masquerading as the creator.
            return UserRoleEnum.ADMIN
        if permission_level in ("can_edit", "can_read"):
            return UserRoleEnum.MEMBER
        return None

    async def _decorate_department_metadata(
        self,
        spaces: list[KnowledgeSpaceInfoResp],
    ) -> list[KnowledgeSpaceInfoResp]:
        if not spaces:
            return spaces
        space_ids = [int(space.id) for space in spaces]
        bindings = await DepartmentKnowledgeSpaceDao.aget_by_space_ids(space_ids)
        if not bindings:
            return spaces
        binding_map = {binding.space_id: binding for binding in bindings}
        departments = await DepartmentDao.aget_by_ids([binding.department_id for binding in bindings])
        department_name_map = {dept.id: dept.name for dept in departments}
        admin_user_ids = sorted(
            {int(binding.admin_user_id) for binding in bindings if getattr(binding, "admin_user_id", None)}
        )
        admin_name_map: dict[int, str] = {}
        if admin_user_ids:
            admin_users = await UserDao.aget_user_by_ids(admin_user_ids)
            admin_name_map = {int(user.user_id): user.user_name for user in admin_users or []}
        for space in spaces:
            binding = binding_map.get(int(space.id))
            if binding is None:
                continue
            space.space_kind = "department"
            space.department_id = binding.department_id
            space.department_name = department_name_map.get(binding.department_id)
            space.approval_enabled = binding.approval_enabled
            space.sensitive_check_enabled = binding.sensitive_check_enabled
            space.is_hidden = binding.is_hidden
            # F045: the single space admin; NULL column ⟺ pending-admin state.
            admin_user_id = getattr(binding, "admin_user_id", None)
            space.admin_user_id = int(admin_user_id) if admin_user_id else None
            space.admin_user_name = admin_name_map.get(int(admin_user_id)) if admin_user_id else None
            space.pending_admin = admin_user_id is None
            # F045 AC-04/AC-12: the creator (super admin) never surfaces on a
            # department space. Kill the Knowledge.user_id-derived CREATOR role
            # the generic formatters synthesize, and show the space admin — not
            # the creator — as the space's front-facing owner figure.
            # Lost once in the 2026-09-01 merge of the 3.0 line; guarded by
            # test/cofco/test_cofco_department_space_admin.py.
            if space.user_role == UserRoleEnum.CREATOR:
                space.user_role = (
                    UserRoleEnum.ADMIN if admin_user_id and self.login_user.user_id == int(admin_user_id) else None
                )
            space.user_name = space.admin_user_name or ""
            space.avatar = None
        return spaces

    async def _populate_root_file_counts(self, spaces: list[KnowledgeSpaceInfoResp]) -> None:
        """Set file_num to the number of files in each space's ROOT directory.

        The space-list badges only reflect files sitting directly in the space
        root, not those nested inside sub-folders. Counting is a single batched
        GROUP BY over every space on the page (no N+1). file_num otherwise
        defaults to 1 from the schema, which is why the list badges all showed
        "1" before. Detail (`get_space_info`) and square keep their own
        whole-space counts and must not call this.
        """
        if not spaces:
            return
        space_ids = [int(space.id) for space in spaces]
        count_map = await KnowledgeFileDao.async_count_root_files_batch(space_ids)
        for space in spaces:
            space.file_num = count_map.get(int(space.id), 0)

    async def _format_managed_space_rows(
        self,
        spaces: list[Knowledge],
        *,
        memberships: list[SpaceChannelMember],
        action_map: dict[str, frozenset[str]],
    ) -> list[KnowledgeRead]:
        """Decorate authorized rows in their existing database order."""
        if not spaces:
            return []
        membership_map = {int(member.business_id): member for member in memberships}

        # Pin state is a per-user preference stored in knowledge_space_user_pin,
        # decoupled from the membership row (a space may be pinned even when
        # reached only via ReBAC / department authorization, with no member row).
        pinned_ids = await KnowledgeSpaceUserPinDao.list_pinned_space_ids(self.login_user.user_id)

        pinned_spaces = []
        normal_spaces = []
        for space in spaces:
            effective_actions = action_map.get(str(space.id), frozenset())
            if not {"visible", "edit"}.issubset(effective_actions):
                continue
            member_conf = membership_map.get(space.id)
            result = KnowledgeSpaceInfoResp(
                **space.model_dump(),
                is_pinned=space.id in pinned_ids,
            )

            if space.user_id == self.login_user.user_id:
                result.user_role = UserRoleEnum.CREATOR
                self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
            elif member_conf:
                result.user_role = member_conf.user_role
                self._apply_subscription_flags(result, self._resolve_subscription_status(member_conf))
            else:
                result.user_role = (
                    UserRoleEnum.ADMIN if "manage_permission" in effective_actions else UserRoleEnum.MEMBER
                )
                self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)

            if result.is_pinned:
                pinned_spaces.append(result)
            else:
                normal_spaces.append(result)

        ordered = pinned_spaces + normal_spaces
        await self._populate_root_file_counts(ordered)
        return await self._decorate_department_metadata(ordered)

    async def _require_write_permission(self, space_id: int) -> None:
        await self._require_action("knowledge_space", space_id, "edit")

    async def _require_manage_permission(self, space_id: int) -> None:
        await self._require_action(
            "knowledge_space",
            space_id,
            "manage_permission",
        )

    async def _require_delete_permission(self, space_id: int) -> Knowledge:
        """
        Verify that the current user has can_delete permission on the space.
        """
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await self._require_action("knowledge_space", space_id, "delete")
        return space

    async def _require_resource_action(
        self,
        action: str,
        object_type: str,
        object_id: int,
    ) -> None:
        await self._require_action(object_type, object_id, action)

    @staticmethod
    def _dedupe_ids(resource_ids: list[int]) -> list[int]:
        return list(dict.fromkeys(resource_ids))

    @staticmethod
    def _dispatch_knowledge_chat_rehome(
        *,
        source_space_id: int,
        resources: list[tuple[str, int]],
        reason: str,
    ) -> int:
        if not resources:
            return 0
        try:
            flows = build_knowledge_chat_flows(source_space_id, resources)
            return dispatch_knowledge_chat_rehome(
                source_space_id=source_space_id,
                source_flow_ids=flows,
                reason=reason,
            )
        except Exception:
            # F068 recovery is best-effort and never changes the committed resource result.
            logger.exception(
                "knowledge_chat_entry.task_failed stage=prepare source_space={} reason={} resources={}",
                source_space_id,
                reason,
                resources,
            )
            return 0

    async def _normalize_batch_delete_inputs(
        self,
        space_id: int,
        file_ids: list[int],
        folder_ids: list[int],
    ) -> tuple[list[int], list[int]]:
        """Remove duplicate descendants covered by a selected ancestor folder."""
        normalized_file_ids = self._dedupe_ids(file_ids)
        normalized_folder_ids = self._dedupe_ids(folder_ids)
        records = await KnowledgeFileDao.aget_file_by_ids(normalized_folder_ids + normalized_file_ids)
        records_by_id = {record.id: record for record in records if record.knowledge_id == space_id}
        selected_folders = set(normalized_folder_ids)

        def covered_by_selected_ancestor(resource_id: int) -> bool:
            record = records_by_id.get(resource_id)
            if record is None:
                return False
            ancestor_ids = {int(segment) for segment in (record.file_level_path or "").split("/") if segment}
            return bool(ancestor_ids & selected_folders)

        normalized_folder_ids = [
            resource_id for resource_id in normalized_folder_ids if not covered_by_selected_ancestor(resource_id)
        ]
        normalized_file_ids = [
            resource_id for resource_id in normalized_file_ids if not covered_by_selected_ancestor(resource_id)
        ]
        return normalized_file_ids, normalized_folder_ids

    @staticmethod
    def _ensure_space_folder(folder: KnowledgeFile | None, space_id: int) -> KnowledgeFile:
        if not folder or folder.file_type != FileType.DIR.value or folder.knowledge_id != space_id:
            raise SpaceFolderNotFoundError()
        return folder

    @staticmethod
    def _ensure_space_file(
        file_record: KnowledgeFile | None,
        space_id: int,
        *,
        allow_folder: bool = False,
    ) -> KnowledgeFile:
        if not file_record or file_record.knowledge_id != space_id:
            raise SpaceFileNotFoundError()
        if not allow_folder and file_record.file_type != FileType.FILE.value:
            raise SpaceFileNotFoundError()
        return file_record

    async def _get_space_files_or_raise(self, space_id: int, file_ids: list[int]) -> list[KnowledgeFile]:
        unique_file_ids = self._dedupe_ids(file_ids)
        if not unique_file_ids:
            return []
        file_records = await KnowledgeFileDao.aget_file_by_ids(unique_file_ids)
        if len(file_records) != len(unique_file_ids):
            raise SpaceFileNotFoundError()
        for file_record in file_records:
            self._ensure_space_file(file_record, space_id)
        return file_records

    async def _require_folder_action(
        self,
        space_id: int,
        folder_id: int,
        action: str,
    ) -> KnowledgeFile:
        await self._require_read_permission(space_id)
        folder = await KnowledgeFileDao.query_by_id(folder_id)
        folder = self._ensure_space_folder(folder, space_id)
        await self._require_resource_action(action, "folder", folder.id)
        return folder

    async def _get_folder_for_action(self, space_id: int, folder_id: int) -> KnowledgeFile:
        folder = await KnowledgeFileDao.query_by_id(folder_id)
        return self._ensure_space_folder(folder, space_id)

    async def _require_folder_delete_permissions(
        self,
        folder: KnowledgeFile,
    ) -> list[KnowledgeFile]:
        """Authorize a folder deletion against the folder and its current subtree."""
        await self._require_action("folder", folder.id, "delete")
        prefix = f"{folder.file_level_path}/{folder.id}"
        children = await SpaceFileDao.get_children_by_prefix(folder.knowledge_id, prefix)
        for child in children:
            resource_type = "folder" if child.file_type == FileType.DIR.value else "knowledge_file"
            await self._require_action(resource_type, child.id, "delete")
        return children

    async def _require_file_action(
        self,
        file_id: int,
        action: str,
        *,
        space_id: int | None = None,
    ) -> KnowledgeFile:
        file_record = await KnowledgeFileDao.query_by_id(file_id)
        if not file_record:
            raise SpaceFileNotFoundError()
        actual_space_id = space_id or file_record.knowledge_id
        await self._require_read_permission(actual_space_id)
        file_record = self._ensure_space_file(file_record, actual_space_id)
        await self._require_resource_action(
            action,
            "knowledge_file",
            file_record.id,
        )
        return file_record

    async def _get_file_for_action(
        self,
        file_id: int,
        *,
        space_id: int | None = None,
    ) -> KnowledgeFile:
        file_record = await KnowledgeFileDao.query_by_id(file_id)
        if not file_record:
            raise SpaceFileNotFoundError()
        return self._ensure_space_file(file_record, space_id or file_record.knowledge_id)

    async def _require_file_or_folder_action(
        self,
        space_id: int,
        resource_id: int,
        action: str,
    ) -> KnowledgeFile:
        resource = await KnowledgeFileDao.query_by_id(resource_id)
        if not resource:
            raise SpaceFileNotFoundError()
        if resource.file_type == FileType.DIR.value:
            return await self._require_folder_action(
                space_id,
                resource_id,
                action,
            )
        return await self._require_file_action(
            resource_id,
            action,
            space_id=space_id,
        )

    async def _get_active_space_membership(self, space_id: int) -> SpaceChannelMember | None:
        cache = self.__dict__.setdefault("_active_membership_cache", {})
        if space_id in cache:
            return cache[space_id]
        member = await SpaceChannelMemberDao.async_find_member(space_id, self.login_user.user_id)
        cache[space_id] = member if (member and member.is_active) else None
        return cache[space_id]

    @staticmethod
    def _build_item_lineage(item: KnowledgeFile, space_id: int) -> list[tuple[str, int]]:
        object_type = "folder" if item.file_type == FileType.DIR.value else "knowledge_file"
        ancestor_ids = [int(part) for part in (item.file_level_path or "").split("/") if part]
        return (
            [(object_type, item.id)]
            + [("folder", fid) for fid in reversed(ancestor_ids)]
            + [
                ("knowledge_space", space_id),
            ]
        )

    async def _get_space_or_raise(self, space_id: int) -> Knowledge:
        """Fetch a space row or raise. 3.0 inlined this lookup; COFCO code and
        its tests still address it by name, and it carries no permission
        semantics of its own."""
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        return space

    async def _space_id_for_resource(self, object_type: str, object_id: int) -> int | None:
        if object_type == "knowledge_space":
            return int(object_id)
        if object_type in {"folder", "knowledge_file"}:
            resource = await KnowledgeFileDao.query_by_id(object_id)
            if resource:
                return resource.knowledge_id
        return None

    @staticmethod
    def _new_file_permission_record(
        *,
        row: KnowledgeFile,
        resource_type: str,
        parent_type: str,
        parent_id: int,
    ) -> KnowledgeFilePermissionRecord:
        if row.id is None or row.tenant_id is None or row.user_id is None:
            raise SpaceFileNotFoundError()
        ancestors = tuple(part for part in (row.file_level_path or "").split("/") if part)
        return KnowledgeFilePermissionRecord(
            tenant_id=int(row.tenant_id),
            resource_type=resource_type,
            resource_id=str(row.id),
            status=("ACTIVE" if resource_type == "folder" else KnowledgeFileStatus(row.status).name),
            owner_user_id=int(row.user_id),
            permission_version=0,
            context_version=f"created:{resource_type}:{row.id}",
            parent_type=parent_type,
            parent_id=str(parent_id),
            mode="INHERIT",
            ancestor_ids=ancestors,
        )

    async def _load_resource_permission_records(
        self,
        resources: list[tuple[str, int]],
    ) -> list[KnowledgeFilePermissionRecord]:
        records: list[KnowledgeFilePermissionRecord] = []
        for resource_type, resource_id in resources:
            adapter = await self._resource_adapter(resource_type)
            record = await adapter.load_permission_record(
                resource_type=resource_type,
                resource_id=str(resource_id),
            )
            if record is None:
                raise SpaceFileNotFoundError()
            records.append(record)
        return records

    async def _initialize_child_resource_permissions(
        self,
        object_type: str,
        object_id: int,
        parent_type: str,
        parent_id: int,
    ) -> None:
        await self.initialize_child_resource_permissions_for_actor(
            object_type=object_type,
            object_id=object_id,
            parent_type=parent_type,
            parent_id=parent_id,
            actor=await self._permission_actor(),
        )

    @classmethod
    async def initialize_child_resource_permissions_for_actor(
        cls,
        *,
        object_type: str,
        object_id: int,
        parent_type: str,
        parent_id: int,
        actor: PermissionActor,
    ) -> None:
        """Register a newly created folder or file with F048.

        Takes the actor rather than reading it off a request-scoped service, so
        the F046 upload saga can run the same registration from a Celery worker
        where there is no logged-in user. One definition, because the saga used
        to write the tuples itself through the legacy permission service — which
        F048 closed to business resources, leaving every approved upload
        retrying forever on `upload.fga`.
        """
        row = await KnowledgeFileDao.query_by_id(object_id)
        if row is None:
            raise SpaceFileNotFoundError()
        record = cls._new_file_permission_record(
            row=row,
            resource_type=object_type,
            parent_type=parent_type,
            parent_id=parent_id,
        )
        adapter = await cls._resource_adapter(object_type)
        await adapter.authorize_created(record=record, actor=actor)

    async def _project_resource_deletes(
        self,
        records: list[KnowledgeFilePermissionRecord],
    ) -> None:
        actor = await self._permission_actor()
        for record in records:
            adapter = await self._resource_adapter(record.resource_type)
            await adapter.project_delete(
                record=record,
                actor=actor,
            )

    async def _cleanup_resource_tuples(
        self,
        resources: list[tuple[str, int]],
    ) -> None:
        records = await self._load_resource_permission_records(resources)
        await self._project_resource_deletes(records)

    @classmethod
    async def sync_direct_space_user_permissions(
        cls,
        space_id: int,
        user_id: int,
        user_role: UserRoleEnum | None,
        *,
        is_active: bool,
        operator_user_id: int | None = None,
    ) -> None:
        """Project one active business membership as a stable Grant source."""

        model_key = _SPACE_MEMBER_ROLE_TO_MODEL.get(user_role) if is_active and user_role is not None else None
        adapter = await get_f048_resource_adapter("knowledge_space")
        await adapter.sync_membership(
            resource_id=str(space_id),
            operator_user_id=operator_user_id or user_id,
            subject_user_id=user_id,
            model_key=model_key,
        )

    @classmethod
    async def clear_space_authorization_for_private(
        cls,
        *,
        space: Knowledge,
        child_resources: list[tuple[str, int]],
        operator_user_id: int,
    ) -> None:
        """Remove ordinary local sources while preserving creator and parents."""

        container = await get_f048_resource_adapter("knowledge_space")
        record = await container.load_permission_record(
            resource_type="knowledge_space",
            resource_id=str(space.id),
        )
        if record is None:
            raise SpaceNotFoundError()
        actor = await cls._actor_for_record(
            operator_user_id=operator_user_id,
            tenant_id=record.tenant_id,
        )
        while True:
            target = await container.resolve_permission_target(
                resource_type="knowledge_space",
                resource_id=str(space.id),
                actor=actor,
                action="manage_permission",
            )
            runtime = await get_f048_runtime()
            outcome = await runtime.remove_ordinary_sources(
                actor=actor,
                target=target,
                idempotency_key=(f"space-private:{space.id}:{target.resource_version}"),
            )
            if outcome is None:
                break
        record = await container.load_permission_record(
            resource_type="knowledge_space",
            resource_id=str(space.id),
        )
        if record is None:
            raise SpaceNotFoundError()
        await container.sync_public_reader(
            record=record,
            actor=actor,
            enabled=False,
        )

        for resource_type, resource_id in child_resources:
            adapter = await get_f048_resource_adapter(resource_type)
            while True:
                target = await adapter.resolve_permission_target(
                    resource_type=resource_type,
                    resource_id=str(resource_id),
                    actor=actor,
                    action="manage_permission",
                )
                runtime = await get_f048_runtime()
                outcome = await runtime.remove_ordinary_sources(
                    actor=actor,
                    target=target,
                    idempotency_key=(f"space-private:{resource_type}:{resource_id}:{target.resource_version}"),
                )
                if outcome is None:
                    break

    @staticmethod
    async def _actor_for_record(
        *,
        operator_user_id: int,
        tenant_id: int,
    ):
        from bisheng.permission.domain.services.permission_action_service import (
            PermissionActor,
        )

        return PermissionActor(
            user_id=operator_user_id,
            current_tenant_id=tenant_id,
        )

    async def _revoke_direct_space_user_permissions(self, space_id: int, user_id: int) -> None:
        """Remove direct ReBAC grants and UI binding metadata for a space user."""
        await self.__class__.sync_direct_space_user_permissions(
            space_id,
            user_id,
            None,
            is_active=False,
            operator_user_id=self.login_user.user_id,
        )

    async def _get_effective_actions(
        self,
        object_type: str,
        object_id: int,
        *,
        space_id: int | None = None,
        shared: dict | None = None,
        include_public_viewer: bool = True,
    ) -> set[str]:
        del space_id, shared, include_public_viewer
        if object_type not in _RESOURCE_ACTIONS:
            return set()
        cache = self.__dict__.setdefault("_effective_actions_cache", {})
        cache_key = (object_type, str(object_id))
        if cache_key in cache:
            return set(cache[cache_key])
        action_map = await self._batch_actions(
            object_type,
            [object_id],
            _RESOURCE_ACTIONS[object_type],
        )
        actions = set(action_map.get(str(object_id), frozenset()))
        cache[cache_key] = actions
        return set(actions)

    async def _build_child_permission_context(self, space_id: int) -> dict:
        return {
            "space_id": space_id,
            "permissions": {},
        }

    async def _get_child_item_effective_actions(
        self,
        item: KnowledgeFile,
        *,
        space_id: int,
        context: dict,
    ) -> set[str]:
        del space_id
        object_type = "folder" if item.file_type == FileType.DIR.value else "knowledge_file"
        key = (object_type, str(item.id))
        permissions = context.setdefault("permissions", {})
        if key not in permissions:
            permissions[key] = await self._get_effective_actions(
                object_type,
                item.id,
            )
        return set(permissions[key])

    async def _chain_effective_actions(
        self,
        ancestor_ids: list[int],
        *,
        space_id: int,
        context: dict,
    ) -> set[str]:
        del context
        if ancestor_ids:
            return await self._get_effective_actions(
                "folder",
                ancestor_ids[-1],
            )
        return await self._get_effective_actions(
            "knowledge_space",
            space_id,
        )

    async def _public_space_viewer_actions(
        self,
        lineage: list[tuple[str, int]],
    ) -> set[str]:
        del lineage
        return set()

    async def can_write_space_container(self, space_id: int, parent_id: int | None = None) -> bool:
        """F030: best-effort boolean — can the acting user upload into this container?

        Populates ``writeable`` in the v2 file list. Mirrors the permission the
        ``add_file`` path enforces: ``upload_file`` on the target folder, or on
        the knowledge space itself when listing the root.
        """
        resource_type = "folder" if parent_id else "knowledge_space"
        resource_id = parent_id or space_id
        return await self._check_action(
            resource_type,
            resource_id,
            "upload_file",
        )

    async def _list_space_child_resources(self, space_id: int) -> list[tuple[str, int]]:
        async with get_async_db_session() as session:
            rows = (
                await session.exec(
                    select(KnowledgeFile.id, KnowledgeFile.file_type).where(
                        KnowledgeFile.knowledge_id == space_id,
                    )
                )
            ).all()
        return [
            ("folder", resource_id) if file_type == FileType.DIR.value else ("knowledge_file", resource_id)
            for resource_id, file_type in rows
        ]

    async def _require_read_permission(self, space_id: int) -> Knowledge:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await self._require_recycle_open_space(space_id)
        await self._require_action("knowledge_space", space_id, "visible")
        return space

    async def _require_recycle_open_space(
        self,
        space_id: int,
        parent_id: int | None = None,
        *,
        listing: bool = False,
    ) -> None:
        from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as recycle

        tenant_id = get_current_tenant_id()
        if tenant_id is None:
            return
        async with get_async_db_session() as session:
            if await recycle.space_is_deleting(session, tenant_id, space_id):
                raise SpaceNotFoundError()
            if parent_id is None:
                return
            if await recycle.folder_is_unavailable(session, tenant_id, space_id, parent_id, listing=listing):
                if listing:
                    raise SpaceFolderNotFoundError()
                raise SpaceFileChangeInvalidStateError(
                    msg="The destination folder is being deleted or is in the recycle bin."
                )

    async def _load_space_listing_scope(
        self,
        space_id: int,
        parent_id: int | None,
    ) -> tuple[Knowledge, KnowledgeFile | None]:
        """Validate a listing's space and parent without deciding authorization.

        Tenant filtering remains active on both business queries. Ordinary
        callers must also authorize the requested container before scanning.
        """
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await self._require_recycle_open_space(space_id, parent_id, listing=True)
        parent_folder = None
        if parent_id:
            parent_folder = await self._get_folder_for_action(space_id, parent_id)
        return space, parent_folder

    async def _require_container_read_permission(
        self,
        space_id: int,
        parent_id: int | None,
    ) -> tuple[Knowledge, KnowledgeFile | None]:
        """Authorize the requested container, including a directly granted subtree."""
        if not parent_id:
            return await self._require_read_permission(space_id), None
        space, folder = await self._load_space_listing_scope(space_id, parent_id)
        if folder is None:
            raise SpaceFolderNotFoundError()
        # A folder grant does not imply access to the space root or siblings.
        # The unified runtime resolves inheritance and CUSTOM boundaries.
        await self._require_action("folder", folder.id, "visible")
        return space, folder

    @staticmethod
    def _is_square_preview_space(space: Knowledge) -> bool:
        return space.is_released and space.auth_type in {
            AuthTypeEnum.PUBLIC,
            AuthTypeEnum.APPROVAL,
        }

    async def _require_space_info_permission(self, space_id: int) -> tuple[Knowledge, bool]:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await self._require_recycle_open_space(space_id)
        if await self._check_action(
            "knowledge_space",
            space_id,
            "visible",
        ):
            return space, True
        if self._is_square_preview_space(space):
            return space, False
        raise SpacePermissionDeniedError()

    # ──────────────────────────── Space CRUD ──────────────────────────────────

    @staticmethod
    async def _is_auto_tag_feature_visible() -> bool:
        (
            cfg,
            _inherited,
            _src,
            _has_override,
        ) = await WorkStationService.get_knowledge_space_config_with_meta()
        return bool(getattr(cfg, "auto_tag_visible", False)) if cfg else False

    @staticmethod
    async def _decorate_auto_tag_for_info(result: KnowledgeSpaceInfoResp) -> None:
        """Populate ``auto_tag_mode`` / ``auto_tag_custom_tags`` for the detail
        view and mask private library ids from the wire.

        A space is in "custom" mode when its bound library is the private one
        whose ``owner_knowledge_id`` equals the space id. In that case the
        client never sees the private library id — only the resolved tag list
        — so it cannot be re-bound from another space.
        """
        library_id = result.auto_tag_library_id
        if not library_id:
            result.auto_tag_mode = "library"
            result.auto_tag_custom_tags = None
            return
        library = await KnowledgeSpaceTagLibraryDao.aget(library_id)
        if library and library.owner_knowledge_id is not None and library.owner_knowledge_id == result.id:
            result.auto_tag_mode = "custom"
            result.auto_tag_custom_tags = list(library.tags or [])
            result.auto_tag_library_id = None
        else:
            result.auto_tag_mode = "library"
            result.auto_tag_custom_tags = None

    @classmethod
    async def _apply_auto_tag_binding(
        cls,
        *,
        knowledge: Knowledge,
        auto_tag_enabled: bool,
        auto_tag_library_id: int | None,
        auto_tag_custom_tags: list[str] | None,
        user_id: int,
        tenant_id: int | None,
    ) -> tuple[bool, int | None]:
        """Resolve the auto-tag fields for a knowledge space.

        Handles three modes for the *desired* state and reconciles any
        existing private library bound to ``knowledge.id``:

        * ``auto_tag_enabled=False`` — tear down any private library and
          unbind ``auto_tag_library_id``.
        * ``auto_tag_custom_tags`` provided — upsert a private library and
          point ``auto_tag_library_id`` at it. Any prior private library row
          for this knowledge id is overwritten in place.
        * ``auto_tag_library_id`` provided — validate the public library,
          then delete any orphan private library for this space.

        Returns the resolved ``(enabled, library_id)`` pair to persist.
        """
        if not auto_tag_enabled:
            await KnowledgeSpaceTagLibraryDao.adelete_private_for_knowledge(knowledge.id)
            return False, None

        if auto_tag_library_id is not None and auto_tag_custom_tags is not None:
            raise KnowledgeSpaceTagLibraryInvalidError(message="不能同时指定标签库与自定义标签")

        if auto_tag_custom_tags is not None:
            normalized = KnowledgeSpaceTagLibraryService.normalize_tags(auto_tag_custom_tags)
            if not normalized:
                raise KnowledgeSpaceTagLibraryInvalidError(message="开启自动标签时必须提供至少一个自定义标签")
            private = await KnowledgeSpaceTagLibraryDao.aupsert_private(
                knowledge_id=knowledge.id,
                tenant_id=tenant_id,
                user_id=user_id,
                tags=normalized,
            )
            return True, private.id

        # library mode
        await KnowledgeSpaceTagLibraryService.validate_bindable_library(auto_tag_library_id)
        # Clean up any leftover private library when switching custom → library
        await KnowledgeSpaceTagLibraryDao.adelete_private_for_knowledge(knowledge.id)
        return True, auto_tag_library_id

    async def create_knowledge_space(
        self,
        name: str,
        description: str | None = None,
        icon: str | None = None,
        auth_type: AuthTypeEnum = AuthTypeEnum.PUBLIC,
        is_released: bool = False,
        auto_tag_enabled: bool = False,
        auto_tag_library_id: int | None = None,
        auto_tag_custom_tags: list[str] | None = None,
        creation_request_id: str | None = None,
        initial_permissions: InitialPermissionsRequest | None = None,
        skip_user_limit: bool = False,
        materialize_creator: bool = True,
        owner_user_id: int | None = None,
    ) -> KnowledgeSpaceCreateResp:
        """Create a new knowledge space, subject to the role-level creation quota."""

        existing = await self._existing_creation(creation_request_id, None)
        workbench_llm = None
        if existing is None:
            if not skip_user_limit:
                await self._assert_space_creation_quota()

            workbench_llm = await LLMService.get_workbench_llm()
            if not workbench_llm or not workbench_llm.embedding_model:
                raise WorkbenchEmbeddingError()

        # Defence-in-depth: a tenant with the feature flag off must not be able to
        # configure auto-tag by hand-crafting requests. Normalize before hashing
        # so retries compare the effective business command.
        if not await self._is_auto_tag_feature_visible():
            auto_tag_enabled = False
            auto_tag_library_id = None
            auto_tag_custom_tags = None
        elif auto_tag_custom_tags is not None:
            auto_tag_custom_tags = KnowledgeSpaceTagLibraryService.normalize_tags(auto_tag_custom_tags)
        payload_hash = self._creation_payload_hash(
            name=name,
            description=description,
            icon=icon,
            auth_type=auth_type,
            is_released=is_released,
            auto_tag_enabled=auto_tag_enabled,
            auto_tag_library_id=auto_tag_library_id,
            auto_tag_custom_tags=auto_tag_custom_tags,
            initial_permissions=initial_permissions,
        )
        if existing is not None:
            if existing.creation_payload_hash != payload_hash:
                raise SpaceCreationRequestConflictError()
            return await self._complete_knowledge_creation(
                existing,
                creation_request_id=creation_request_id,
                initial_permissions=initial_permissions,
                owner_user_id=owner_user_id,
            )
        if workbench_llm is None or workbench_llm.embedding_model is None:
            raise WorkbenchEmbeddingError()

        # Library-id needs the freshly minted knowledge.id when we are upserting
        # a private library, so defer the auto-tag fields until after insert.
        db_knowledge = Knowledge(
            name=name,
            description=description,
            icon=icon,
            auth_type=auth_type,
            type=KnowledgeTypeEnum.SPACE.value,
            model=workbench_llm.embedding_model.id,
            is_released=is_released,
            auto_tag_enabled=False,
            auto_tag_library_id=None,
            creation_request_id=creation_request_id,
            creation_payload_hash=payload_hash if creation_request_id is not None else None,
        )

        created = True
        try:
            knowledge_space = KnowledgeService.create_knowledge_base(
                self.request, self.login_user, db_knowledge, skip_hook=True
            )
        except IntegrityError:
            # A concurrent request with the same durable key won the insert.
            # Only that exact command may be resumed; a different hash conflicts.
            knowledge_space = await self._existing_creation(creation_request_id, payload_hash)
            if knowledge_space is None:
                raise
            created = False

        if created and (auto_tag_enabled or auto_tag_library_id is not None or auto_tag_custom_tags is not None):
            resolved_enabled, resolved_library_id = await self._apply_auto_tag_binding(
                knowledge=knowledge_space,
                auto_tag_enabled=auto_tag_enabled,
                auto_tag_library_id=auto_tag_library_id,
                auto_tag_custom_tags=auto_tag_custom_tags,
                user_id=self.login_user.user_id,
                tenant_id=self.login_user.tenant_id,
            )
            if resolved_enabled or resolved_library_id is not None:
                knowledge_space.auto_tag_enabled = resolved_enabled
                knowledge_space.auto_tag_library_id = resolved_library_id
                knowledge_space = await KnowledgeDao.async_update_space(knowledge_space)

        result = await self._complete_knowledge_creation(
            knowledge_space,
            creation_request_id=creation_request_id,
            initial_permissions=initial_permissions,
            owner_user_id=owner_user_id,
        )

        if not created:
            return result

        # F045: a department knowledge space is managed by its single explicit
        # admin, so the creating super admin gets no front-facing CREATOR row.
        # Knowledge.user_id still records the operator for auditing.
        if materialize_creator:
            member = SpaceChannelMember(
                business_id=str(knowledge_space.id),
                business_type=BusinessTypeEnum.SPACE,
                user_id=self.login_user.user_id,
                user_role=UserRoleEnum.CREATOR,
                status=MembershipStatusEnum.ACTIVE,
            )
            await SpaceChannelMemberDao.async_insert_member(member)

        # Audit log for knowledge space creation
        await KnowledgeAuditTelemetryService.audit_create_knowledge_space(
            self.login_user, self.request, knowledge_space
        )

        return result

    async def _complete_knowledge_creation(
        self,
        knowledge_space: Knowledge,
        *,
        creation_request_id: str | None,
        initial_permissions: InitialPermissionsRequest | None,
        owner_user_id: int | None = None,
    ) -> KnowledgeSpaceCreateResp:
        container_adapter = await self._resource_adapter("knowledge_space")
        actor = await self._permission_actor()
        await container_adapter.authorize_created(
            record=KnowledgeContainerPermissionRecord(
                tenant_id=int(knowledge_space.tenant_id),
                resource_type="knowledge_space",
                resource_id=str(knowledge_space.id),
                status=KnowledgeState.PUBLISHED.name,
                kind=KnowledgeTypeEnum.SPACE.name,
                owner_user_id=int(owner_user_id or knowledge_space.user_id),
                permission_version=0,
                context_version=(f"created:knowledge_space:{knowledge_space.id}"),
            ),
            actor=actor,
        )
        permission_result = None
        if initial_permissions is not None and initial_permissions.grants:
            if self.initial_grant_application is None or creation_request_id is None:
                raise RuntimeError("F050 Initial Grant application is not configured")
            try:
                target = await container_adapter.resolve_permission_target(
                    resource_type="knowledge_space",
                    resource_id=str(knowledge_space.id),
                    actor=actor,
                    action="manage_permission",
                )
                request = InitialGrantRequest(
                    command_key=creation_request_id,
                    expected_catalog_release_id=initial_permissions.expected_catalog_release_id,
                    additions=tuple(
                        InitialGrantAddition(
                            model_key=grant.model_key,
                            subject_type=grant.subject.type,
                            subject_id=grant.subject.id,
                            userset_relation=grant.subject.userset_relation,
                            include_children=grant.subject.include_children,
                        )
                        for grant in initial_permissions.grants
                    ),
                )
                outcome = await self.initial_grant_application.apply(
                    actor=actor,
                    target=target,
                    request=request,
                )
                mutation = outcome.mutation
                permission_result = InitialPermissionApplyResult(
                    status="succeeded",
                    # None when every person named at creation was invited
                    # instead of granted, which leaves the resource untouched.
                    resource_version=(target.resource_version if mutation is None else mutation.resource_version),
                    assignee_ids=(
                        []
                        if mutation is None
                        else [
                            str(source.source_id)
                            for grant in mutation.grants
                            for source in grant.sources
                            if source.active and not source.protected
                        ]
                    ),
                    direct_applied_count=0 if mutation is None else len(mutation.grants),
                    invite_created_count=sum(1 for item in outcome.pending if item.outcome == "invite_created"),
                    invite_existing_count=sum(1 for item in outcome.pending if item.outcome == "invite_existing"),
                    results=[
                        AuthorizationItemResult(
                            operation="grant",
                            subject_type="user",
                            subject_id=int(item.subject_id),
                            relation=item.model_key,
                            model_id=item.model_key,
                            outcome=item.outcome,
                            approval_instance_id=item.approval_instance_id,
                        )
                        for item in outcome.pending
                    ],
                )
            except Exception as exc:
                # Ordinary Grants are explicitly the partial-success phase: the
                # business resource and protected owner are already durable.
                logger.exception("Initial Knowledge Space Grant mutation failed")
                permission_result = InitialPermissionApplyResult(
                    status="failed",
                    error_code=exc.code if isinstance(exc, BaseErrorCode) else 500,
                )
        return KnowledgeSpaceCreateResp.model_validate(
            {
                **knowledge_space.model_dump(),
                "initial_permission_result": permission_result,
            }
        )

    async def _existing_creation(
        self,
        creation_request_id: str | None,
        payload_hash: str | None,
    ) -> Knowledge | None:
        if creation_request_id is None:
            return None
        existing = await KnowledgeDao.aget_by_creation_request(
            tenant_id=int(self.login_user.tenant_id),
            user_id=int(self.login_user.user_id),
            knowledge_type=KnowledgeTypeEnum.SPACE.value,
            creation_request_id=creation_request_id,
        )
        if existing is not None and payload_hash is not None and existing.creation_payload_hash != payload_hash:
            raise SpaceCreationRequestConflictError()
        return existing

    @staticmethod
    def _creation_payload_hash(
        *,
        name: str,
        description: str | None,
        icon: str | None,
        auth_type: AuthTypeEnum,
        is_released: bool,
        auto_tag_enabled: bool,
        auto_tag_library_id: int | None,
        auto_tag_custom_tags: list[str] | None,
        initial_permissions: InitialPermissionsRequest | None,
    ) -> str:
        payload = {
            "name": name,
            "description": description,
            "icon": icon,
            "auth_type": auth_type.value,
            "is_released": is_released,
            "auto_tag_enabled": auto_tag_enabled,
            "auto_tag_library_id": auto_tag_library_id,
            "auto_tag_custom_tags": auto_tag_custom_tags,
            "initial_permissions": None,
        }
        if initial_permissions is not None:
            grants = sorted(
                (
                    {
                        "model_key": grant.model_key.strip(),
                        "subject": {
                            "type": grant.subject.type.strip().lower(),
                            "id": grant.subject.id.strip(),
                            "userset_relation": grant.subject.userset_relation,
                            "include_children": grant.subject.include_children,
                        },
                    }
                    for grant in initial_permissions.grants
                ),
                key=lambda row: (
                    row["model_key"],
                    row["subject"]["type"],
                    row["subject"]["id"],
                    row["subject"]["userset_relation"] or "",
                    row["subject"]["include_children"],
                ),
            )
            payload["initial_permissions"] = {
                "expected_catalog_release_id": initial_permissions.expected_catalog_release_id,
                "grants": grants,
            }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return sha256(canonical.encode()).hexdigest()

    async def get_creation_permission_context(self) -> dict[str, object]:
        prospective, actor, tenant_id = await self._prospective_creation_access()
        return await prospective.get_context(
            actor=actor,
            tenant_id=tenant_id,
            resource_type="knowledge_space",
        )

    async def list_creation_grant_users(
        self,
        *,
        keyword: str,
        page: int,
        page_size: int,
    ) -> dict[str, object]:
        prospective, actor, tenant_id = await self._prospective_creation_access()
        return await prospective.list_users(
            actor=actor,
            tenant_id=tenant_id,
            resource_type="knowledge_space",
            keyword=keyword,
            page=page,
            page_size=page_size,
        )

    async def list_creation_grant_user_tree_children(
        self,
        *,
        parent_id: int | None,
        user_page: int,
        user_page_size: int,
    ) -> dict[str, object]:
        prospective, actor, tenant_id = await self._prospective_creation_access()
        return await prospective.list_user_tree_children(
            actor=actor,
            tenant_id=tenant_id,
            resource_type="knowledge_space",
            parent_id=parent_id,
            user_page=user_page,
            user_page_size=user_page_size,
        )

    async def search_creation_grant_user_tree(
        self,
        *,
        keyword: str,
        limit: int,
    ) -> dict[str, object]:
        prospective, actor, tenant_id = await self._prospective_creation_access()
        return await prospective.search_user_tree(
            actor=actor,
            tenant_id=tenant_id,
            resource_type="knowledge_space",
            keyword=keyword,
            limit=limit,
        )

    async def list_creation_grant_user_groups(
        self,
        *,
        keyword: str,
        page: int,
        page_size: int,
    ) -> dict[str, object]:
        prospective, actor, tenant_id = await self._prospective_creation_access()
        return await prospective.list_user_groups(
            actor=actor,
            tenant_id=tenant_id,
            resource_type="knowledge_space",
            keyword=keyword,
            page=page,
            page_size=page_size,
        )

    async def list_creation_grant_department_children(
        self,
        *,
        parent_id: int | None,
    ) -> list[dict[str, object]]:
        prospective, actor, tenant_id = await self._prospective_creation_access()
        return await prospective.list_department_children(
            actor=actor,
            tenant_id=tenant_id,
            resource_type="knowledge_space",
            parent_id=parent_id,
        )

    async def search_creation_grant_departments(
        self,
        *,
        keyword: str,
        limit: int,
    ) -> dict[str, object]:
        prospective, actor, tenant_id = await self._prospective_creation_access()
        return await prospective.search_departments(
            actor=actor,
            tenant_id=tenant_id,
            resource_type="knowledge_space",
            keyword=keyword,
            limit=limit,
        )

    async def get_creation_grant_department_path(self, department_id: int) -> dict[str, object]:
        prospective, actor, tenant_id = await self._prospective_creation_access()
        return await prospective.get_department_path(
            actor=actor,
            tenant_id=tenant_id,
            resource_type="knowledge_space",
            department_id=department_id,
        )

    async def _assert_space_creation_quota(self) -> None:
        """Enforce the role-configurable cap on Knowledge Spaces a user may create.

        Reads the quota through ``get_effective_quota`` rather than
        ``check_quota``: this also guards the six F050 prospective-grant GET
        endpoints, two of which fire on every keystroke in a search box.
        ``check_quota`` walks the tenant chain and, on a Root tenant, fans out
        one COUNT per active child; ``get_effective_quota`` short-circuits on an
        unlimited role quota and only touches the tenant when that tenant
        actually sets the key.

        Counting stays on ``async_count_spaces_by_user`` (department spaces
        excluded) so the gate keeps its own single definition, independent of
        the quota engine's counting path.
        """
        effective = await QuotaService.get_effective_quota(
            self.login_user.user_id,
            QuotaResourceType.KNOWLEDGE_SPACE,
            self.login_user.tenant_id,
            login_user=self.login_user,
        )
        if effective == -1:
            return
        count = await KnowledgeDao.async_count_spaces_by_user(
            self.login_user.user_id,
            exclude_department_spaces=True,
        )
        if count >= effective:
            raise SpaceLimitError()

    async def _prospective_creation_access(self):
        if self.prospective_grant_application is None:
            raise RuntimeError("F050 Prospective Grant application is not configured")
        await self._assert_space_creation_quota()
        workbench_llm = await LLMService.get_workbench_llm()
        if not workbench_llm or not workbench_llm.embedding_model:
            raise WorkbenchEmbeddingError()
        return (
            self.prospective_grant_application,
            await self._permission_actor(),
            int(self.login_user.tenant_id),
        )

    async def get_space_info(self, space_id: int) -> KnowledgeSpaceInfoResp:
        request_started_at = perf_counter()
        stage = "prepare"
        stage_elapsed_ms = dict.fromkeys(
            (
                "prepare_elapsed_ms",
                "auth_elapsed_ms",
                "member_count_elapsed_ms",
                "file_count_elapsed_ms",
                "creator_elapsed_ms",
                "subscription_role_elapsed_ms",
                "download_catalog_elapsed_ms",
                "department_elapsed_ms",
                "auto_tag_elapsed_ms",
                "rebuild_elapsed_ms",
            ),
            0.0,
        )
        has_content_permission: bool | None = None

        @contextmanager
        def measure_stage(name: str) -> Iterator[None]:
            nonlocal stage
            stage = name
            started_at = perf_counter()
            try:
                yield
            finally:
                # Include the time spent in a stage even when it raises.
                stage_elapsed_ms[f"{name}_elapsed_ms"] += (perf_counter() - started_at) * 1000

        def emit_info_metric(*, status: str, error_type: str | None = None) -> None:
            emit_metric(
                "knowledge_space_info",
                status=status,
                space_id=space_id,
                has_content_permission=has_content_permission,
                failed_stage=stage if status == "error" else None,
                error_type=error_type,
                actor_resolve_count=self._permission_actor_resolve_count,
                actor_cache_hits=self._permission_actor_cache_hits,
                actor_resolve_elapsed_ms=self._permission_actor_resolve_elapsed_ms,
                total_elapsed_ms=(perf_counter() - request_started_at) * 1000,
                **stage_elapsed_ms,
            )

        try:
            with measure_stage("prepare"):
                from bisheng.worker import rebuild_knowledge_celery

            with measure_stage("auth"):
                space, has_content_permission = await self._require_space_info_permission(space_id)

            with measure_stage("member_count"):
                follower_num = await SpaceChannelMemberDao.async_count_space_members(space_id)
            with measure_stage("file_count"):
                total_file_num = (await KnowledgeFileDao.async_count_success_files_batch([space_id])).get(space_id, 0)
            with measure_stage("prepare"):
                result = KnowledgeSpaceInfoResp(**space.model_dump())
                result.follower_num = follower_num
                result.file_num = total_file_num
            with measure_stage("creator"):
                if space.user_id != self.login_user.user_id:
                    create_user = await UserDao.aget_user(space.user_id)
                    result.user_name = create_user.user_name if create_user else str(space.user_id)
                else:
                    result.user_name = self.login_user.user_name

            with measure_stage("subscription_role"):
                if space.user_id == self.login_user.user_id:
                    result.user_role = UserRoleEnum.CREATOR
                    membership_status = SpaceSubscriptionStatusEnum.SUBSCRIBED
                    self._apply_subscription_flags(result, membership_status)
                else:
                    has_joined_visibility = await self._has_joined_visibility(
                        space_id,
                        has_content_permission=has_content_permission,
                    )
                    member_info = await SpaceChannelMemberDao.async_find_member(
                        space_id=space.id,
                        user_id=self.login_user.user_id,
                    )
                    membership_status = self._resolve_subscription_status(member_info)
                    if member_info and member_info.is_active:
                        result.user_role = member_info.user_role
                    subscription_status = self._resolve_effective_subscription_status(
                        membership_status,
                        has_visible=has_joined_visibility,
                    )
                    self._apply_subscription_flags(result, subscription_status)
                    if result.user_role is None and has_content_permission:
                        result.user_role = (
                            UserRoleEnum.ADMIN
                            if await self._check_action(
                                "knowledge_space",
                                space_id,
                                "manage_permission",
                            )
                            else UserRoleEnum.MEMBER
                        )
                result.membership_status = membership_status
            with measure_stage("download_catalog"):
                # COFCO offers downloads without a per-file affordance check.
                # Preserve the Catalog switch; preview-only callers skip it.
                if has_content_permission:
                    runtime = await get_f048_runtime()
                    result.download_action_enabled = "download" in await runtime.effective_actions("knowledge_file")
            # The share-link guard only needs the entry's visible decision.
            # Full button permissions are fetched through my-permissions.
            with measure_stage("prepare"):
                result.actions = ["visible"] if has_content_permission else []
            with measure_stage("department"):
                await self._decorate_department_metadata([result])
            with measure_stage("auto_tag"):
                await self._decorate_auto_tag_for_info(result)

            with measure_stage("rebuild"):
                if space.state != KnowledgeState.PUBLISHED.value:
                    current_tid = get_current_tenant_id()
                    if space.tenant_id is None or current_tid in (None, space.tenant_id):
                        rebuild_knowledge_celery.delay(
                            space_id,
                            new_model_id=space.model,
                            invoke_user_id=self.login_user.user_id,
                        )
                    else:
                        logger.warning(
                            "skip knowledge space rebuild across tenant boundary: "
                            "space_id={} space_tenant_id={} current_tenant_id={} user_id={}",
                            space.id,
                            space.tenant_id,
                            current_tid,
                            self.login_user.user_id,
                        )
        except Exception as exc:
            emit_info_metric(status="error", error_type=type(exc).__name__)
            raise

        emit_info_metric(status="success")
        return result

    async def clear_space(self, space_id: int) -> None:
        """F030: clear a knowledge space's contents but keep the space itself.

        Mirrors ``delete_space``'s content cleanup (vector + ES + minio + child
        file/folder rows + child FGA tuples) while preserving the space row, its
        members, space-level FGA tuples and tag library — i.e. name/description/id
        and membership survive, only the files/folders inside are removed.
        """
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await self._require_action("knowledge_space", space_id, "delete")
        await self._require_recycle_open_space(space_id)
        from bisheng.knowledge.domain.repositories.knowledge_space_recycle_repository import member_query

        tenant_id = get_current_tenant_id()
        if tenant_id is not None:
            async with get_async_db_session() as session:
                if (await session.exec(member_query(tenant_id, space_id).limit(1))).first() is not None:
                    raise SpaceFileChangeConflictError(msg="The space contains active recycle bin items.")
        child_resources = await self._list_space_child_resources(space_id)
        child_permission_records = await self._load_resource_permission_records(child_resources)
        await self._project_resource_deletes(child_permission_records)

        # Cleaned vector + ES data
        await asyncio.to_thread(KnowledgeService.delete_knowledge_file_in_vector, space)
        # Cleaned minio data
        await asyncio.to_thread(KnowledgeService.delete_knowledge_file_in_minio, space_id)

        # Remove child file/folder rows only (only_clear keeps the space row).
        await KnowledgeDao.async_delete_knowledge(knowledge_id=space_id, only_clear=True)
        self._dispatch_knowledge_chat_rehome(
            source_space_id=space_id,
            resources=child_resources,
            reason="clear_space",
        )

        # The vector drop above removed the Milvus collection + ES index; recreate
        # empty ones so the cleared space stays queryable (empty result, not 500).
        await asyncio.to_thread(KnowledgeService._init_knowledge_indices_sync, self.login_user.user_id, space)

    async def delete_space(self, space_id: int) -> None:
        from bisheng.knowledge.domain.services.knowledge_space_recycle_service import KnowledgeSpaceRecycleService

        await KnowledgeSpaceRecycleService(self).delete_space(space_id)

    async def finish_recycle_space_delete(self, space: Knowledge) -> None:
        """Apply the existing space side effects after physical recycle cleanup."""
        space_id = space.id
        child_resources = await self._list_space_child_resources(space_id)
        original_members = await SpaceChannelMemberDao.async_get_members_by_space(space_id)
        original_member_ids = {member.user_id for member in original_members}
        original_member_ids.update(await self._authorized_space_user_ids(space_id))
        child_permission_records = await self._load_resource_permission_records(child_resources)
        container_adapter = await self._resource_adapter("knowledge_space")
        container_record = await container_adapter.load_permission_record(
            resource_type="knowledge_space",
            resource_id=str(space_id),
        )
        if container_record is None:
            raise SpaceNotFoundError()
        actor = await self._permission_actor()
        await self._project_resource_deletes(child_permission_records)
        await container_adapter.project_delete(
            record=container_record,
            actor=actor,
        )

        await self._send_space_event_notification(
            action_code=SPACE_DELETED_MESSAGE,
            receiver_user_ids=sorted(original_member_ids),
            space_id=space_id,
            space_name=space.name,
            navigable=False,
        )

        # Drop the private auto-tag library bound to this space (if any) so
        # we never leave orphan rows in knowledge_space_tag_library.
        try:
            await KnowledgeSpaceTagLibraryDao.adelete_private_for_knowledge(space_id)
        except Exception as e:
            _logger.warning(
                "Failed to delete private tag library for space %s: %s",
                space_id,
                e,
            )

        # delete space channel memeber
        await SpaceChannelMemberDao.clean_space_member(space_id)

        # TC-040: prune channel ➜ knowledge-space sync bindings that target
        # this space so the channel UI and the Celery sync worker stop
        # referencing a tombstone. Import lazily to avoid pulling the channel
        # module into the knowledge module's import graph.
        from bisheng.channel.domain.models.channel_knowledge_sync import (
            ChannelKnowledgeSyncDao,
        )

        try:
            await ChannelKnowledgeSyncDao.adelete_by_space_id(str(space_id))
        except Exception as e:
            _logger.warning(
                "Failed to cleanup channel knowledge sync bindings for space %s: %s",
                space_id,
                e,
            )

        # Audit log and telemetry
        if self.request is not None:
            await KnowledgeAuditTelemetryService.audit_delete_knowledge_space(self.login_user, self.request, space)
        KnowledgeAuditTelemetryService.telemetry_delete_knowledge(self.login_user)
        return

    async def update_knowledge_space(
        self,
        space_id: int,
        name: str | None = None,
        description: str | None = None,
        icon: str | None = None,
        auth_type: AuthTypeEnum | None = None,
        is_released: bool = False,
        auto_tag_enabled: bool | None = None,
        auto_tag_library_id: int | None = None,
        auto_tag_custom_tags: list[str] | None = None,
    ) -> Knowledge:
        """Modify an existing knowledge space."""
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()

        await self._require_action("knowledge_space", space_id, "edit")

        old_auth_type = space.auth_type
        # A space bound to a department is shared by construction — it can
        # never be turned private, including one that predates the binding.
        if auth_type == AuthTypeEnum.PRIVATE:
            department_binding = await DepartmentKnowledgeSpaceDao.aget_by_space_id(space_id)
            if department_binding is not None:
                raise DepartmentSpacePrivateForbiddenError()

        if name is not None:
            space.name = name
        if description is not None:
            space.description = description
        if icon is not None:
            space.icon = icon
        if auth_type is not None:
            space.auth_type = auth_type
        space.is_released = is_released

        auto_tag_touched = (
            auto_tag_enabled is not None or auto_tag_library_id is not None or auto_tag_custom_tags is not None
        )
        if auto_tag_touched:
            if not await self._is_auto_tag_feature_visible():
                # Tenant has the feature gated off — force-disable instead of
                # honouring the request payload.
                desired_enabled = False
                desired_library_id: int | None = None
                desired_custom_tags: list[str] | None = None
            else:
                desired_enabled = space.auto_tag_enabled if auto_tag_enabled is None else auto_tag_enabled
                desired_library_id = auto_tag_library_id
                desired_custom_tags = auto_tag_custom_tags
                if desired_enabled and desired_library_id is None and desired_custom_tags is None:
                    # Toggling enabled without choosing a source — fall back to
                    # the currently bound library so validate_bindable_library
                    # still runs (and rejects empty libraries).
                    desired_library_id = space.auto_tag_library_id

            resolved_enabled, resolved_library_id = await self._apply_auto_tag_binding(
                knowledge=space,
                auto_tag_enabled=desired_enabled,
                auto_tag_library_id=desired_library_id,
                auto_tag_custom_tags=desired_custom_tags,
                user_id=self.login_user.user_id,
                tenant_id=self.login_user.tenant_id,
            )
            space.auto_tag_enabled = resolved_enabled
            space.auto_tag_library_id = resolved_library_id

        space = await KnowledgeDao.async_update_space(space)
        new_auth_type = space.auth_type
        # When switching to PRIVATE, remove all non-creator members
        if old_auth_type != AuthTypeEnum.PRIVATE and new_auth_type == AuthTypeEnum.PRIVATE:
            removed_members = await SpaceChannelMemberDao.async_get_members_by_space(space_id)
            removed_user_ids = {
                member.user_id for member in removed_members if member.user_role != UserRoleEnum.CREATOR
            }
            removed_user_ids.update(await self._authorized_space_user_ids(space_id))
            child_resources = await self._list_space_child_resources(space_id)
            await self.__class__.clear_space_authorization_for_private(
                space=space,
                child_resources=child_resources,
                operator_user_id=self.login_user.user_id,
            )
            await SpaceChannelMemberDao.async_delete_non_creator_members(space_id)
            await self._send_space_event_notification(
                action_code=SPACE_MADE_PRIVATE_MESSAGE,
                receiver_user_ids=sorted(removed_user_ids),
                space_id=space_id,
                space_name=space.name,
                navigable=False,
            )
        elif old_auth_type == AuthTypeEnum.APPROVAL and new_auth_type == AuthTypeEnum.PUBLIC:
            pending_members = await SpaceChannelMemberDao.async_get_members_by_space(
                space_id,
                status=MembershipStatusEnum.PENDING,
            )
            for member in pending_members:
                member.status = MembershipStatusEnum.ACTIVE
                await SpaceChannelMemberDao.update(member)
                await self.__class__.sync_direct_space_user_permissions(
                    space_id,
                    member.user_id,
                    member.user_role,
                    is_active=True,
                    operator_user_id=self.login_user.user_id,
                )
            await SpaceChannelMemberDao.async_delete_rejected_members(space_id)

        return space

    # ──────────────────────────── Listings ────────────────────────────────────

    async def _format_basic_spaces(self, space_ids: list[int], order_by: str) -> list[KnowledgeRead]:
        """Format an already-authorized space list with only per-user pin state."""
        if not space_ids:
            return []

        spaces = await KnowledgeDao.async_get_spaces_by_ids(space_ids, order_by)
        return await self._format_basic_space_rows(spaces)

    async def _format_basic_space_rows(self, spaces: list[Knowledge]) -> list[KnowledgeRead]:
        """Format already-loaded rows without permission, count, or metadata reads."""

        if not spaces:
            return []
        pinned_ids = await KnowledgeSpaceUserPinDao.list_pinned_space_ids(self.login_user.user_id)
        results = [
            KnowledgeRead(
                **space.model_dump(),
                is_pinned=space.id in pinned_ids,
            )
            for space in spaces
        ]
        return [item for item in results if item.is_pinned] + [item for item in results if not item.is_pinned]

    @staticmethod
    def _sort_joined_space_rows(spaces: list[Knowledge], order_by: str) -> list[Knowledge]:
        """Restore one deterministic business order after chunked ID queries."""

        if order_by == "name":
            return sorted(spaces, key=lambda row: (row.name.casefold(), int(row.id or 0)))
        if order_by == "create_time":
            return sorted(
                spaces,
                key=lambda row: (row.create_time or datetime.min, int(row.id or 0)),
                reverse=True,
            )
        return sorted(
            spaces,
            key=lambda row: (row.update_time or datetime.min, int(row.id or 0)),
            reverse=True,
        )

    async def _format_member_spaces(
        self,
        members: list[SpaceChannelMember],
        order_by: str,
    ) -> list[KnowledgeSpaceListItemResp]:
        if not members:
            return []

        members_map = {int(one.business_id): one for one in members}
        res = await KnowledgeDao.async_get_spaces_by_ids(list(members_map.keys()), order_by)
        # Pin state comes from the per-user pin table, not the legacy member row.
        pinned_ids = await KnowledgeSpaceUserPinDao.list_pinned_space_ids(self.login_user.user_id)
        pinned_spaces = []
        normal_spaces = []
        for one in res:
            member_conf = members_map.get(one.id)
            if not member_conf:
                continue

            if one.id in pinned_ids:
                pinned_spaces.append(
                    KnowledgeSpaceListItemResp(
                        **one.model_dump(),
                        is_pinned=True,
                        user_role=member_conf.user_role,
                        subscription_status=SpaceSubscriptionStatusEnum.SUBSCRIBED,
                        is_followed=True,
                    )
                )
            else:
                normal_spaces.append(
                    KnowledgeSpaceListItemResp(
                        **one.model_dump(),
                        is_pinned=False,
                        user_role=member_conf.user_role,
                        subscription_status=SpaceSubscriptionStatusEnum.SUBSCRIBED,
                        is_followed=True,
                    )
                )
        return pinned_spaces + normal_spaces

    async def get_my_created_spaces(self, order_by: str = "update_time") -> list[KnowledgeSpaceListItemResp]:
        members = await SpaceChannelMemberDao.async_get_user_created_members(self.login_user.user_id)
        if members:
            department_space_ids = set(
                (
                    await DepartmentKnowledgeSpaceDao.aget_department_ids_by_space_ids(
                        [int(member.business_id) for member in members]
                    )
                ).keys()
            )
            members = [member for member in members if int(member.business_id) not in department_space_ids]
        return await self._format_member_spaces(members, order_by)

    async def get_my_managed_spaces(self, order_by: str = "name") -> list[KnowledgeRead]:
        """Use visible IDs and bulk edit checks for non-global actors."""
        started = perf_counter()
        stage = "actor"
        elapsed = dict.fromkeys(("actor", "visible_ids", "candidates", "members", "permission", "metadata"), 0.0)
        visible_count = loaded_count = batch_count = 0
        result: list[KnowledgeRead] = []
        status = "error"
        error_type = None
        system_scope = False

        @contextmanager
        def measure(name: str):
            nonlocal stage
            stage = name
            phase_started = perf_counter()
            try:
                yield
            finally:
                elapsed[name] += (perf_counter() - phase_started) * 1000

        try:
            with measure("actor"):
                actor = await self._permission_actor()
                runtime = await get_f048_runtime()
                system_scope = actor.super_admin and actor.data_scope == DATA_SCOPE_ALL
            visible_ids: list[int] | None = None
            if not system_scope:
                with measure("visible_ids"):
                    visible = await runtime.list_visible_objects(
                        actor, resource_type="knowledge_space", max_results=_MANAGED_VISIBLE_MAX_RESULTS
                    )
                    if visible.resource_type != "knowledge_space" or visible.status != "NORMAL":
                        raise PermissionEnumerationIncompleteError(msg="Knowledge-space enumeration is incomplete")
                    try:
                        visible_ids = list(dict.fromkeys(int(value) for value in visible.object_ids))
                    except (TypeError, ValueError) as exc:
                        raise PermissionEnumerationIncompleteError(
                            msg="Knowledge-space enumeration returned an invalid ID", exception=exc
                        ) from exc
                    if any(str(int(value)) != value or int(value) <= 0 for value in visible.object_ids):
                        raise PermissionEnumerationIncompleteError(
                            msg="Knowledge-space enumeration returned an invalid ID"
                        )
                    if len(visible_ids) > _MANAGED_VISIBLE_MAX_RESULTS:
                        raise PermissionEnumerationIncompleteError(msg="Knowledge-space enumeration exceeded capacity")
                    visible_count = len(visible_ids)
            with measure("candidates"):
                spaces = (
                    await self.space_listing_repository.list_spaces(visible_ids, order_by)
                    if visible_ids is None or visible_ids
                    else []
                )
                # Defense against stale enumeration IDs and an incorrectly
                # scoped business loader, including the global-admin branch.
                spaces = [space for space in spaces if space.tenant_id == actor.current_tenant_id]
                loaded_count = len(spaces)
            with measure("members"):
                members = (
                    await SpaceChannelMemberDao.async_get_user_managed_members(self.login_user.user_id)
                    if spaces
                    else []
                )
            action_map: dict[str, frozenset[str]] = {}
            with measure("permission"):
                if system_scope:
                    action_map = {
                        str(space.id): frozenset(("visible", "edit", "manage_permission")) for space in spaces
                    }
                elif spaces:
                    adapter = self.f048_permission_adapter or await self._resource_adapter("knowledge_space")
                    member_ids = {int(member.business_id) for member in members}
                    rows_by_id = {str(space.id): space for space in spaces}
                    for offset in range(0, len(spaces), _MANAGED_PERMISSION_BATCH_SIZE):
                        batch_count += 1
                        targets = await adapter.resolve_permission_targets_from_rows(
                            rows=spaces[offset : offset + _MANAGED_PERMISSION_BATCH_SIZE],
                            resource_type="knowledge_space",
                            actor=actor,
                        )
                        edit_map = await batch_check_verified_business_actions(
                            actor=actor, targets=targets, actions=("edit",)
                        )
                        editable = tuple(
                            target
                            for target in targets
                            if "edit" in edit_map.get((target.resource_type, target.resource_id), frozenset())
                        )
                        visible_map = await batch_check_verified_business_visible(actor=actor, targets=editable)
                        allowed = tuple(
                            target
                            for target in editable
                            if visible_map.get((target.resource_type, target.resource_id), False)
                        )
                        # Management is display metadata only. Do not require
                        # it from an editor or expand it for known member roles.
                        role_targets = tuple(
                            target
                            for target in allowed
                            if int(target.resource_id) not in member_ids
                            and rows_by_id[target.resource_id].user_id != self.login_user.user_id
                        )
                        roles = await batch_check_verified_business_actions(
                            actor=actor, targets=role_targets, actions=("manage_permission",)
                        )
                        for target in allowed:
                            action_map[target.resource_id] = frozenset(("visible", "edit")) | roles.get(
                                (target.resource_type, target.resource_id), frozenset()
                            )
            with measure("metadata"):
                result = await self._format_managed_space_rows(spaces, memberships=members, action_map=action_map)
            status = "success"
            return result
        except Exception as exc:
            error_type = type(exc).__name__
            raise
        finally:
            emit_metric(
                "knowledge_space_managed",
                status=status,
                system_scope=system_scope,
                visible_count=visible_count,
                candidate_count=loaded_count,
                batch_count=batch_count,
                returned_count=len(result),
                total_elapsed_ms=(perf_counter() - started) * 1000,
                failed_stage=stage if status == "error" else None,
                error_type=error_type,
                **{f"{name}_elapsed_ms": value for name, value in elapsed.items()},
            )

    async def get_my_followed_spaces(self, order_by: str = "update_time") -> list[KnowledgeRead]:
        """Return complete personally visible spaces created by another user."""

        started = perf_counter()
        runtime = await get_f048_runtime()
        actor = await self._permission_actor()
        fga_started = perf_counter()
        visible = await runtime.list_visible_objects(
            actor,
            resource_type="knowledge_space",
            max_results=_JOINED_VISIBLE_MAX_RESULTS,
        )
        fga_elapsed_ms = (perf_counter() - fga_started) * 1000
        try:
            visible_ids = [int(resource_id) for resource_id in visible.object_ids]
        except (TypeError, ValueError) as exc:
            raise PermissionEnumerationIncompleteError(
                msg="Knowledge-space visible enumeration returned an invalid resource ID",
                exception=exc,
            ) from exc

        spaces: list[Knowledge] = []
        db_started = perf_counter()
        for offset in range(0, len(visible_ids), _JOINED_DB_ID_BATCH_SIZE):
            spaces.extend(
                await KnowledgeDao.async_get_joined_spaces_by_visible_ids(
                    visible_ids[offset : offset + _JOINED_DB_ID_BATCH_SIZE],
                    tenant_id=actor.current_tenant_id,
                    exclude_creator_id=actor.user_id,
                    order_by=order_by,
                )
            )
        result = await self._format_basic_space_rows(self._sort_joined_space_rows(spaces, order_by))
        emit_metric(
            "permission_visible_list",
            tenant=actor.current_tenant_id,
            resource_type="knowledge_space",
            strategy="visible_ids_first_joined",
            candidate_count=len(visible_ids),
            visible_count=len(visible_ids),
            scanned_count=len(visible_ids),
            scan_amplification=1 if visible_ids else 0,
            stream_completed=True,
            capacity=_JOINED_VISIBLE_MAX_RESULTS,
            db_elapsed_ms=(perf_counter() - db_started) * 1000,
            fga_elapsed_ms=fga_elapsed_ms,
            total_elapsed_ms=(perf_counter() - started) * 1000,
            returned_count=len(result),
            alert=("capacity_80_percent" if len(visible_ids) >= _JOINED_VISIBLE_MAX_RESULTS * 0.8 else None),
        )
        return result

    async def alist_mine_and_joined_cursor(
        self,
        name: str | None = None,
        page_size: int = 10,
        cursor: str | None = None,
    ) -> "PageInfiniteCursorData":
        """F030 AD-08: unified v2 list of "我创建的 + 我加入的" knowledge spaces.

        Reuses ``get_my_created_spaces`` + ``get_my_followed_spaces`` (each returns
        the fully-decorated ``KnowledgeRead`` list for ``self.login_user``), merges
        & de-dupes by id, applies an optional name filter, then pseudo-cursor
        pagination (key=``[page_num]``, **no total**, INV-6 — mirrors F027 AD-15).
        Department spaces and the square are intentionally excluded.
        "我" follows ``self.login_user`` (the resolved operator / 代用户).
        """
        from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
        from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError
        from bisheng.common.schemas.api import PageInfiniteCursorData

        context = "filelib_space|mine_joined"
        try:
            decoded = decode_cursor(cursor, expected_key_len=1, expected_context=context)
        except CursorDecodeError as exc:
            raise KnowledgeSpaceInvalidCursorError(exception=exc)
        page_num = decoded[0] if decoded else 1
        if not isinstance(page_num, int) or page_num < 1:
            raise KnowledgeSpaceInvalidCursorError()

        created = await self.get_my_created_spaces()
        # exclude_created=True inside get_my_followed_spaces guarantees no overlap.
        joined = await self.get_my_followed_spaces()

        merged: dict = {}
        for space in [*created, *joined]:
            merged[space.id] = space
        items = list(merged.values())

        if name:
            keyword = name.strip().lower()
            items = [sp for sp in items if sp.name and keyword in sp.name.lower()]

        # Default order: update_time desc (fall back to create_time / id when null).
        items.sort(
            key=lambda sp: (sp.update_time or sp.create_time or datetime.min, sp.id),
            reverse=True,
        )

        start = (page_num - 1) * page_size
        page_items = items[start : start + page_size + 1]
        has_more = len(page_items) > page_size
        page_items = page_items[:page_size]

        # F030: enrich the page with creator user_name + the acting identity's
        # effective permission ids (the v1 list paths leave these unset). Only the
        # page is enriched, so the cost is bounded by page_size.
        if page_items:
            user_ids = {sp.user_id for sp in page_items if sp.user_id is not None}
            users = await UserDao.aget_user_by_ids(list(user_ids)) or []
            user_name_map = {u.user_id: u.user_name for u in users}
            action_lists = await asyncio.gather(
                *[self._get_effective_actions("knowledge_space", sp.id) for sp in page_items]
            )
            for sp, actions in zip(page_items, action_lists, strict=True):
                sp.user_name = user_name_map.get(sp.user_id, str(sp.user_id))
                sp.actions = sorted(actions)

        next_cursor = encode_cursor((page_num + 1,), context=context) if has_more else None
        return PageInfiniteCursorData(
            data=page_items,
            page_size=page_size,
            has_more=has_more,
            next_cursor=next_cursor,
        )

    async def asearch_space_children_cursor(
        self,
        space_id: int,
        parent_id: int | None = None,
        keyword: str | None = None,
        file_status: list[int] | None = None,
        page_size: int = 20,
        cursor: str | None = None,
    ) -> "PageInfiniteCursorData":
        """F030: keyword search over a space's files, adapted to the cursor contract.

        The v2 file list keeps a single ``PageInfiniteCursorData`` shape whether or
        not a keyword is supplied. ``search_space_children`` batch-scans the
        candidate set and returns ``has_more`` directly (F040 — it no longer
        materialises every match to compute a total), so we forward that
        ``has_more`` via the F027 AD-15 pseudo-cursor (key=``[page_num]``).
        ``total`` is **not** exposed.
        """
        from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
        from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError

        context = "filelib_space|search"
        try:
            decoded = decode_cursor(cursor, expected_key_len=1, expected_context=context)
        except CursorDecodeError as exc:
            raise KnowledgeSpaceInvalidCursorError(exception=exc)
        page_num = decoded[0] if decoded else 1
        if not isinstance(page_num, int) or page_num < 1:
            raise KnowledgeSpaceInvalidCursorError()

        result = await self.search_space_children(
            space_id,
            parent_id=parent_id,
            keyword=keyword,
            page=page_num,
            page_size=page_size,
            file_status=file_status,
        )
        rows = result.get("data", [])
        has_more = bool(result.get("has_more"))
        next_cursor = encode_cursor((page_num + 1,), context=context) if has_more else None
        return FolderDeletionPage(
            scope_deletion_status=result.get("scope_deletion_status"),
            data=rows,
            page_size=page_size,
            has_more=has_more,
            next_cursor=next_cursor,
        )

    async def list_uploadable_spaces(
        self,
        *,
        keyword: str | None = None,
        limit: int = 200,
    ) -> list[Knowledge]:
        """Scan tenant-owned candidates and BatchCheck exact upload_file."""

        spaces: list[Knowledge] = []
        cursor = None
        while len(spaces) < limit:
            batch = await KnowledgeDao.aget_all_knowledge(
                name=keyword,
                knowledge_type=KnowledgeTypeEnum.SPACE,
                sort_by="update_time",
                limit=100,
                cursor=cursor,
            )
            if not batch:
                break
            action_map = await self._batch_actions(
                "knowledge_space",
                [space.id for space in batch],
                ("upload_file",),
            )
            spaces.extend(space for space in batch if "upload_file" in action_map.get(str(space.id), frozenset()))
            if len(batch) < 100:
                break
            last = batch[-1]
            cursor = [last.update_time, last.id]
        return spaces[:limit]

    async def list_open_uploadable_spaces(
        self,
        *,
        name: str | None,
        page_size: int,
        cursor: str | None,
    ) -> "PageInfiniteCursorData":
        from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
        from bisheng.common.schemas.api import PageInfiniteCursorData

        context = f"filelib_space|uploadable|{name or ''}"
        try:
            after = decode_cursor(cursor, expected_key_len=2, expected_context=context)
        except CursorDecodeError as exc:
            raise KnowledgeSpaceInvalidCursorError(exception=exc) from exc
        visible = []
        next_cursor = None
        while True:
            rows = await KnowledgeDao.aget_all_knowledge(
                name=name,
                knowledge_type=KnowledgeTypeEnum.SPACE,
                limit=100,
                cursor=after,
            )
            if not rows:
                break
            actions = await self._batch_actions(
                "knowledge_space",
                [row.id for row in rows],
                ("visible", "upload_file"),
            )
            for row in rows:
                if {"visible", "upload_file"} <= set(actions.get(str(row.id), ())):
                    if len(visible) == page_size:
                        next_cursor = encode_cursor(after, context=context)
                        break
                    visible.append({"id": row.id, "name": row.name, "type": row.type})
                after = [row.update_time, row.id]
            if next_cursor is not None or len(rows) < 100:
                break
        return PageInfiniteCursorData(
            data=visible,
            page_size=page_size,
            has_more=next_cursor is not None,
            next_cursor=next_cursor,
        )

    async def list_open_space_items(
        self,
        space_id: int,
        *,
        parent_id: int | None,
        file_ids: list[int] | None,
        page_size: int,
        cursor: str | None,
        file_status: list[int] | None = None,
    ) -> "PageInfiniteCursorData":
        """List descendant directories or resolve explicit file IDs without a per-directory walk."""
        from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
        from bisheng.common.schemas.api import PageInfiniteCursorData

        if file_ids is None or parent_id is not None:
            space, folder = await self._require_container_read_permission(space_id, parent_id)
        else:
            space, folder = await self._load_space_listing_scope(space_id, None)
        prefix = f"{folder.file_level_path or ''}/{folder.id}" if folder else None
        identifiers = sorted(set(file_ids or ()))
        statuses = sorted(set(file_status or ()))
        context = f"filelib_space|{space_id}|{parent_id}|{identifiers}|{statuses}"
        try:
            after = decode_cursor(cursor, expected_key_len=1, expected_context=context)
        except CursorDecodeError as exc:
            raise KnowledgeSpaceInvalidCursorError(exception=exc) from exc
        last_id = after[0] if after else 0
        if isinstance(last_id, bool) or not isinstance(last_id, int) or last_id < 0:
            raise KnowledgeSpaceInvalidCursorError()

        repo = self.knowledge_file_repo
        if repo is None:
            raise RuntimeError("KnowledgeFileRepository is required for open file lookups")
        permission_context = await self._build_child_permission_context(space_id)
        permission_context["verified_space"] = space
        excluded = await self._get_file_change_excluded_ids(space_id=space_id)
        results = []
        next_cursor = None
        while True:
            candidates = await repo.list_open_space_items(
                space.id,
                after_id=last_id,
                limit=100,
                prefix=prefix,
                file_ids=identifiers if file_ids is not None else None,
                file_status=statuses,
            )
            if not candidates:
                break
            visible = await self._filter_visible_child_items(
                [row for row in candidates if row.id not in excluded],
                space_id=space_id,
                context=permission_context,
            )
            visible_ids = {row.id for row in visible}
            for row in candidates:
                if row.id in visible_ids:
                    if len(results) == page_size:
                        next_cursor = encode_cursor((last_id,), context=context)
                        break
                    results.append(row)
                last_id = row.id
            if next_cursor is not None or len(candidates) < 100:
                break

        ancestors = sorted(
            {int(part) for row in results for part in (row.file_level_path or "").split("/") if part.isdecimal()}
        )
        parent_names = {}
        for batch in range(0, len(ancestors), 100):
            ancestor_ids = ancestors[batch : batch + 100]
            ancestor_rows = await repo.find_by_ids(ancestor_ids)
            visible_ancestors = await self._filter_visible_child_items(
                [row for row in ancestor_rows if row.knowledge_id == space_id and row.file_type == FileType.DIR.value],
                space_id=space_id,
                context=permission_context,
            )
            parent_names.update({row.id: row.file_name for row in visible_ancestors if row.id not in excluded})

        if file_ids is not None:
            data = await self._handle_file_folder_extra_info(results, file_change_excluded_ids=excluded)
        else:
            data = [{"id": row.id, "file_name": row.file_name, "file_type": row.file_type} for row in results]
        for row, item in zip(results, data, strict=True):
            path = [int(part) for part in (row.file_level_path or "").split("/") if part.isdecimal()]
            known = []
            for item_id in reversed(path):
                if item_id not in parent_names:
                    break
                known.append(parent_names[item_id])
            item.update(
                {
                    "parent_id": path[-1] if path and path[-1] in parent_names else None,
                    "parent_path": "/".join(reversed(known)) or None,
                }
            )
        return PageInfiniteCursorData(
            data=data,
            page_size=page_size,
            has_more=next_cursor is not None,
            next_cursor=next_cursor,
        )

    async def pin_space(self, space_id: int, is_pinned: bool = True) -> bool:
        """Pin/unpin a knowledge space for the current user.

        Pin state lives in the decoupled ``knowledge_space_user_pin`` table, not
        on the membership row — a user may pin a space reachable only via ReBAC /
        department authorization (no membership row). We gate on concrete
        ``visible`` first so a pin can only be written for a space the user can
        actually see.
        """
        await self._require_read_permission(space_id)
        if is_pinned:
            await KnowledgeSpaceUserPinDao.pin(user_id=self.login_user.user_id, space_id=space_id)
        else:
            await KnowledgeSpaceUserPinDao.unpin(user_id=self.login_user.user_id, space_id=space_id)
        return True

    async def get_knowledge_square(self, keyword: str | None = None, page: int = 1, page_size: int = 20) -> dict:
        from bisheng.user.domain.services.user import UserService

        """
        Return PUBLIC/APPROVAL spaces for the Knowledge Square with pagination, sorted by:
        1. Not-joined first (easier to explore)
        2. Already-joined or pending last
        3. Within each group: unique active subscriber count descending
        Sorting and pagination are handled at the SQL level for efficiency.
        Returns: {"total": int, "page": int, "page_size": int, "data": List[KnowledgeSpaceInfoResp]}
        """
        # 1. SQL-level paginated query with multi-table JOIN
        rows, total = await asyncio.gather(
            KnowledgeDao.async_get_public_spaces_paginated(
                user_id=self.login_user.user_id,
                keyword=keyword,
                page=page,
                page_size=page_size,
            ),
            KnowledgeDao.async_count_public_spaces(keyword=keyword),
        )

        if not rows:
            return {"total": 0, "page": page, "page_size": page_size, "data": []}

        # 2. Collect current page space IDs and creator IDs for enrichment
        space_ids_int = [row[0].id for row in rows]
        creator_ids = list({row[0].user_id for row in rows if row[0].user_id})

        # 3. Batch fetch creator info and file counts for the current page only
        creator_users_task = UserDao.aget_user_by_ids(creator_ids) if creator_ids else None
        if creator_users_task:
            creator_users, success_file_map = await asyncio.gather(
                creator_users_task,
                KnowledgeFileDao.async_count_success_files_batch(space_ids_int),
            )
        else:
            creator_users = []
            success_file_map = await KnowledgeFileDao.async_count_success_files_batch(space_ids_int)
        user_map = {u.user_id: u for u in (creator_users or [])}

        # 4. Build response items
        result_list: list = []
        for space, member_status, member_updated_at, subscriber_count in rows:
            creator = user_map.get(space.user_id)
            subscription_status = (
                SpaceSubscriptionStatusEnum.SUBSCRIBED
                if space.user_id == self.login_user.user_id
                else self._resolve_subscription_status_from_fields(member_status, member_updated_at)
            )
            result_list.append(
                KnowledgeSpaceInfoResp(
                    **space.model_dump(),
                    **{
                        "space": space,
                        "is_followed": subscription_status == SpaceSubscriptionStatusEnum.SUBSCRIBED,
                        "is_pending": subscription_status == SpaceSubscriptionStatusEnum.PENDING,
                        "membership_status": subscription_status,
                        "subscription_status": subscription_status,
                        "user_name": creator.user_name if creator else str(space.user_id),
                        "avatar": await UserService.get_avatar_share_link(creator.avatar) if creator else None,
                        "file_num": success_file_map.get(space.id, 0),
                        "follower_num": subscriber_count,
                    },
                )
            )

        await self._decorate_department_metadata(result_list)
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "data": result_list,
        }

    async def _send_space_event_notification(
        self,
        *,
        action_code: str,
        receiver_user_ids: list[int],
        space_id: int,
        space_name: str | None = None,
        navigable: bool = False,
    ) -> None:
        if not self.message_service or not receiver_user_ids:
            return
        try:
            if space_name is None:
                space = await KnowledgeDao.aquery_by_id(space_id)
                space_name = space.name if space else str(space_id)
            await self.message_service.send_generic_notify(
                sender=self.login_user.user_id,
                receiver_user_ids=receiver_user_ids,
                content_item_list=build_notify_content(
                    action_code=action_code,
                    target_name=space_name,
                    business_type="knowledge_space_id",
                    business_id=space_id,
                    actor_user_id=self.login_user.user_id,
                    actor_user_name=getattr(self.login_user, "user_name", None),
                    navigable=navigable,
                ),
                action_code=action_code,
            )
        except Exception:
            _logger.exception(
                "failed to send knowledge-space event notification: action_code=%s space_id=%s",
                action_code,
                space_id,
            )

    @staticmethod
    async def _authorized_space_user_ids(space_id: int) -> set[int]:
        del space_id
        return set()

    async def _enrich_with_version_info(self, items: list[KnowledgeFile]) -> list[KnowledgeFile]:
        """Attach version_no / is_multi_version / has_similar to file items in-place.

        Requires self.version_repo to be set.  Folders are skipped (file_type==0).
        The method mutates each KnowledgeFile object by setting dynamic attributes;
        these are picked up by _handle_file_folder_extra_info when it calls
        model_dump() because it updates the dict with the extra fields.
        Returns the same list for convenience.
        """
        if not self.version_repo:
            # version_repo is injected by the DI factory for the list/search paths
            # that render version columns. Reaching _enrich_with_version_info without
            # it means this instance was built bypassing that injection, so files
            # would silently render as single-version. Surface the misconfiguration
            # instead of masking it (no-op when version_repo is correctly injected).
            logger.warning(
                "KnowledgeSpaceService.version_repo not injected; skipping version enrichment "
                "({} items would render as single-version)",
                len(items),
            )
            return items

        file_items = [it for it in items if it.file_type != FileType.DIR.value]
        if not file_items:
            return items

        file_id_list = [f.id for f in file_items]
        # Fetch primary version rows for all visible file-page items in one query.
        primary_versions = await self.version_repo.find_primary_versions_by_file_ids(file_id_list)
        # Map: knowledge_file_id -> KnowledgeDocumentVersion
        ver_by_file: dict[int, KnowledgeDocumentVersion] = {v.knowledge_file_id: v for v in primary_versions}

        # Count all versions per document to determine is_multi_version.
        # Batch by unique document_ids to avoid N queries.
        # Uses the module-level get_async_db_session so that tests can patch it.
        from sqlalchemy import func as _func

        doc_ids = list({v.document_id for v in primary_versions})
        doc_version_counts: dict[int, int] = {}
        if doc_ids:
            stmt = (
                select(
                    KnowledgeDocumentVersion.document_id,
                    _func.count(KnowledgeDocumentVersion.id),
                )
                .where(KnowledgeDocumentVersion.document_id.in_(doc_ids))
                .group_by(KnowledgeDocumentVersion.document_id)
            )
            async with get_async_db_session() as session:
                rows = (await session.execute(stmt)).all()
            doc_version_counts = {row[0]: row[1] for row in rows}

        for item in file_items:
            ver = ver_by_file.get(item.id)
            if ver is not None:
                count = doc_version_counts.get(ver.document_id, 1)
                item._version_no = ver.version_no
                item._is_multi_version = count > 1
            else:
                item._version_no = None
                item._is_multi_version = False
            item._has_similar = item.similar_status == 1

        return items

    async def _handle_file_folder_extra_info(
        self,
        res: list[KnowledgeFile],
        *,
        space_creator_user_id: int | None = None,
        file_change_excluded_ids: set[int] | None = None,
    ) -> list[dict]:
        folder_prefix_groups: dict[tuple[int, int], dict[int, str]] = {}
        file_ids = []
        for one in res:
            if one.file_type == FileType.DIR:
                folder_prefix = f"{one.file_level_path or ''}/{one.id}"
                group_key = (int(one.knowledge_id), folder_prefix.count("/"))
                folder_prefix_groups.setdefault(group_key, {})[int(one.id)] = folder_prefix
            else:
                file_ids.append(one.id)

        # Prefixes at the same depth cannot contain one another. Children pages
        # therefore use one query, while search results split parent/child hits.
        folder_states = {}
        if folder_prefix_groups:
            if self.knowledge_file_repo is None:
                raise RuntimeError("KnowledgeFileRepository is required for folder enrichment")
            for (knowledge_id, _depth), folder_prefixes in sorted(folder_prefix_groups.items()):
                folder_states.update(
                    await self.knowledge_file_repo.find_folder_descendant_status_flags(
                        knowledge_id,
                        folder_prefixes,
                        # F046: files awaiting file-change approval are missing from the
                        # listing, so they must not make their parent folder look abnormal.
                        excluded_file_ids=file_change_excluded_ids,
                    )
                )
        is_space_creator = space_creator_user_id is not None and int(space_creator_user_id) == int(
            self.login_user.user_id
        )

        # file need find all tags
        file_tags = {}
        if file_ids:
            tag_dict = await asyncio.to_thread(
                TagDao.get_tags_by_resource_batch,
                [ResourceTypeEnum.SPACE_FILE],
                [str(fid) for fid in file_ids],
            )
            for fid_str, tags in tag_dict.items():
                file_tags[int(fid_str)] = [{"id": t.id, "name": t.name} for t in tags]

        result = []
        deleting_ids = await self._recycle_deleting_ids(res)
        for one in res:
            item = one.model_dump()
            if one.id in deleting_ids:
                item["recycle_status"] = "deleting"
            if item.get("user_metadata"):
                item["user_metadata"] = public_metadata(item["user_metadata"])
            if one.file_type == FileType.DIR:
                state = folder_states.get(one.id)
                has_abnormal = state.has_abnormal_files if state is not None else False
                item.update(
                    {
                        "has_failed_files": has_abnormal,
                        "has_abnormal_files": is_space_creator and has_abnormal,
                        "has_processing_files": state.has_processing_files if state is not None else False,
                    }
                )
            else:
                item["thumbnails"] = self.get_logo_share_link(one.thumbnails)
                item["tags"] = file_tags.get(one.id, [])
                # Version enrichment fields set by _enrich_with_version_info (if version_repo is set).
                item["version_no"] = getattr(one, "_version_no", None)
                item["is_multi_version"] = getattr(one, "_is_multi_version", False)
                item["has_similar"] = getattr(one, "_has_similar", (one.similar_status == 1))
            result.append(item)

        return await self._enrich_file_change_approval_views(res, result)

    async def _recycle_deleting_ids(self, rows: list[KnowledgeFile]) -> set[int]:
        from bisheng.knowledge.domain.models.knowledge_space_recycle import (
            KnowledgeSpaceRecycleMember,
            RecycleState,
        )
        from bisheng.knowledge.domain.repositories.knowledge_space_recycle_repository import member_query

        tenant_id = get_current_tenant_id()
        if tenant_id is None or not rows:
            return set()
        ids = set()
        async with get_async_db_session() as session:
            for space_id in {row.knowledge_id for row in rows}:
                query = member_query(tenant_id, space_id, (RecycleState.DELETING,)).where(
                    col(KnowledgeSpaceRecycleMember.resource_id).in_([row.id for row in rows]),
                )
                ids.update((await session.exec(query)).all())
        return ids

    async def _filter_visible_child_items_reference(
        self,
        items: list[KnowledgeFile],
        *,
        space_id: int,
        context: dict | None = None,
    ) -> list[KnowledgeFile]:
        return await self._filter_visible_child_items(
            items,
            space_id=space_id,
            context=context,
        )

    async def _filter_visible_child_items(
        self,
        items: list[KnowledgeFile],
        *,
        space_id: int,
        context: dict | None = None,
    ) -> list[KnowledgeFile]:
        if not items:
            return []
        context = context or {"permissions": {}}
        permissions = context.setdefault("permissions", {})
        by_type = {
            "folder": [item.id for item in items if item.file_type == FileType.DIR.value],
            "knowledge_file": [item.id for item in items if item.file_type != FileType.DIR.value],
        }
        actor = await self._permission_actor()
        verified_space = context.get("verified_space")
        performance = context.setdefault("performance", {})
        if verified_space is not None:
            target_started_at = perf_counter()
            adapter = await self._resource_adapter("knowledge_file")
            targets = await adapter.resolve_permission_targets_from_rows(
                rows=items,
                knowledge=verified_space,
                actor=actor,
                action="visible",
            )
            performance["target_build_elapsed_ms"] = (
                performance.get(
                    "target_build_elapsed_ms",
                    0.0,
                )
                + (perf_counter() - target_started_at) * 1000
            )
            performance["verified_target_count"] = performance.get(
                "verified_target_count",
                0,
            ) + len(targets)

            decision_started_at = perf_counter()
            visible_map = await batch_check_verified_business_visible(
                actor=actor,
                targets=targets,
            )
            performance["decision_elapsed_ms"] = (
                performance.get(
                    "decision_elapsed_ms",
                    0.0,
                )
                + (perf_counter() - decision_started_at) * 1000
            )
            for resource_type, resource_ids in by_type.items():
                for resource_id in resource_ids:
                    permissions[(resource_type, str(resource_id))] = (
                        {"visible"} if visible_map.get((resource_type, str(resource_id)), False) else set()
                    )
        else:
            # Compatibility path for callers that have only ids. The children
            # endpoint supplies verified_space and never enters this branch.
            for resource_type, resource_ids in by_type.items():
                if not resource_ids:
                    continue
                visible_map = await batch_check_business_visible(
                    self.login_user,
                    resource_type=resource_type,
                    resource_ids=resource_ids,
                    actor=actor,
                )
                for resource_id in resource_ids:
                    permissions[(resource_type, str(resource_id))] = (
                        {"visible"} if visible_map.get(str(resource_id), False) else set()
                    )
        visible_keys = {key for key, value in permissions.items() if value}
        visible = [
            item
            for item in items
            if (
                ("folder" if item.file_type == FileType.DIR.value else "knowledge_file"),
                str(item.id),
            )
            in visible_keys
        ]
        return await self._hide_others_failed_files(visible, space_id=space_id)

    async def _can_manage_space_cached(self, space_id: int) -> bool:
        """Admin / space manager check, resolved once per space per request."""
        if self.login_user.is_admin():
            return True
        cache = self.__dict__.setdefault("_can_manage_space_cache", {})
        normalized = int(space_id)
        if normalized not in cache:
            cache[normalized] = await self._check_action(
                "knowledge_space",
                normalized,
                "manage_permission",
            )
        return cache[normalized]

    async def _hide_others_failed_files(
        self,
        items: list[KnowledgeFile],
        *,
        space_id: int,
    ) -> list[KnowledgeFile]:
        """A parse failure is only the uploader's (and the managers') business.

        Everyone else in the space sees neither the row nor, through the folder rollup that
        reuses this filter, any hint of it. The rule lives here rather than in the client's
        `file_status` query so listing, folder rollup and any other reader agree — the query
        param it replaces hid the row from the uploader too, and left the file reachable by
        anyone who called the API directly.

        Timeout and violation are deliberately NOT covered: they stayed visible to every
        member under the old client rule, and a violation in particular is the space's
        business, not just the uploader's.
        """
        failed_items = [
            item
            for item in items
            if item.file_type != FileType.DIR.value and item.status == KnowledgeFileStatus.FAILED.value
        ]
        if not failed_items:
            return items
        if await self._can_manage_space_cached(space_id):
            return items
        user_id = self.login_user.user_id
        hidden = {int(item.id) for item in failed_items if getattr(item, "user_id", None) != user_id}
        if not hidden:
            return items
        return [item for item in items if int(item.id) not in hidden]

    async def _scan_visible_child_items(
        self,
        *,
        space_id: int,
        parent_id: int | None,
        file_ids: list[int] | None,
        order_field: str,
        order_sort: str,
        file_status: list[int] | None,
        file_type: int | None,
        page_size: int,
        cursor: list | None = None,
        exclude_file_ids: list[int] | None = None,
        system_scope: bool = False,
        verified_space: Knowledge | None = None,
        public_preview_space: Knowledge | None = None,
    ) -> tuple[list[KnowledgeFile], bool, list | None]:
        """F027 cursor-paginated scan: keep fetching batches via keyset, fold
        through ReBAC filtering, stop once we've accumulated ``page_size + 1``
        visible items (the +1 probes ``has_more``) or the DB is exhausted.

        Returns visible items, ``has_more``, and the last consumed candidate
        key. The response cursor must resume after that candidate, not after the
        last visible row, so denied rows are not rescanned on the next page.
        """
        from bisheng.knowledge.domain.models.knowledge_space_file import _compute_ext_rank_python

        visible_page_items: list[KnowledgeFile] = []
        candidate_batch_size = min(max(page_size + 1, 1), _CHILD_PERMISSION_SCAN_BATCH_SIZE)
        scan_started_at = perf_counter()
        permission_context = (
            None
            if system_scope or public_preview_space is not None
            else await self._build_child_permission_context(space_id)
        )
        if permission_context is not None and verified_space is not None:
            permission_context["verified_space"] = verified_space
        file_change_excluded_ids = await self._get_file_change_excluded_ids(space_id=space_id)
        batch_cursor: list | None = list(cursor) if cursor else None
        resume_cursor: list | None = None
        scanned_candidates = 0
        batch_count = 0
        db_elapsed_ms = 0.0
        permission_elapsed_ms = 0.0

        def emit_scan_metric(*, has_more: bool) -> None:
            amplification = scanned_candidates / max(len(visible_page_items), 1)
            emit_metric(
                "permission_visible_list",
                resource_type="space_child",
                strategy="candidate_first_batch_check",
                candidate_count=scanned_candidates,
                visible_count=len(visible_page_items),
                scanned_candidates=scanned_candidates,
                returned_items=len(visible_page_items),
                scanned_count=scanned_candidates,
                scan_amplification=amplification,
                stream_completed=True,
                has_more=has_more,
                alert="scan_amplification" if amplification > 10 else None,
                batch_count=batch_count,
                system_scope=system_scope,
                db_elapsed_ms=db_elapsed_ms,
                permission_elapsed_ms=permission_elapsed_ms,
                total_elapsed_ms=(perf_counter() - scan_started_at) * 1000,
                target_build_elapsed_ms=(permission_context or {})
                .get("performance", {})
                .get("target_build_elapsed_ms", 0.0),
                permission_decision_elapsed_ms=(permission_context or {})
                .get("performance", {})
                .get("decision_elapsed_ms", 0.0),
                verified_target_count=(permission_context or {}).get("performance", {}).get("verified_target_count", 0),
            )

        def candidate_cursor(item: KnowledgeFile) -> list:
            return [
                item.file_type,
                _compute_ext_rank_python(item.file_name),
                item.update_time,
                item.id,
            ]

        while True:
            batch_count += 1
            db_started_at = perf_counter()
            batch_items = await SpaceFileDao.async_list_children(
                space_id,
                parent_id,
                file_ids=file_ids,
                order_field=order_field,
                order_sort=order_sort,
                file_status=file_status,
                page=0,  # cursor mode bypasses OFFSET
                page_size=candidate_batch_size,
                file_type=file_type,
                exclude_file_ids=exclude_file_ids,
                cursor=batch_cursor,
            )
            db_elapsed_ms += (perf_counter() - db_started_at) * 1000
            if not batch_items:
                break

            visible_batch = batch_items
            if public_preview_space is not None:
                visible_batch = await self._filter_public_preview_items(batch_items, space=public_preview_space)
            elif not system_scope:
                permission_started_at = perf_counter()
                visible_batch = await self._filter_visible_child_items(
                    batch_items,
                    space_id=space_id,
                    context=permission_context,
                )
                permission_elapsed_ms += (perf_counter() - permission_started_at) * 1000
            visible_ids = {item.id for item in visible_batch}
            visible_ids -= file_change_excluded_ids
            for item in batch_items:
                if item.id in visible_ids:
                    if len(visible_page_items) == page_size:
                        emit_scan_metric(has_more=True)
                        return visible_page_items, True, resume_cursor
                    visible_page_items.append(item)
                scanned_candidates += 1
                resume_cursor = candidate_cursor(item)

            # Advance batch_cursor to the LAST DB row of this batch (not last
            # visible) so the next batch picks up strictly after; if we used
            # the last visible, items filtered out between them would be
            # re-emitted on the next batch.
            last_db = batch_items[-1]
            batch_cursor = candidate_cursor(last_db)

            if len(batch_items) < candidate_batch_size:
                break

        emit_scan_metric(has_more=False)
        return visible_page_items, False, None

    async def _scan_visible_search_items(
        self,
        *,
        space_id: int,
        file_name: str | None,
        filter_files: list[int] | None,
        extra_file_ids: list[int] | None,
        file_status: list[int] | None,
        file_level_path: str | None,
        order_field: str,
        order_sort: str,
        exclude_file_ids: list[int] | None,
        page: int,
        page_size: int,
        system_scope: bool = False,
    ) -> tuple[list[KnowledgeFile], bool]:
        """F040 batch-scan for keyword search: fetch the candidate set in
        successive OFFSET windows (``id``-tie-broken for a stable order across
        batches), fold each window through the SAME ReBAC visibility filter, and
        accumulate until we have ``page * page_size + 1`` visible items (the +1
        probes ``has_more``) or the candidates are exhausted.

        Returns ``(page_slice, has_more)`` where ``page_slice`` is the requested
        page's visible items. This bounds the DB fetch + visibility evaluation to
        what the page needs, instead of materialising every keyword match and
        filtering all of it just to slice one page. The shared
        ``permission_context`` keeps the binding index from being rebuilt per
        batch (same idea as ``_scan_visible_child_items``).
        """
        needed = page * page_size + 1
        permission_context = None if system_scope else await self._build_child_permission_context(space_id)
        file_change_excluded_ids = await self._get_file_change_excluded_ids(space_id=space_id)
        visible: list[KnowledgeFile] = []
        batch_num = 0

        while len(visible) < needed:
            batch_num += 1
            batch = await KnowledgeFileDao.aget_file_by_filters(
                space_id,
                file_name=file_name,
                file_ids=filter_files,
                extra_file_ids=extra_file_ids,
                status=file_status,
                file_level_path=file_level_path,
                order_by="file_type",
                order_field=order_field,
                order_sort=order_sort,
                exclude_file_ids=exclude_file_ids,
                page=batch_num,
                page_size=_SEARCH_SCAN_BATCH_SIZE,
                id_tiebreaker=True,
            )
            if not batch:
                break
            if system_scope:
                visible.extend(item for item in batch if int(item.id) not in file_change_excluded_ids)
            else:
                visible.extend(
                    item
                    for item in await self._filter_visible_child_items(
                        batch,
                        space_id=space_id,
                        context=permission_context,
                    )
                    if int(item.id) not in file_change_excluded_ids
                )
            if len(batch) < _SEARCH_SCAN_BATCH_SIZE:
                break

        has_more = len(visible) > page * page_size
        page_slice = visible[(page - 1) * page_size : page * page_size]
        return page_slice, has_more

    async def _filter_public_preview_items(
        self, items: list[KnowledgeFile], *, space: Knowledge
    ) -> list[KnowledgeFile]:
        """A published directory can list only resources inheriting from its verified parent."""
        candidates = {}
        for item in items:
            if item.id is None or item.knowledge_id != space.id or item.tenant_id != space.tenant_id:
                continue
            if item.file_type == FileType.DIR.value and item.status == FolderStatus.NORMAL:
                resource_type = "folder"
            elif item.file_type == FileType.FILE.value and item.status == KnowledgeFileStatus.SUCCESS.value:
                resource_type = "knowledge_file"
            else:
                continue

            path = (item.file_level_path or "").strip("/")
            parent_type = "folder" if path else "knowledge_space"
            parent_id = path.rsplit("/", 1)[-1] if path else str(space.id)
            candidates[(space.tenant_id, resource_type, str(item.id))] = (item, parent_type, parent_id)

        if not candidates:
            return []
        runtime = await get_f048_runtime()
        snapshots = await runtime.get_permission_snapshots(tuple(candidates))
        return [
            item
            for key, (item, parent_type, parent_id) in candidates.items()
            if (snapshot := snapshots.get(key)) is not None
            and snapshot.mode == "INHERIT"
            and snapshot.projection_state == "CURRENT"
            and (snapshot.parent_type, snapshot.parent_id) == (parent_type, parent_id)
        ]

    async def list_public_preview_children(
        self,
        space_id: int,
        *,
        parent_id: int | None = None,
        cursor: str | None = None,
        page_size: int = 20,
    ) -> "PageInfiniteCursorData":
        """List catalog metadata for a same-tenant, released PUBLIC space."""
        from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
        from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError
        from bisheng.common.schemas.api import PageInfiniteCursorData

        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await self._require_recycle_open_space(space_id)
        actor = await self._permission_actor()
        if (
            not space.is_released
            or space.auth_type != AuthTypeEnum.PUBLIC
            or space.tenant_id != actor.current_tenant_id
            or actor.subject_type != "user"
            or actor.data_scope != DATA_SCOPE_ALL
        ):
            raise SpacePermissionDeniedError()

        if parent_id is not None:
            parent = await self._get_folder_for_action(space_id, parent_id)
            ancestors = tuple(part for part in (parent.file_level_path or "").split("/") if part)
            if any(not part.isdecimal() for part in ancestors):
                raise SpacePermissionDeniedError()
            chain_ids = (*map(int, ancestors), parent_id)
            ancestor_rows = await KnowledgeFileDao.aget_file_by_ids(list(chain_ids[:-1])) if ancestors else []
            chain = {row.id: row for row in (*ancestor_rows, parent)}
            excluded_ids = await self._get_file_change_excluded_ids(space_id=space_id)
            if (
                len(chain) != len(chain_ids)
                or chain.keys() != set(chain_ids)
                or any(
                    folder_id in excluded_ids
                    or chain[folder_id].file_type != FileType.DIR.value
                    or tuple(part for part in (chain[folder_id].file_level_path or "").split("/") if part)
                    != ancestors[:index]
                    for index, folder_id in enumerate(chain_ids)
                )
            ):
                raise SpacePermissionDeniedError()
            if len(await self._filter_public_preview_items(list(chain.values()), space=space)) != len(chain_ids):
                raise SpacePermissionDeniedError()

        context = f"public_space_preview|space={space_id}|parent={parent_id}"
        try:
            decoded = decode_cursor(cursor, expected_key_len=4, expected_context=context)
        except CursorDecodeError as exc:
            raise KnowledgeSpaceInvalidCursorError(exception=exc) from exc

        excluded_versions = (
            await self.version_repo.find_non_primary_file_ids_by_knowledge_ids([space_id])
            if self.version_repo is not None
            else None
        )
        rows, has_more, next_key = await self._scan_visible_child_items(
            space_id=space_id,
            parent_id=parent_id,
            file_ids=None,
            order_field="file_type",
            order_sort="asc",
            file_status=[KnowledgeFileStatus.SUCCESS.value],
            file_type=None,
            page_size=page_size,
            cursor=decoded,
            exclude_file_ids=excluded_versions,
            public_preview_space=space,
        )
        return PageInfiniteCursorData(
            data=[
                {
                    "id": row.id,
                    "file_name": row.file_name,
                    "file_type": row.file_type,
                    "file_size": row.file_size,
                    "status": row.status,
                    "parent_id": parent_id,
                    "create_time": row.create_time,
                    "update_time": row.update_time,
                }
                for row in rows
            ],
            page_size=page_size,
            has_more=has_more,
            next_cursor=encode_cursor(next_key, context=context) if has_more and next_key else None,
        )

    async def list_space_children(
        self,
        space_id: int,
        parent_id: int | None = None,
        file_ids: list[int] | None = None,
        order_field: str = "file_type",
        order_sort: str = "asc",
        file_status: list[int] | None = None,
        cursor: str | None = None,
        page_size: int = 40,
        file_type: int | None = None,
    ) -> "PageInfiniteCursorData":
        """F027 cursor-paginated listing of direct children under a parent folder.

        Response shape (PageInfiniteCursorData): ``{data, page_size, has_more,
        next_cursor}``. Legacy ``total`` / ``page`` fields removed (AC-03);
        clients drive infinite-scroll via ``has_more`` + ``next_cursor``.
        """
        with KnowledgeReadTrace(
            "children",
            space_id=space_id,
            parent_id=parent_id,
            file_type=file_type,
            page_size=page_size,
            has_cursor=bool(cursor),
            source=knowledge_list_source(getattr(self, "request", None), operation="children", file_type=file_type),
        ) as trace:
            from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
            from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError

            system_scope = bool(self.login_user.is_global_super) and not _f066_data_scope_narrowed()
            request_started_at = perf_counter()
            stage = "authorize"
            trace.stage("authorize")
            stage_elapsed_ms = {
                "auth_elapsed_ms": 0.0,
                "cursor_elapsed_ms": 0.0,
                "version_filter_elapsed_ms": 0.0,
                "scan_elapsed_ms": 0.0,
                "version_enrich_elapsed_ms": 0.0,
                "extra_info_elapsed_ms": 0.0,
                "deletion_status_elapsed_ms": 0.0,
            }

            def emit_children_metric(
                *,
                status: str,
                returned_count: int | None = None,
                has_more: bool | None = None,
                failed_stage: str | None = None,
                error_type: str | None = None,
            ) -> None:
                emit_metric(
                    "knowledge_space_children",
                    status=status,
                    failed_stage=failed_stage,
                    error_type=error_type,
                    space_id=space_id,
                    parent_id=parent_id,
                    file_type=file_type,
                    parent_scope="folder" if parent_id else "root",
                    page_size=page_size,
                    system_scope=system_scope,
                    returned_count=returned_count,
                    has_more=has_more,
                    actor_resolve_count=self._permission_actor_resolve_count,
                    actor_cache_hits=self._permission_actor_cache_hits,
                    actor_resolve_elapsed_ms=self._permission_actor_resolve_elapsed_ms,
                    total_elapsed_ms=(perf_counter() - request_started_at) * 1000,
                    **stage_elapsed_ms,
                )

            try:
                stage_started_at = perf_counter()
                if system_scope:
                    verified_space, parent_folder = await self._load_space_listing_scope(space_id, parent_id)
                else:
                    verified_space, parent_folder = await self._require_container_read_permission(space_id, parent_id)
                stage_elapsed_ms["auth_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

                stage = "decode_cursor"
                trace.stage("decode_cursor")
                stage_started_at = perf_counter()
                context = f"space_children|order={order_field}_{(order_sort or 'asc').lower()}"
                try:
                    decoded = decode_cursor(
                        cursor,
                        expected_key_len=4,
                        expected_context=context,
                    )
                except CursorDecodeError as exc:
                    raise KnowledgeSpaceInvalidCursorError(exception=exc) from exc
                stage_elapsed_ms["cursor_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

                # Exclude only this space's non-primary revisions. The previous
                # unscoped query scanned version rows for every knowledge space.
                stage = "version_filter"
                trace.stage("version_filter")
                stage_started_at = perf_counter()
                exclude_file_ids: list[int] | None = None
                if self.version_repo is not None:
                    exclude_file_ids = (
                        await self.version_repo.find_non_primary_file_ids_by_knowledge_ids([space_id]) or None
                    )
                stage_elapsed_ms["version_filter_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

                stage = "scan_visible"
                trace.stage("scan_visible")
                stage_started_at = perf_counter()
                visible_page_items, has_more, scan_cursor = await self._scan_visible_child_items(
                    space_id=space_id,
                    parent_id=parent_id,
                    file_ids=file_ids,
                    order_field=order_field,
                    order_sort=order_sort,
                    file_status=file_status,
                    file_type=file_type,
                    page_size=page_size,
                    cursor=decoded,
                    exclude_file_ids=exclude_file_ids,
                    system_scope=system_scope,
                    verified_space=verified_space,
                )
                stage_elapsed_ms["scan_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

                stage = "version_enrich"
                trace.stage("version_enrich")
                stage_started_at = perf_counter()
                await self._enrich_with_version_info(visible_page_items)
                stage_elapsed_ms["version_enrich_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

                stage = "extra_info"
                trace.stage("extra_info")
                stage_started_at = perf_counter()
                space_creator_user_id = getattr(verified_space, "user_id", None)
                data = await self._handle_file_folder_extra_info(
                    visible_page_items,
                    space_creator_user_id=space_creator_user_id,
                    file_change_excluded_ids=await self._get_file_change_excluded_ids(space_id=space_id),
                )
                stage_elapsed_ms["extra_info_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

                next_cursor: str | None = None
                if has_more and scan_cursor:
                    next_cursor = encode_cursor(scan_cursor, context=context)

                stage = "deletion_status"
                trace.stage(stage)
                stage_started_at = perf_counter()
                scope = await KnowledgeFolderDeletionService(space_id).project_page(
                    visible_page_items, data, parent_folder, owner=self, space=verified_space
                )
                stage_elapsed_ms["deletion_status_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000
                result = FolderDeletionPage(
                    scope_deletion_status=scope,
                    data=data,
                    page_size=page_size,
                    has_more=has_more,
                    next_cursor=next_cursor,
                )
                emit_children_metric(
                    status="success",
                    returned_count=len(data),
                    has_more=has_more,
                )
                trace.update(returned_count=len(data), has_more=has_more)
                return result
            except Exception as exc:
                emit_children_metric(
                    status="error",
                    failed_stage=stage,
                    error_type=type(exc).__name__,
                )
                raise

    async def search_space_children(
        self,
        space_id: int,
        parent_id: int | None = None,
        tag_ids: list[int] | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
        file_status: list[int] | None = None,
        order_field: str = "file_type",
        order_sort: str = "asc",
    ) -> dict:
        with KnowledgeReadTrace(
            "search",
            space_id=space_id,
            parent_id=parent_id,
            page_size=page_size,
            page=page,
            source=knowledge_list_source(getattr(self, "request", None), operation="search"),
        ) as trace:
            trace.stage("authorize")
            system_scope = bool(self.login_user.is_global_super) and not _f066_data_scope_narrowed()
            parent_folder = None
            if system_scope:
                space, parent_folder = await self._load_space_listing_scope(space_id, parent_id)
            else:
                space, parent_folder = await self._require_container_read_permission(space_id, parent_id)

            tracker = KnowledgeFolderDeletionService(space_id)

            async def empty_page():
                trace.stage("deletion_status")
                trace.update(returned_count=0, has_more=False)
                return {
                    "page": page,
                    "page_size": page_size,
                    "data": [],
                    "has_more": False,
                    "scope_deletion_status": await tracker.project_page([], [], parent_folder, owner=self, space=space),
                }

            file_level_path = None
            filter_files = []

            if parent_id:
                if parent_folder is None:
                    raise SpaceFolderNotFoundError()
                file_level_path = f"{parent_folder.file_level_path}/{parent_folder.id}"
                trace.stage("scope_filter")
                children_ids = await SpaceFileDao.get_children_by_prefix(space_id, file_level_path)
                if not children_ids:
                    return await empty_page()
                filter_files = [one.id for one in children_ids]

            if tag_ids:
                trace.stage("tag_filter")
                resources = await TagDao.aget_resources_by_tags(tag_ids, ResourceTypeEnum.SPACE_FILE)
                if not resources:
                    return await empty_page()
                if filter_files:
                    filter_files = list(set(filter_files) & {int(one.resource_id) for one in resources})
                else:
                    filter_files = [int(one.resource_id) for one in resources]
                if not filter_files:
                    return await empty_page()

            extra_file_ids = []
            if keyword:
                query = {"match_phrase": {"text": keyword}}
                if filter_files:
                    query = {
                        "bool": {
                            "must": [
                                query,
                                {"terms": {"metadata.document_id": filter_files}},
                            ]
                        }
                    }
                trace.stage("keyword_search")
                es_vector = await KnowledgeRag.init_knowledge_es_vectorstore(knowledge=space)
                # Bound the terms aggregation by the space's file count. Without an
                # explicit size the ES terms agg defaults to 10 buckets, so a keyword
                # matching the BODY of more than 10 files would silently surface only
                # the top 10 (file-name matches are unaffected — they go through
                # file_name=keyword below). Ceil defensively so a huge space cannot
                # trigger a pathological aggregation; sum_other_doc_count flags the
                # rare truncation past the ceiling.
                file_count = await KnowledgeFileDao.async_count_file_by_knowledge_id(space_id) or 0
                terms_size = min(max(file_count, 1), 10000)
                es_result = await es_vector.client.search(
                    index=space.index_name,
                    body={
                        "query": query,
                        "aggs": {
                            "document_ids": {
                                "terms": {
                                    "field": "metadata.document_id",
                                    "size": terms_size,
                                }
                            }
                        },
                        "size": 0,
                    },
                )
                document_ids_agg = (es_result.get("aggregations") or {}).get("document_ids", {})
                for one in document_ids_agg.get("buckets", []):
                    extra_file_ids.append(one["key"])
                other_doc_count = document_ids_agg.get("sum_other_doc_count", 0)
                if other_doc_count:
                    logger.warning(
                        "keyword search in space {} truncated content matches: {} docs beyond terms size {}",
                        space_id,
                        other_doc_count,
                        terms_size,
                    )
                if filter_files:
                    extra_file_ids = list(set(filter_files) & set(extra_file_ids))

            # Exclude non-primary version files so only the current primary revision is visible.
            trace.stage("version_filter")
            exclude_file_ids: list[int] | None = None
            if self.version_repo is not None:
                exclude_file_ids = await self.version_repo.find_non_primary_file_ids() or None

            # F040: batch-scan the candidate set with early stop instead of fetching
            # every keyword match, filtering all, then Python-slicing. A broad keyword
            # (filename LIKE) or large ES hit set could otherwise materialise thousands
            # of rows + run ReBAC over all of them just to show one page.
            trace.stage("scan_visible")
            page_items, has_more = await self._scan_visible_search_items(
                space_id=space_id,
                file_name=keyword,
                filter_files=filter_files,
                extra_file_ids=extra_file_ids,
                file_status=file_status,
                file_level_path=file_level_path,
                order_field=order_field,
                order_sort=order_sort,
                exclude_file_ids=exclude_file_ids,
                page=page,
                page_size=page_size,
                system_scope=system_scope,
            )

            # Enrich page items with version fields (version_no, is_multi_version, has_similar).
            trace.stage("version_enrich")
            await self._enrich_with_version_info(page_items)

            trace.stage("extra_info")
            data = await self._handle_file_folder_extra_info(
                page_items,
                space_creator_user_id=space.user_id,
                file_change_excluded_ids=await self._get_file_change_excluded_ids(space_id=space_id),
            )
            # `total` is intentionally dropped (INV-6): an accurate post-ReBAC-filter
            # count requires materialising every match, which is exactly what the
            # batch-scan avoids. Both consumers (client useFileManager, F030
            # asearch_space_children_cursor) drive next-page off `has_more`.
            trace.stage("deletion_status")
            trace.update(returned_count=len(data), has_more=has_more)
            return {
                "page": page,
                "page_size": page_size,
                "data": data,
                "has_more": has_more,
                "scope_deletion_status": await tracker.project_page(
                    page_items, data, parent_folder, owner=self, space=space
                ),
            }

    # ──────────────────────────── Folders ─────────────────────────────────────

    async def add_folder(
        self,
        knowledge_id: int,
        folder_name: str,
        parent_id: int | None = None,
    ) -> KnowledgeFile:
        await self._require_recycle_open_space(knowledge_id, parent_id)
        if parent_id:
            await self._require_action("folder", parent_id, "create_folder")
        else:
            await self._require_action(
                "knowledge_space",
                knowledge_id,
                "create_folder",
            )
        level = 0
        file_level_path = ""
        parent_type = "knowledge_space"
        parent_resource_id = knowledge_id

        if parent_id:
            parent_folder = await self._get_folder_for_action(knowledge_id, parent_id)
            level = parent_folder.level + 1
            if level > MAX_FOLDER_LEVEL:
                raise SpaceFolderDepthError()
            file_level_path = f"{parent_folder.file_level_path}/{parent_id}"
            parent_type = "folder"
            parent_resource_id = parent_id

        if await SpaceFileDao.count_folder_by_name(knowledge_id, folder_name, file_level_path) > 0:
            raise SpaceFolderDuplicateError()

        added_folder = await KnowledgeFileDao.aadd_file(
            KnowledgeFile(
                knowledge_id=knowledge_id,
                user_id=self.login_user.user_id,
                user_name=self.login_user.user_name,
                updater_id=self.login_user.user_id,
                updater_name=self.login_user.user_name,
                file_name=folder_name,
                file_type=0,
                level=level,
                file_level_path=file_level_path,
                status=KnowledgeFileStatus.SUCCESS.value,
            )
        )
        try:
            await self._initialize_child_resource_permissions(
                "folder",
                added_folder.id,
                parent_type,
                parent_resource_id,
            )
        except Exception:
            await KnowledgeFileDao.adelete_batch([added_folder.id])
            raise
        await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge_id)
        return added_folder

    async def rename_folder(self, folder_id: int, new_name: str) -> KnowledgeFile:
        folder = await KnowledgeFileDao.query_by_id(folder_id)
        if not folder or folder.file_type != 0:
            raise SpaceFolderNotFoundError()
        folder = self._ensure_space_folder(folder, folder.knowledge_id)
        await self._require_action("folder", folder_id, "rename")

        updated_folder = await self._rename_direct_resource(folder, new_name, is_folder=True)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(folder.knowledge_id)
        return updated_folder

    async def _rename_direct_resource(
        self, resource: KnowledgeFile, new_name: str, *, is_folder: bool
    ) -> KnowledgeFile:
        """Serialize direct renames without entering the approval executor's UoW."""
        from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
            KnowledgeSpaceMutationRepository,
        )

        tenant_id = get_current_tenant_id()
        if tenant_id is None:
            tenant_id = self.login_user.tenant_id
        not_found = SpaceFolderNotFoundError if is_folder else SpaceFileNotFoundError
        async with get_async_db_session() as session:
            async with session.begin():
                repository = KnowledgeSpaceMutationRepository(session)
                space = await repository.lock_space(tenant_id=tenant_id, space_id=resource.knowledge_id)
                if space is None:
                    raise SpaceNotFoundError()
                current = await repository.get_formal_file(
                    tenant_id=tenant_id,
                    space_id=resource.knowledge_id,
                    file_id=resource.id,
                    for_update=True,
                )
                if current is None or current.file_type != (FileType.DIR.value if is_folder else FileType.FILE.value):
                    raise not_found()
                if not is_folder:
                    self._ensure_space_async_task_tenant_consistency(space, "rename_file")
                    if current.file_source == FileSource.WEB_LINK.value:
                        new_name = self._normalize_web_link_display_name(new_name)
                    else:
                        old_suffix = current.file_name.rsplit(".", 1)[-1] if "." in current.file_name else ""
                        new_suffix = new_name.rsplit(".", 1)[-1] if "." in new_name else ""
                        if old_suffix != new_suffix:
                            raise SpaceFileExtensionError()
                if await repository.direct_rename_name_conflicts(
                    tenant_id=tenant_id, root=current, target_name=new_name
                ):
                    raise SpaceFolderDuplicateError() if is_folder else SpaceFileNameDuplicateError()
                updated = await repository.apply_direct_rename(root=current, target_name=new_name)
        return updated

    async def _delete_formal_resource(self, resource, *, operation_id=None) -> dict:
        from bisheng.knowledge.domain.services.knowledge_space_direct_delete_service import (
            KnowledgeSpaceDirectDeleteService,
        )

        return await KnowledgeSpaceDirectDeleteService(
            authorize=self._require_action,
            load_permission_records=self._load_resource_permission_records,
        ).delete(resource=resource, applicant_user_id=self.login_user.user_id, operation_id=operation_id)

    async def delete_folder(self, space_id: int, folder_id: int, *, operation_id=None, source_snapshot=None):
        if operation_id is None:
            from bisheng.knowledge.domain.services.knowledge_folder_deletion_service import (
                KnowledgeFolderDeletionService,
            )

            folder = await self._get_folder_for_action(space_id, folder_id)
            await self._require_action("folder", folder.id, "delete")
            async with KnowledgeFolderDeletionService(space_id).track(folder_id, self.login_user.user_id) as token:
                return await self.delete_folder(
                    space_id, folder_id, operation_id=token, source_snapshot=source_snapshot
                )
        folder = await self._get_folder_for_action(space_id, folder_id)
        ensure_source_unchanged(folder, source_snapshot or {})
        await self._require_folder_delete_permissions(folder)
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space:
            raise SpaceNotFoundError()
        self._ensure_space_async_task_tenant_consistency(space, "delete_folder")

        manifest = await self._delete_formal_resource(folder, operation_id=operation_id)
        try:
            self._dispatch_knowledge_chat_rehome(
                source_space_id=space_id,
                resources=[(item["resource_type"], item["resource_id"]) for item in manifest["fga_resources"]],
                reason="delete_folder",
            )
        except Exception:
            # The cutover committed; a notification failure cannot undo deletion.
            logger.exception("Failed to dispatch chat rehome after deleting folder {}", folder_id)
        from bisheng.channel.domain.models.channel_knowledge_sync import ChannelKnowledgeSyncDao

        try:
            await ChannelKnowledgeSyncDao.adelete_by_folder_ids(manifest["folder_ids"])
        except Exception:
            logger.exception("Failed to cleanup channel sync bindings after deleting folder {}", folder_id)
        try:
            await self.update_folder_update_time(folder.file_level_path)
            await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        except Exception:
            # Post-commit timestamp refresh is independent of the deletion ledger.
            logger.exception("Failed to refresh timestamps after deleting folder {}", folder_id)

    async def get_folder_file_parent(self, space_id: int, file_id: int) -> list[dict]:
        file_record = await self._require_file_or_folder_action(
            space_id,
            file_id,
            "visible",
        )
        # Build the breadcrumb path: ancestors (from file_level_path) followed by
        # the target folder/file itself as the leaf. The leaf is included so the
        # frontend has an authoritative name for it and does not have to guess
        # from a possibly-stale local file list (which intermittently fell back
        # to showing the raw id in the breadcrumb).
        res = []
        if file_record.level != 0 and file_record.file_level_path:
            ancestor_ids = [int(one) for one in file_record.file_level_path.split("/") if one]
            ancestors = await KnowledgeFileDao.aget_file_by_ids(ancestor_ids)
            ancestor_map = {file.id: file for file in ancestors}
            for one in ancestor_ids:
                ancestor = ancestor_map.get(one)
                res.append(
                    {
                        "id": one,
                        "file_name": ancestor.file_name if ancestor else one,
                    }
                )
        res.append({"id": file_record.id, "file_name": file_record.file_name})
        return res

    # ──────────────────────────── Files ───────────────────────────────────────

    @staticmethod
    def _resolve_upload_file_source(file_name: str, default_source: str) -> str:
        suffix = file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
        if suffix in _AUDIO_FILE_EXTENSIONS:
            return FileSource.AUDIO_TRANSCRIPT.value
        if suffix in _VIDEO_FILE_EXTENSIONS:
            return FileSource.VIDEO_TRANSCRIPT.value
        return default_source

    @staticmethod
    def _normalize_web_link_display_name(title: str | None, fallback_url: str | None = None) -> str:
        candidate = (title or "").strip()
        if not candidate and fallback_url:
            parsed = urlparse(fallback_url)
            candidate = parsed.netloc or parsed.path.rsplit("/", 1)[-1]
        candidate = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", candidate).strip(" .")
        if not candidate:
            candidate = "web_link"
        if len(candidate) > 180:
            candidate = candidate[:180].rstrip(" .")
        if not candidate.lower().endswith(".html"):
            candidate = f"{candidate}.html"
        return candidate

    @staticmethod
    def _get_web_link_markdown_object_name(file_id: int) -> str:
        return f"original/{file_id}.md"

    @staticmethod
    def _build_web_link_split_rule(knowledge_id: int) -> dict:
        split_rule = FileProcessBase(knowledge_id=knowledge_id).model_dump()
        split_rule["separator"] = _WEB_LINK_SEPARATORS
        split_rule["separator_rule"] = _WEB_LINK_SEPARATOR_RULES
        split_rule["chunk_overlap"] = 0
        return split_rule

    async def _create_primary_document_for_file(self, db_file: KnowledgeFile) -> None:
        async with get_async_db_session() as v_session:
            v_doc = KnowledgeDocument(
                knowledge_id=db_file.knowledge_id,
                file_level_path=db_file.file_level_path,
                level=db_file.level or 0,
            )
            v_session.add(v_doc)
            await v_session.flush()
            v_version = KnowledgeDocumentVersion(
                document_id=v_doc.id,
                knowledge_file_id=db_file.id,
                version_no=1,
                is_primary=True,
            )
            v_session.add(v_version)
            await v_session.flush()
            v_doc.primary_version_id = v_version.id
            v_session.add(v_doc)
            await v_session.commit()

    async def _cleanup_created_web_link_file(self, db_file: KnowledgeFile | None) -> None:
        if not db_file or not getattr(db_file, "id", None):
            return
        expanded_ids = await self._cascade_version_links_on_delete([db_file.id])
        await self._cleanup_resource_tuples([("knowledge_file", file_id) for file_id in expanded_ids])
        await KnowledgeFileDao.adelete_batch(expanded_ids)
        minio_client = get_minio_storage_sync()
        metadata = db_file.user_metadata or {}
        for object_name in {db_file.object_name, metadata.get("html_snapshot_object_name")}:
            if object_name:
                try:
                    minio_client.remove_object_sync(bucket_name=minio_client.bucket, object_name=object_name)
                except Exception as exc:
                    logger.warning(f"Failed to cleanup web link object {object_name}: {exc}")

    async def import_web_link(
        self,
        knowledge_id: int,
        url: str,
        title: str | None = None,
        parent_id: int | None = None,
        overwrite: bool = False,
    ) -> KnowledgeFile:
        if parent_id:
            await self._require_action("folder", parent_id, "upload_file")
        else:
            await self._require_action(
                "knowledge_space",
                knowledge_id,
                "upload_file",
            )

        db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not db_knowledge:
            raise SpaceNotFoundError()
        self._ensure_space_async_task_tenant_consistency(db_knowledge, "import_web_link")

        level = 0
        file_level_path = ""
        parent_type = "knowledge_space"
        parent_resource_id = knowledge_id
        if parent_id:
            parent_folder = await self._get_folder_for_action(knowledge_id, parent_id)
            level = parent_folder.level + 1
            file_level_path = f"{parent_folder.file_level_path}/{parent_id}"
            parent_type = "folder"
            parent_resource_id = parent_id

        import_result = await KnowledgeWebLinkImportService.fetch(url)
        display_title = title or import_result.title
        file_name = self._normalize_web_link_display_name(display_title, import_result.final_url)
        markdown_bytes = import_result.markdown.encode("utf-8")
        html_snapshot_bytes = (import_result.html_snapshot or "").encode("utf-8")

        skip_content_dedup = is_web_link_non_dedup_markdown(import_result.markdown)
        repeat_files = KnowledgeFileDao.get_file_by_condition(
            knowledge_id=knowledge_id,
            md5_=None if skip_content_dedup else import_result.content_hash,
            file_name=file_name,
        )
        content_duplicate = (
            None
            if skip_content_dedup
            else next((file for file in repeat_files if file.md5 == import_result.content_hash), None)
        )
        duplicate_file = content_duplicate or (repeat_files[0] if repeat_files else None)
        if duplicate_file and not overwrite:
            if content_duplicate:
                raise SpaceFileDuplicateError()
            raise SpaceFileNameDuplicateError()

        role_user_limit_bytes = await QuotaService.get_knowledge_space_upload_limit_bytes(self.login_user)
        current_user_total = int(await SpaceFileDao.get_user_total_file_size(self.login_user.user_id))
        if role_user_limit_bytes is not None and current_user_total + len(markdown_bytes) > role_user_limit_bytes:
            raise SpaceFileSizeLimitError()

        tenant_remaining_bytes = await QuotaService.get_tenant_storage_remaining_bytes(db_knowledge.tenant_id)
        if tenant_remaining_bytes is not None and len(markdown_bytes) > tenant_remaining_bytes:
            tenant_used_bytes = await QuotaService.get_tenant_storage_used_bytes(db_knowledge.tenant_id)
            blocker = (
                db_knowledge.tenant_id,
                "tenant_limit",
                round((tenant_used_bytes + len(markdown_bytes)) / (1024**3), 2),
                round((tenant_used_bytes + tenant_remaining_bytes) / (1024**3), 2),
                "",
            )
            raise QuotaService._make_storage_quota_error(blocker, "storage_gb")

        split_rule = self._build_web_link_split_rule(knowledge_id)
        user_metadata = {
            "source_type": FileSource.WEB_LINK.value,
            "source_url": url,
            "final_url": import_result.final_url,
            "web_title": file_name,
            "imported_at": datetime.utcnow().isoformat(),
            "html_snapshot_object_name": "",
        }

        if duplicate_file:
            return await self._overwrite_web_link_file(
                duplicate_file,
                file_name=file_name,
                file_size=len(markdown_bytes),
                content_hash=import_result.content_hash,
                split_rule=split_rule,
                markdown_bytes=markdown_bytes,
                html_snapshot_bytes=html_snapshot_bytes,
                user_metadata=user_metadata,
                level=level,
                file_level_path=file_level_path,
                parent_type=parent_type,
                parent_resource_id=parent_resource_id,
            )

        db_file: KnowledgeFile | None = None
        try:
            db_file = KnowledgeFile(
                knowledge_id=knowledge_id,
                tenant_id=db_knowledge.tenant_id,
                file_name=file_name,
                file_size=len(markdown_bytes),
                md5=import_result.content_hash,
                split_rule=json.dumps(split_rule, ensure_ascii=False),
                user_id=self.login_user.user_id,
                user_name=self.login_user.user_name,
                updater_id=self.login_user.user_id,
                updater_name=self.login_user.user_name,
                level=level,
                file_level_path=file_level_path,
                file_source=FileSource.WEB_LINK.value,
                user_metadata=user_metadata,
            )
            db_file = KnowledgeFileDao.add_file(db_file)
            db_file.object_name = self._get_web_link_markdown_object_name(db_file.id)
            html_snapshot_object_name = f"preview/{db_file.id}.html"
            db_file.user_metadata = {**user_metadata, "html_snapshot_object_name": html_snapshot_object_name}
            minio_client = get_minio_storage_sync()
            minio_client.put_object_sync(
                bucket_name=minio_client.bucket,
                object_name=db_file.object_name,
                file=markdown_bytes,
                content_type="text/markdown; charset=utf-8",
            )
            if html_snapshot_bytes:
                minio_client.put_object_sync(
                    bucket_name=minio_client.bucket,
                    object_name=html_snapshot_object_name,
                    file=html_snapshot_bytes,
                    content_type="text/html; charset=utf-8",
                )
            db_file = KnowledgeFileDao.update(db_file)
            await self._create_primary_document_for_file(db_file)
            await self._initialize_child_resource_permissions(
                "knowledge_file",
                db_file.id,
                parent_type,
                parent_resource_id,
            )
        except Exception:
            await self._cleanup_created_web_link_file(db_file)
            raise

        KnowledgeService.audit_telemetry_service.telemetry_new_knowledge_file(self.login_user)
        from bisheng.worker.knowledge import scheduler as file_scheduler

        file_scheduler.enqueue_or_dispatch(
            user_id=db_file.user_id,
            file_id=db_file.id,
            file_name=db_file.file_name,
            preview_cache_key=self.get_preview_cache_key(
                knowledge_id, import_result.final_url, import_result.content_hash
            ),
            callback_url=None,
        )
        await self.update_folder_update_time(file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge_id)
        return db_file

    async def _overwrite_web_link_file(
        self,
        db_file: KnowledgeFile,
        *,
        file_name: str,
        file_size: int,
        content_hash: str,
        split_rule: dict,
        markdown_bytes: bytes,
        html_snapshot_bytes: bytes,
        user_metadata: dict,
        level: int,
        file_level_path: str,
        parent_type: str,
        parent_resource_id: int,
    ) -> KnowledgeFile:
        old_parent = self._parent_ref_from_level_path(db_file.file_level_path, db_file.knowledge_id)
        new_parent = (parent_type, parent_resource_id)
        db_file.file_name = file_name
        db_file.file_size = file_size
        db_file.md5 = content_hash
        db_file.split_rule = json.dumps(split_rule, ensure_ascii=False)
        db_file.level = level
        db_file.file_level_path = file_level_path
        db_file.file_source = FileSource.WEB_LINK.value
        db_file.status = KnowledgeFileStatus.WAITING.value
        db_file.remark = ""
        db_file.preview_file_object_name = ""
        db_file.updater_id = self.login_user.user_id
        db_file.updater_name = self.login_user.user_name
        db_file.object_name = self._get_web_link_markdown_object_name(db_file.id)
        html_snapshot_object_name = f"preview/{db_file.id}.html"
        db_file.user_metadata = {**user_metadata, "html_snapshot_object_name": html_snapshot_object_name}

        minio_client = get_minio_storage_sync()
        minio_client.put_object_sync(
            bucket_name=minio_client.bucket,
            object_name=db_file.object_name,
            file=markdown_bytes,
            content_type="text/markdown; charset=utf-8",
        )
        if html_snapshot_bytes:
            minio_client.put_object_sync(
                bucket_name=minio_client.bucket,
                object_name=html_snapshot_object_name,
                file=html_snapshot_bytes,
                content_type="text/html; charset=utf-8",
            )
        updated_file = await KnowledgeFileDao.async_update(db_file)
        if old_parent != new_parent:
            await self._replace_resource_parent_tuple("knowledge_file", db_file.id, old_parent, new_parent)

        from bisheng.worker.knowledge import scheduler as file_scheduler

        file_scheduler.enqueue_or_dispatch(
            user_id=updated_file.user_id,
            file_id=updated_file.id,
            file_name=updated_file.file_name,
            preview_cache_key=self.get_preview_cache_key(
                updated_file.knowledge_id, user_metadata.get("final_url", ""), content_hash
            ),
            callback_url=None,
        )
        await self.update_folder_update_time(file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(updated_file.knowledge_id)
        return updated_file

    async def add_file(
        self,
        knowledge_id: int,
        file_path: list[str],
        parent_id: int | None = None,
        file_source: FileSource = None,
        skip_approval: bool = False,
        skip_dedup: bool = False,
        *,
        open_api_upload: bool = False,
    ) -> list[KnowledgeSpaceFileResponse]:
        await self._require_recycle_open_space(knowledge_id, parent_id)
        if file_source is None:
            file_source = FileSource.SPACE_UPLOAD
        if parent_id:
            await self._require_action("folder", parent_id, "upload_file")
        else:
            await self._require_action(
                "knowledge_space",
                knowledge_id,
                "upload_file",
            )

        db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not db_knowledge:
            raise SpaceFolderNotFoundError()
        self._ensure_space_async_task_tenant_consistency(db_knowledge, "upload_file")

        level = 0
        file_level_path = ""
        parent_type = "knowledge_space"
        parent_resource_id = knowledge_id

        if parent_id:
            parent_folder = await self._get_folder_for_action(knowledge_id, parent_id)
            level = parent_folder.level + 1
            file_level_path = f"{parent_folder.file_level_path}/{parent_id}"
            parent_type = "folder"
            parent_resource_id = parent_id

        KnowledgeService.validate_upload_file_types(file_path)

        # User-role cap (multi-role max GB; admin returns None = unlimited).
        role_user_limit_bytes = await QuotaService.get_knowledge_space_upload_limit_bytes(self.login_user)
        logger.debug(f"space_file_upload_limit_bytes={role_user_limit_bytes} user_id={self.login_user.user_id}")
        current_user_total = int(await SpaceFileDao.get_user_total_file_size(self.login_user.user_id))

        # Tenant-level cap: applies to the *target tenant* of the destination
        # knowledge space, regardless of the writer's role/admin status.
        # Raises 19403 here if the tenant chain is already exhausted.
        target_tid = db_knowledge.tenant_id
        tenant_remaining_bytes = await QuotaService.get_tenant_storage_remaining_bytes(target_tid)
        if tenant_remaining_bytes is not None:
            tenant_used_at_start_bytes = await QuotaService.get_tenant_storage_used_bytes(target_tid)
            tenant_cap_bytes = tenant_used_at_start_bytes + tenant_remaining_bytes
            current_tenant_total_bytes = tenant_used_at_start_bytes
        else:
            tenant_cap_bytes = None
            current_tenant_total_bytes = 0

        folder_id2name = {}

        async def get_folder_name(tmp_file_level_path: str) -> str:
            if not tmp_file_level_path:
                return ""
            folder_ids = [int(fid) for fid in tmp_file_level_path.split("/") if fid]
            not_exists_ids = [one for one in folder_ids if one not in folder_id2name]
            if not_exists_ids:
                folder_list = await KnowledgeFileDao.aget_file_by_ids(folder_ids)
                for folder in folder_list:
                    folder_id2name[folder.id] = folder.file_name
            tmp = ""
            for one in folder_ids:
                folder_name = folder_id2name.get(one, one)
                tmp += f"/{folder_name}"
            return tmp

        file_split_rule = FileProcessBase(knowledge_id=knowledge_id)
        process_files = []
        failed_files = []
        preview_cache_keys = []
        created_files = []

        async def cleanup_created_files() -> None:
            created_file_ids = [created_file.id for created_file in created_files if getattr(created_file, "id", None)]
            if not created_file_ids:
                return
            # Most rollback paths fire before the V1 doc/version rows are
            # written, so the cascade is a defensive no-op here. Kept for the
            # case where a partial create leaves stale chain rows.
            expanded_ids = await self._cascade_version_links_on_delete(created_file_ids)
            try:
                await self._cleanup_resource_tuples(
                    [("knowledge_file", created_file_id) for created_file_id in expanded_ids]
                )
            finally:
                await KnowledgeFileDao.adelete_batch(expanded_ids)

        try:
            for one in file_path:
                db_file = KnowledgeService.process_one_file(
                    self.login_user,
                    knowledge=db_knowledge,
                    file_info=KnowledgeFileOne(file_path=one, excel_rule=ExcelRule()),
                    split_rule={
                        **file_split_rule.model_dump(),
                        **({OPEN_API_UPLOAD_KEY: True} if open_api_upload else {}),
                    },
                    file_kwargs={
                        "level": level,
                        "file_level_path": file_level_path,
                        "file_source": file_source.value,
                    },
                    skip_dedup=skip_dedup,
                )
                if db_file.status != KnowledgeFileStatus.FAILED.value:
                    resolved_file_source = self._resolve_upload_file_source(db_file.file_name, file_source.value)
                    if db_file.file_source != resolved_file_source:
                        db_file.file_source = resolved_file_source
                        db_file = KnowledgeFileDao.update(db_file)
                    if getattr(db_file, "id", None):
                        created_files.append(db_file)
                        # Plan 2 Task 9: also create a logical document + V1 (primary) for the uploaded file.
                        # This is independent of the version-management switch (D3): the rows always
                        # exist so the file list can be document-driven even when the switch is off.
                        async with get_async_db_session() as v_session:
                            v_doc = KnowledgeDocument(
                                knowledge_id=db_file.knowledge_id,
                                file_level_path=db_file.file_level_path,
                                level=db_file.level or 0,
                            )
                            v_session.add(v_doc)
                            await v_session.flush()
                            v_version = KnowledgeDocumentVersion(
                                document_id=v_doc.id,
                                knowledge_file_id=db_file.id,
                                version_no=1,
                                is_primary=True,
                            )
                            v_session.add(v_version)
                            await v_session.flush()
                            v_doc.primary_version_id = v_version.id
                            v_session.add(v_doc)
                            await v_session.commit()
                    # Get a preview cache of this filekey
                    cache_key = self.preview_cache_key_for_split_rule(
                        knowledge_id,
                        one,
                        {**file_split_rule.model_dump(), "excel_rule": ExcelRule().model_dump()},
                    )
                    preview_cache_keys.append(cache_key)
                    process_files.append(db_file)
                    current_user_total += db_file.file_size
                    current_tenant_total_bytes += db_file.file_size
                else:
                    failed_file = KnowledgeSpaceFileResponse(**db_file.model_dump())
                    failed_file.old_file_level_path = await get_folder_name(db_file.file_level_path)
                    failed_file.file_level_path = file_level_path
                    failed_files.append(failed_file)
                # Tenant-level cap: applies to admins as well; the write triggered by
                # this upload would push the target tenant over its storage_gb cap.
                if tenant_cap_bytes is not None and current_tenant_total_bytes > tenant_cap_bytes:
                    blocker = (
                        target_tid,
                        "tenant_limit",
                        round(current_tenant_total_bytes / (1024**3), 2),
                        round(tenant_cap_bytes / (1024**3), 2),
                        "",
                    )
                    raise QuotaService._make_storage_quota_error(blocker, "storage_gb")
                # User-role cap (preserved). Admins skip this branch because
                # role_user_limit_bytes is None for them.
                if role_user_limit_bytes is not None and current_user_total > role_user_limit_bytes:
                    raise SpaceFileSizeLimitError()
            for created_file in created_files:
                await self._initialize_child_resource_permissions(
                    "knowledge_file",
                    created_file.id,
                    parent_type,
                    parent_resource_id,
                )
        except Exception:
            try:
                await cleanup_created_files()
            except Exception as cleanup_exc:
                logger.warning(f"Failed to cleanup files after knowledge space upload error: {cleanup_exc}")
            raise
        from bisheng.worker.knowledge import scheduler as file_scheduler

        for index, one in enumerate(process_files):
            file_scheduler.enqueue_or_dispatch(
                user_id=one.user_id,
                file_id=one.id,
                file_name=one.file_name,
                preview_cache_key=preview_cache_keys[index],
                callback_url=None,
            )
        await self.update_folder_update_time(file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge_id)
        return failed_files + process_files

    MAX_FOLDER_UPLOAD_FILES = 1000

    async def upload_folder_items(
        self,
        knowledge_id: int,
        items: list[FolderUploadItem],
        parent_id: int | None = None,
    ) -> list[KnowledgeSpaceFileResponse]:
        """F034 §5.5 folder upload: rebuild the client-side directory tree, then
        register every file through the regular add_file pipeline.

        Batch pre-checks (count / depth / top-level folder duplicate / capacity)
        are all-or-nothing: any failure rejects the whole batch before a single
        row is created. Per-file duplicates keep the existing FAILED+overwrite
        semantics from add_file and never reject the batch.
        """
        if len(items) > self.MAX_FOLDER_UPLOAD_FILES:
            raise SpaceFolderUploadCountExceededError()

        # Entry permission: same gate as single-file upload (design §9.4 / C4).
        if parent_id:
            await self._require_action("folder", parent_id, "upload_file")
        else:
            await self._require_action(
                "knowledge_space",
                knowledge_id,
                "upload_file",
            )

        db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not db_knowledge:
            raise SpaceNotFoundError()
        self._ensure_space_async_task_tenant_consistency(db_knowledge, "upload_file")

        base_path = ""
        base_child_level = 0
        if parent_id:
            parent_folder = await self._get_folder_for_action(knowledge_id, parent_id)
            base_path = f"{parent_folder.file_level_path}/{parent_id}"
            base_child_level = parent_folder.level + 1

        # Parse relative paths into (dir chain, file path); collect every
        # directory that needs creating. "." / ".." / empty segments are
        # dropped so a crafted path cannot escape the drop point.
        # Reject before creating any directories; clients can submit only the
        # supported subset. An invalid direct request retains atomic preflight.
        for item in items:
            require_upload_type(item.relative_path.replace("\\", "/").rsplit("/", 1)[-1])
        KnowledgeService.validate_upload_file_types([item.file_path for item in items])
        parsed: list[tuple[tuple[str, ...], str]] = []
        dir_set: set[tuple[str, ...]] = set()
        for item in items:
            parts = [p for p in item.relative_path.replace("\\", "/").split("/") if p and p not in (".", "..")]
            if not parts:
                raise SpaceFolderNotFoundError()
            dir_parts = tuple(parts[:-1])
            parsed.append((dir_parts, item.file_path))
            for depth in range(1, len(dir_parts) + 1):
                dir_set.add(dir_parts[:depth])

        # Depth: deepest created FOLDER must stay within MAX_FOLDER_LEVEL.
        max_chain = max((len(d) for d in dir_set), default=0)
        if max_chain and base_child_level + max_chain - 1 > MAX_FOLDER_LEVEL:
            raise SpaceFolderDepthError()

        # Duplicate check only for the top-level folder names (design 坑 U3):
        # everything below them is freshly created and cannot clash.
        for top_name in {d[0] for d in dir_set}:
            if await SpaceFileDao.count_folder_by_name(knowledge_id, top_name, base_path) > 0:
                raise SpaceFolderDuplicateError()

        # Capacity pre-check on the whole batch (design 坑 U2): client-reported
        # sizes give the all-or-nothing UX; add_file keeps the authoritative
        # per-file check during registration.
        total_size = sum(item.size or 0 for item in items)
        role_user_limit_bytes = await QuotaService.get_knowledge_space_upload_limit_bytes(self.login_user)
        if role_user_limit_bytes is not None:
            current_user_total = int(await SpaceFileDao.get_user_total_file_size(self.login_user.user_id))
            if current_user_total + total_size > role_user_limit_bytes:
                raise SpaceFileSizeLimitError()
        target_tid = db_knowledge.tenant_id
        tenant_remaining_bytes = await QuotaService.get_tenant_storage_remaining_bytes(target_tid)
        if tenant_remaining_bytes is not None and total_size > tenant_remaining_bytes:
            tenant_used_bytes = await QuotaService.get_tenant_storage_used_bytes(target_tid)
            blocker = (
                target_tid,
                "tenant_limit",
                round((tenant_used_bytes + total_size) / (1024**3), 2),
                round((tenant_used_bytes + tenant_remaining_bytes) / (1024**3), 2),
                "",
            )
            raise QuotaService._make_storage_quota_error(blocker, "storage_gb")

        # Build the directory tree parents-first. node_info maps a dir chain to
        # (folder_id, file_level_path for its children, level for its children);
        # the empty chain is the drop point itself.
        node_info: dict[tuple[str, ...], tuple[int | None, str, int]] = {(): (parent_id, base_path, base_child_level)}
        created_folders: list[KnowledgeFile] = []
        try:
            for dir_parts in sorted(dir_set, key=len):
                parent_node_id, child_path, child_level = node_info[dir_parts[:-1]]
                folder_row = await KnowledgeFileDao.aadd_file(
                    KnowledgeFile(
                        knowledge_id=knowledge_id,
                        user_id=self.login_user.user_id,
                        user_name=self.login_user.user_name,
                        updater_id=self.login_user.user_id,
                        updater_name=self.login_user.user_name,
                        file_name=dir_parts[-1],
                        file_type=0,
                        level=child_level,
                        file_level_path=child_path,
                        status=KnowledgeFileStatus.SUCCESS.value,
                    )
                )
                created_folders.append(folder_row)
                # Every created node must get its permission tuple (design 坑 U7);
                # skipping this leaves an ownerless folder with a broken
                # inheritance chain.
                await self._initialize_child_resource_permissions(
                    "folder",
                    folder_row.id,
                    "folder" if parent_node_id else "knowledge_space",
                    parent_node_id or knowledge_id,
                )
                node_info[dir_parts] = (folder_row.id, f"{child_path}/{folder_row.id}", child_level + 1)
        except Exception:
            try:
                await self._cleanup_resource_tuples([("folder", row.id) for row in created_folders])
            finally:
                await KnowledgeFileDao.adelete_batch([row.id for row in created_folders])
            raise

        # Register files per directory through the regular pipeline (quota,
        # dedup/FAILED semantics, doc+V1 rows, parse dispatch all reused).
        groups: dict[tuple[str, ...], list[str]] = {}
        for dir_parts, file_path in parsed:
            groups.setdefault(dir_parts, []).append(file_path)
        results: list[KnowledgeSpaceFileResponse] = []
        for dir_parts, file_paths in groups.items():
            results.extend(await self.add_file(knowledge_id, file_paths, parent_id=node_info[dir_parts][0]))
        await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge_id)
        return results

    async def rename_file(self, file_id: int, new_name: str) -> KnowledgeFile:
        from bisheng.worker.knowledge.rebuild_knowledge_worker import (
            rebuild_knowledge_file_chunk,
        )

        file_record = await self._get_file_for_action(file_id)
        await self._require_action("knowledge_file", file_id, "rename")
        space = await KnowledgeDao.aquery_by_id(file_record.knowledge_id)
        if not space:
            raise SpaceNotFoundError()
        self._ensure_space_async_task_tenant_consistency(space, "rename_file")

        updated_file = await self._rename_direct_resource(file_record, new_name, is_folder=False)

        if updated_file.status == KnowledgeFileStatus.SUCCESS.value:
            rebuild_knowledge_file_chunk.delay(file_id=file_id)
        await self.update_folder_update_time(updated_file.file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(updated_file.knowledge_id)
        return updated_file

    # ── Move (F034) ───────────────────────────────────────────────────────────

    @staticmethod
    def _parent_ref_from_level_path(file_level_path: str, space_id: int) -> tuple[str, int]:
        """Resolve the OpenFGA parent ref a file/folder currently hangs off of.

        Empty path → the space root (knowledge_space); otherwise the last segment
        of the level path is the immediate parent folder id.
        """
        segments = [p for p in (file_level_path or "").split("/") if p]
        if segments:
            return "folder", int(segments[-1])
        return "knowledge_space", space_id

    async def _replace_resource_parent_tuple(
        self,
        object_type: str,
        object_id: int,
        old_parent: tuple[str, int],
        new_parent: tuple[str, int],
    ) -> None:
        """Project a business-validated parent change through the ledger."""

        adapter = await self._resource_adapter(object_type)
        target = await adapter.load_permission_record(
            resource_type=object_type,
            resource_id=str(object_id),
        )
        if target is None:
            raise SpaceFileNotFoundError()
        if (
            target.parent_type,
            target.parent_id,
        ) != (new_parent[0], str(new_parent[1])):
            raise SpacePermissionDeniedError()
        source = replace(
            target,
            parent_type=old_parent[0],
            parent_id=str(old_parent[1]),
        )
        await adapter.project_move(
            source=source,
            target=target,
            actor=await self._permission_actor(),
        )

    async def _dispatch_cross_space_migration(self, file_id: int, source_space_id: int) -> None:
        """Hand a file's retrieval-data migration to the async worker (T007).

        ``source_space_id`` is where the chunks currently live (the file's
        knowledge_id was already flipped to the target); the worker reads source
        and re-embeds into the file's current (target) space.
        """
        from bisheng.worker.knowledge.move_worker import migrate_file_vectors

        migrate_file_vectors.delay(file_id=file_id, source_space_id=source_space_id)

    async def _collect_version_chain_file_ids(self, session, file_ids: list[int]) -> tuple[set[int], set[int]]:
        """Expand the given primary/leaf file ids to their full version chains.

        Returns ``(all_knowledge_file_ids, all_document_ids)`` so cross-space move
        can relocate the primary **and** every historical version together with the
        document anchor (design 决策 4). Files without a version row map to
        themselves only. Direct session queries keep it inside the move txn.
        """
        from sqlmodel import select

        from bisheng.knowledge.domain.models.knowledge_document_version import KnowledgeDocumentVersion

        all_files: set[int] = set(file_ids)
        all_docs: set[int] = set()
        doc_ids: set[int] = set()
        for fid in file_ids:
            v = (
                await session.exec(
                    select(KnowledgeDocumentVersion).where(KnowledgeDocumentVersion.knowledge_file_id == fid)
                )
            ).first()
            if v is not None:
                doc_ids.add(v.document_id)
        for did in doc_ids:
            all_docs.add(did)
            versions = (
                await session.exec(select(KnowledgeDocumentVersion).where(KnowledgeDocumentVersion.document_id == did))
            ).all()
            for v in versions:
                all_files.add(v.knowledge_file_id)
        return all_files, all_docs

    async def move_items(
        self,
        space_id: int,
        items: list[dict],
        target_space_id: int,
        target_folder_id: int | None = None,
        skip_invalid: bool = False,
    ) -> dict:
        """Move files/folders within a space or across spaces (F034).

        Returns ``{"moved": [...], "invalid": [...]}``; see design §4.2. Same-space
        is a synchronous metadata move; cross-space additionally relocates the whole
        version chain, clears tags (AC-23), marks SUCCESS files REBUILDING, and
        dispatches async retrieval-data migration per file.
        """
        from sqlmodel import col, func, or_, select

        from bisheng.knowledge.domain.models.knowledge import Knowledge
        from bisheng.knowledge.domain.models.knowledge_document import KnowledgeDocument
        from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as recycle

        await self._require_read_permission(space_id)
        await self._require_recycle_open_space(target_space_id, target_folder_id)
        cross_space = target_space_id != space_id
        # Depth limit counts FOLDER layers only (see MAX_FOLDER_LEVEL). Files may
        # sit inside a deepest-level folder, so file moves carry no depth check.
        max_folder_level = MAX_FOLDER_LEVEL

        async with get_async_db_session() as session:
            spaces = (
                await session.exec(
                    select(Knowledge)
                    .where(
                        col(Knowledge.id).in_([space_id, target_space_id]),
                    )
                    .order_by(col(Knowledge.id))
                    .with_for_update()
                )
            ).all()
            spaces_by_id = {space.id: space for space in spaces}
            source_space = spaces_by_id.get(space_id)
            target_space = spaces_by_id.get(target_space_id)
            if not target_space or target_space.type != KnowledgeTypeEnum.SPACE.value:
                raise SpaceNotFoundError()
            if source_space and target_space.tenant_id != source_space.tenant_id:
                raise SpaceTenantMismatchError()
            if await recycle.space_is_deleting(session, target_space.tenant_id, space_id) or (
                cross_space and await recycle.space_is_deleting(session, target_space.tenant_id, target_space_id)
            ):
                raise SpaceNotFoundError()

            if target_folder_id:
                target_folder = await session.get(KnowledgeFile, target_folder_id)
                if (
                    not target_folder
                    or target_folder.file_type != FileType.DIR.value
                    or target_folder.knowledge_id != target_space_id
                ):
                    raise SpaceFolderNotFoundError()
                target_level_path = f"{target_folder.file_level_path}/{target_folder.id}"
                target_level = target_folder.level + 1
                new_parent: tuple[str, int] = ("folder", target_folder.id)
            else:
                target_level_path = ""
                target_level = 0
                new_parent = ("knowledge_space", target_space_id)

            # Target-side upload permission (same + cross space): moving items
            # into a folder / space root is semantically "placing files there",
            # so require upload_file on the target — mirrors add_file. The move
            # dialog already hides targets the user can't upload to; this also
            # blocks direct API calls into a no-permission target (decision-8
            # reversal, see 测试反馈修复-R1.md #5).
            if target_folder_id:
                target_actions = await self._get_effective_actions("folder", target_folder_id, space_id=target_space_id)
            else:
                target_actions = await self._get_effective_actions(
                    "knowledge_space", target_space_id, space_id=target_space_id
                )
            if "upload_file" not in target_actions:
                raise SpacePermissionDeniedError()

            # ── validate each item ──
            valid: list[KnowledgeFile] = []
            invalid: list[dict] = []
            for it in items:
                rec = await session.get(KnowledgeFile, int(it["id"]))
                if not rec or rec.knowledge_id != space_id:
                    raise SpaceFileNotFoundError()
                is_folder = rec.file_type == FileType.DIR.value
                word = "folder" if is_folder else "file"
                otype = "folder" if is_folder else "knowledge_file"
                self_prefix = f"{rec.file_level_path}/{rec.id}"

                reason: str | None = None
                effective_actions = await self._get_effective_actions(
                    otype,
                    rec.id,
                    space_id=space_id,
                )
                if "move" not in effective_actions:
                    reason = "no_permission"
                elif await recycle.move_overlaps_recycle(session, target_space.tenant_id, rec, cross_space=cross_space):
                    reason = "recycle_conflict"
                elif is_folder and not cross_space and target_folder_id == rec.id:
                    reason = "into_self"
                elif is_folder and not cross_space and target_level_path.startswith(f"{self_prefix}/"):
                    reason = "into_subtree"
                elif not cross_space and target_level_path == (rec.file_level_path or ""):
                    reason = "into_current_parent"
                else:
                    if is_folder:
                        # Deepest FOLDER in the moved subtree (the folder itself
                        # included); files are excluded — they don't count as a
                        # layer, so an empty folder and a folder whose deepest
                        # node is a file are both limited by their folders only.
                        max_sub = await session.scalar(
                            select(func.max(KnowledgeFile.level)).where(
                                KnowledgeFile.knowledge_id == space_id,
                                KnowledgeFile.file_type == FileType.DIR.value,
                                or_(
                                    KnowledgeFile.id == rec.id,
                                    col(KnowledgeFile.file_level_path) == self_prefix,
                                    col(KnowledgeFile.file_level_path).like(f"{self_prefix}/%"),
                                ),
                            )
                        )
                        depth_after = target_level + ((max_sub or rec.level) - rec.level)
                        if depth_after > max_folder_level:
                            reason = "depth_exceeded"
                    # AC-12: same-level FOLDER name conflict is rejected for BOTH
                    # same-space and cross-space moves (the dup query already scopes
                    # to target_space_id). Files are never name-checked on move.
                    if reason is None and is_folder:
                        # Root-level rows persist file_level_path as NULL or "";
                        # normalise both at the target root, otherwise SQL's
                        # NULL == "" (false) lets a same-name root folder slip
                        # through the dup check and the move silently succeeds.
                        level_path_cond = (
                            SpaceFileDao._root_path_filter()
                            if target_level_path == ""
                            else KnowledgeFile.file_level_path == target_level_path
                        )
                        dup = await session.scalar(
                            select(func.count(KnowledgeFile.id)).where(
                                KnowledgeFile.knowledge_id == target_space_id,
                                KnowledgeFile.file_type == FileType.DIR.value,
                                KnowledgeFile.file_name == rec.file_name,
                                level_path_cond,
                                KnowledgeFile.id != rec.id,
                            )
                        )
                        if dup and dup > 0:
                            reason = "name_conflict"

                if reason:
                    invalid.append({"id": rec.id, "type": word, "name": rec.file_name, "reason": reason})
                else:
                    valid.append(rec)

            if invalid and not skip_invalid:
                return {"moved": [], "invalid": invalid}

            # ── execute valid items ──
            moved: list[dict] = []
            moved_file_ids: set[int] = set()  # all relocated files (tag clearing, AC-23)
            files_to_migrate: set[int] = set()  # only files with data to move (was SUCCESS → REBUILDING)
            direct_move_resources: set[tuple[str, int]] = set()
            for rec in valid:
                is_folder = rec.file_type == FileType.DIR.value
                word = "folder" if is_folder else "file"
                old_parent = self._parent_ref_from_level_path(rec.file_level_path, space_id)
                level_delta = target_level - rec.level

                rows: list[KnowledgeFile] = [rec]
                if is_folder:
                    old_self_prefix = f"{rec.file_level_path}/{rec.id}"
                    new_self_prefix = f"{target_level_path}/{rec.id}"
                    descendants = (
                        await session.exec(
                            select(KnowledgeFile).where(
                                KnowledgeFile.knowledge_id == space_id,
                                or_(
                                    col(KnowledgeFile.file_level_path) == old_self_prefix,
                                    col(KnowledgeFile.file_level_path).like(f"{old_self_prefix}/%"),
                                ),
                            )
                        )
                    ).all()
                    for d in descendants:
                        d.file_level_path = new_self_prefix + (d.file_level_path or "")[len(old_self_prefix) :]
                        d.level = d.level + level_delta
                        rows.append(d)
                if cross_space:
                    direct_move_resources.update(
                        (
                            "folder" if row.file_type == FileType.DIR.value else "knowledge_file",
                            row.id,
                        )
                        for row in rows
                    )
                rec.file_level_path = target_level_path
                rec.level = target_level

                if cross_space:
                    leaf_file_ids = [r.id for r in rows if r.file_type == FileType.FILE.value]
                    chain_files, chain_docs = await self._collect_version_chain_file_ids(session, leaf_file_ids)
                    for cfid in chain_files:
                        cf = await session.get(KnowledgeFile, cfid)
                        if cf is None:
                            continue
                        cf.knowledge_id = target_space_id
                        moved_file_ids.add(cfid)
                        if cf.status == KnowledgeFileStatus.SUCCESS.value:
                            # Only completed files have chunks to migrate. Files still
                            # parsing/failed continue in the target space via their own
                            # parse/retry flow (AC-21); no migration dispatch for them.
                            cf.status = KnowledgeFileStatus.REBUILDING.value
                            files_to_migrate.add(cfid)
                        session.add(cf)
                    for r in rows:
                        r.knowledge_id = target_space_id
                    for did in chain_docs:
                        doc = await session.get(KnowledgeDocument, did)
                        if doc is not None:
                            doc.knowledge_id = target_space_id
                            session.add(doc)

                for r in rows:
                    session.add(r)

                moved.append(
                    {
                        "id": rec.id,
                        "type": word,
                        "old_parent_id": old_parent[1] if old_parent[0] == "folder" else None,
                        "cross_space": cross_space,
                    }
                )

            await session.commit()

        # ── post-commit side effects (FGA tuples / tags / async dispatch) ──
        if cross_space:
            self._dispatch_knowledge_chat_rehome(
                source_space_id=space_id,
                resources=sorted(direct_move_resources),
                reason="cross_space_move",
            )

        for m in moved:
            otype = "folder" if m["type"] == "folder" else "knowledge_file"
            old_parent = ("folder", m["old_parent_id"]) if m["old_parent_id"] else ("knowledge_space", space_id)
            await self._replace_resource_parent_tuple(otype, m["id"], old_parent, new_parent)

        if cross_space:
            # AC-23: clear space tags on every relocated file (tags don't migrate).
            for fid in moved_file_ids:
                await TagDao.aupdate_resource_tags([], str(fid), ResourceTypeEnum.SPACE_FILE, self.login_user.user_id)
            # Dispatch retrieval-data migration only for files that had data (source = old space).
            for fid in files_to_migrate:
                await self._dispatch_cross_space_migration(fid, source_space_id=space_id)

        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        if cross_space:
            await KnowledgeDao.async_update_knowledge_update_time_by_id(target_space_id)
        return {"moved": moved, "invalid": invalid}

    async def update_file_encoding(
        self,
        file_id: int,
        encoding: str,
    ) -> KnowledgeFile:
        """Update a file's file_encoding (shougang feature). Owner/admin only."""
        file_record = await self._get_file_for_action(file_id)
        # Reuse the concrete rename action; that action is owner/admin-only,
        # matching the required privilege level for editing encoding.
        await self._require_action("knowledge_file", file_id, "rename")

        cleaned = encoding.strip()
        if not cleaned:
            raise ValueError("encoding cannot be empty after strip")

        file_record.file_encoding = cleaned
        file_record.updater_id = self.login_user.user_id
        file_record.updater_name = self.login_user.user_name
        return await KnowledgeFileDao.async_update(file_record)

    async def _cascade_version_links_on_delete(self, file_ids: list[int]) -> list[int]:
        """Resolve version-chain cleanup before hard-deleting KnowledgeFile rows.

        Product spec (2026-05-23):
          • non-primary version in a multi-version chain → drop only that row
          • primary version OR sole V1 → drop the whole chain (every version,
            every sibling file, and the document anchor)
          • file with no version row (legacy / pre-version-mgmt) → untouched

        Returns the union of input file_ids and any sibling file_ids picked up
        via primary-of-multi-version expansion, so the caller can run the same
        tuple / index / minio cleanup against them in one shot.

        No-op (returns input as-is) when the repos are not injected — keeps the
        flow safe for any code path that constructs the service without the
        version DI wiring.
        """
        if not self.version_repo or not self.doc_repo or not file_ids:
            return list(file_ids)

        pending_per_doc: dict[int, list] = {}
        for fid in file_ids:
            v = await self.version_repo.find_by_knowledge_file_id(fid)
            if v is None:
                continue
            pending_per_doc.setdefault(v.document_id, []).append(v)

        expanded: set[int] = set(file_ids)
        versions_to_delete: list[int] = []
        documents_to_delete: list[int] = []

        for doc_id, pending_versions in pending_per_doc.items():
            chain = await self.version_repo.find_by_document_id(doc_id)
            pending_ids = {v.id for v in pending_versions}
            primary_in_pending = any(v.is_primary for v in pending_versions)
            all_in_chain_pending = len(chain) == len(pending_ids)

            if primary_in_pending or all_in_chain_pending:
                for v in chain:
                    versions_to_delete.append(v.id)
                    expanded.add(v.knowledge_file_id)
                documents_to_delete.append(doc_id)
            else:
                for v in pending_versions:
                    versions_to_delete.append(v.id)

        for vid in versions_to_delete:
            await self.version_repo.delete(vid)
        for did in documents_to_delete:
            # Clear the pointer before deleting the anchor — defensive against
            # any future FK constraint that might be added to primary_version_id.
            await self.doc_repo.update_primary_version_id(did, None)
            await self.doc_repo.delete(did)

        return list(expanded)

    async def delete_file(self, file_id: int):
        file_record = await self._get_file_for_action(file_id)
        await self._require_action("knowledge_file", file_id, "delete")
        space = await KnowledgeDao.aquery_by_id(file_record.knowledge_id)
        if not space:
            raise SpaceNotFoundError()
        self._ensure_space_async_task_tenant_consistency(space, "delete_file")

        manifest = await self._delete_formal_resource(file_record)
        self._dispatch_knowledge_chat_rehome(
            source_space_id=file_record.knowledge_id,
            resources=[(item["resource_type"], item["resource_id"]) for item in manifest["fga_resources"]],
            reason="delete_file",
        )
        await self.update_folder_update_time(file_record.file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(file_record.knowledge_id)

    async def get_file_preview(self, file_id: int) -> dict:
        # Product contract: preview is intentionally action-free. The business
        # service still resolves the canonical file row and status, but it does
        # not invoke PermissionAction or treat `visible` as a preview action.
        file_record = await self._get_file_for_action(file_id)
        await self._file_change_visibility_service().require_file_change_visible(
            space_id=file_record.knowledge_id,
            resource_id=file_id,
            allow_unpublished_stakeholder=True,
        )

        original_url, preview_url = KnowledgeService.get_file_share_url(file_id)
        metadata = file_record.user_metadata or {}
        html_preview_url = ""
        html_snapshot_object_name = metadata.get("html_snapshot_object_name")
        if html_snapshot_object_name:
            html_preview_url = KnowledgeService.get_file_share_url_with_empty(html_snapshot_object_name)

        return {
            "original_url": original_url,
            "preview_url": preview_url,
            "file_source": file_record.file_source,
            "source_url": metadata.get("source_url", ""),
            "final_url": metadata.get("final_url", ""),
            "web_title": metadata.get("web_title", ""),
            "media_kind": metadata.get("media_kind", ""),
            "html_preview_url": html_preview_url,
        }

    async def get_file_download(self, file_id: int, *, space_id: int | None = None) -> dict:
        file_record = await self._get_file_for_action(file_id, space_id=space_id)
        if self.f048_file_delivery is not None:
            from bisheng.permission.domain.services.permission_action_service import (
                PermissionActor,
            )

            await self.f048_file_delivery.require_download(
                resource_type="knowledge_file",
                resource_id=str(file_id),
                actor=PermissionActor(
                    user_id=self.login_user.user_id,
                    current_tenant_id=self.login_user.tenant_id,
                    super_admin=bool(self.login_user.is_global_super),
                ),
            )
        else:
            await self._require_action(
                "knowledge_file",
                file_id,
                "download",
            )

        await self._file_change_visibility_service().require_file_change_visible(
            space_id=file_record.knowledge_id,
            resource_id=file_id,
        )

        original_url, preview_url = KnowledgeService.get_file_share_url(file_id)

        return {
            "original_url": original_url,
            "preview_url": preview_url,
        }

    # ──────────────────────────── Tags ───────────────────────────────────
    async def get_space_tags(self, space_id: int) -> list[Tag]:
        await self._require_read_permission(space_id)
        await self._require_action("knowledge_space", space_id, "visible")
        tags = await TagDao.get_tags_by_business(
            business_type=TagBusinessTypeEnum.KNOWLEDGE_SPACE, business_id=str(space_id)
        )
        return tags

    async def add_space_tag(self, space_id: int, tag_name: str) -> Tag:
        from bisheng.knowledge.domain.repositories.knowledge_space_tag_repository import KnowledgeSpaceTagRepository

        await self._require_action("knowledge_space", space_id, "edit")
        return await KnowledgeSpaceTagRepository.add(space_id, tag_name, self.login_user.user_id)

    async def delete_space_tag(self, space_id: int, tag_id: int):
        await self._require_action("knowledge_space", space_id, "edit")
        return await TagDao.delete_business_tag(
            tag_id,
            business_id=str(space_id),
            business_type=TagBusinessTypeEnum.KNOWLEDGE_SPACE,
        )

    async def update_file_tags(
        self,
        space_id: int,
        file_id: int,
        tag_ids: list[int],
        *,
        expected_tag_ids: list[int] | None = None,
        open_api: bool = False,
    ) -> list[int] | None:
        """Overwrite tags for one file using the same association lock as batch edits."""
        from bisheng.knowledge.domain.repositories.knowledge_space_tag_repository import KnowledgeSpaceTagRepository

        file_record = await self._get_file_for_action(file_id, space_id=space_id)
        await self._require_action("knowledge_file", file_id, "rename")
        if open_api:
            if file_record.status != KnowledgeFileStatus.SUCCESS.value:
                raise SpaceFileChangeInvalidStateError(msg="File must finish parsing before tagging")
            await self._file_change_visibility_service().require_file_change_visible(
                space_id=space_id,
                resource_id=file_id,
            )
        updated = await KnowledgeSpaceTagRepository.update_file(
            space_id,
            file_id,
            tag_ids,
            self.login_user.user_id,
            expected_tag_ids=expected_tag_ids,
            validate_space=open_api,
        )
        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        return updated if open_api else None

    async def batch_add_file_tags(self, space_id: int, file_ids: list[int], tag_ids: list[int]):
        """Batch add tags to files."""
        from bisheng.knowledge.domain.repositories.knowledge_space_tag_repository import KnowledgeSpaceTagRepository

        await self._require_read_permission(space_id)
        if not file_ids or not tag_ids:
            return
        files = await self._get_space_files_or_raise(space_id, file_ids)
        for file_record in files:
            await self._require_action("knowledge_file", file_record.id, "rename")
            await KnowledgeSpaceTagRepository.update_file(
                space_id,
                file_record.id,
                tag_ids,
                self.login_user.user_id,
                append=True,
            )
        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)

    async def _replace_file_across_folders(self, file: KnowledgeFile, payload: dict) -> None:
        """Keep the original row visible until its new permission parent is ready."""
        from bisheng.core.storage.minio.minio_manager import get_minio_storage
        from bisheng.worker.knowledge.file_worker import retry_knowledge_file_celery

        space_id = file.knowledge_id
        path = payload["file_level_path"] or ""
        old_parent = self._parent_ref_from_level_path(file.file_level_path, space_id)
        new_parent = self._parent_ref_from_level_path(path, space_id)
        folder_id = new_parent[1] if new_parent[0] == "folder" else None
        await self.authorize_upload_stage(space_id, folder_id)
        if folder_id is not None:
            folder = await self._get_folder_for_action(space_id, folder_id)
            if path != f"{folder.file_level_path or ''}/{folder.id}":
                raise SpaceFileChangeConflictError(msg="The destination folder changed. Retry the upload.")
        elif path:
            raise SpaceFileChangeConflictError(msg="Invalid root folder path.")

        adapter = await self._resource_adapter("knowledge_file")
        ancestors = tuple(part for part in path.split("/") if part)
        move = {
            "resource_type": "knowledge_file",
            "resource_id": str(file.id),
            "actor": await self._permission_actor(),
            "old_parent": (old_parent[0], str(old_parent[1])),
            "new_parent": (new_parent[0], str(new_parent[1])),
            "new_ancestors": ancestors,
        }
        storage = await get_minio_storage()
        async with get_async_db_session() as session:
            current = await session.get(KnowledgeFile, file.id, with_for_update=True)
            if (
                current is None
                or current.knowledge_id != space_id
                or current.file_type != FileType.FILE.value
                or current.file_level_path != file.file_level_path
                or current.update_time != file.update_time
            ):
                raise SpaceFileChangeConflictError(msg="The file changed. Retry the upload.")

            # Reuse the same reversible parent switch as approved moves. The adapter
            # reads the committed source row and verifies the current permission version.
            try:
                await adapter.project_approved_move(**move, revert=False)
                cache_key = await self.prepare_retry_file(current, payload, self.login_user, storage)
                current.level = len(ancestors)
                await session.commit()
            except (Exception, asyncio.CancelledError):
                try:
                    await adapter.project_approved_move(**move, revert=True)
                except Exception:
                    logger.exception("Failed to restore permission parent for replacement file {}", file.id)
                raise

        retry_knowledge_file_celery.delay(file.id, cache_key, None)

    async def retry_space_files(self, space_id: int, req_data: dict) -> list:
        """
        Retry logic for multiple files in a knowledge space with potentially new split rules.
        Similar to KnowledgeService.retry_files but scoped to a space.
        """
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await self._require_read_permission(space_id)
        self._ensure_space_async_task_tenant_consistency(space, "retry_space_files")

        db_file_retry = req_data.get("file_objs")
        if not db_file_retry:
            return []

        id2input = {file.get("id"): file for file in db_file_retry}
        file_ids = list(id2input.keys())
        db_files = await KnowledgeFileDao.aget_file_by_ids(file_ids)
        if not db_files:
            return []

        for db_file in db_files:
            if db_file.knowledge_id != space_id:
                raise SpaceFileNotFoundError()
            await self._require_resource_action(
                "rename",
                "knowledge_file",
                db_file.id,
            )

        KnowledgeService.validate_replacement_file_types(db_files, id2input)

        same_folder = []
        folder_paths = set()
        for file in db_files:
            payload = id2input[file.id]
            if (file.file_level_path or "") == (payload["file_level_path"] or ""):
                same_folder.append(file)
                continue
            await self._replace_file_across_folders(file, payload)
            folder_paths.update(path for path in (file.file_level_path, payload["file_level_path"]) if path)

        if same_folder:
            _, updated_paths = await self.process_retry_files(same_folder, id2input, self.login_user)
            folder_paths.update(updated_paths)

        for folder_path in folder_paths:
            await self.update_folder_update_time(folder_path)

        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        return []

    async def batch_retry_failed_files(self, space_id: int, file_ids: list[int]):
        from bisheng.worker import retry_knowledge_file_celery

        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space:
            raise SpaceNotFoundError()
        await self._require_read_permission(space_id)
        self._ensure_space_async_task_tenant_consistency(space, "batch_retry_failed_files")

        retry_files = await KnowledgeFileDao.aget_file_by_ids(file_ids)
        all_file_ids = []
        all_file_level_path = set()
        retryable_status = KnowledgeFileStatus.abnormal_values()
        for file in retry_files:
            if file.knowledge_id != space_id:
                continue
            if file.file_type == FileType.FILE.value and file.status in retryable_status:
                await self._require_resource_action(
                    "rename",
                    "knowledge_file",
                    file.id,
                )
                retry_knowledge_file_celery.delay(file.id)
                all_file_ids.append(file.id)
                all_file_level_path.add(file.file_level_path)
            elif file.file_type == FileType.DIR.value:
                await self._require_resource_action(
                    "rename",
                    "folder",
                    file.id,
                )
                all_failed_files = await SpaceFileDao.get_children_by_prefix(
                    knowledge_id=space_id, prefix=file.file_level_path + f"/{file.id}"
                )
                for item in all_failed_files:
                    if item.status in retryable_status and item.file_type == FileType.FILE.value:
                        await self._require_resource_action(
                            "rename",
                            "knowledge_file",
                            item.id,
                        )
                        retry_knowledge_file_celery.delay(item.id)
                        all_file_ids.append(item.id)
                        all_file_level_path.add(file.file_level_path)
        if all_file_ids:
            await KnowledgeFileDao.aupdate_file_status(
                all_file_ids, KnowledgeFileStatus.WAITING, "batch_retry_failed_files"
            )
            await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        for one in all_file_level_path:
            if one:
                await self.update_folder_update_time(one)
        return True

    # ──────────────────────────── Batch Ops ───────────────────────────────────

    async def batch_delete(self, knowledge_id: int, file_ids: list[int], folder_ids: list[int]):
        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not knowledge:
            raise SpaceNotFoundError()

        await self._require_read_permission(knowledge_id)
        self._ensure_space_async_task_tenant_consistency(knowledge, "batch_delete")
        file_ids, folder_ids = await self._normalize_batch_delete_inputs(
            knowledge_id,
            file_ids,
            folder_ids,
        )

        for folder_id in folder_ids:
            await self.delete_folder(knowledge.id, folder_id)

        if file_ids:
            direct_files = []
            for file_id in self._dedupe_ids(file_ids):
                file_record = await self._get_file_for_action(file_id, space_id=knowledge_id)
                await self._require_action(
                    "knowledge_file",
                    file_id,
                    "delete",
                )
                direct_files.append(file_record)
            deleted_ids: set[int] = set()
            for file_record in direct_files:
                if file_record.id in deleted_ids:
                    continue
                manifest = await self._delete_formal_resource(file_record)
                deleted_ids.update(manifest["file_ids"])
                self._dispatch_knowledge_chat_rehome(
                    source_space_id=knowledge.id,
                    resources=[(item["resource_type"], item["resource_id"]) for item in manifest["fga_resources"]],
                    reason="batch_delete_files",
                )
        # Prune channel ➜ knowledge-folder sync bindings for the top-level
        # folders deleted in this batch so the Celery sync worker stops
        # referencing a tombstone. Per-folder cascades are pruned by
        # delete_folder() above.
        if folder_ids:
            from bisheng.channel.domain.models.channel_knowledge_sync import (
                ChannelKnowledgeSyncDao,
            )

            try:
                await ChannelKnowledgeSyncDao.adelete_by_folder_ids(folder_ids)
            except Exception as e:
                _logger.warning(
                    "Failed to cleanup channel knowledge sync bindings for folders %s: %s",
                    folder_ids,
                    e,
                )

        if file_ids:
            await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge.id)

    async def batch_download(self, space_id: int, file_ids: list[int], folder_ids: list[int]) -> str:
        """
        Download selected files and folders, preserving the original directory structure,
        compress into a zip archive, upload to the MinIO tmp bucket, and return a
        presigned URL (valid for 7 days).

        Directory structure is reconstructed from file_level_path (e.g. '/7/42') by
        resolving each segment id to the corresponding folder name.
        """
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()

        # ── 1. Collect all file records to include ────────────────────────────
        # Explicit files requested directly
        direct_files = []
        for file_id in self._dedupe_ids(file_ids):
            file_record = await self._get_file_for_action(file_id, space_id=space_id)
            await self._require_action(
                "knowledge_file",
                file_id,
                "download",
            )
            direct_files.append(file_record)

        # Files & sub-folders under every requested folder_id
        folder_db_records: list[KnowledgeFile] = []
        for folder_id in self._dedupe_ids(folder_ids):
            folder = await self._get_folder_for_action(space_id, folder_id)
            await self._require_action("folder", folder_id, "download")
            prefix = f"{folder.file_level_path}/{folder.id}"
            descendants = await SpaceFileDao.get_children_by_prefix(folder.knowledge_id, prefix)
            for descendant in descendants:
                if descendant.file_type == FileType.DIR.value:
                    await self._require_action(
                        "folder",
                        descendant.id,
                        "download",
                    )
                else:
                    await self._require_action(
                        "knowledge_file",
                        descendant.id,
                        "download",
                    )
            folder_db_records.append(folder)
            folder_db_records.extend(descendants)

        # All KnowledgeFile objects this download touches
        all_records: list[KnowledgeFile] = direct_files + folder_db_records

        # ── 2. Build id→name map for every folder encountered ─────────────────
        #       We need this to translate '/7/42' → 'Reports/Q1'
        folder_id_to_name: dict[int, str] = {}
        for rec in all_records:
            if rec.file_type == FileType.DIR.value:
                folder_id_to_name[rec.id] = rec.file_name

        # Collect any ancestor folder IDs referenced in file_level_path but not yet known
        missing_ids: set[int] = set()
        for rec in all_records:
            if not rec.file_level_path:
                continue
            for part in rec.file_level_path.split("/"):
                if not part:
                    continue
                try:
                    fid = int(part)
                    if fid not in folder_id_to_name:
                        missing_ids.add(fid)
                except ValueError:
                    pass

        if missing_ids:
            extra_folders = await KnowledgeFileDao.aget_file_by_ids(list(missing_ids))
            for f in extra_folders:
                if f.file_type == FileType.DIR.value:
                    folder_id_to_name[f.id] = f.file_name

        def resolve_dir_path(file_level_path: str | None) -> str:
            """Convert '/7/42' to 'FolderA/SubFolderB' using the name map."""
            if not file_level_path:
                return ""
            parts = [p for p in file_level_path.split("/") if p]
            names = []
            for part in parts:
                try:
                    fid = int(part)
                    names.append(folder_id_to_name.get(fid, str(fid)))
                except ValueError:
                    names.append(part)
            return "/".join(names)

        # ── 3. Download files from MinIO and write into a temp dir ────────────
        from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync

        minio = get_minio_storage_sync()

        import os
        import zipfile
        from datetime import datetime

        with tempfile.TemporaryDirectory() as tmp_dir:
            for rec in all_records:
                rel_dir = resolve_dir_path(rec.file_level_path)
                local_dir = os.path.join(tmp_dir, rel_dir) if rel_dir else tmp_dir
                os.makedirs(local_dir, exist_ok=True)
                local_path = os.path.join(local_dir, rec.file_name)

                if rec.file_type == FileType.DIR.value:
                    # Create the folder explicitly so empty folders exist in tmp_dir
                    os.makedirs(local_path, exist_ok=True)
                    continue

                target_object_name = rec.object_name
                # If file source is CHANNEL, use preview_object_name to download the HTML file
                if rec.file_source == FileSource.CHANNEL.value and rec.preview_file_object_name:
                    target_object_name = rec.preview_file_object_name
                    name, _ = os.path.splitext(rec.file_name)
                    local_path = os.path.join(local_dir, f"{name}.html")

                if not target_object_name:  # No stored object to download.
                    continue

                try:
                    response = minio.download_object_sync(object_name=target_object_name)
                    with open(local_path, "wb") as f:
                        for one in response.stream(65536):
                            f.write(one)
                except Exception:
                    # Skip files that cannot be fetched (e.g. not yet parsed)
                    continue
                finally:
                    response.close()
                    response.release_conn()

            # ── 4. Create zip archive ─────────────────────────────────────────
            timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
            zip_folder = generate_uuid()
            zip_name = f"{timestamp}_{zip_folder[:6]}.zip"
            zip_path = os.path.join(tmp_dir, zip_name)

            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for root, dirs, files in os.walk(tmp_dir):
                    # Add directories to ensure empty directories are included in the zip
                    for dirname in dirs:
                        dir_path = os.path.join(root, dirname)
                        arcname = os.path.relpath(dir_path, tmp_dir)
                        zf.write(dir_path, arcname)
                    # Add files
                    for filename in files:
                        if filename == zip_name:
                            continue  # don't zip the zip itself
                        full_path = os.path.join(root, filename)
                        arcname = os.path.relpath(full_path, tmp_dir)
                        zf.write(full_path, arcname)

            # ── 5. Upload zip to MinIO tmp bucket & return presigned URL ──────
            minio_object_name = f"download/{zip_folder}/{zip_name}"
            await minio.put_object_tmp(minio_object_name, Path(zip_path), content_type="application/zip")
            share_url = await minio.get_share_link(
                minio_object_name,
                bucket=minio.tmp_bucket,
                clear_host=True,
                expire_days=7,
            )

        return share_url

    # ──────────────────────────── Subscribe ───────────────────────────────────

    async def subscribe_space(self, space_id: int) -> dict:
        """
        Subscribe the current user to a knowledge space.
        - PRIVATE spaces cannot be subscribed.
        - PUBLIC spaces: status = active (True) → 'subscribed'
        - APPROVAL spaces: status = pending (False) → 'pending'
        Returns {"status": "subscribed" | "pending", "space_id": space_id}
        """
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()

        if space.auth_type == AuthTypeEnum.PRIVATE:
            raise SpaceSubscribePrivateError()

        target_status = (
            MembershipStatusEnum.ACTIVE if space.auth_type == AuthTypeEnum.PUBLIC else MembershipStatusEnum.PENDING
        )

        existing = await SpaceChannelMemberDao.async_find_member(space_id, self.login_user.user_id)
        if existing is not None:
            if existing.user_role != UserRoleEnum.MEMBER:
                return {
                    "status": "subscribed",
                    "space_id": space_id,
                }
            if existing.status == MembershipStatusEnum.ACTIVE:
                return {
                    "status": "subscribed",
                    "space_id": space_id,
                }
            # NOTE: no early "already pending → return" short-circuit here. That
            # trusted a possibly-stale async_find_member read (which has returned
            # phantom PENDING rows on DM under rapid requests), returning success
            # without writing anything — the membership silently vanished on
            # refresh. We now always fall through to the (idempotent) approval
            # gate + an authoritative upsert, so the row is durably written even
            # when the read lied. The gate dedupes on business_key, so a genuine
            # re-click creates no duplicate approval instance.

        if not existing or existing.status == MembershipStatusEnum.REJECTED:
            # Limit is role-configurable via F005 quota (knowledge_space_subscribe,
            # default 100; admins/-1 = unlimited). Tenant cap applies only if the
            # tenant sets the key; otherwise effective == role quota.
            effective = await QuotaService.get_effective_quota(
                self.login_user.user_id,
                QuotaResourceType.KNOWLEDGE_SPACE_SUBSCRIBE,
                self.login_user.tenant_id,
                login_user=self.login_user,
            )
            if effective != -1:
                # Count only joined spaces that STILL EXIST. The legacy DAO count reads
                # space_channel_member without joining `knowledge`, so a subscription to a
                # since-deleted space (orphan row) would inflate the count and reject the
                # next join one slot early. get_user_resource_count uses the canonical
                # INNER JOIN knowledge template, matching the front-end joined-spaces count.
                count = await QuotaService.get_user_resource_count(
                    self.login_user.user_id, QuotaResourceType.KNOWLEDGE_SPACE_SUBSCRIBE
                )
                if count >= effective:
                    raise SpaceSubscribeLimitError(quota=effective)

        previous_status = existing.status if existing else None

        if space.auth_type == AuthTypeEnum.APPROVAL:
            # Run the approval gate BEFORE persisting any membership change. If the
            # scenario is missing/disabled the gate raises ApprovalScenarioDisabledError;
            # we must not leave a stray PENDING membership behind, otherwise the early
            # "already pending" return above would short-circuit before the gate on the
            # next click and mask the error (first click errors, second click silently
            # "succeeds"). The membership is written only once the gate has decided.
            gate = self.approval_gate or self._build_space_approval_gate()
            # F045 AC-09: a department space without a space admin has no valid
            # approver — block the join request instead of stranding it.
            from bisheng.knowledge.domain.services.department_knowledge_space_service import (
                DepartmentKnowledgeSpaceService,
            )

            await DepartmentKnowledgeSpaceService.ensure_space_not_pending_admin(space.id)
            primary_dept = await UserDepartmentDao.aget_user_primary_department(self.login_user.user_id)
            gate_result = await gate.request_or_pass(
                ApprovalGateRequest(
                    tenant_id=self.login_user.tenant_id,
                    scenario_code="knowledge_space_subscribe_request",
                    business_key=f"space:{space.id}:user:{self.login_user.user_id}",
                    business_resource_type="knowledge_space",
                    business_resource_id=str(space.id),
                    business_name=space.name,
                    applicant_user_id=self.login_user.user_id,
                    applicant_user_name=self.login_user.user_name,
                    applicant_department_id=primary_dept.department_id if primary_dept else None,
                    payload_snapshot={
                        "space_id": space.id,
                        "space_name": space.name,
                        "space_type": getattr(space, "type", ""),
                        "applicant_user_id": self.login_user.user_id,
                    },
                    ip_address=get_request_ip(self.request) if self.request else None,
                )
            )

            # PASS → activate immediately; PENDING/EXCEPTION → keep as pending member.
            resolved_status = (
                MembershipStatusEnum.ACTIVE if gate_result.decision == "pass" else MembershipStatusEnum.PENDING
            )
            member = await self._persist_space_member(existing, space_id, resolved_status)

            if gate_result.decision == "pass":
                await self.__class__.sync_direct_space_user_permissions(
                    space_id,
                    member.user_id,
                    member.user_role,
                    is_active=True,
                    operator_user_id=self.login_user.user_id,
                )
                return {
                    "status": "subscribed",
                    "space_id": space_id,
                }

            if gate_result.decision == ApprovalGateDecision.PENDING and gate_result.task_ids and self.message_service:
                await self._send_space_approval_notification(
                    space=space,
                    instance_id=gate_result.instance_id,
                    task_ids=gate_result.task_ids,
                )
            return {
                "status": "pending",
                "space_id": space_id,
            }

        # PUBLIC space → activate immediately, no approval gate.
        member = await self._persist_space_member(existing, space_id, target_status)
        if previous_status != MembershipStatusEnum.PENDING:
            await self._send_subscription_notification(space)

        if member.status == MembershipStatusEnum.ACTIVE:
            await self.__class__.sync_direct_space_user_permissions(
                space_id,
                member.user_id,
                member.user_role,
                is_active=True,
                operator_user_id=self.login_user.user_id,
            )

        return {
            "status": "subscribed" if member.status == MembershipStatusEnum.ACTIVE else "pending",
            "space_id": space_id,
        }

    async def _persist_space_member(self, existing, space_id: int, status: MembershipStatusEnum):
        """Authoritatively set the current user's space membership to ``status``.

        Centralizes persistence so callers can defer it until after a decision
        (e.g. the approval gate) has been made. The write is read-independent: it
        does NOT trust the passed-in ``existing`` (a prior async_find_member read
        can be stale — phantom rows on DM under rapid requests caused the
        membership to silently not persist). The DAO UPSERTs by natural key
        (UPDATE; INSERT only if no row was actually affected).
        """
        return await SpaceChannelMemberDao.async_upsert_space_member_status(
            space_id=space_id,
            user_id=self.login_user.user_id,
            status=status,
        )

    def _build_space_approval_gate(self) -> ApprovalGate:
        registry = ApprovalRegistry.with_default_presets()
        registry.register_handler(
            "knowledge_space_subscribe_request",
            KnowledgeSpaceSubscribeScenarioHandler(
                find_member=SpaceChannelMemberDao.async_find_member,
                update_member=SpaceChannelMemberDao.update,
                sync_permissions=self.__class__.sync_direct_space_user_permissions,
            ),
        )
        return ApprovalGate(registry=registry)

    async def _send_space_approval_notification(
        self,
        *,
        space: Knowledge,
        instance_id: int,
        task_ids: list[int],
    ) -> None:
        from bisheng.approval.domain.repositories.approval_instance_repository import ApprovalInstanceRepository

        approver_user_ids: list[int] = []
        seen: set[int] = set()
        for task_id in task_ids:
            task = await ApprovalInstanceRepository.get_task(task_id)
            if task and task.approver_user_id not in seen:
                seen.add(task.approver_user_id)
                approver_user_ids.append(task.approver_user_id)
        if not approver_user_ids:
            return
        await self.message_service.send_generic_approval(
            applicant_user_id=self.login_user.user_id,
            applicant_user_name=self.login_user.user_name,
            action_code="request_knowledge_space",
            business_type="approval_instance_id",
            business_id=str(instance_id),
            business_name=space.name,
            button_action_code="request_knowledge_space",
            receiver_user_ids=approver_user_ids,
            scenario_code="knowledge_space_subscribe_request",
        )

    async def _send_subscription_notification(self, space: Knowledge):
        if space.auth_type != AuthTypeEnum.APPROVAL or not self.message_service:
            return
        members = await SpaceChannelMemberDao.async_get_members_by_space(
            space.id, user_roles=[UserRoleEnum.ADMIN, UserRoleEnum.CREATOR]
        )
        member_ids = [one.user_id for one in members]
        await self.message_service.send_generic_approval(
            applicant_user_id=self.login_user.user_id,
            applicant_user_name=self.login_user.user_name,
            action_code="request_knowledge_space",
            business_type="knowledge_space_id",
            business_id=str(space.id),
            business_name=space.name,
            button_action_code="request_knowledge_space",
            receiver_user_ids=member_ids,
            scenario_code="knowledge_space_subscribe_request",
        )

    async def unsubscribe_space(self, space_id: int) -> bool:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()

        current_membership = await SpaceChannelMemberDao.async_find_member(space_id, self.login_user.user_id)
        if space.user_id == self.login_user.user_id or (
            current_membership and current_membership.user_role == UserRoleEnum.CREATOR
        ):
            raise SpacePermissionDeniedError()

        if not current_membership:
            # No membership row, but the caller may still be here by their own
            # doing: accepting an invitation writes a personal Grant source and
            # no row at all. Dropping that source is exactly what leaving means
            # for them, so try it before refusing.
            adapter = await get_f048_resource_adapter("knowledge_space")
            if await adapter.remove_own_sources(
                resource_id=str(space_id),
                subject_user_id=self.login_user.user_id,
            ):
                return True
            # Nothing of their own to give up: the space reached them through a
            # department or group grant, which an individual cannot resign from.
            # The joined list is resolved from the `visible` decision, so it
            # carries those too — exiting one revoked nothing, deleted no row
            # and still reported success, so the space came back on refresh.
            raise SpaceGrantedNotJoinedError()

        await self._revoke_direct_space_user_permissions(space_id, self.login_user.user_id)
        deleted = await SpaceChannelMemberDao.delete_space_member(space_id, self.login_user.user_id)
        return deleted

    async def _enrich_file_change_approval_views(
        self,
        rows: list[KnowledgeFile],
        items: list[dict],
    ) -> list[dict]:
        """Attach one tenant-bound F046 projection to a formal-resource page."""

        if not rows:
            return items
        from bisheng.knowledge.domain.models.knowledge_space_file_change_request import (
            KnowledgeSpaceFileChangeLockScope,
        )
        from bisheng.knowledge.domain.repositories.knowledge_space_file_change_footprint_repository import (
            FootprintEntry,
            KnowledgeSpaceFileChangeFootprintRepository,
        )
        from bisheng.knowledge.domain.services.knowledge_space_file_change_approver_resolver import (
            KnowledgeSpaceFileChangeApproverResolver,
        )

        tenant_id = self._file_change_visibility_service().require_explicit_tenant()
        space_ids = {int(row.knowledge_id) for row in rows}
        if len(space_ids) != 1:
            raise RuntimeError("formal file approval enrichment cannot mix knowledge spaces")
        space_id = space_ids.pop()

        def full_path(row: KnowledgeFile) -> str:
            prefix = str(row.file_level_path or "").strip("/")
            raw = f"/{prefix}/{int(row.id)}/" if prefix else f"/{int(row.id)}/"
            normalized = KnowledgeSpaceFileChangeFootprintRepository.normalize_path_root(raw)
            assert normalized is not None
            return normalized

        page_resources = [
            FootprintEntry(
                space_id=space_id,
                resource_type="folder" if int(row.file_type) == FileType.DIR.value else "knowledge_file",
                resource_id=int(row.id),
                path_root=full_path(row),
                lock_scope=KnowledgeSpaceFileChangeLockScope.EXACT,
            )
            for row in rows
        ]
        matches = await self._load_file_change_approval_matches(
            tenant_id=tenant_id,
            space_id=space_id,
            resources=page_resources,
        )
        if not matches:
            return items
        try:
            is_current_approver = bool(
                await KnowledgeSpaceFileChangeApproverResolver.is_current_approver(
                    tenant_id=tenant_id,
                    space_id=space_id,
                    user_id=int(self.login_user.user_id),
                )
            )
        except SpaceFileChangeApproverUnavailableError:
            logger.warning(
                "file-change approval enrichment denied unavailable approver lookup: tenant_id={} space_id={}",
                tenant_id,
                space_id,
            )
            is_current_approver = False

        for row, item in zip(rows, items, strict=True):
            row_path = full_path(row)
            for match in matches:
                request = match.request
                applicant = int(request.applicant_user_id) == int(self.login_user.user_id)
                if not applicant and not is_current_approver:
                    continue
                root_resource_id = int(request.resource_id)
                inherited = int(row.id) != root_resource_id
                if inherited and (
                    match.lock_scope != KnowledgeSpaceFileChangeLockScope.SUBTREE
                    or not match.path_root
                    or not row_path.startswith(str(match.path_root))
                ):
                    continue
                if not inherited and int(row.id) != root_resource_id:
                    continue
                item["file_change_approval"] = {
                    "status": self._file_change_approval_view_status(str(request.execution_state)),
                    "action": str(request.action),
                    "instance_id": int(request.approval_instance_id),
                    "request_id": int(request.id),
                    "can_approve": bool(is_current_approver and not applicant),
                    "inherited": inherited,
                    "root_resource_id": root_resource_id,
                }
                break
        return items

    @staticmethod
    def _file_change_approval_view_status(execution_state: str) -> str:
        """Map Knowledge execution state to the public list badge vocabulary."""

        from bisheng.knowledge.domain.models.knowledge_space_file_change_request import (
            KnowledgeSpaceFileChangeExecutionState,
        )

        return {
            KnowledgeSpaceFileChangeExecutionState.NOT_STARTED: "pending",
            KnowledgeSpaceFileChangeExecutionState.QUEUED: "executing",
            KnowledgeSpaceFileChangeExecutionState.APPLYING: "executing",
            KnowledgeSpaceFileChangeExecutionState.COMPENSATING: "executing",
            KnowledgeSpaceFileChangeExecutionState.FAILED: "execute_failed",
        }.get(str(execution_state), "exception")

    def _file_change_visibility_service(self):
        if not hasattr(self, "_knowledge_file_visibility_service"):
            from bisheng.knowledge.domain.services.knowledge_file_visibility_service import (
                KnowledgeFileVisibilityService,
            )

            visibility = KnowledgeFileVisibilityService(self.request, self.login_user)
            visibility.version_repo = self.version_repo
            self._knowledge_file_visibility_service = visibility
        return self._knowledge_file_visibility_service

    async def _get_file_change_excluded_ids(self, *, space_id: int) -> set[int]:
        """Load publication/deletion hard-deny IDs once per service request."""
        normalized_space_id = int(space_id)
        visibility_service = self._file_change_visibility_service()
        effective_tenant_id = visibility_service.require_explicit_tenant()
        cache = self.__dict__.setdefault("_file_change_excluded_ids_cache", {})
        cache_key = (effective_tenant_id, normalized_space_id)
        if cache_key not in cache:
            cache[cache_key] = await visibility_service.list_file_change_excluded_ids(
                space_ids=[normalized_space_id],
            )
        return set(cache[cache_key])

    async def _load_file_change_approval_matches(self, *, tenant_id: int, space_id: int, resources):
        from bisheng.knowledge.domain.repositories.knowledge_space_file_change_footprint_repository import (
            KnowledgeSpaceFileChangeFootprintRepository,
        )

        async with get_async_db_session() as session:
            return await KnowledgeSpaceFileChangeFootprintRepository(session).list_active_resource_matches(
                tenant_id=int(tenant_id),
                space_id=int(space_id),
                resources=resources,
            )

    async def _require_file_change_batch_visible(
        self,
        *,
        space_id: int,
        resource_ids: list[int],
    ) -> None:
        unique_ids = set(self._dedupe_ids(resource_ids))
        if not unique_ids:
            return
        visible_ids = await self._file_change_visibility_service().filter_file_change_visible_ids(
            space_ids=[int(space_id)],
            resource_ids=unique_ids,
        )
        if visible_ids != unique_ids:
            raise SpaceFileChangeRequestNotFoundError()

    async def authorize_folder_delete_root(self, command):
        folder = await self._get_folder_for_action(command.space_id, command.resource_id)
        await self._require_action("folder", folder.id, "delete")

    async def authorize_file_change(self, command) -> None:
        """Permission-first owner check used before policy or approval state is read."""
        if command.action == "restore":
            from bisheng.knowledge.domain.services.knowledge_space_recycle_service import KnowledgeSpaceRecycleService

            await KnowledgeSpaceRecycleService(self).validate_restore(command.space_id, command.resource_id)
            return
        if command.action == "upload":
            await self.authorize_upload_stage(command.space_id, command.source_parent_id)
            require_upload_type(getattr(command, "file_name", None) or command.resource_name)
            return

        is_folder = command.resource_type == "folder"
        if is_folder:
            record = await self._get_folder_for_action(command.space_id, command.resource_id)
        else:
            record = await self._get_file_for_action(command.resource_id, space_id=command.space_id)
        expected_path = command.action_snapshot.get("recycle_expected_path")
        if expected_path is not None and str(record.file_level_path or "") != expected_path:
            raise SpaceFileChangeConflictError(msg="The file location changed. Confirm the current location and retry.")
        # 3.0's actions are scoped by resource type, so no _folder / _file suffix.
        if command.action == "delete" and is_folder:
            await self._require_folder_delete_permissions(record)
        else:
            await self._require_action(
                "folder" if is_folder else "knowledge_file",
                int(record.id),
                command.action,
            )
        if command.action == "move":
            target_space_id = int(command.target_space_id)
            if command.target_parent_id is not None:
                await self._get_folder_for_action(target_space_id, command.target_parent_id)
                await self._require_action(
                    "folder",
                    command.target_parent_id,
                    "upload_file",
                )
            else:
                await self._require_action("knowledge_space", target_space_id, "upload_file")

    async def authorize_upload_stage(self, space_id: int, parent_id: int | None = None) -> None:
        """Authorize byte staging against the same destination gate as registration."""
        await self._require_recycle_open_space(space_id, parent_id)
        if parent_id is not None:
            folder = await self._get_folder_for_action(space_id, parent_id)
            await self._require_action("folder", folder.id, "upload_file")
        else:
            await self._require_action("knowledge_space", space_id, "upload_file")

    async def build_file_change_command(
        self,
        *,
        action: str,
        space_id: int,
        resource_id: int | None = None,
        resource_type: str = "file",
        upload_id: str | None = None,
        parent_id: int | None = None,
        relative_path: str | None = None,
        name: str | None = None,
        target_space_id: int | None = None,
        target_folder_id: int | None = None,
        open_api_upload: bool = False,
        **_ignored,
    ):
        """Build the immutable F046 command without accepting storage metadata."""
        from bisheng.knowledge.domain.models.knowledge_space_file_change_request import (
            KnowledgeSpaceFileChangeResourceType,
        )
        from bisheng.knowledge.domain.repositories.knowledge_space_upload_stage_repository import (
            KnowledgeSpaceUploadStageRepository,
        )
        from bisheng.knowledge.domain.services.knowledge_space_file_change_service import (
            FileChangeRequestCommand,
        )

        tenant_id = get_current_tenant_id()
        if tenant_id is None:
            raise RuntimeError("tenant context is required for file change command")
        internal_type = (
            KnowledgeSpaceFileChangeResourceType.FOLDER
            if resource_type == "folder"
            else KnowledgeSpaceFileChangeResourceType.KNOWLEDGE_FILE
        )
        resource = None
        stage = None
        source_space_name = ""
        source_display_path = None
        target_display_path = None
        async with get_async_db_session() as session:
            from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
                KnowledgeSpaceMutationRepository,
            )

            mutation_repository = KnowledgeSpaceMutationRepository(session)
            source_space = await mutation_repository.get_space(
                tenant_id=int(tenant_id),
                space_id=int(space_id),
            )
            if source_space is not None:
                source_space_name = str(source_space.name or "")

            if action == "upload" and upload_id:
                stage = await KnowledgeSpaceUploadStageRepository(session).get_by_upload_id(
                    tenant_id=int(tenant_id),
                    upload_id=upload_id,
                )
                internal_type = KnowledgeSpaceFileChangeResourceType.STAGED_UPLOAD
            elif resource_id is not None:
                resource = await mutation_repository.get_formal_file(
                    tenant_id=int(tenant_id),
                    space_id=int(space_id),
                    file_id=int(resource_id),
                )

            source_folder_ids = [
                int(part) for part in str(getattr(resource, "file_level_path", "") or "").split("/") if part
            ]
            if resource is None and parent_id is not None:
                source_parent = await mutation_repository.get_folder(
                    tenant_id=int(tenant_id),
                    space_id=int(space_id),
                    folder_id=int(parent_id),
                )
                if source_parent is not None:
                    source_folder_ids = [
                        *[int(part) for part in str(source_parent.file_level_path or "").split("/") if part],
                        int(source_parent.id),
                    ]
            source_display_path = await mutation_repository.resolve_folder_display_path(
                tenant_id=int(tenant_id),
                space_id=int(space_id),
                folder_ids=source_folder_ids,
            )

            if action == "move" and target_space_id is not None:
                if target_folder_id is None:
                    target_display_path = "/"
                else:
                    target_parent = await mutation_repository.get_folder(
                        tenant_id=int(tenant_id),
                        space_id=int(target_space_id),
                        folder_id=int(target_folder_id),
                    )
                    if target_parent is not None:
                        target_folder_ids = [
                            *[int(part) for part in str(target_parent.file_level_path or "").split("/") if part],
                            int(target_parent.id),
                        ]
                        target_display_path = await mutation_repository.resolve_folder_display_path(
                            tenant_id=int(tenant_id),
                            space_id=int(target_space_id),
                            folder_ids=target_folder_ids,
                        )

        old_name = str(getattr(resource, "file_name", "") or "")
        resource_name = old_name or str(getattr(stage, "file_name", "") or name or upload_id or resource_id or "")
        snapshot = {
            "space_name": source_space_name,
            "old_name": old_name or None,
            "new_name": name,
            "source_path": getattr(resource, "file_level_path", None),
            "source_display_path": source_display_path,
            "source_level": getattr(resource, "level", None),
            "target_display_path": target_display_path,
            "relative_path": relative_path,
        }
        if action == "upload" and open_api_upload:
            snapshot[OPEN_API_UPLOAD_KEY] = True
        return FileChangeRequestCommand(
            action=action,
            space_id=int(space_id),
            applicant_user_id=int(self.login_user.user_id),
            applicant_user_name=str(self.login_user.user_name or ""),
            resource_type=internal_type,
            resource_name=resource_name,
            resource_id=int(resource_id) if resource_id is not None else None,
            upload_id=upload_id,
            source_parent_id=parent_id,
            target_space_id=target_space_id,
            target_parent_id=target_folder_id,
            action_snapshot={key: value for key, value in snapshot.items() if value is not None},
            login_user=self.login_user,
            ip_address=get_request_ip(self.request),
        )

    async def build_file_change_commands(
        self,
        *,
        action: str,
        space_id: int,
        items: list[dict],
        **kwargs,
    ) -> list:
        commands = []
        for item in items:
            commands.append(
                await self.build_file_change_command(
                    action=action,
                    space_id=space_id,
                    resource_id=item.get("id"),
                    resource_type=str(item.get("type") or "file"),
                    upload_id=item.get("upload_id"),
                    relative_path=item.get("relative_path"),
                    name=item.get("name"),
                    **kwargs,
                )
            )
        return commands

    async def cleanup_failed_file_change_upload(
        self,
        *,
        tenant_id: int,
        space_id: int,
        request_id: int,
        executed_resource_id: int,
    ) -> None:
        """Idempotently remove one unpublished failed F046 upload.

        This owner operation does not re-check the applicant's current delete
        permission. The resource never became visible, while the request,
        tenant, space and formal resource binding are all verified here.
        """

        current_tenant_id = get_current_tenant_id()
        if current_tenant_id is None or int(current_tenant_id) != int(tenant_id):
            raise RuntimeError("tenant context does not match failed upload cleanup")

        from bisheng.knowledge.domain.models.knowledge_space_file_change_request import (
            KnowledgeSpaceFileChangeAction,
        )
        from bisheng.knowledge.domain.repositories.knowledge_space_file_change_request_repository import (
            KnowledgeSpaceFileChangeRequestRepository,
        )
        from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
            KnowledgeSpaceMutationRepository,
        )

        file_ids = [int(executed_resource_id)]
        async with get_async_db_session() as session:
            async with session.begin():
                request = await KnowledgeSpaceFileChangeRequestRepository(session).get_by_id(
                    tenant_id=int(tenant_id),
                    request_id=int(request_id),
                    for_update=True,
                )
                if (
                    request is None
                    or request.action != KnowledgeSpaceFileChangeAction.UPLOAD
                    or int(request.space_id) != int(space_id)
                    or int(request.executed_resource_id or 0) != int(executed_resource_id)
                ):
                    raise SpaceFileChangeInvalidStateError()

                repository = KnowledgeSpaceMutationRepository(session)
                file_record = await repository.get_formal_file(
                    tenant_id=int(tenant_id),
                    space_id=int(space_id),
                    file_id=int(executed_resource_id),
                    for_update=True,
                )
                if file_record is not None:
                    if int(file_record.status) == KnowledgeFileStatus.SUCCESS.value:
                        raise SpaceFileChangeInvalidStateError()
                    manifest = await repository.build_delete_manifest(
                        tenant_id=int(tenant_id),
                        space_id=int(space_id),
                        resource_id=int(executed_resource_id),
                        resource_type="knowledge_file",
                        source_name=str(file_record.file_name),
                        source_path=str(file_record.file_level_path or ""),
                        source_level=int(file_record.level or 0),
                    )
                    file_ids = [int(file_id) for file_id in manifest.get("file_ids", file_ids)]
                    await repository.apply_delete_cutover(
                        tenant_id=int(tenant_id),
                        manifest=manifest,
                    )

        from bisheng.worker.knowledge.file_worker import delete_knowledge_file_celery

        delete_knowledge_file_celery.apply_async(
            kwargs={
                "file_ids": file_ids,
                "knowledge_id": int(space_id),
                "clear_minio": True,
            },
            headers={"tenant_id": int(tenant_id)},
        )
        await self._cleanup_resource_tuples([("knowledge_file", int(file_id)) for file_id in file_ids])

    async def execute_direct_file_change(self, command, *, stage_service):
        """Run the existing authoritative mutation body for no-review decisions."""
        from bisheng.knowledge.domain.services.knowledge_space_recycle_approval import (
            RESTORE_EXECUTION_MODE,
            recycle_mode,
        )

        mode = recycle_mode(command.action_snapshot)
        if mode is not None:
            from bisheng.knowledge.domain.services.knowledge_space_recycle_service import KnowledgeSpaceRecycleService

            recycle = KnowledgeSpaceRecycleService(
                self,
                operation_source=command.action_snapshot.get("recycle_source"),
                audit_identity=command.action_snapshot.get("recycle_audit_identity"),
            )
            if mode == RESTORE_EXECUTION_MODE:
                result = await recycle.restore(command.space_id, [command.resource_id])
            else:
                result = await recycle.trash(
                    command.space_id,
                    [command.resource_id],
                    expected_path=command.action_snapshot.get("recycle_expected_path"),
                )
            return result["items"][0]
        if command.action == "rename":
            if command.resource_type == "folder":
                return await self.rename_folder(command.resource_id, command.action_snapshot["new_name"])
            return await self.rename_file(command.resource_id, command.action_snapshot["new_name"])
        if command.action == "move":
            result = await self.move_items(
                command.space_id,
                [{"id": command.resource_id, "type": "folder" if command.resource_type == "folder" else "file"}],
                target_space_id=command.target_space_id,
                target_folder_id=command.target_parent_id,
                skip_invalid=True,
            )
            if not result["moved"]:
                raise ValueError(str(result["invalid"][0].get("reason") or "move is invalid"))
            return result["moved"][0]
        if command.action == "delete":
            if command.resource_type == "folder":
                await self.delete_folder(
                    command.space_id,
                    command.resource_id,
                    operation_id=command.folder_operation_id,
                    source_snapshot=command.action_snapshot,
                )
            else:
                await self.delete_file(command.resource_id)
            return None
        if command.action != "upload":
            raise ValueError(f"unsupported direct file change action: {command.action}")

        tenant_id = get_current_tenant_id()
        async with get_async_db_session() as session:
            from bisheng.knowledge.domain.repositories.knowledge_space_upload_stage_repository import (
                KnowledgeSpaceUploadStageRepository,
            )

            stage = await KnowledgeSpaceUploadStageRepository(session).get_by_upload_id(
                tenant_id=int(tenant_id),
                upload_id=str(command.upload_id),
            )
        if (
            stage is None
            or int(stage.space_id) != int(command.space_id)
            or int(stage.uploader_user_id) != int(command.applicant_user_id)
        ):
            raise SpaceFileChangeRequestNotFoundError()
        from bisheng.knowledge.domain.models.knowledge_space_upload_stage import (
            KnowledgeSpaceUploadStageState,
        )
        from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
            KnowledgeSpaceMutationRepository,
        )

        if stage.state in {
            KnowledgeSpaceUploadStageState.ATTACHED,
            KnowledgeSpaceUploadStageState.CONSUMED,
        }:
            async with get_async_db_session() as session:
                existing_file = await KnowledgeSpaceMutationRepository(session).find_duplicate_file(
                    tenant_id=int(tenant_id),
                    space_id=int(command.space_id),
                    file_name=str(stage.file_name),
                    content_hash=str(stage.content_hash),
                )
            if existing_file is not None and existing_file.md5 == stage.content_hash:
                if stage.state == KnowledgeSpaceUploadStageState.ATTACHED:
                    await stage_service.consume(str(command.upload_id))
                return existing_file
            if stage.state == KnowledgeSpaceUploadStageState.CONSUMED:
                raise RuntimeError("consumed direct upload stage has no formal file")
        stage = await stage_service.attach(str(command.upload_id))
        upload_file_name = await KnowledgeService.save_upload_file_original_name(stage.file_name)
        temporary_object = upload_file_name
        await stage_service.storage.copy_object(
            source_bucket=stage_service.storage.bucket,
            source_object=stage.object_name,
            dest_bucket=stage_service.storage.tmp_bucket,
            dest_object=temporary_object,
        )
        source_url = await stage_service.storage.get_share_link(
            temporary_object,
            bucket=stage_service.storage.tmp_bucket,
            expire_days=1,
        )
        parent_id = command.source_parent_id
        relative_parts = [
            part
            for part in str(command.action_snapshot.get("relative_path") or "").replace("\\", "/").split("/")
            if part and part not in {".", ".."}
        ]
        child_path = ""
        if parent_id is not None:
            parent = await self._get_folder_for_action(command.space_id, parent_id)
            child_path = f"{parent.file_level_path or ''}/{int(parent.id)}"
        for folder_name in relative_parts[:-1]:
            async with get_async_db_session() as session:
                folder = await KnowledgeSpaceMutationRepository(session).get_folder_by_name_and_path(
                    tenant_id=int(tenant_id),
                    space_id=int(command.space_id),
                    folder_name=folder_name,
                    file_level_path=child_path,
                )
            if folder is None:
                folder = await self.add_folder(command.space_id, folder_name, parent_id)
            parent_id = int(folder.id)
            child_path = f"{folder.file_level_path or ''}/{int(folder.id)}"
        try:
            resources = await self.add_file(
                command.space_id,
                [source_url],
                parent_id=parent_id,
                open_api_upload=command.action_snapshot.get(OPEN_API_UPLOAD_KEY) is True,
            )
        finally:
            try:
                await stage_service.storage.remove_object(stage_service.storage.tmp_bucket, temporary_object)
            except Exception:
                # Temporary bridge cleanup is best effort; the authoritative stage/formal rows remain recoverable.
                logger.exception("failed to remove direct-upload compatibility object {}", temporary_object)
        await stage_service.consume(str(command.upload_id))
        return resources[0] if resources else None

    async def resolve_file_change_footprints(self, command):
        """Delegate authoritative expansion to the session-bound owner repository."""
        from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
            KnowledgeSpaceMutationRepository,
        )

        tenant_id = get_current_tenant_id()
        if tenant_id is None:
            raise RuntimeError("tenant context is required for file change footprint")
        async with get_async_db_session() as session:
            return await KnowledgeSpaceMutationRepository(session).resolve_file_change_footprints(
                tenant_id=int(tenant_id),
                command=command,
            )

    @classmethod
    async def add_file_in_uow(
        cls,
        *,
        session,
        request,
        stage,
        applicant_user_name: str | None = None,
        mutation_repository=None,
    ):
        """Create a staged upload's formal file graph in the caller transaction.

        This is the session-bound counterpart of ``add_file``. It deliberately
        performs no MinIO/OpenFGA/telemetry/worker action and never commits. The
        caller can therefore persist the F046 request link and durable steps in
        the same transaction before any formal row becomes visible.
        """
        from bisheng.knowledge.domain.models.knowledge_space_file_change_request import (
            KnowledgeSpaceFileChangeAction,
        )
        from bisheng.knowledge.domain.models.knowledge_space_upload_stage import (
            KnowledgeSpaceUploadStageState,
        )
        from bisheng.knowledge.domain.repositories import knowledge_space_recycle_repository as recycle
        from bisheng.knowledge.domain.repositories.knowledge_space_mutation_repository import (
            FormalUploadBundle,
            KnowledgeSpaceMutationRepository,
        )

        if not session.in_transaction():
            raise RuntimeError("add_file_in_uow requires an active caller transaction")
        if request.action != KnowledgeSpaceFileChangeAction.UPLOAD:
            raise ValueError("add_file_in_uow only accepts upload requests")
        if request.upload_stage_id is None or int(request.upload_stage_id) != int(stage.id):
            raise ValueError("upload request is not bound to the supplied stage")
        if request.tenant_id is None or int(request.tenant_id) != int(stage.tenant_id):
            raise ValueError("upload request and stage tenant do not match")
        if int(request.space_id) != int(stage.space_id):
            raise ValueError("upload request and stage space do not match")
        if int(request.applicant_user_id) != int(stage.uploader_user_id):
            raise ValueError("upload request and stage uploader do not match")
        if (
            request.file_name != stage.file_name
            or int(request.file_size or -1) != int(stage.file_size)
            or request.content_hash != stage.content_hash
        ):
            raise ValueError("upload stage metadata changed after approval submission")
        if stage.state not in {
            KnowledgeSpaceUploadStageState.ATTACHED,
            KnowledgeSpaceUploadStageState.CONSUMED,
        }:
            raise ValueError(f"upload stage cannot become formal from state={stage.state}")

        # Approval can outlive a capability change. Recheck before the first
        # formal row or relative directory is created in the transaction.
        require_upload_type(stage.file_name)

        repository = mutation_repository or KnowledgeSpaceMutationRepository(session)
        duplicate = await repository.find_duplicate_file(
            tenant_id=int(request.tenant_id),
            space_id=int(request.space_id),
            file_name=str(stage.file_name),
            content_hash=str(stage.content_hash),
        )
        if duplicate is not None:
            if duplicate.md5 == stage.content_hash:
                raise SpaceFileDuplicateError()
            raise SpaceFileNameDuplicateError()

        display_user_name = applicant_user_name or str(request.applicant_user_id)
        level = 0
        file_level_path = ""
        if request.source_parent_id is not None:
            parent = await repository.get_folder(
                tenant_id=int(request.tenant_id),
                space_id=int(request.space_id),
                folder_id=int(request.source_parent_id),
                for_update=True,
            )
            if parent is None or await recycle.folder_is_unavailable(
                session,
                int(request.tenant_id),
                int(request.space_id),
                int(parent.id),
                listing=False,
            ):
                raise SpaceFolderNotFoundError()
            level = int(parent.level or 0) + 1
            file_level_path = f"{parent.file_level_path or ''}/{int(parent.id)}"

        # Folder uploads persist their relative directories only after approval.
        # Replaying the same request reuses any directory already created at the
        # same parent path; the request row lock serializes concurrent attempts.
        relative_path = str((request.action_snapshot or {}).get("relative_path") or "")
        relative_parts = [
            part for part in relative_path.replace("\\", "/").split("/") if part and part not in {".", ".."}
        ]
        relative_folders = relative_parts[:-1] if relative_parts else []
        created_folders: list[KnowledgeFile] = []
        for folder_name in relative_folders:
            folder = await repository.get_folder_by_name_and_path(
                tenant_id=int(request.tenant_id),
                space_id=int(request.space_id),
                folder_name=folder_name,
                file_level_path=file_level_path,
            )
            if folder is None:
                if level > MAX_FOLDER_LEVEL:
                    raise SpaceFolderDepthError()
                folder = KnowledgeFile(
                    tenant_id=int(request.tenant_id),
                    knowledge_id=int(request.space_id),
                    user_id=int(request.applicant_user_id),
                    user_name=display_user_name,
                    updater_id=int(request.applicant_user_id),
                    updater_name=display_user_name,
                    file_name=folder_name,
                    file_type=FileType.DIR.value,
                    file_source=FileSource.SPACE_UPLOAD.value,
                    level=level,
                    file_level_path=file_level_path,
                    status=KnowledgeFileStatus.SUCCESS.value,
                )
                await repository.add_folder(folder)
                created_folders.append(folder)
            elif await recycle.folder_is_unavailable(
                session,
                int(request.tenant_id),
                int(request.space_id),
                int(folder.id),
                listing=False,
            ):
                raise SpaceFolderNotFoundError()
            level = int(folder.level or 0) + 1
            file_level_path = f"{folder.file_level_path or ''}/{int(folder.id)}"

        split_rule = FileProcessBase(knowledge_id=int(request.space_id)).model_dump()
        if (request.action_snapshot or {}).get(OPEN_API_UPLOAD_KEY) is True:
            split_rule[OPEN_API_UPLOAD_KEY] = True
        db_file = KnowledgeFile(
            tenant_id=int(request.tenant_id),
            knowledge_id=int(request.space_id),
            file_name=str(stage.file_name),
            file_size=int(stage.file_size),
            md5=str(stage.content_hash),
            split_rule=json.dumps(split_rule, ensure_ascii=False),
            user_id=int(request.applicant_user_id),
            user_name=display_user_name,
            updater_id=int(request.applicant_user_id),
            updater_name=display_user_name,
            level=level,
            file_level_path=file_level_path,
            file_source=cls._resolve_upload_file_source(
                str(stage.file_name),
                FileSource.SPACE_UPLOAD.value,
            ),
            status=KnowledgeFileStatus.WAITING.value,
            object_name=str(stage.object_name),
        )
        bundle = await repository.add_formal_upload_bundle(
            file=db_file,
            document=KnowledgeDocument(
                knowledge_id=int(request.space_id),
                file_level_path=file_level_path,
                level=level,
            ),
            version=KnowledgeDocumentVersion(
                document_id=0,
                knowledge_file_id=0,
                version_no=1,
                is_primary=True,
            ),
        )
        stage.state = KnowledgeSpaceUploadStageState.CONSUMED
        from bisheng.knowledge.domain.repositories.knowledge_space_upload_stage_repository import (
            KnowledgeSpaceUploadStageRepository,
        )

        await KnowledgeSpaceUploadStageRepository(session).save(stage)
        return FormalUploadBundle(
            file=bundle.file,
            document=bundle.document,
            version=bundle.version,
            created_folders=tuple(created_folders),
        )

    @staticmethod
    def _should_preserve_private_space_tuple(
        creator_user_id: int,
        resource_type: str,
        tuple_item: dict,
    ) -> bool:
        relation = tuple_item.get("relation")
        tuple_user = tuple_item.get("user")
        if resource_type == "knowledge_space":
            return relation == "owner" and tuple_user == f"user:{creator_user_id}"
        if resource_type in {"folder", "knowledge_file"}:
            return relation == "parent"
        return False

    async def _withdraw_pending_invites_for_private(self, space_id: int) -> None:
        """Withdraw still-pending F045 share invitations when a space goes PRIVATE.

        Only ``AWAITING_APPROVAL`` invites still own a PENDING approval instance
        that can be withdrawn; ``QUEUED``/``APPLYING``/``FAILED`` rows mean the
        invitee already decided, and those are handled by the accept-side PRIVATE
        guard in ``ResourceAuthorizationService._validate_confirmed_grant_command``.

        Withdrawal is performed on behalf of each invite's applicant (the
        inviter) — the only operator ``withdraw_instance`` accepts — and is
        best-effort: a concurrent acceptance may terminalise the instance first,
        raising here, in which case the accept-side guard blocks the grant.
        """
        from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService
        from bisheng.permission.domain.models.resource_user_invite_request import (
            ResourceUserInviteExecutionState,
        )
        from bisheng.permission.domain.services.resource_user_invite_application_service import (
            build_runtime_resource_user_invite_application_service,
        )

        tenant_id = self.login_user.tenant_id
        try:
            invite_service = build_runtime_resource_user_invite_application_service()
            pending = await invite_service.list_pending_invites(
                tenant_id=tenant_id,
                resource_type="knowledge_space",
                resource_id=str(space_id),
            )
        except Exception as error:  # pragma: no cover - defensive
            logger.warning(
                "failed to list pending invites while making space {} private: {}",
                space_id,
                error,
            )
            return

        for invite in pending:
            if invite.execution_state != ResourceUserInviteExecutionState.AWAITING_APPROVAL:
                continue
            approval_instance_id = getattr(invite, "approval_instance_id", None)
            if approval_instance_id is None:
                continue
            try:
                await ApprovalCenterService.withdraw_instance(
                    instance_id=int(approval_instance_id),
                    operator_user_id=int(invite.inviter_user_id),
                    reason="知识空间已转为私密, 邀请自动撤回",
                )
            except Exception as error:
                # A concurrent accept (or an already-terminal instance) raises
                # here; the accept-side PRIVATE guard is the backstop for it.
                logger.warning(
                    "failed to withdraw pending invite instance {} for space {}: {}",
                    approval_instance_id,
                    space_id,
                    error,
                )

    # ──────────────────────────── Listings ────────────────────────────────────


def _f066_data_scope_narrowed() -> bool:
    """F066: a narrowed open-platform token must not take super-admin reads.

    Off the open-platform surface there is no contextual actor and this stays
    False, so the v1 console behaviour is untouched.
    """

    from bisheng.permission.application.data_scope import DATA_SCOPE_ALL
    from bisheng.permission.application.identity import get_current_permission_actor

    actor = get_current_permission_actor()
    return actor is not None and actor.data_scope != DATA_SCOPE_ALL
