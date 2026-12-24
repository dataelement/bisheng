import asyncio
import json
import logging
import re
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import sha256
from time import perf_counter
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from fastapi import Request
from loguru import logger
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from bisheng.api.v1.schemas import FileProcessBase, KnowledgeFileOne
from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateDecision, ApprovalGateRequest
from bisheng.approval.domain.services.approval_gate import ApprovalGate
from bisheng.approval.domain.services.approval_registry import ApprovalRegistry
from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
    KnowledgeSpaceSubscribeScenarioHandler,
)
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode import BaseErrorCode
from bisheng.common.errcode.admin_scope import AdminScopeTenantRequiredError
from bisheng.common.errcode.knowledge import (
    KnowledgeNoEmbeddingError,
    KnowledgeOperationPlanChangedError,
    KnowledgeSpaceTagLibraryInvalidError,
)
from bisheng.common.errcode.knowledge_space import (
    DepartmentKnowledgeSpacePrivateError,
    KnowledgeSpaceInvalidCursorError,
    SpaceCreationRequestConflictError,
    SpaceFileDuplicateError,
    SpaceFileExtensionError,
    SpaceFileNameDuplicateError,
    SpaceFileNotFoundError,
    SpaceFileSizeLimitError,
    SpaceFolderDepthError,
    SpaceFolderDuplicateError,
    SpaceFolderNotFoundError,
    SpaceFolderUploadCountExceededError,
    SpaceLimitError,
    SpaceNotFoundError,
    SpacePermissionDeniedError,
    SpaceSubscribeLimitError,
    SpaceSubscribePrivateError,
    SpaceTagExistsError,
    SpaceTenantMismatchError,
)
from bisheng.common.errcode.permission import PermissionDeniedError, PermissionEnumerationIncompleteError
from bisheng.common.models.space_channel_member import (
    MembershipStatusEnum,
    SpaceChannelMember,
    SpaceChannelMemberDao,
    UserRoleEnum,
)
from bisheng.common.services.config_service import ConfigService
from bisheng.common.services.metric_log import emit_metric
from bisheng.core.context.tenant import (
    get_admin_scope_tenant_id,
    get_current_tenant_id,
    get_is_management_api,
    is_tenant_filter_bypassed,
    management_tenant_scope,
    strict_tenant_filter,
    tenant_execution_scope,
)
from bisheng.core.database import get_async_db_session
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
from bisheng.database.models.department import DepartmentDao, UserDepartmentDao
from bisheng.database.models.group_resource import ResourceTypeEnum
from bisheng.database.models.tag import Tag, TagBusinessTypeEnum, TagDao
from bisheng.database.models.user_group import UserGroupDao
from bisheng.knowledge.application.model_reference import KnowledgeModelReferenceApplication
from bisheng.knowledge.domain.knowledge_rag import KnowledgeRag
from bisheng.knowledge.domain.models.department_knowledge_space import (
    DepartmentKnowledgeSpaceDao,
)
from bisheng.knowledge.domain.models.knowledge import (
    AuthTypeEnum,
    Knowledge,
    KnowledgeDao,
    KnowledgeRead,
    KnowledgeState,
    KnowledgeTypeEnum,
    assert_copy_ready,
)
from bisheng.knowledge.domain.models.knowledge_document_version import (
    KnowledgeDocumentVersion,
)
from bisheng.knowledge.domain.models.knowledge_file import (
    FileSource,
    FileType,
    KnowledgeFile,
    KnowledgeFileDao,
    KnowledgeFileStatus,
)
from bisheng.knowledge.domain.models.knowledge_space_file import SpaceFileDao, space_child_cursor_key
from bisheng.knowledge.domain.models.knowledge_space_tag_library import (
    KnowledgeSpaceTagLibraryDao,
)
from bisheng.knowledge.domain.models.knowledge_space_user_pin import KnowledgeSpaceUserPinDao
from bisheng.knowledge.domain.repositories.knowledge_space_listing_repository import KnowledgeSpaceListingRepository
from bisheng.knowledge.domain.repositories.knowledge_space_tag_repository import KnowledgeSpaceTagRepository
from bisheng.knowledge.domain.schemas.direct_delete_scope import DeleteSelection
from bisheng.knowledge.domain.schemas.knowledge_space_schema import (
    FolderUploadItem,
    InitialPermissionApplyResult,
    InitialPermissionsRequest,
    KnowledgeSpaceAdminListItemResp,
    KnowledgeSpaceCreateResp,
    KnowledgeSpaceFileResponse,
    KnowledgeSpaceInfoResp,
    KnowledgeSpaceListItemResp,
    SpaceSubscriptionStatusEnum,
)
from bisheng.knowledge.domain.schemas.processing_settings import (
    LegacyProcessingOverrides,
    ProcessingDefaults,
    ProcessingOverrides,
)
from bisheng.knowledge.domain.schemas.upload_preview import PreparedUpload
from bisheng.knowledge.domain.services.knowledge_audit_telemetry_service import (
    KnowledgeAuditTelemetryService,
)
from bisheng.knowledge.domain.services.knowledge_creation_policy import (
    KnowledgeCreationContext,
    KnowledgeCreationPolicy,
)
from bisheng.knowledge.domain.services.knowledge_permission_service import (
    KnowledgeContainerPermissionRecord,
    KnowledgeFilePermissionRecord,
)
from bisheng.knowledge.domain.services.knowledge_processing_guard import require_space_processing_idle
from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
from bisheng.knowledge.domain.services.knowledge_space_chat_history_retention_service import (
    build_knowledge_chat_flows,
    dispatch_knowledge_chat_rehome,
)
from bisheng.knowledge.domain.services.knowledge_space_tag_library_service import (
    KnowledgeSpaceTagLibraryService,
)
from bisheng.knowledge.domain.services.knowledge_utils import KnowledgeUtils
from bisheng.knowledge.domain.services.web_link_import_service import (
    KnowledgeWebLinkImportService,
    is_web_link_non_dedup_markdown,
)
from bisheng.knowledge.domain.upload_policy import validate_knowledge_upload_file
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
from bisheng.permission.application.request_boundary import request_business_target
from bisheng.permission.domain.services.permission_action_service import PermissionActor
from bisheng.resource_reference.application.source_sync import notify_reference_sync
from bisheng.role.domain.services.quota_service import QuotaResourceType, QuotaService
from bisheng.user.application.avatar import read_visible_user_avatar_urls
from bisheng.user.domain.models.user import UserDao
from bisheng.utils import generate_knowledge_index_name, get_request_ip
from bisheng.workstation.domain.services.workstation_service import WorkStationService

if TYPE_CHECKING:
    from bisheng.common.schemas.api import PageData, PageInfiniteCursorData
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
_CHILD_CURSOR_VALUE_TYPES = {
    "file_name": str,
    "file_size": (int, type(None)),
    "create_time": str,
}
_JOINED_VISIBLE_MAX_RESULTS = 5_000
_JOINED_DB_ID_BATCH_SIZE = 500
_MANAGED_VISIBLE_MAX_RESULTS = 5_000
_MANAGED_PERMISSION_BATCH_SIZE = 100
_SEARCH_PROBE_MIN_JOINED = 50
_SEARCH_PROBE_TIMEOUT_SECONDS = 0.05
# F040: keyword-search batch-scan window. A batch shrunk by ReBAC visibility
# filtering is refilled from the next OFFSET window, so this only bounds per-round
# DB fetch + visibility evaluation, not the page size.
_SEARCH_SCAN_BATCH_SIZE = 100
_AUDIO_FILE_EXTENSIONS = {"mp3", "wav", "m4a", "aac", "flac", "ogg"}
_VIDEO_FILE_EXTENSIONS = {"mp4", "mov", "avi", "mkv", "webm"}


@dataclass(slots=True)
class _UploadDispatchBatch:
    files: list[tuple[KnowledgeFile, str | None]] = field(default_factory=list)
    folder_paths: list[str] = field(default_factory=list)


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
        upload_application_factory=None,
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
        self.upload_application_factory = upload_application_factory
        self._upload_accounting_user = None
        self._upload_execution_guard = None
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
        """Current visibility wins; revoked access must not retain a stale joined state."""
        if has_visible:
            return SpaceSubscriptionStatusEnum.SUBSCRIBED
        if subscription_status == SpaceSubscriptionStatusEnum.SUBSCRIBED:
            return SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED
        return subscription_status

    async def _exclude_failed_subscriptions(self, statuses: dict[int, SpaceSubscriptionStatusEnum]) -> None:
        """A failed execution has no pending approval; keep its recovery in approval."""
        from bisheng.approval.application.request_state import get_failed_request_keys

        pending_ids = [
            space_id for space_id, status in statuses.items() if status == SpaceSubscriptionStatusEnum.PENDING
        ]
        if not pending_ids:
            return
        keys = {f"space:{space_id}:user:{self.login_user.user_id}": space_id for space_id in pending_ids}
        failed = await get_failed_request_keys(
            tenant_id=self.login_user.tenant_id,
            scenario_code="knowledge_space_subscribe_request",
            applicant_user_id=self.login_user.user_id,
            business_keys=list(keys),
        )
        for key in failed:
            statuses[keys[key]] = SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED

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

    @staticmethod
    async def _space_creator_avatars(
        spaces: Iterable[Knowledge | KnowledgeRead | KnowledgeSpaceListItemResp],
    ) -> dict[tuple[int, int], str]:
        return await read_visible_user_avatar_urls(
            (space.tenant_id, space.user_id)
            for space in spaces
            if space.tenant_id is not None and space.user_id is not None
        )

    async def add_child_folder_flags(self, items: list[dict], *, space_id: int | None = None) -> None:
        """Mark Web roots by space ID, or folders within one space by exact child path."""
        if space_id is None:
            nodes = [(item["id"], item) for item in items]
        else:
            nodes = [
                (f"{item['file_level_path'] or ''}/{item['id']}", item)
                for item in items
                if item["file_type"] == FileType.DIR.value
            ]
        if not nodes:
            return

        found = set()
        limit = _CHILD_PERMISSION_SCAN_BATCH_SIZE
        for offset in range(0, len(nodes), limit):
            pending = {key for key, _ in nodes[offset : offset + limit]} - found
            after_id = 0
            before_id = None
            probes = 0
            while pending:
                # Keep the first two short reads, probe the tail once, then exhaust the open interval.
                # One lookahead row avoids an extra query at exact batch boundaries.
                from_tail = probes == 2
                size = limit if probes < 3 else 4 * limit
                candidates = await self.space_listing_repository.alist_direct_folders(
                    space_ids=list(pending) if space_id is None else [space_id],
                    paths=None if space_id is None else list(pending),
                    after_id=after_id,
                    before_id=before_id,
                    from_tail=from_tail,
                    limit=size + 1,
                )
                batch = candidates[:size]
                if not batch:
                    break
                folders = [folder for folder, _ in batch]
                system_scope = self.login_user.is_global_super and not _f066_data_scope_narrowed()
                if not system_scope:
                    folders = await self._filter_visible_child_items(
                        folders,
                        space_id=space_id,
                        context={"verified_space": [space for _, space in batch]},
                        first_visible_folder=len(pending) == 1,
                    )
                for folder in folders:
                    key = folder.knowledge_id if space_id is None else folder.file_level_path
                    found.add(key)
                    pending.discard(key)
                if len(candidates) <= size:
                    break
                probes += 1
                if from_tail:
                    before_id = batch[-1][0].id
                else:
                    after_id = batch[-1][0].id

        for key, item in nodes:
            item["has_child_folders"] = key in found

    async def decorate_web_space_list(self, spaces: Sequence[KnowledgeRead | KnowledgeSpaceListItemResp]) -> list[dict]:
        items = await self.decorate_web_space_list_creators(spaces)
        await self.add_child_folder_flags(items)
        return items

    @classmethod
    async def decorate_web_space_list_creators(
        cls, spaces: Sequence[KnowledgeRead | KnowledgeSpaceListItemResp]
    ) -> list[dict]:
        """Enrich the already-authorized web lists with creator names and avatars."""
        creator_ids = sorted({space.user_id for space in spaces if space.user_id is not None})
        if not creator_ids:
            return [{**space.model_dump(), "avatar": None} for space in spaces]

        creators, avatars = await asyncio.gather(
            UserDao.aget_user_by_ids(creator_ids), cls._space_creator_avatars(spaces)
        )
        names = {creator.user_id: creator.user_name for creator in creators or []}
        return [
            {
                **space.model_dump(),
                "user_name": space.user_name or names.get(space.user_id),
                "avatar": avatars.get((space.tenant_id, space.user_id)),
            }
            for space in spaces
        ]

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
            # F071 recovery is best-effort and never changes the committed resource result.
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
        row = await KnowledgeFileDao.query_by_id(object_id)
        if row is None:
            raise SpaceFileNotFoundError()
        record = self._new_file_permission_record(
            row=row,
            resource_type=object_type,
            parent_type=parent_type,
            parent_id=parent_id,
        )
        adapter = await self._resource_adapter(object_type)
        await adapter.authorize_created(
            record=record,
            actor=await self._permission_actor(),
        )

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

    async def require_upload_container(self, space_id: int, parent_id: int | None = None) -> Knowledge:
        """Read upload rules with the same target action as the actual upload."""
        await self._require_action("folder" if parent_id else "knowledge_space", parent_id or space_id, "upload_file")
        space, _ = await self._load_space_listing_scope(space_id, parent_id)
        self._ensure_space_async_task_tenant_consistency(space, "read_upload_settings")
        return space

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
        await self._require_action("knowledge_space", space_id, "visible")
        return space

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
    def _is_joinable_preview_space(space: Knowledge) -> bool:
        """Share previews follow the join policy; release controls square discovery."""
        return space.auth_type in {
            AuthTypeEnum.PUBLIC,
            AuthTypeEnum.APPROVAL,
        }

    async def _require_space_info_permission(self, space_id: int) -> tuple[Knowledge, bool]:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        if await self._check_action(
            "knowledge_space",
            space_id,
            "visible",
        ):
            return space, True
        if self._is_joinable_preview_space(space):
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
        embedding_model_id: int | None = None,
        processing_defaults: ProcessingDefaults | None = None,
        web_creation_context: KnowledgeCreationContext | None = None,
        entry_kind: str = "web",
        initial_metadata_fields: list[dict] | None = None,
    ) -> KnowledgeSpaceCreateResp:
        """Create a new knowledge space, subject to the role-level creation quota."""

        if entry_kind not in {"web", "open_api"}:
            raise PermissionDeniedError()
        advanced = (
            embedding_model_id is not None or processing_defaults is not None or initial_metadata_fields is not None
        )
        if entry_kind == "open_api":
            from bisheng.open_api.domain.context import get_current_open_api_principal

            principal = get_current_open_api_principal()
            if (
                principal is None
                or web_creation_context is not None
                or not principal.has_scope("knowledge:write")
                or principal.tenant_id != get_current_tenant_id()
                or (principal.effective_user_id or principal.resource_owner_user_id) != self.login_user.user_id
            ):
                raise PermissionDeniedError()
        elif advanced and (
            not isinstance(web_creation_context, KnowledgeCreationContext)
            or web_creation_context.user_id != self.login_user.user_id
        ):
            raise PermissionDeniedError()
        if web_creation_context is not None:
            await KnowledgeCreationPolicy.revalidate(web_creation_context)
        if embedding_model_id is not None and (type(embedding_model_id) is not int or embedding_model_id <= 0):
            raise ValueError("embedding_model_id must be a positive integer")
        defaults = (
            ProcessingDefaults.model_validate(processing_defaults.model_dump(mode="json"))
            if processing_defaults is not None
            else None
        )
        if initial_metadata_fields is not None:
            from bisheng.knowledge.domain.schemas.knowledge_schema import MetadataField

            initial_metadata_fields = [
                MetadataField.model_validate(value).model_dump(mode="json") for value in initial_metadata_fields
            ]
        existing = await self._existing_creation(creation_request_id, None)
        selected_model_id = embedding_model_id
        if existing is None:
            if not skip_user_limit:
                await self._assert_space_creation_quota()

            if selected_model_id is None:
                knowledge_llm = await LLMService.aget_knowledge_llm(slots=("embedding_model_id",))
                if not knowledge_llm or not knowledge_llm.embedding_model_id:
                    raise KnowledgeNoEmbeddingError()
                selected_model_id = knowledge_llm.embedding_model_id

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
            embedding_model_id=embedding_model_id,
            processing_defaults=defaults,
        )
        if initial_metadata_fields is not None:
            schema_input = json.dumps(
                initial_metadata_fields, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            )
            payload_hash = sha256(f"{payload_hash}|initial_metadata|{schema_input}".encode()).hexdigest()
        if existing is not None:
            if existing.creation_payload_hash != payload_hash:
                raise SpaceCreationRequestConflictError()
            return await self._complete_knowledge_creation(
                existing,
                creation_request_id=creation_request_id,
                initial_permissions=initial_permissions,
            )
        if selected_model_id is None:
            raise KnowledgeNoEmbeddingError()

        # Library-id needs the freshly minted knowledge.id when we are upserting
        # a private library, so defer the auto-tag fields until after insert.
        db_knowledge = Knowledge(
            name=name,
            description=description,
            icon=icon,
            auth_type=auth_type,
            type=KnowledgeTypeEnum.SPACE.value,
            model=selected_model_id,
            metadata_fields=initial_metadata_fields,
            processing_defaults=defaults.model_dump(mode="json") if defaults is not None else None,
            is_released=is_released,
            auto_tag_enabled=False,
            auto_tag_library_id=None,
            creation_request_id=creation_request_id,
            creation_payload_hash=payload_hash if creation_request_id is not None else None,
        )

        created = True
        try:
            if web_creation_context is not None:
                await KnowledgeCreationPolicy.revalidate(web_creation_context)
            knowledge_space = await self._create_space_with_model(db_knowledge)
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
                tenant_id=knowledge_space.tenant_id,
            )
            if resolved_enabled or resolved_library_id is not None:
                knowledge_space.auto_tag_enabled = resolved_enabled
                knowledge_space.auto_tag_library_id = resolved_library_id
                knowledge_space = await KnowledgeDao.async_update_space(knowledge_space)

        result = await self._complete_knowledge_creation(
            knowledge_space,
            creation_request_id=creation_request_id,
            initial_permissions=initial_permissions,
            project_created=not created,
        )

        if not created:
            return result

        # Audit log for knowledge space creation
        await KnowledgeAuditTelemetryService.audit_create_knowledge_space(
            self.login_user, self.request, knowledge_space
        )

        return result

    async def _create_space_with_model(self, knowledge_space: Knowledge) -> Knowledge:
        """Persist the actual space and creator before notifying reverse hints."""
        knowledge_space.index_name = generate_knowledge_index_name()
        knowledge_space.collection_name = knowledge_space.index_name
        knowledge_space.user_id = self.login_user.user_id
        knowledge_space.tenant_id = KnowledgeModelReferenceApplication.repository._tenant_id()
        async with get_async_db_session() as session:

            async def project_created(actual):
                await KnowledgeModelReferenceApplication.repository.aadd_space_creator(
                    session, actual, user_id=self.login_user.user_id
                )
                await self._project_space_created(actual)

            await KnowledgeModelReferenceApplication.acreate(
                session, knowledge_space, login_user=self.login_user, project_created=project_created
            )
            await session.commit()
            await notify_reference_sync(get_current_tenant_id(), "knowledge", str(knowledge_space.id))
        await asyncio.to_thread(KnowledgeService._init_knowledge_indices_sync, self.login_user.user_id, knowledge_space)
        return knowledge_space

    async def _project_space_created(self, knowledge_space: Knowledge) -> None:
        container_adapter = await self._resource_adapter("knowledge_space")
        actor = await self._permission_actor()
        await container_adapter.authorize_created(
            record=KnowledgeContainerPermissionRecord(
                tenant_id=int(knowledge_space.tenant_id),
                resource_type="knowledge_space",
                resource_id=str(knowledge_space.id),
                status=KnowledgeState.PUBLISHED.name,
                kind=KnowledgeTypeEnum.SPACE.name,
                owner_user_id=int(knowledge_space.user_id),
                permission_version=0,
                context_version=(f"created:knowledge_space:{knowledge_space.id}"),
            ),
            actor=actor,
        )

    async def _complete_knowledge_creation(
        self,
        knowledge_space: Knowledge,
        *,
        creation_request_id: str | None,
        initial_permissions: InitialPermissionsRequest | None,
        project_created: bool = True,
    ) -> KnowledgeSpaceCreateResp:
        container_adapter = await self._resource_adapter("knowledge_space")
        actor = await self._permission_actor()
        if project_created:
            await self._project_space_created(knowledge_space)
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
                mutation = await self.initial_grant_application.apply(
                    actor=actor,
                    target=target,
                    request=request,
                )
                permission_result = InitialPermissionApplyResult(
                    status="succeeded",
                    resource_version=mutation.resource_version,
                    assignee_ids=[
                        str(source.source_id)
                        for grant in mutation.grants
                        for source in grant.sources
                        if source.active and not source.protected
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
            tenant_id=KnowledgeModelReferenceApplication.repository._tenant_id(),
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
        embedding_model_id: int | None = None,
        processing_defaults: ProcessingDefaults | None = None,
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
        # Omitted fields retain the legacy command hash for durable retries.
        if embedding_model_id is not None:
            payload["embedding_model_id"] = embedding_model_id
        if processing_defaults is not None:
            payload["processing_defaults"] = processing_defaults.model_dump(mode="json")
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
        """Check role usage and tenant remaining independently, including prospective reads."""
        from bisheng.common.errcode.tenant_quota import TenantRoleQuotaExceededError

        try:
            await QuotaService.check_quota(
                self.login_user.user_id,
                QuotaResourceType.KNOWLEDGE_SPACE,
                self.login_user.tenant_id,
                login_user=self.login_user,
            )
        except TenantRoleQuotaExceededError as exc:
            raise SpaceLimitError() from exc

    async def _prospective_creation_access(self):
        if self.prospective_grant_application is None:
            raise RuntimeError("F050 Prospective Grant application is not configured")
        await self._assert_space_creation_quota()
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
                creator_avatars = await self._space_creator_avatars([space])
                result.avatar = creator_avatars.get((space.tenant_id, space.user_id))

            with measure_stage("subscription_role"):
                if space.user_id == self.login_user.user_id:
                    result.user_role = UserRoleEnum.CREATOR
                    self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
                else:
                    has_joined_visibility = await self._has_joined_visibility(
                        space_id,
                        has_content_permission=has_content_permission,
                    )
                    subscription_status = SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED
                    member_info = await SpaceChannelMemberDao.async_find_member(
                        space_id=space.id,
                        user_id=self.login_user.user_id,
                    )
                    if member_info:
                        subscription_status = self._resolve_subscription_status(member_info)
                        if member_info.is_active and has_content_permission:
                            result.user_role = member_info.user_role
                    if not has_joined_visibility:
                        statuses = {space_id: subscription_status}
                        await self._exclude_failed_subscriptions(statuses)
                        subscription_status = statuses[space_id]
                    subscription_status = self._resolve_effective_subscription_status(
                        subscription_status,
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
            # The share-link guard only needs the entry's visible decision.
            # Full button permissions are fetched through my-permissions.
            with measure_stage("prepare"):
                result.actions = ["visible"] if has_content_permission else []
            with measure_stage("department"):
                await self._decorate_department_metadata([result])
            with measure_stage("auto_tag"):
                await self._decorate_auto_tag_for_info(result)

            with measure_stage("rebuild"):
                # This query only observes rebuild status. An explicit model
                # change owns operation proof, SQL/R2 and subsequent dispatch.
                result.state = space.state
        except Exception as exc:
            emit_info_metric(status="error", error_type=type(exc).__name__)
            raise

        emit_info_metric(status="success")
        return result

    async def clear_space(self, space_id: int) -> None:
        """Clear through the confirmed lifecycle, preserving the space and model."""
        manifest = await self._deletion_application().aordinary_delete(
            identity=self.login_user, space_id=space_id, operation="knowledge_space_clear"
        )
        self._dispatch_knowledge_chat_rehome(
            source_space_id=space_id,
            resources=[(row["resource_type"], row["resource_id"]) for row in manifest["fga_resources"]],
            reason="clear_space",
        )

    async def delete_space(self, space_id: int) -> None:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await self._require_action("knowledge_space", space_id, "delete")
        original_members = await SpaceChannelMemberDao.async_get_members_by_space(space_id)
        original_member_ids = {member.user_id for member in original_members}
        original_member_ids.update(await self._authorized_space_user_ids(space_id))
        await self._deletion_application().aordinary_delete(
            identity=self.login_user, space_id=space_id, operation="knowledge_space_delete"
        )
        await self._send_space_event_notification(
            action_code=SPACE_DELETED_MESSAGE,
            receiver_user_ids=sorted(original_member_ids),
            space_id=space_id,
            space_name=space.name,
            navigable=False,
        )

        # Audit log and telemetry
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

        if auth_type == AuthTypeEnum.PRIVATE and await DepartmentKnowledgeSpaceDao.aget_by_space_id(space_id):
            raise DepartmentKnowledgeSpacePrivateError()

        old_auth_type = space.auth_type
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
                tenant_id=space.tenant_id,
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
            removed_user_ids.update(await self._authorized_space_user_ids(space_id, ordinary_only=True))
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

    def _is_management_super_actor(self, actor: PermissionActor, tenant_id: int) -> bool:
        """Keep the original identity while using one trusted management tenant."""
        return (
            actor.subject_type == "user"
            and actor.subject_id == self.login_user.user_id
            and actor.current_tenant_id == self.login_user.tenant_id
            and actor.super_admin
            and actor.data_scope == DATA_SCOPE_ALL
            and get_is_management_api()
            and get_admin_scope_tenant_id() == tenant_id == get_current_tenant_id()
        )

    async def list_admin_spaces(
        self,
        *,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
        has_abnormal: bool | None = None,
        space_kind: str | None = None,
        order_by: str = "update_time",
    ) -> "PageData[KnowledgeSpaceAdminListItemResp]":
        """List one trusted management tenant without ordinary visibility filters."""
        from bisheng.common.schemas.api import PageData

        if type(page) is not int or page < 1 or type(page_size) is not int or not 1 <= page_size <= 200:
            raise ValueError("page and page_size must be positive and page_size at most 200")
        tenant_id = get_admin_scope_tenant_id()
        if type(tenant_id) is not int or tenant_id <= 0:
            raise AdminScopeTenantRequiredError()
        actor = await self._permission_actor()
        if (
            tenant_id != get_current_tenant_id()
            or (actor.current_tenant_id != tenant_id and not self._is_management_super_actor(actor, tenant_id))
            or actor.subject_type != "user"
            or actor.data_scope != DATA_SCOPE_ALL
            or not (actor.super_admin or tenant_id in actor.tenant_admin_tenant_ids)
        ):
            raise PermissionDeniedError()
        rows, total = await self.space_listing_repository.alist_admin(
            keyword=keyword,
            page=page,
            page_size=page_size,
            has_abnormal=has_abnormal is True,
            space_kind=space_kind,
            order_by=order_by,
        )
        if any(row.tenant_id != tenant_id or row.type != KnowledgeTypeEnum.SPACE.value for row in rows):
            raise SpaceNotFoundError()
        abnormal = await self.space_listing_repository.aexists_abnormal_files(space_ids=[row.id for row in rows])
        bindings = (
            await DepartmentKnowledgeSpaceDao.aget_by_space_ids([row.id for row in rows])
            if rows and space_kind is None
            else []
        )
        department_ids = {binding.space_id for binding in bindings}
        creator_ids = sorted({row.user_id for row in rows if row.user_id is not None})
        creators = await UserDao.aget_user_by_ids(creator_ids) if creator_ids else []
        creator_names = {user.user_id: user.user_name for user in (creators or [])}
        return PageData[KnowledgeSpaceAdminListItemResp](
            data=[
                KnowledgeSpaceAdminListItemResp.model_validate(row).model_copy(
                    update={
                        "user_name": creator_names.get(row.user_id, ""),
                        "has_abnormal_files": row.id in abnormal,
                        "space_kind": space_kind or ("department" if row.id in department_ids else "normal"),
                    }
                )
                for row in rows
            ],
            total=total,
        )

    async def list_visible_spaces(
        self,
        *,
        keyword: str | None = None,
        page_size: int = 20,
        cursor: str | None = None,
        has_abnormal: bool | None = None,
        name_only: bool = False,
    ) -> "PageInfiniteCursorData[KnowledgeSpaceListItemResp]":
        """Consume at most 1000 SQL candidates, independently of visible density."""
        from bisheng.common.cursor import decode_cursor, encode_cursor
        from bisheng.common.schemas.api import PageInfiniteCursorData

        if type(page_size) is not int or not 1 <= page_size <= 200:
            raise ValueError("page_size must contain 1..200 items")
        tenant_id = get_current_tenant_id()
        actor = await self._permission_actor()
        management_super = self._is_management_super_actor(actor, tenant_id)
        if (
            type(tenant_id) is not int
            or tenant_id <= 0
            or (actor.current_tenant_id != tenant_id and not management_super)
        ):
            raise PermissionDeniedError()
        keyword = keyword.strip() if keyword is not None else None
        has_abnormal = True if has_abnormal is True else None
        context_values = [tenant_id, actor.fga_subject, actor.data_scope, keyword or "", page_size, has_abnormal]
        if name_only:
            context_values.append("name_only")
        context = "knowledge-space-visible|" + sha256(json.dumps(context_values).encode()).hexdigest()
        try:
            decoded = decode_cursor(cursor, expected_key_len=2, expected_context=context)
            after = None
            if decoded is not None:
                timestamp, ident = decoded
                if type(ident) is not int or ident <= 0 or (timestamp is not None and not isinstance(timestamp, str)):
                    raise ValueError("invalid space seek key")
                timestamp = datetime.fromisoformat(timestamp) if timestamp is not None else None
                if timestamp is not None and timestamp.tzinfo is not None:
                    raise ValueError("space seek timestamps use the database's naive time")
                after = (timestamp, ident)
        except (ValueError, TypeError, AttributeError) as exc:
            raise KnowledgeSpaceInvalidCursorError() from exc

        items: list[KnowledgeSpaceListItemResp] = []
        consumed = 0
        last_key = after
        adapter = self.f048_permission_adapter or await self._resource_adapter("knowledge_space")
        name_options = {"name_only": True} if name_only else {}

        async def result(has_more):
            abnormal = await self.space_listing_repository.aexists_abnormal_files(space_ids=[item.id for item in items])
            return PageInfiniteCursorData[KnowledgeSpaceListItemResp](
                data=[item.model_copy(update={"has_abnormal_files": item.id in abnormal}) for item in items],
                page_size=page_size,
                has_more=has_more,
                next_cursor=encode_cursor(last_key, context=context) if has_more else None,
            )

        while consumed < 1000:
            limit = min(100, 1000 - consumed)
            batch = await self.space_listing_repository.alist_candidates(
                keyword=keyword, after=after, limit=limit, has_abnormal=has_abnormal, **name_options
            )
            if not batch:
                return await result(False)
            if any(row.tenant_id != tenant_id or row.type != KnowledgeTypeEnum.SPACE.value for row in batch):
                raise SpaceNotFoundError()
            # The repository released its data connection before permission I/O.
            targets = await adapter.resolve_permission_targets_from_rows(
                rows=batch, resource_type="knowledge_space", actor=actor
            )
            if management_super:
                # The system shortcut accepts only IDs that passed this loaded
                # business/snapshot validation, never the raw SQL candidates.
                actions = await self._batch_actions(
                    "knowledge_space", [target.resource_id for target in targets], ("visible",)
                )
                visible = {("knowledge_space", ident): "visible" in codes for ident, codes in actions.items()}
            else:
                visible = await batch_check_verified_business_visible(actor=actor, targets=targets)
            for row in batch:
                if len(items) == page_size:
                    # This row has not been consumed and must remain on the next page.
                    return await result(True)
                consumed += 1
                last_key = (row.update_time, row.id)
                if visible.get(("knowledge_space", str(row.id)), False):
                    items.append(
                        KnowledgeSpaceListItemResp.model_validate(row).model_copy(update={"actions": ["visible"]})
                    )
            after = last_key
            if len(batch) < limit:
                return await result(False)
            if len(items) == page_size or consumed == 1000:
                # A one-row, unconsumed SQL probe distinguishes EOF. It neither
                # checks permission nor advances the consumption cursor/budget.
                pending = await self.space_listing_repository.alist_candidates(
                    keyword=keyword, after=after, limit=1, has_abnormal=has_abnormal, **name_options
                )
                return await result(bool(pending))
        return await result(False)

    @staticmethod
    async def _complete_visible_space_ids(
        actor: PermissionActor, runtime, *, max_results: int = _MANAGED_VISIBLE_MAX_RESULTS
    ) -> list[int]:
        """Validate complete enumeration before using it as a list candidate set."""
        visible = await runtime.list_visible_objects(actor, resource_type="knowledge_space", max_results=max_results)
        if visible.resource_type != "knowledge_space" or visible.status != "NORMAL":
            raise PermissionEnumerationIncompleteError(msg="Knowledge-space enumeration is incomplete")
        try:
            visible_ids = list(dict.fromkeys(int(value) for value in visible.object_ids))
        except (TypeError, ValueError) as exc:
            raise PermissionEnumerationIncompleteError(
                msg="Knowledge-space enumeration returned an invalid ID", exception=exc
            ) from exc
        if any(str(int(value)) != value or not 0 < int(value) <= 2**63 - 1 for value in visible.object_ids):
            raise PermissionEnumerationIncompleteError(msg="Knowledge-space enumeration returned an invalid ID")
        if len(visible_ids) > max_results:
            raise PermissionEnumerationIncompleteError(msg="Knowledge-space enumeration exceeded capacity")
        return visible_ids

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
                    visible_ids = await self._complete_visible_space_ids(actor, runtime)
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

    @staticmethod
    def _joined_ids(object_ids: tuple[str, ...]) -> list[int]:
        try:
            return [int(resource_id) for resource_id in object_ids]
        except (TypeError, ValueError) as exc:
            raise PermissionEnumerationIncompleteError(
                msg="Knowledge-space visible enumeration returned an invalid resource ID",
                exception=exc,
            ) from exc

    async def decorate_navigation_search(self, result: "PageInfiniteCursorData[KnowledgeSpaceListItemResp]") -> dict:
        """Classify visible hits even when their navigation pages haven't been fetched."""
        payload = result.model_dump()
        if not result.data:
            return payload
        bindings = await DepartmentKnowledgeSpaceDao.aget_by_space_ids([item.id for item in result.data])
        departments = {binding.space_id for binding in bindings}
        pins = await KnowledgeSpaceUserPinDao.list_pinned_space_ids(self.login_user.user_id)
        for item in payload["data"]:
            item["space_kind"] = "department" if item["id"] in departments else "normal"
            item["is_pinned"] = item["id"] in pins
        return payload

    async def visible_department_ids(self, candidates: list[int]) -> list[int]:
        if not candidates:
            return []
        actor = await self._permission_actor()
        expected = request_business_target()
        if actor.super_admin and actor.data_scope == DATA_SCOPE_ALL:
            actions = await self._batch_actions("knowledge_space", candidates, ("visible",))
            return [ident for ident in candidates if "visible" in actions.get(str(ident), ())]
        if expected is not None and expected != actor.current_tenant_id:
            return []
        adapter = self.f048_permission_adapter or await self._resource_adapter("knowledge_space")
        visible = []
        for offset in range(0, len(candidates), 500):
            ids = candidates[offset : offset + 500]
            with strict_tenant_filter():
                rows = await KnowledgeDao.aget_list_by_ids(ids)
            for row in rows:
                assert_copy_ready(row)
            targets = await adapter.resolve_permission_targets_from_rows(
                rows=rows, resource_type="knowledge_space", actor=actor
            )
            actions = await batch_check_verified_business_actions(actor=actor, targets=targets, actions=("visible",))
            visible.extend(ident for ident in ids if "visible" in actions.get(("knowledge_space", str(ident)), ()))
        return visible

    async def search_navigation(
        self,
        *,
        keyword: str,
        category: str = "all",
        order_by: str = "create_time",
        page_size: int = 50,
        cursor: str | None = None,
    ) -> "PageInfiniteCursorData[dict]":
        """Seek matching candidates until one extra visible result or exhaustion."""
        from bisheng.common.cursor import decode_cursor, encode_cursor
        from bisheng.common.schemas.api import PageInfiniteCursorData

        if (
            category not in {"all", "department", "created", "joined"}
            or order_by not in {"create_time", "update_time", "name"}
            or not 1 <= page_size <= 50
        ):
            raise ValueError("invalid search options")
        keyword = keyword.strip().lower()
        if not keyword:
            return PageInfiniteCursorData(data=[], page_size=page_size, has_more=False)
        actor = await self._permission_actor()
        tenant = get_current_tenant_id()
        if type(tenant) is not int or tenant <= 0 or actor.current_tenant_id != tenant:
            raise PermissionDeniedError()
        user_id = self.login_user.user_id
        scope = [tenant, user_id, actor.fga_subject, actor.data_scope, keyword, category, order_by, page_size]
        context = "space-search-v2|" + sha256(json.dumps(scope).encode()).hexdigest()
        start_at = None
        try:
            decoded = decode_cursor(cursor, expected_key_len=3, expected_context=context)
            if decoded is not None:
                rank, value, ident = decoded
                if (
                    type(ident) is not int
                    or ident <= 0
                    or type(rank) is not int
                    or rank not in (0, 1)
                    or (value is not None and not isinstance(value, str))
                ):
                    raise ValueError("invalid search position")
                if value is not None and order_by != "name":
                    value = datetime.fromisoformat(value)
                    if value.tzinfo is not None:
                        raise ValueError("unexpected timezone")
                start_at = (rank, value, ident)
        except (ValueError, TypeError, AttributeError, OverflowError) as exc:
            raise KnowledgeSpaceInvalidCursorError() from exc

        pinned = set(await KnowledgeSpaceUserPinDao.list_pinned_space_ids(user_id))

        def position(row: Knowledge) -> tuple:
            return (int(row.id not in pinned), getattr(row, order_by), row.id)

        items = []
        sources = {}
        next_cursor = None
        joined_ids = None
        can_probe = actor.data_scope == DATA_SCOPE_ALL
        limit = page_size + 1
        while True:
            batch = await self.space_listing_repository.navigation_candidates(
                keyword=keyword,
                category=category,
                order_by=order_by,
                user_id=user_id,
                exclude_creator_id=actor.user_id if actor.subject_type == "user" else None,
                pinned=pinned,
                start_at=start_at,
                limit=limit + 1,
                joined_ids=joined_ids,
            )
            if any(row.tenant_id != tenant or row.type != KnowledgeTypeEnum.SPACE.value for row, _ in batch):
                raise SpaceNotFoundError()
            matches = [(r, source) for r, source in batch[:limit] if keyword in r.name.lower()]
            departments = [r.id for r, source in matches if source == "department"]
            allowed = {r.id for r, source in matches if source == "created"}
            if departments:
                allowed.update(await self.visible_department_ids(departments))
            visible = {}
            joined = [r for r, source in matches if source == "joined"]
            if joined:
                # Personal visible never admits an admin solely by management scope.
                adapter = self.f048_permission_adapter or await self._resource_adapter("knowledge_space")
                targets = await adapter.resolve_permission_targets_from_rows(
                    rows=joined, resource_type="knowledge_space", actor=actor
                )
                visible = await batch_check_verified_business_visible(actor=actor, targets=targets)

            for row, source in matches:
                if source == "joined":
                    key = ("knowledge_space", str(row.id))
                    if key not in visible:
                        # Missing or pending snapshots cannot establish a negative decision.
                        raise PermissionEnumerationIncompleteError(msg="Knowledge-space visibility is incomplete")
                    if not visible[key]:
                        continue
                elif row.id not in allowed:
                    continue
                if len(items) == page_size:
                    # Resume inclusively and recheck this visible row without rescanning a denied gap.
                    next_cursor = encode_cursor(position(row), context=context)
                    break
                item = KnowledgeSpaceListItemResp.model_validate(row)
                item.is_pinned = row.id in pinned
                if source == "created":
                    item.user_role = UserRoleEnum.CREATOR
                    item.subscription_status = SpaceSubscriptionStatusEnum.SUBSCRIBED
                    item.is_followed = True
                items.append(item)
                sources[row.id] = source
            if next_cursor or len(batch) <= limit:
                break
            # Try one complete reverse lookup only for a sparse personal batch (<= 10% visible).
            # This is a candidate filter, never a grant. Recheck every survivor as above.
            if can_probe and len(joined) >= _SEARCH_PROBE_MIN_JOINED and sum(visible.values()) * 10 <= len(joined):
                can_probe = False
                try:
                    async with asyncio.timeout(_SEARCH_PROBE_TIMEOUT_SECONDS):
                        joined_ids = await self._complete_visible_space_ids(
                            actor, await get_f048_runtime(), max_results=_JOINED_VISIBLE_MAX_RESULTS
                        )
                except (PermissionEnumerationIncompleteError, TimeoutError):
                    # An incomplete, oversized or slow enumeration cannot exclude any row.
                    joined_ids = None
            # The unread SQL row stays internal until its visibility is established.
            start_at = position(batch[limit][0])
            limit = 100

        data = await self.decorate_web_space_list(items) if items else []
        for entry in data:
            entry["source"] = sources[entry["id"]]
        return PageInfiniteCursorData[dict](
            data=data,
            page_size=page_size,
            has_more=next_cursor is not None,
            next_cursor=next_cursor,
        )

    async def navigation_page(self, section: str, order_by: str, page: int, page_size: int) -> "PageData[dict]":
        from bisheng.common.schemas.api import PageData

        if page < 1 or not 1 <= page_size <= 200:
            raise ValueError("invalid navigation pagination")
        members = {}
        reused = False
        exclude_creator_id = None
        if section == "department":
            candidates = [int(binding.space_id) for binding in await DepartmentKnowledgeSpaceDao.aget_all()]
            ids = await self.visible_department_ids(candidates)
        elif section == "created":
            created = await SpaceChannelMemberDao.async_get_user_created_members(self.login_user.user_id)
            members = {int(member.business_id): member for member in created}
            ids = list(members)
        elif section == "joined":
            actor = await self._permission_actor()
            if actor.current_tenant_id != get_current_tenant_id():
                raise PermissionDeniedError()
            runtime = await get_f048_runtime()
            candidates, reused = await runtime.visible_page_candidates(
                actor,
                resource_type="knowledge_space",
                max_results=_JOINED_VISIBLE_MAX_RESULTS,
                page=page,
                page_size=page_size,
            )
            ids = self._joined_ids(candidates)
            if actor.subject_type == "user":
                exclude_creator_id = actor.user_id
        else:
            raise ValueError("unknown navigation group")
        if not ids:
            return PageData(data=[], total=0)
        pinned = set(await KnowledgeSpaceUserPinDao.list_pinned_space_ids(self.login_user.user_id))

        async def load_page(space_ids):
            return await self.space_listing_repository.navigation_page(
                section=section,
                space_ids=space_ids,
                pinned=pinned,
                order_by=order_by,
                page=page,
                page_size=page_size,
                exclude_creator_id=exclude_creator_id,
            )

        rows, total = await load_page(ids)
        if reused:
            adapter = self.f048_permission_adapter or await self._resource_adapter("knowledge_space")
            targets = await adapter.resolve_permission_targets_from_rows(
                rows=rows, resource_type="knowledge_space", actor=actor
            )
            visible = await batch_check_verified_business_visible(actor=actor, targets=targets)
            if not rows or not all(visible.get(("knowledge_space", str(row.id))) for row in rows):
                # Lost grants shift page boundaries. Recompute the entire authorized order.
                fresh, _ = await runtime.visible_page_candidates(
                    actor,
                    resource_type="knowledge_space",
                    max_results=_JOINED_VISIBLE_MAX_RESULTS,
                    page=1,
                    page_size=page_size,
                )
                rows, total = await load_page(self._joined_ids(fresh))
        items = []
        for row in rows:
            item = KnowledgeSpaceListItemResp.model_validate(row)
            item.is_pinned = row.id in pinned
            if section == "created":
                item.user_role = members[row.id].user_role
                item.subscription_status = SpaceSubscriptionStatusEnum.SUBSCRIBED
                item.is_followed = True
            items.append(item)
        return PageData(data=await self.decorate_web_space_list(items), total=total)

    async def get_my_followed_spaces(self, order_by: str = "update_time") -> list[KnowledgeRead]:
        """Return complete personally visible spaces created by another user."""

        started = perf_counter()
        runtime = await get_f048_runtime()
        actor = await self._permission_actor()
        fga_started = perf_counter()
        visible = await runtime.list_visible_objects(
            actor, resource_type="knowledge_space", max_results=_JOINED_VISIBLE_MAX_RESULTS
        )
        visible_ids = self._joined_ids(visible.object_ids)
        fga_elapsed_ms = (perf_counter() - fga_started) * 1000
        spaces: list[Knowledge] = []
        db_started = perf_counter()
        for offset in range(0, len(visible_ids), _JOINED_DB_ID_BATCH_SIZE):
            spaces.extend(
                await KnowledgeDao.async_get_joined_spaces_by_visible_ids(
                    visible_ids[offset : offset + _JOINED_DB_ID_BATCH_SIZE],
                    tenant_id=actor.current_tenant_id,
                    # A service account creates nothing itself; its id is not a creator user id.
                    exclude_creator_id=actor.user_id if actor.subject_type == "user" else None,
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

        # A service account (mode S) sees only what it was granted: spaces the
        # resource owner created are the owner's, not the account's (F049 AC-32).
        actor = await self._permission_actor()
        created = await self.get_my_created_spaces() if actor.subject_type == "user" else []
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
        from bisheng.common.schemas.api import PageInfiniteCursorData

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
        return PageInfiniteCursorData(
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
        """Batch-prepare loaded candidates before checking exact upload_file.

        Ordinary action grants have a visible projection, so enumeration avoids
        checking the whole tenant. Admins retain their existing action shortcut
        scope. Neither branch requires edit; exact upload_file remains decisive.
        """

        spaces: list[Knowledge] = []
        if limit <= 0:
            return spaces
        actor = await self._permission_actor()
        system_scope = actor.super_admin and actor.data_scope == DATA_SCOPE_ALL
        administrative_scope = system_scope or (
            actor.data_scope == DATA_SCOPE_ALL and actor.current_tenant_id in actor.tenant_admin_tenant_ids
        )
        candidates = None
        if not administrative_scope:
            runtime = await get_f048_runtime()
            visible_ids = await self._complete_visible_space_ids(actor, runtime)
            if not visible_ids:
                return spaces
            candidates = await self.space_listing_repository.list_spaces(visible_ids, "update_time", keyword=keyword)
            candidates = [space for space in candidates if space.tenant_id == actor.current_tenant_id]
        adapter = (
            None if system_scope else self.f048_permission_adapter or await self._resource_adapter("knowledge_space")
        )
        cursor = None
        offset = 0
        while len(spaces) < limit:
            batch = (
                candidates[offset : offset + _MANAGED_PERMISSION_BATCH_SIZE]
                if candidates is not None
                else await KnowledgeDao.aget_all_knowledge(
                    name=keyword,
                    knowledge_type=KnowledgeTypeEnum.SPACE,
                    sort_by="update_time",
                    limit=_MANAGED_PERMISSION_BATCH_SIZE,
                    cursor=cursor,
                )
            )
            if not batch:
                break
            if system_scope:
                # Preserve the existing unrestricted-super-admin fast path.
                spaces.extend(batch)
            else:
                targets = await adapter.resolve_permission_targets_from_rows(
                    rows=batch,
                    resource_type="knowledge_space",
                    actor=actor,
                )
                action_map = await batch_check_verified_business_actions(
                    actor=actor, targets=targets, actions=("upload_file",)
                )
                spaces.extend(
                    space
                    for space in batch
                    if "upload_file" in action_map.get(("knowledge_space", str(space.id)), frozenset())
                )
            if len(batch) < _MANAGED_PERMISSION_BATCH_SIZE:
                break
            offset += len(batch)
            last = batch[-1]
            cursor = [last.update_time, last.id]
        return spaces[:limit]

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
        """
        Return PUBLIC/APPROVAL spaces for the Knowledge Square with pagination, sorted by:
        1. Not-joined first (easier to explore)
        2. Already-joined or pending last
        3. Within each group: unique active subscriber count descending
        Sorting and pagination are handled at the SQL level for efficiency.
        Returns: {"total": int, "page": int, "page_size": int, "data": List[KnowledgeSpaceInfoResp]}
        """
        # 1. SQL-level paginated query with multi-table JOIN
        # PUBLIC means discoverable inside the tenant, not across tenants.
        with strict_tenant_filter():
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
        if creator_ids:
            creator_users, success_file_map, creator_avatars = await asyncio.gather(
                UserDao.aget_user_by_ids(creator_ids),
                KnowledgeFileDao.async_count_success_files_batch(space_ids_int),
                self._space_creator_avatars(row[0] for row in rows),
            )
        else:
            creator_users = []
            success_file_map = await KnowledgeFileDao.async_count_success_files_batch(space_ids_int)
            creator_avatars = {}
        # Square subscription state must match the personal ``/joined`` list.
        # Do not use the generic action batch here: it expands every action for
        # super admins, which would incorrectly label every square space joined.
        visible_map = await batch_check_business_visible(
            self.login_user,
            resource_type="knowledge_space",
            resource_ids=space_ids_int,
        )
        user_map = {u.user_id: u for u in (creator_users or [])}
        resolved_subscription_status = {
            row[0].id: self._resolve_effective_subscription_status(
                self._resolve_subscription_status_from_fields(row[1], row[2]),
                has_visible=row[0].user_id == self.login_user.user_id or visible_map.get(str(row[0].id), False),
            )
            for row in rows
        }
        await self._exclude_failed_subscriptions(resolved_subscription_status)

        # 4. Build response items
        result_list: list = []
        for row in rows:
            space = row[0]
            subscriber_count = row[3]

            creator = user_map.get(space.user_id)

            subscription_status = resolved_subscription_status[space.id]
            result_list.append(
                KnowledgeSpaceInfoResp(
                    **space.model_dump(),
                    **{
                        "space": space,
                        "is_followed": subscription_status == SpaceSubscriptionStatusEnum.SUBSCRIBED,
                        "is_pending": subscription_status == SpaceSubscriptionStatusEnum.PENDING,
                        "subscription_status": subscription_status,
                        "user_name": creator.user_name if creator else str(space.user_id),
                        "avatar": creator_avatars.get((space.tenant_id, space.user_id)),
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

    async def _authorized_space_user_ids(self, space_id: int, *, ordinary_only: bool = False) -> set[int]:
        """Users who can see the space through its Grant roster, for best-effort notices.

        Call before deletion/privatization clears the roster. ``ordinary_only`` keeps
        only the sources a private switch removes. Tenant-wide sources are not
        expanded, so a whole-tenant grant never fans out to every user.
        """
        try:
            adapter = await get_f048_resource_adapter("knowledge_space")
            target = await adapter.resolve_permission_target(
                resource_type="knowledge_space",
                resource_id=str(space_id),
                actor=await self._permission_actor(),
                action="visible",
            )
            runtime = await get_f048_runtime()
            sources = await runtime.read_effective_action_sources(target=target, action="visible")

            user_ids: set[int] = set()
            exact_dept_ids: set[int] = set()
            subtree_dept_ids: set[int] = set()
            group_keys: set[tuple[int, bool]] = set()  # (group_id, admins rather than members)
            for source in sources:
                if (ordinary_only and source.protected) or not source.subject_id.isdigit():
                    continue
                subject_id = int(source.subject_id)
                if source.subject_type == "user":
                    user_ids.add(subject_id)
                elif source.subject_type == "department":
                    if source.include_children or source.userset_relation == "subtree_member":
                        subtree_dept_ids.add(subject_id)
                    else:
                        exact_dept_ids.add(subject_id)
                elif source.subject_type == "user_group":
                    group_keys.add((subject_id, source.userset_relation == "admin"))

            for department in await DepartmentDao.aget_by_ids(sorted(subtree_dept_ids)):
                exact_dept_ids.add(int(department.id))
                if department.path:
                    exact_dept_ids.update(await DepartmentDao.aget_subtree_ids(department.path))
            if exact_dept_ids:
                user_ids.update(await UserDepartmentDao.aget_user_ids_by_department_ids(sorted(exact_dept_ids)))
            if group_keys:
                for row in await UserGroupDao.aget_group_users(sorted({group_id for group_id, _ in group_keys})):
                    if row.user_id is not None and (int(row.group_id), bool(row.is_group_admin)) in group_keys:
                        user_ids.add(int(row.user_id))
            return user_ids
        except Exception:
            # A notice must never block the delete/private operation itself.
            _logger.exception("failed to resolve knowledge-space grant users for notices: space_id=%s", space_id)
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
                [ResourceTypeEnum.SPACE_FILE, ResourceTypeEnum.KNOWLEDGE_FILE],
                [str(fid) for fid in file_ids],
            )
            for fid_str, tags in tag_dict.items():
                file_tags[int(fid_str)] = list({t.id: {"id": t.id, "name": t.name} for t in tags}.values())

        result = []
        for one in res:
            item = one.model_dump()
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

        return result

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
        space_id: int | None,
        context: dict | None = None,
        first_visible_folder: bool = False,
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
            if first_visible_folder and len(targets) > _CHILD_PERMISSION_SCAN_BATCH_SIZE:
                # Only a single parent's existence probe can stop at the first positive decision.
                size = _CHILD_PERMISSION_SCAN_BATCH_SIZE
                for offset in range(0, len(targets), size):
                    action_map = await batch_check_verified_business_actions(
                        actor=actor, targets=targets[offset : offset + size], actions=("visible",)
                    )
                    if any("visible" in actions for actions in action_map.values()):
                        break
            else:
                action_map = await batch_check_verified_business_actions(
                    actor=actor, targets=targets, actions=("visible",)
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
                        {"visible"} if "visible" in action_map.get((resource_type, str(resource_id)), ()) else set()
                    )
        else:
            # Compatibility path for callers that have only ids. The children
            # endpoint supplies verified_space and never enters this branch.
            for resource_type, resource_ids in by_type.items():
                if not resource_ids:
                    continue
                action_map = await self._batch_actions(
                    resource_type=resource_type,
                    resource_ids=resource_ids,
                    actions=("visible",),
                )
                for resource_id in resource_ids:
                    permissions[(resource_type, str(resource_id))] = (
                        {"visible"} if "visible" in action_map.get(str(resource_id), ()) else set()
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
        if space_id is None:
            # Root markers span multiple spaces. File failure visibility needs a single owner scope.
            if by_type["knowledge_file"]:
                raise ValueError("File visibility requires a space ID")
            return visible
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
    ) -> tuple[list[KnowledgeFile], bool, list | None]:
        """F027 cursor-paginated scan: keep fetching batches via keyset, fold
        through ReBAC filtering, stop once we've accumulated ``page_size + 1``
        visible items (the +1 probes ``has_more``) or the DB is exhausted.

        Returns visible items, ``has_more``, and the response boundary key.
        Internal batches advance past all scanned candidates. Response cursors
        for the new sorts use a visible row because they include raw metadata.
        """
        visible_page_items: list[KnowledgeFile] = []
        candidate_batch_size = min(max(page_size + 1, 1), _CHILD_PERMISSION_SCAN_BATCH_SIZE)
        scan_started_at = perf_counter()
        permission_context = None if system_scope else await self._build_child_permission_context(space_id)
        if permission_context is not None and verified_space is not None:
            permission_context["verified_space"] = verified_space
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
            if not system_scope:
                permission_started_at = perf_counter()
                visible_batch = await self._filter_visible_child_items(
                    batch_items,
                    space_id=space_id,
                    context=permission_context,
                )
                permission_elapsed_ms += (perf_counter() - permission_started_at) * 1000
            visible_ids = {item.id for item in visible_batch}
            for item in batch_items:
                if item.id in visible_ids:
                    if len(visible_page_items) == page_size:
                        emit_scan_metric(has_more=True)
                        if order_field in _CHILD_CURSOR_VALUE_TYPES:
                            # The cursor is base64 encoded. Avoid exposing sort
                            # values from a candidate that failed visibility.
                            resume_cursor = (
                                space_child_cursor_key(visible_page_items[-1], order_field)
                                if visible_page_items
                                else None
                            )
                        return visible_page_items, True, resume_cursor
                    visible_page_items.append(item)
                scanned_candidates += 1
                resume_cursor = space_child_cursor_key(item, order_field)

            # Advance batch_cursor to the LAST DB row of this batch (not last
            # visible) so the next batch picks up strictly after; if we used
            # the last visible, items filtered out between them would be
            # re-emitted on the next batch.
            last_db = batch_items[-1]
            batch_cursor = space_child_cursor_key(last_db, order_field)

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
                visible.extend(batch)
            else:
                visible.extend(
                    await self._filter_visible_child_items(
                        batch,
                        space_id=space_id,
                        context=permission_context,
                    )
                )
            if len(batch) < _SEARCH_SCAN_BATCH_SIZE:
                break

        has_more = len(visible) > page * page_size
        page_slice = visible[(page - 1) * page_size : page * page_size]
        return page_slice, has_more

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
        from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
        from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError
        from bisheng.common.schemas.api import PageInfiniteCursorData

        system_scope = bool(self.login_user.is_global_super) and not _f066_data_scope_narrowed()
        request_started_at = perf_counter()
        stage = "authorize"
        stage_elapsed_ms = {
            "auth_elapsed_ms": 0.0,
            "cursor_elapsed_ms": 0.0,
            "version_filter_elapsed_ms": 0.0,
            "scan_elapsed_ms": 0.0,
            "version_enrich_elapsed_ms": 0.0,
            "extra_info_elapsed_ms": 0.0,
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
                verified_space, _ = await self._load_space_listing_scope(space_id, parent_id)
            else:
                verified_space, _ = await self._require_container_read_permission(space_id, parent_id)
            stage_elapsed_ms["auth_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

            stage = "decode_cursor"
            stage_started_at = perf_counter()
            context = f"space_children|order={order_field}_{(order_sort or 'asc').lower()}"
            try:
                decoded = decode_cursor(
                    cursor,
                    expected_key_len=4,
                    expected_context=context,
                )
                if decoded is not None:
                    value_type = _CHILD_CURSOR_VALUE_TYPES.get(order_field)
                    if value_type and (decoded[0] != order_field or not isinstance(decoded[1], value_type)):
                        raise CursorDecodeError("cursor does not contain a valid sort value")
                    if not isinstance(decoded[3], int) or decoded[3] <= 0:
                        raise CursorDecodeError("cursor does not contain a valid file ID")
                    if order_field == "file_type" and not all(isinstance(value, int) for value in decoded[:2]):
                        raise CursorDecodeError("cursor does not contain a valid file type and extension rank")
                    decoded[2] = datetime.fromisoformat(decoded[2])
                    if order_field == "create_time":
                        decoded[1] = datetime.fromisoformat(decoded[1])
            except (AttributeError, TypeError, ValueError) as exc:
                raise KnowledgeSpaceInvalidCursorError(exception=exc) from exc
            stage_elapsed_ms["cursor_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

            # Exclude only this space's non-primary revisions. The previous
            # unscoped query scanned version rows for every knowledge space.
            stage = "version_filter"
            stage_started_at = perf_counter()
            exclude_file_ids: list[int] | None = None
            if self.version_repo is not None:
                exclude_file_ids = (
                    await self.version_repo.find_non_primary_file_ids_by_knowledge_ids([space_id]) or None
                )
            stage_elapsed_ms["version_filter_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

            stage = "scan_visible"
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
            stage_started_at = perf_counter()
            await self._enrich_with_version_info(visible_page_items)
            stage_elapsed_ms["version_enrich_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

            stage = "extra_info"
            stage_started_at = perf_counter()
            space_creator_user_id = getattr(verified_space, "user_id", None)
            if space_creator_user_id is None:
                data = await self._handle_file_folder_extra_info(visible_page_items)
            else:
                data = await self._handle_file_folder_extra_info(
                    visible_page_items,
                    space_creator_user_id=space_creator_user_id,
                )
            stage_elapsed_ms["extra_info_elapsed_ms"] = (perf_counter() - stage_started_at) * 1000

            next_cursor: str | None = None
            if has_more and scan_cursor:
                next_cursor = encode_cursor(scan_cursor, context=context)

            result = PageInfiniteCursorData(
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
        system_scope = bool(self.login_user.is_global_super) and not _f066_data_scope_narrowed()
        parent_folder = None
        if system_scope:
            space, parent_folder = await self._load_space_listing_scope(space_id, parent_id)
        else:
            space, parent_folder = await self._require_container_read_permission(space_id, parent_id)

        file_level_path = None
        filter_files = []

        if parent_id:
            if parent_folder is None:
                raise SpaceFolderNotFoundError()
            file_level_path = f"{parent_folder.file_level_path}/{parent_folder.id}"
            children_ids = await SpaceFileDao.get_children_by_prefix(space_id, file_level_path)
            if not children_ids:
                return {"page": page, "page_size": page_size, "data": [], "has_more": False}
            filter_files = [one.id for one in children_ids]

        if tag_ids:
            resources = await TagDao.aget_resources_by_tags(tag_ids, ResourceTypeEnum.SPACE_FILE)
            if not resources:
                return {"page": page, "page_size": page_size, "data": [], "has_more": False}
            if filter_files:
                filter_files = list(set(filter_files) & {int(one.resource_id) for one in resources})
            else:
                filter_files = [int(one.resource_id) for one in resources]
            if not filter_files:
                return {"page": page, "page_size": page_size, "data": [], "has_more": False}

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
        exclude_file_ids: list[int] | None = None
        if self.version_repo is not None:
            exclude_file_ids = await self.version_repo.find_non_primary_file_ids() or None

        # F040: batch-scan the candidate set with early stop instead of fetching
        # every keyword match, filtering all, then Python-slicing. A broad keyword
        # (filename LIKE) or large ES hit set could otherwise materialise thousands
        # of rows + run ReBAC over all of them just to show one page.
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
        await self._enrich_with_version_info(page_items)

        data = await self._handle_file_folder_extra_info(
            page_items,
            space_creator_user_id=space.user_id,
        )
        # `total` is intentionally dropped (INV-6): an accurate post-ReBAC-filter
        # count requires materialising every match, which is exactly what the
        # batch-scan avoids. Both consumers (client useFileManager, F030
        # asearch_space_children_cursor) drive next-page off `has_more`.
        return {"page": page, "page_size": page_size, "data": data, "has_more": has_more}

    # ──────────────────────────── Folders ─────────────────────────────────────

    async def add_folder(
        self,
        knowledge_id: int,
        folder_name: str,
        parent_id: int | None = None,
    ) -> KnowledgeFile:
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

        if (
            await SpaceFileDao.count_folder_by_name(
                folder.knowledge_id,
                new_name,
                folder.file_level_path,
                exclude_id=folder_id,
            )
            > 0
        ):
            raise SpaceFolderDuplicateError()

        folder.file_name = new_name
        updated_folder = await KnowledgeFileDao.async_update(folder)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(folder.knowledge_id)
        return updated_folder

    def _deletion_application(self):
        factory = getattr(self, "deletion_application_factory", None)
        if factory is None:
            raise RuntimeError("knowledge deletion composition is not configured")
        return factory()

    async def confirm_deletion(self, space_id, change):
        """New confirmation retains the old notifications, audit and chat hooks."""
        application = self._deletion_application()
        operation, _ = await application.acompletion_details(
            identity=self.login_user, space_id=space_id, request=change
        )
        space, notice = None, None
        if operation == "knowledge_space_delete":
            space = await KnowledgeDao.aquery_by_id(space_id)
            if space is not None:
                # Resolve recipients now: the deletion removes the grants before it
                # finalizes, and a parsing space finalizes later in the worker.
                members = await SpaceChannelMemberDao.async_get_members_by_space(space_id)
                recipients = {member.user_id for member in members}
                recipients.update(await self._authorized_space_user_ids(space_id))
                if recipients:
                    notice = {
                        "sender": self.login_user.user_id,
                        "receiver_user_ids": sorted(recipients),
                        "content_item_list": build_notify_content(
                            action_code=SPACE_DELETED_MESSAGE,
                            target_name=space.name,
                            business_type="knowledge_space_id",
                            business_id=space_id,
                            actor_user_id=self.login_user.user_id,
                            actor_user_name=getattr(self.login_user, "user_name", None),
                            navigable=False,
                        ),
                        "action_code": SPACE_DELETED_MESSAGE,
                    }
        result = await application.aconfirm(identity=self.login_user, space_id=space_id, request=change, notice=notice)
        if result["state"] != "succeeded" or result.get("reused"):
            return result
        _, manifest = await application.acompletion_details(
            identity=self.login_user, space_id=space_id, request=change, completed=True
        )
        if operation == "knowledge_space_delete":
            if space is not None:
                await KnowledgeAuditTelemetryService.audit_delete_knowledge_space(self.login_user, self.request, space)
                KnowledgeAuditTelemetryService.telemetry_delete_knowledge(self.login_user)
        else:
            self._dispatch_knowledge_chat_rehome(
                source_space_id=space_id,
                resources=[(row["resource_type"], row["resource_id"]) for row in manifest["fga_resources"]],
                reason=operation,
            )
            await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        return result

    async def _delete_formal_resource(self, resource) -> dict:
        return await self._deletion_application().aordinary_delete(
            identity=self.login_user,
            space_id=resource.knowledge_id,
            selections=(DeleteSelection("folder" if resource.file_type == 0 else "knowledge_file", resource.id),),
        )

    def _audit_space(self, event_type: str, object_id: str, object_name: str, note: str) -> None:
        from bisheng.api.services.audit_log import AuditLogService
        from bisheng.utils import get_request_ip

        ip_address = ""
        if self.request is not None:
            ip_address = get_request_ip(self.request)
        AuditLogService.record(
            operator_id=self.login_user.user_id,
            operator_name=self.login_user.user_name,
            system_id="knowledge_space",
            event_type=event_type,
            object_type="knowledge_space",
            object_id=object_id,
            object_name=object_name,
            ip_address=ip_address,
            note=note,
        )

    async def delete_folder(self, space_id: int, folder_id: int, *, audit: bool = True):
        folder = await self._get_folder_for_action(space_id, folder_id)
        await self._require_action("folder", folder_id, "delete")
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space:
            raise SpaceNotFoundError()
        self._ensure_space_async_task_tenant_consistency(space, "delete_folder")

        manifest = await self._delete_formal_resource(folder)
        self._dispatch_knowledge_chat_rehome(
            source_space_id=folder.knowledge_id,
            resources=[(item["resource_type"], item["resource_id"]) for item in manifest["fga_resources"]],
            reason="delete_folder",
        )

        await self.update_folder_update_time(folder.file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(folder.knowledge_id)
        if audit:
            self._audit_space(
                "delete_file",
                str(space_id),
                folder.file_name,
                "来源=知识空间；类型=文件夹；结果=成功",  # noqa: RUF001
            )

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
    def _build_web_link_split_rule(knowledge: Knowledge, *, file_name: str) -> dict:
        from bisheng.knowledge.application.file_processing_adapter import legacy_rule_from_snapshot

        snapshot = KnowledgeUtils.processing_snapshot_for_legacy_request(
            FileProcessBase(knowledge_id=knowledge.id),
            knowledge=knowledge,
            file_name=file_name,
            file_source=FileSource.WEB_LINK.value,
        )
        rule = legacy_rule_from_snapshot(snapshot, space_id=knowledge.id).model_dump(mode="json")
        rule["_effective_processing"] = snapshot.model_dump(mode="json")
        return rule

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
        require_space_processing_idle(db_knowledge, operation="import_web_link")

        with self._upload_execution_scope(db_knowledge):
            return await self._import_web_link_in_execution_scope(
                db_knowledge, url=url, title=title, parent_id=parent_id, overwrite=overwrite
            )

    async def _import_web_link_in_execution_scope(
        self, db_knowledge: Knowledge, *, url: str, title: str | None, parent_id: int | None, overwrite: bool
    ) -> KnowledgeFile:
        from bisheng.knowledge.application.web_link_upload import PreparedWebLink

        knowledge_id = db_knowledge.id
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

        import_result = await KnowledgeWebLinkImportService.fetch(
            url, allow_intranet=await ConfigService.allow_intranet_import()
        )
        display_title = title or import_result.title
        file_name = self._normalize_web_link_display_name(display_title, import_result.final_url)
        markdown_bytes = import_result.markdown.encode("utf-8")
        html_snapshot_bytes = (import_result.html_snapshot or "").encode("utf-8")

        skip_content_dedup = is_web_link_non_dedup_markdown(import_result.markdown)
        repeat_files = KnowledgeFileDao.get_file_by_condition(
            knowledge_id=knowledge_id,
            md5_=None if skip_content_dedup else import_result.content_hash,
            file_name=file_name,
            current_versions_only=True,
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

        split_rule = self._build_web_link_split_rule(db_knowledge, file_name=file_name)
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

        application = self.upload_application_factory()
        try:
            db_file = await application.acreate_web_link(
                knowledge=db_knowledge,
                parent_id=parent_id,
                prepared=PreparedWebLink(
                    file_name=file_name,
                    content_hash=import_result.content_hash,
                    markdown_bytes=markdown_bytes,
                    html_snapshot_bytes=html_snapshot_bytes,
                    split_rule=json.dumps(split_rule, ensure_ascii=False),
                    user_metadata=user_metadata,
                ),
            )
        except BaseException:
            await self._compensate_upload(application)
            raise

        KnowledgeService.audit_telemetry_service.telemetry_new_knowledge_file(self.login_user)
        from bisheng.worker.knowledge import scheduler as file_scheduler

        file_scheduler.enqueue_or_dispatch(
            user_id=db_file.user_id,
            file_id=db_file.id,
            file_name=db_file.file_name,
            preview_cache_key=self.preview_cache_key_for_split_rule(
                knowledge_id, import_result.final_url, split_rule, md5_value=import_result.content_hash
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
        from bisheng.knowledge.domain.repositories.knowledge_version_read_repository import (
            KnowledgeVersionReadRepository,
        )

        # A retained file never gains an initial-upload deletion receipt. Validate
        # its full existing chain before the original in-place object writes.
        anchor = await KnowledgeVersionReadRepository(get_async_db_session).aget_anchor(
            tenant_id=get_current_tenant_id(), file_id=db_file.id
        )
        if anchor is None or anchor.space.id != db_file.knowledge_id:
            raise SpaceFileNotFoundError()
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
            preview_cache_key=self.preview_cache_key_for_split_rule(
                updated_file.knowledge_id, user_metadata.get("final_url", ""), split_rule, md5_value=content_hash
            ),
            callback_url=None,
        )
        await self.update_folder_update_time(file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(updated_file.knowledge_id)
        return updated_file

    async def _rollback_uploaded_files(
        self,
        files: list[KnowledgeFile],
        *,
        parent_type: str,
        parent_id: int,
    ) -> None:
        errors = []
        for row in files:
            try:
                # Creation records do not require an existing permission mirror:
                # the failed file and subsequent files may never have had one.
                record = self._new_file_permission_record(
                    row=row, resource_type="knowledge_file", parent_type=parent_type, parent_id=parent_id
                )
                adapter = await self._resource_adapter("knowledge_file")
                await adapter.rollback_created(record=record, actor=await self._permission_actor())
                if row.object_name:
                    storage = get_minio_storage_sync()
                    storage.remove_object_sync(bucket_name=storage.bucket, object_name=row.object_name)
                expanded_ids = await self._cascade_version_links_on_delete([row.id])
                await KnowledgeFileDao.adelete_batch(expanded_ids)
            except Exception as exc:
                # Keep this business row if compensation is uncertain, but do
                # not let it prevent cleanup of the other files in the batch.
                logger.exception("Failed to roll back uploaded knowledge file {}", row.id)
                errors.append(exc)
        if errors:
            raise ExceptionGroup("Knowledge space upload compensation failed", errors)

    async def add_file(
        self,
        knowledge_id: int,
        file_path: list[str],
        parent_id: int | None = None,
        file_source: FileSource = None,
        skip_approval: bool = False,
        skip_dedup: bool = False,
        audit: bool = True,
        *,
        processing_overrides: ProcessingOverrides | LegacyProcessingOverrides | None = None,
        callback_url: str | None = None,
        _legacy_inputs: tuple[KnowledgeFileOne, ...] | None = None,
        _legacy_request: FileProcessBase | None = None,
        _application=None,
        _deferred: _UploadDispatchBatch | None = None,
        _upload_entries: dict[str, PreparedUpload] | None = None,
        trusted_sources: list | None = None,
    ) -> list[KnowledgeSpaceFileResponse]:
        if (_legacy_inputs is None) != (_legacy_request is None):
            raise ValueError("Legacy inputs and request must be paired")
        if _legacy_inputs is not None:
            if (
                not isinstance(_legacy_inputs, tuple)
                or not isinstance(_legacy_request, FileProcessBase)
                or _legacy_request.knowledge_id != knowledge_id
                or processing_overrides is not None
                or len(_legacy_inputs) != len(file_path)
                or any(
                    not isinstance(one, KnowledgeFileOne) or one.file_path != path
                    for one, path in zip(_legacy_inputs, file_path, strict=True)
                )
            ):
                raise ValueError("Legacy upload inputs must exactly match this SPACE batch")
            _legacy_inputs, _legacy_request = deepcopy((_legacy_inputs, _legacy_request))
        if _deferred is not None and callback_url is not None:
            raise ValueError("Deferred uploads cannot dispatch callbacks")
        if trusted_sources is not None:
            # Server-resolved sources replace client paths; they never mix with
            # verified upload receipts, which already own their server path.
            if _upload_entries is not None:
                raise ValueError("Trusted sources and verified upload receipts are exclusive")
            if len(trusted_sources) != len(file_path):
                raise ValueError("Upload sources do not match file paths")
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
        require_space_processing_idle(db_knowledge, operation="upload_file")

        if (_application is None) != (_deferred is None):
            raise ValueError("Shared upload application and dispatch batch must be paired")
        with self._upload_execution_scope(db_knowledge):
            return await self._add_files_in_execution_scope(
                db_knowledge,
                file_path,
                parent_id=parent_id,
                file_source=file_source,
                skip_dedup=skip_dedup,
                processing_overrides=processing_overrides,
                callback_url=callback_url,
                audit=audit,
                legacy_inputs=_legacy_inputs,
                legacy_request=_legacy_request,
                application=_application,
                deferred=_deferred,
                **({"_upload_entries": _upload_entries} if _upload_entries is not None else {}),
                **({"trusted_sources": trusted_sources} if trusted_sources is not None else {}),
            )

    @contextmanager
    def _upload_execution_scope(self, knowledge: Knowledge):
        target_tid = knowledge.tenant_id
        if (
            type(target_tid) is not int
            or target_tid <= 0
            or type(get_current_tenant_id()) is not int
            or get_current_tenant_id() != target_tid
            or is_tenant_filter_bypassed()
            or (get_admin_scope_tenant_id() is not None and not get_is_management_api())
        ):
            raise SpaceTenantMismatchError.http_exception()
        if self.upload_application_factory is None:
            raise RuntimeError("SPACE upload application factory is not configured")
        # The original authorization above admits the concrete destination.
        # Bind dispatch as well as SQL; the scheduler reads the raw tenant var.
        pin = get_admin_scope_tenant_id()
        management = get_is_management_api()
        with (
            tenant_execution_scope(target_tid),
            management_tenant_scope(pin) if management and pin is not None else nullcontext(),
        ):
            yield

    async def _add_files_in_execution_scope(
        self,
        db_knowledge: Knowledge,
        file_path: list[str],
        *,
        parent_id: int | None,
        file_source: FileSource,
        skip_dedup: bool,
        processing_overrides: ProcessingOverrides | LegacyProcessingOverrides | None,
        callback_url: str | None = None,
        audit: bool = True,
        legacy_inputs: tuple[KnowledgeFileOne, ...] | None = None,
        legacy_request: FileProcessBase | None = None,
        application=None,
        deferred: _UploadDispatchBatch | None = None,
        _upload_entries: dict[str, PreparedUpload] | None = None,
        trusted_sources: list | None = None,
    ) -> list[KnowledgeSpaceFileResponse]:
        knowledge_id = db_knowledge.id
        file_level_path = ""

        if parent_id:
            parent_folder = await self._get_folder_for_action(knowledge_id, parent_id)
            file_level_path = f"{parent_folder.file_level_path}/{parent_id}"

        # User-role cap (multi-role max GB; admin returns None = unlimited).
        accounting_user = self._upload_accounting_user or self.login_user
        if self._upload_accounting_user is not None and accounting_user.tenant_id != db_knowledge.tenant_id:
            raise SpaceTenantMismatchError.http_exception()
        role_user_limit_bytes = await QuotaService.get_knowledge_space_upload_limit_bytes(accounting_user)
        logger.debug(f"space_file_upload_limit_bytes={role_user_limit_bytes} user_id={self.login_user.user_id}")
        current_user_total = int(await SpaceFileDao.get_user_total_file_size(accounting_user.user_id))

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

        legacy_overrides = isinstance(processing_overrides, LegacyProcessingOverrides)
        explicit_rules = (
            (
                processing_overrides if legacy_overrides else ProcessingOverrides.model_validate(processing_overrides)
            ).model_dump(mode="json", exclude_none=True)
            if processing_overrides is not None
            else {}
        )
        file_split_rule = legacy_request or FileProcessBase(
            knowledge_id=knowledge_id,
            **explicit_rules.get("document", {}),
            **({"excel_rule": explicit_rules["table"]} if explicit_rules.get("table") else {}),
        )
        process_files = []
        failed_files = []
        preview_cache_keys = []
        application = application if application is not None else self.upload_application_factory()

        if trusted_sources is not None and len(trusted_sources) != len(file_path):
            raise ValueError("Upload sources do not match file paths")
        try:
            for index, one in enumerate(file_path):
                selected_upload = _upload_entries.get(one) if _upload_entries is not None else None
                if _upload_entries is not None and not isinstance(selected_upload, PreparedUpload):
                    raise ValueError("Missing verified upload preparation")
                if selected_upload is not None:
                    explicit = selected_upload.overrides.model_dump(mode="json", exclude_none=True)
                    file_split_rule = FileProcessBase(
                        knowledge_id=knowledge_id,
                        **explicit.get("document", {}),
                        **({"excel_rule": explicit["table"]} if explicit.get("table") else {}),
                    )
                if self._upload_execution_guard is not None:
                    await self._upload_execution_guard()
                prepared = KnowledgeService.prepare_one_file(
                    self.login_user,
                    knowledge=db_knowledge,
                    file_info=legacy_inputs[index] if legacy_inputs is not None else KnowledgeFileOne(file_path=one),
                    split_rule=file_split_rule.model_dump(),
                    file_kwargs={"file_source": file_source.value},
                    processing_rule_request=file_split_rule,
                    ordinary_overrides_only=legacy_inputs is None and not legacy_overrides,
                    trusted_source=trusted_sources[index] if trusted_sources is not None else None,
                )
                if self._upload_execution_guard is not None:
                    await self._upload_execution_guard()
                # Authoritative per-file gate: the object just read is what will
                # be registered, so neither the size the caller reported at
                # staging nor a skipped staging step can widen it.
                validate_knowledge_upload_file(prepared.original_file_name, prepared.file_size)
                repeat_files = KnowledgeFileDao.get_file_by_condition(
                    knowledge_id=knowledge_id,
                    md5_=prepared.md5,
                    file_name=prepared.original_file_name,
                    current_versions_only=True,
                )
                if repeat_files and not skip_dedup:
                    db_file = KnowledgeService.stage_prepared_duplicate(prepared=prepared, repeat_files=repeat_files)
                else:
                    projected_user_total = current_user_total + prepared.file_size
                    projected_tenant_total = current_tenant_total_bytes + prepared.file_size
                    if tenant_cap_bytes is not None and projected_tenant_total > tenant_cap_bytes:
                        blocker = (
                            target_tid,
                            "tenant_limit",
                            round(projected_tenant_total / (1024**3), 2),
                            round(tenant_cap_bytes / (1024**3), 2),
                            "",
                        )
                        raise QuotaService._make_storage_quota_error(blocker, "storage_gb")
                    if role_user_limit_bytes is not None and projected_user_total > role_user_limit_bytes:
                        raise SpaceFileSizeLimitError()
                    resolved_source = self._resolve_upload_file_source(prepared.original_file_name, file_source.value)
                    db_file = await application.acreate_file(
                        knowledge=db_knowledge,
                        parent_id=parent_id,
                        prepared=prepared,
                        file_source=FileSource(resolved_source),
                    )
                if db_file.status != KnowledgeFileStatus.FAILED.value:
                    # Get a preview cache of this filekey
                    cache_key = self.preview_cache_key_for_split_rule(
                        knowledge_id,
                        one,
                        json.loads(db_file.split_rule),
                    )
                    preview_cache_keys.append(selected_upload.cache_key if selected_upload is not None else cache_key)
                    process_files.append(db_file)
                    current_user_total += db_file.file_size
                    current_tenant_total_bytes += db_file.file_size
                else:
                    failed_file = KnowledgeSpaceFileResponse(**db_file.model_dump())
                    failed_file.old_file_level_path = await get_folder_name(db_file.file_level_path)
                    # Overwrite retains the actual existing document's parent;
                    # the duplicate dialog is not a move confirmation.
                    failed_file.file_level_path = db_file.file_level_path
                    failed_files.append(
                        {**failed_file.model_dump(), "file_path": one} if legacy_inputs is not None else failed_file
                    )
                if selected_upload is not None:
                    selected_upload.rows.append(
                        KnowledgeSpaceFileResponse(**db_file.model_dump()).model_dump(mode="json")
                    )
        except BaseException:
            if deferred is None:
                await self._compensate_upload(application)
            raise
        batch = deferred if deferred is not None else _UploadDispatchBatch()
        batch.files.extend(zip(process_files, preview_cache_keys, strict=True))
        batch.folder_paths.append(file_level_path)
        if deferred is None:
            await self._dispatch_upload_batch(knowledge_id, batch, callback_url=callback_url)
            if audit and process_files:
                self._audit_space(
                    "upload_file",
                    str(knowledge_id),
                    db_knowledge.name,
                    f"来源=知识空间；类型=文件；数量={len(process_files)}；结果=成功",  # noqa: RUF001
                )
        return failed_files + process_files

    @staticmethod
    async def _compensate_upload(application) -> None:
        try:
            await application.arollback_created()
        except BaseException:
            # Keep the staging error primary; uncertain ownership is retained.
            logger.opt(exception=True).error("Initial SPACE upload compensation requires reconciliation")

    async def _dispatch_upload_batch(
        self, knowledge_id: int, batch: _UploadDispatchBatch, *, callback_url: str | None = None
    ) -> None:
        from bisheng.worker.knowledge import scheduler as file_scheduler

        if self._upload_execution_guard is not None:
            await self._upload_execution_guard()
        # Dispatch can have succeeded even when its acknowledgement fails.
        # Callers must not compensate registered resources after entering here.
        for row, cache_key in batch.files:
            file_scheduler.enqueue_or_dispatch(
                user_id=row.user_id,
                file_id=row.id,
                file_name=row.file_name,
                preview_cache_key=cache_key,
                callback_url=callback_url,
            )
        for folder_path in dict.fromkeys(batch.folder_paths):
            await self.update_folder_update_time(folder_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge_id)
        if self._upload_execution_guard is not None:
            await self._upload_execution_guard()

    MAX_FOLDER_UPLOAD_FILES = 1000

    async def upload_folder_items(
        self,
        knowledge_id: int,
        items: list[FolderUploadItem],
        parent_id: int | None = None,
        *,
        processing_overrides: ProcessingOverrides | None = None,
        _upload_entries: dict[str, PreparedUpload] | None = None,
        trusted_sources: list | None = None,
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
        require_space_processing_idle(db_knowledge, operation="upload_folder_items")

        with self._upload_execution_scope(db_knowledge):
            return await self._upload_folder_items_in_execution_scope(
                db_knowledge,
                items,
                parent_id,
                processing_overrides=processing_overrides,
                **({"_upload_entries": _upload_entries} if _upload_entries is not None else {}),
                **({"trusted_sources": trusted_sources} if trusted_sources is not None else {}),
            )

    async def _upload_folder_items_in_execution_scope(
        self,
        db_knowledge: Knowledge,
        items: list[FolderUploadItem],
        parent_id: int | None,
        *,
        processing_overrides: ProcessingOverrides | None = None,
        _upload_entries: dict[str, PreparedUpload] | None = None,
        trusted_sources: list | None = None,
    ) -> list[KnowledgeSpaceFileResponse]:
        knowledge_id = db_knowledge.id
        base_path = ""
        base_child_level = 0
        if parent_id:
            parent_folder = await self._get_folder_for_action(knowledge_id, parent_id)
            base_path = f"{parent_folder.file_level_path}/{parent_id}"
            base_child_level = parent_folder.level + 1

        # Parse relative paths into (dir chain, file path); collect every
        # directory that needs creating. "." / ".." / empty segments are
        # dropped so a crafted path cannot escape the drop point.
        if trusted_sources is not None and len(trusted_sources) != len(items):
            raise ValueError("Upload sources do not match folder items")
        parsed: list[tuple[tuple[str, ...], str, object]] = []
        dir_set: set[tuple[str, ...]] = set()
        for index, item in enumerate(items):
            parts = [p for p in item.relative_path.replace("\\", "/").split("/") if p and p not in (".", "..")]
            if not parts:
                raise SpaceFolderNotFoundError()
            dir_parts = tuple(parts[:-1])
            parsed.append((dir_parts, item.file_path, trusted_sources[index] if trusted_sources is not None else None))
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
        application = self.upload_application_factory()
        batch = _UploadDispatchBatch()
        results: list[KnowledgeSpaceFileResponse] = []
        try:
            for dir_parts in sorted(dir_set, key=len):
                parent_node_id, _, _ = node_info[dir_parts[:-1]]
                folder_row = await application.acreate_folder(
                    knowledge=db_knowledge,
                    parent_id=parent_node_id,
                    folder_name=dir_parts[-1],
                )
                node_info[dir_parts] = (
                    folder_row.id,
                    f"{folder_row.file_level_path}/{folder_row.id}",
                    folder_row.level + 1,
                )

            # Each group retains the ordinary permission/quota/dedup pipeline.
            # One receipt owner covers the entire request; no group dispatches.
            groups: dict[tuple[str, ...], list[tuple[str, object]]] = {}
            for dir_parts, file_path, source in parsed:
                groups.setdefault(dir_parts, []).append((file_path, source))
            for dir_parts, entries in groups.items():
                results.extend(
                    await self.add_file(
                        knowledge_id,
                        [path for path, _ in entries],
                        parent_id=node_info[dir_parts][0],
                        audit=False,
                        processing_overrides=processing_overrides,
                        _application=application,
                        _deferred=batch,
                        **({"_upload_entries": _upload_entries} if _upload_entries is not None else {}),
                        **(
                            {"trusted_sources": [source for _, source in entries]}
                            if trusted_sources is not None
                            else {}
                        ),
                    )
                )
        except BaseException:
            await self._compensate_upload(application)
            raise

        await self._dispatch_upload_batch(knowledge_id, batch)
        if dir_set or results:
            self._audit_space(
                "upload_file",
                str(knowledge_id),
                db_knowledge.name,
                f"来源=知识空间；类型=文件夹；目录={len(dir_set)}；文件={len(results)}；结果=成功",  # noqa: RUF001
            )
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

        if file_record.file_source == FileSource.WEB_LINK.value:
            new_name = self._normalize_web_link_display_name(new_name)
        else:
            old_suffix = file_record.file_name.rsplit(".", 1)[-1] if "." in file_record.file_name else ""
            new_suffix = new_name.rsplit(".", 1)[-1] if "." in new_name else ""
            if old_suffix != new_suffix:
                raise SpaceFileExtensionError()

        if await SpaceFileDao.count_file_by_name(file_record.knowledge_id, new_name, exclude_id=file_id) > 0:
            raise SpaceFileNameDuplicateError()

        file_record.file_name = new_name
        if file_record.file_source == FileSource.WEB_LINK.value:
            metadata = file_record.user_metadata or {}
            metadata["web_title"] = new_name
            file_record.user_metadata = metadata
        updated_file = await KnowledgeFileDao.async_update(file_record)

        if updated_file.status == KnowledgeFileStatus.SUCCESS.value:
            rebuild_knowledge_file_chunk.delay(file_id=file_id)
        await self.update_folder_update_time(file_record.file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(file_record.knowledge_id)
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

    async def aprecheck_move(self, space_id, request):
        if not callable(getattr(self, "move_application_factory", None)):
            from bisheng.common.errcode.knowledge import KnowledgeOperationPlanConflictError

            raise KnowledgeOperationPlanConflictError(reason="move_application_unconfigured")
        application = await self.move_application_factory()
        return await application.aprecheck(space_id, request, identity=self.login_user, entry_kind="web")

    async def aconfirm_move(self, space_id, request):
        if not callable(getattr(self, "move_application_factory", None)):
            from bisheng.common.errcode.knowledge import KnowledgeOperationPlanConflictError

            raise KnowledgeOperationPlanConflictError(reason="move_application_unconfigured")
        application = await self.move_application_factory()
        return await application.aconfirm(space_id, request, identity=self.login_user, entry_kind="web")

    async def move_items(self, space_id, items, target_space_id, target_folder_id=None, skip_invalid=False):
        """Retain synchronous same-space moves; cross-space requires confirmation."""
        from bisheng.knowledge.domain.schemas.knowledge_space_schema import FileMoveReq

        if not callable(getattr(self, "move_application_factory", None)):
            from bisheng.common.errcode.knowledge import KnowledgeOperationPlanConflictError

            raise KnowledgeOperationPlanConflictError(reason="move_application_unconfigured")
        application = await self.move_application_factory()
        return await application.move_legacy(
            space_id,
            FileMoveReq(
                items=items,
                target_space_id=target_space_id,
                target_folder_id=target_folder_id,
                skip_invalid=skip_invalid,
            ),
            identity=self.login_user,
            entry_kind="web",
        )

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

    async def delete_file(self, file_id: int, *, space_id: int | None = None):
        file_record = await self._get_file_for_action(file_id, space_id=space_id)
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
        self._audit_space(
            "delete_file",
            str(file_record.knowledge_id),
            file_record.file_name,
            "来源=知识空间；类型=文件；结果=成功",  # noqa: RUF001
        )

    async def get_file_preview(self, file_id: int, *, space_id: int | None = None) -> dict:
        """Authorize current file visibility before issuing content URLs."""
        file_record = await self._get_file_for_action(file_id, space_id=space_id)
        await self._require_action("knowledge_file", file_record.id, "visible")

        original_url, preview_url = KnowledgeService.get_file_share_url(file=file_record)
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

        original_url, preview_url = KnowledgeService.get_file_share_url(file_id)
        self._audit_space(
            "download_file",
            str(file_record.knowledge_id),
            file_record.file_name,
            "来源=知识空间；类型=文件；结果=成功",  # noqa: RUF001
        )

        return {
            "original_url": original_url,
            "preview_url": preview_url,
        }

    # ──────────────────────────── Tags ───────────────────────────────────
    async def get_space_tags(self, space_id: int) -> list[Tag]:
        await self._require_read_permission(space_id)
        await self._require_action("knowledge_space", space_id, "visible")
        return await KnowledgeSpaceTagRepository().list_space_tags(space_id)

    async def add_space_tag(self, space_id: int, tag_name: str) -> Tag:
        await self._require_action("knowledge_space", space_id, "edit")

        existing_tags = await KnowledgeSpaceTagRepository().list_space_tags(space_id, name=tag_name)
        if any(t.name == tag_name for t in existing_tags):
            raise SpaceTagExistsError()

        new_tag = Tag(
            name=tag_name,
            user_id=self.login_user.user_id,
            business_type=TagBusinessTypeEnum.KNOWLEDGE_SPACE,
            business_id=str(space_id),
        )
        return await TagDao.ainsert_tag(new_tag)

    async def delete_space_tag(self, space_id: int, tag_id: int):
        await self._require_action("knowledge_space", space_id, "edit")
        return await KnowledgeSpaceTagRepository().delete_space_tag(space_id, tag_id)

    async def update_file_tags(self, space_id: int, file_id: int, tag_ids: list[int]):
        """Overwrite tags for a single file."""
        await self._get_file_for_action(file_id, space_id=space_id)
        await self._require_action("knowledge_file", file_id, "rename")

        await KnowledgeSpaceTagRepository().replace_file_tags(
            space_id, file_id, tag_ids, user_id=self.login_user.user_id
        )
        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)

    async def _ordinary_batch(self, space_id, operation, items, **parameters):
        from bisheng.knowledge.domain.schemas.knowledge_batch import BatchCommand

        factory = getattr(self, "batch_application_factory", None)
        if factory is None:
            raise RuntimeError("ordinary batch application is not configured")
        app = factory()
        if hasattr(app, "__await__"):
            app = await app
        return await app.aordinary(
            identity=self.login_user,
            space_id=space_id,
            command=BatchCommand(operation=operation, items=items, **parameters),
        )

    async def batch_add_file_tags(self, space_id: int, file_ids: list[int], tag_ids: list[int]):
        if not file_ids or not tag_ids:
            return
        await self._ordinary_batch(
            space_id, "tag", [{"id": ident, "type": "file"} for ident in file_ids], tag_ids=tag_ids
        )

    async def retry_space_files(self, space_id: int, req_data: dict):
        factory = getattr(self, "legacy_retry_factory", None)
        if not callable(factory):
            raise RuntimeError("SPACE legacy retry application is not configured")
        result = await factory().aretry(
            request=self.request,
            identity=self.login_user,
            req_data=req_data,
            space_id=space_id,
        )
        if not isinstance(result, tuple):
            return result
        _space, _files, file_level_path = result
        if not _files:
            return []
        for path in file_level_path:
            await self.update_folder_update_time(path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        return []

    async def batch_retry_failed_files(self, space_id: int, file_ids: list[int]):
        records = await KnowledgeFileDao.aget_file_by_ids(file_ids)
        types = {row.id: "folder" if row.file_type == 0 else "file" for row in records}
        await self._ordinary_batch(
            space_id, "retry", [{"id": ident, "type": types.get(ident, "file")} for ident in file_ids]
        )
        return True

    # ──────────────────────────── Batch Ops ───────────────────────────────────

    async def batch_delete(self, knowledge_id: int, file_ids: list[int], folder_ids: list[int]):
        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not knowledge:
            raise SpaceNotFoundError()

        self._ensure_space_async_task_tenant_consistency(knowledge, "batch_delete")
        selections = tuple(
            [DeleteSelection("folder", ident) for ident in self._dedupe_ids(folder_ids)]
            + [DeleteSelection("knowledge_file", ident) for ident in self._dedupe_ids(file_ids)]
        )
        if not selections:
            return
        manifest = await self._deletion_application().aordinary_delete(
            identity=self.login_user, space_id=knowledge_id, selections=selections
        )
        self._dispatch_knowledge_chat_rehome(
            source_space_id=knowledge_id,
            resources=[(row["resource_type"], row["resource_id"]) for row in manifest["fga_resources"]],
            reason="batch_delete_files",
        )
        await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge_id)
        self._audit_space(
            "delete_file",
            str(knowledge.id),
            knowledge.name,
            f"来源=知识空间；类型=批量；文件={len(file_ids)}；文件夹={len(folder_ids)}；结果=成功",  # noqa: RUF001
        )

    async def batch_download(self, space_id: int, file_ids: list[int], folder_ids: list[int]) -> str:
        result = await self._ordinary_batch(
            space_id,
            "download",
            [{"id": ident, "type": "file"} for ident in file_ids]
            + [{"id": ident, "type": "folder"} for ident in folder_ids],
        )
        if any(row["state"] == "failed" for row in result["items"]):
            raise KnowledgeOperationPlanChangedError(reason="batch_download_partial_failure", result=result)
        space = await KnowledgeDao.aquery_by_id(space_id)
        self._audit_space(
            "download_file",
            str(space_id),
            space.name if space is not None else "",
            f"来源=知识空间；类型=批量；文件={len(file_ids)}；文件夹={len(folder_ids)}；结果=成功",  # noqa: RUF001
        )
        return result["url"]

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
        if not space or space.type != KnowledgeTypeEnum.SPACE.value or space.tenant_id != self.login_user.tenant_id:
            raise SpaceNotFoundError()

        if space.auth_type == AuthTypeEnum.PRIVATE:
            raise SpaceSubscribePrivateError()
        if space.user_id == self.login_user.user_id:
            return {"status": "subscribed", "space_id": space_id}

        target_status = (
            MembershipStatusEnum.ACTIVE if space.auth_type == AuthTypeEnum.PUBLIC else MembershipStatusEnum.PENDING
        )

        existing = await SpaceChannelMemberDao.async_find_member(space_id, self.login_user.user_id)
        if existing is not None:
            if existing.user_role != UserRoleEnum.MEMBER or existing.status == MembershipStatusEnum.ACTIVE:
                has_visible = await self._has_joined_visibility(
                    space_id,
                    has_content_permission=await self._check_action("knowledge_space", space_id, "visible"),
                )
                if has_visible:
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
            from bisheng.common.errcode.tenant_quota import TenantRoleQuotaExceededError

            try:
                await QuotaService.check_quota(
                    self.login_user.user_id,
                    QuotaResourceType.KNOWLEDGE_SPACE_SUBSCRIBE,
                    self.login_user.tenant_id,
                    login_user=self.login_user,
                )
            except TenantRoleQuotaExceededError as exc:
                raise SpaceSubscribeLimitError(quota=exc.kwargs.get("quota")) from exc

        previous_status = existing.status if existing else None

        if space.auth_type == AuthTypeEnum.APPROVAL:
            # Run the approval gate BEFORE persisting any membership change. If the
            # scenario is missing/disabled the gate raises ApprovalScenarioDisabledError;
            # we must not leave a stray PENDING membership behind, otherwise the early
            # "already pending" return above would short-circuit before the gate on the
            # next click and mask the error (first click errors, second click silently
            # "succeeds"). The membership is written only once the gate has decided.
            gate = self.approval_gate or self._build_space_approval_gate()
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

    async def get_space_exit_status(self, space_id: int):
        from bisheng.knowledge.domain.services.knowledge_space_exit_service import KnowledgeSpaceExitService

        return await KnowledgeSpaceExitService(self).status(space_id)

    async def unsubscribe_space(self, space_id: int) -> bool:
        from bisheng.knowledge.domain.services.knowledge_space_exit_service import KnowledgeSpaceExitService

        return await KnowledgeSpaceExitService(self).execute(space_id)


def _f066_data_scope_narrowed() -> bool:
    """F066: a narrowed open-platform token must not take super-admin reads.

    Off the open-platform surface there is no contextual actor and this stays
    False, so the v1 console behaviour is untouched.
    """

    from bisheng.permission.application.data_scope import DATA_SCOPE_ALL
    from bisheng.permission.application.identity import get_current_permission_actor

    actor = get_current_permission_actor()
    return actor is not None and actor.data_scope != DATA_SCOPE_ALL
