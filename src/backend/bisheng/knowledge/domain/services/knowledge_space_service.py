import asyncio
import contextvars
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from fastapi import Request
from langchain_core.documents import Document
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import func, update
from sqlmodel import col, select

from bisheng.api.v1.schemas import ExcelRule, FileProcessBase, KnowledgeFileOne
from bisheng.approval.domain.schemas.approval_center_schema import ApprovalGateDecision, ApprovalGateRequest
from bisheng.approval.domain.services.approval_gate import ApprovalGate
from bisheng.approval.domain.services.approval_registry import ApprovalRegistry
from bisheng.approval.domain.services.knowledge_space_subscribe_scenario_handler import (
    KnowledgeSpaceSubscribeScenarioHandler,
)
from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum
from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.http_error import NotFoundError, UnAuthorizedError
from bisheng.common.errcode.knowledge import (
    KnowledgeChunkError,
    KnowledgeDepartmentFileUnavailableError,
    KnowledgeDepartmentFileViewApprovalRequiredError,
    KnowledgeDepartmentShareLoginRequiredError,
    KnowledgeFileNotExistError,
    KnowledgeFileNotSupportedError,
    KnowledgeInvalidCursorError,
    KnowledgeShareCreationDisabledError,
    KnowledgeSpaceTagLibraryInvalidError,
)
from bisheng.common.errcode.knowledge_space import (
    AbnormalFileStateConflictError,
    DepartmentKnowledgeSpaceAmbiguousError,
    FavoriteSpaceProtectedError,
    FolderOrBatchDownloadNotAllowedError,
    FreeSpaceMigratingError,
    FreeSpaceMigrationEmbeddingMismatchError,
    FreeSpaceMigrationTargetNotFoundError,
    KnowledgeDocumentDownloadDeniedError,
    KnowledgeDocumentEntryTypeInvalidError,
    KnowledgeDocumentManagerRequiredError,
    KnowledgeDocumentStateConflictError,
    PersonalSpaceProtectedError,
    PortalShareDownloadGrantInvalidError,
    ReviewTagFeatureDisabledError,
    SpaceBusinessDomainCodeInvalidError,
    SpaceCreateDepartmentDeniedError,
    SpaceCreatePublicDeniedError,
    SpaceFileDuplicateError,
    SpaceFileEncodingDuplicateError,
    SpaceFileExtensionError,
    SpaceFileNameDuplicateError,
    SpaceFileNameSensitiveWordError,
    SpaceFileNotFoundError,
    SpaceFileSizeLimitError,
    SpaceFolderCircularMoveError,
    SpaceFolderDepthError,
    SpaceFolderDuplicateError,
    SpaceFolderNotFoundError,
    SpaceInvalidLevelError,
    SpaceInvalidScopeOwnerError,
    SpaceNameAllocationBusyError,
    SpaceNameDuplicateError,
    SpaceNameSensitiveWordError,
    SpaceNotFoundError,
    SpacePermissionDeniedError,
    SpacePersonalCreateForbiddenError,
    SpacePersonalPinForbiddenError,
    SpaceSubscribeLimitError,
    SpaceSubscribePrivateError,
    SpaceTenantMismatchError,
)
from bisheng.common.errcode.llm import WorkbenchEmbeddingError
from bisheng.common.models.space_channel_member import (
    BusinessTypeEnum,
    MembershipStatusEnum,
    SpaceChannelMember,
    SpaceChannelMemberDao,
    UserRoleEnum,
)
from bisheng.common.schemas.api import PageData
from bisheng.common.schemas.telemetry.event_data_schema import (
    PortalDocumentDownloadEventData,
    PortalDocumentReadEventData,
)
from bisheng.common.telemetry.portal_event_service import (
    PORTAL_BFF_TELEMETRY_SOURCE_HEADER,
    PortalTelemetryEventService,
    is_portal_bff_proxy_source,
)
from bisheng.core.context.tenant import DEFAULT_TENANT_ID, get_current_tenant_id
from bisheng.core.database import get_async_db_session
from bisheng.core.openfga.client import (
    begin_fga_read_stats,
    finish_fga_read_stats,
)
from bisheng.core.storage.minio.minio_manager import get_minio_storage_sync
from bisheng.database.models.audit_log import AuditLogDao
from bisheng.database.models.department import DepartmentDao, UserDepartment, UserDepartmentDao
from bisheng.database.models.department_admin_grant import DepartmentAdminGrantDao
from bisheng.database.models.group import GroupDao
from bisheng.database.models.group_resource import ResourceTypeEnum
from bisheng.database.models.review_tags import ReviewTag, ReviewTagDao
from bisheng.database.models.tag import Tag, TagBusinessTypeEnum, TagDao, TagResourceTypeEnum
from bisheng.database.models.tenant import TenantDao
from bisheng.database.models.user_group import UserGroupDao
from bisheng.department.domain.services.department_display_service import (
    build_department_name_projection,
    get_department_display_name,
)
from bisheng.department.domain.services.department_service import DepartmentService
from bisheng.knowledge.domain import knowledge_fulltext_constants as fulltext_constants
from bisheng.knowledge.domain.constants import (
    BUSINESS_DOMAIN_CODE_KEY,
    BUSINESS_DOMAIN_OPTIONS,
    get_business_domain_code_from_file,
    normalize_business_domain_code,
    parse_shougang_file_encoding_codes,
)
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
)
from bisheng.knowledge.domain.models.knowledge_document import (
    KnowledgeDocument,
    KnowledgeDocumentLifecycleStatus,
)
from bisheng.knowledge.domain.models.knowledge_document_version import (
    KnowledgeDocumentVersion,
)
from bisheng.knowledge.domain.models.knowledge_file import (
    MEMBER_HIDDEN_FILE_STATUSES,
    FileSource,
    FileType,
    KnowledgeFile,
    KnowledgeFileDao,
    KnowledgeFileEntryStatus,
    KnowledgeFileEntryType,
    KnowledgeFileProjectionStatus,
    KnowledgeFileStatus,
)
from bisheng.knowledge.domain.models.knowledge_space_file import SpaceFileDao
from bisheng.knowledge.domain.models.knowledge_space_scope import (
    KnowledgeSpaceLevelEnum,
    KnowledgeSpaceOwnerTypeEnum,
    KnowledgeSpaceScope,
    KnowledgeSpaceScopeDao,
)
from bisheng.knowledge.domain.models.knowledge_space_shared_storage import (
    KnowledgeSpaceSharedStorageRoutingDao,
)
from bisheng.knowledge.domain.models.knowledge_space_tag_library import (
    KnowledgeSpaceTagLibraryDao,
)
from bisheng.knowledge.domain.models.knowledge_tag_library_link import KnowledgeTagLibraryLinkDao
from bisheng.knowledge.domain.repositories.implementations.knowledge_file_repository_impl import (
    KnowledgeFileRepositoryImpl,
)
from bisheng.knowledge.domain.repositories.implementations.knowledge_repository_impl import (
    KnowledgeRepositoryImpl,
)
from bisheng.knowledge.domain.repositories.implementations.portal_recommendation_redis_repository import (
    PortalRecommendationRedisRepositoryImpl,
)
from bisheng.knowledge.domain.repositories.implementations.portal_recommendation_repository_impl import (
    PortalRecommendationRepositoryImpl,
)
from bisheng.knowledge.domain.schemas.favorite_notification_schema import (
    FavoriteChangeEvent,
    FavoriteRecipientSnapshot,
)
from bisheng.knowledge.domain.schemas.knowledge_document_distribution_schema import (
    KnowledgeDocumentEntryCapabilities,
)
from bisheng.knowledge.domain.schemas.knowledge_fulltext_search_schema import (
    KnowledgeFulltextAdvancedSearchQuery,
    KnowledgeFulltextSearchSort,
)
from bisheng.knowledge.domain.schemas.knowledge_space_schema import (
    BatchAliasActionResult,
    BatchAliasFailure,
    GroupedKnowledgeSpacesResp,
    KnowledgeSpaceChildrenPage,
    KnowledgeSpaceCreateOptionDepartment,
    KnowledgeSpaceCreateOptionDepartmentsResp,
    KnowledgeSpaceCreateOptionsResp,
    KnowledgeSpaceCreateOptionUserGroup,
    KnowledgeSpaceCreateOptionUserGroupsResp,
    KnowledgeSpaceFileResponse,
    KnowledgeSpaceInfoResp,
    RemoveSpaceMemberRequest,
    ShougangPortalAdvancedFileSearchReq,
    ShougangPortalAdvancedUploaderItemResp,
    ShougangPortalAdvancedUploaderSearchReq,
    ShougangPortalCategoryFileCountItem,
    ShougangPortalDomainBindableSpaceResp,
    ShougangPortalDomainFileCountItem,
    ShougangPortalFavoriteCreateReq,
    ShougangPortalFavoriteCreateResp,
    ShougangPortalFavoriteFileItem,
    ShougangPortalFavoriteFilesResp,
    ShougangPortalFavoriteRemoveReq,
    ShougangPortalFavoriteRemoveResp,
    ShougangPortalFavoriteStatusReq,
    ShougangPortalFavoriteStatusResp,
    ShougangPortalFavoriteStatusResultItem,
    ShougangPortalFileBrowseReq,
    ShougangPortalFileCountReq,
    ShougangPortalFileItemResp,
    ShougangPortalFileSearchReq,
    ShougangPortalHomeReq,
    ShougangPortalPersonalSpaceItemResp,
    ShougangPortalQaCategoryFileRefsReq,
    ShougangPortalQaCategoryFilesReq,
    ShougangPortalQaFileSearchReq,
    ShougangPortalShareLinkAccessResp,
    ShougangPortalShareLinkCreateReq,
    ShougangPortalShareLinkCreateResp,
    ShougangPortalShareLinkMetaResp,
    ShougangPortalShareLinkVerifyReq,
    ShougangPortalSharePermissions,
    ShougangPortalShareType,
    ShougangPortalShareVisibility,
    ShougangPortalSpaceBusinessDomainCodesSyncReq,
    ShougangPortalSpaceInfoError,
    ShougangPortalSpaceInfoItemResp,
    ShougangPortalTelemetryEventReq,
    ShougangPortalUploadedFileResp,
    SpaceMemberPageResponse,
    SpaceMemberResponse,
    SpaceSubscriptionStatusEnum,
    UpdateSpaceMemberRoleRequest,
    UploadFolderRecommendationItemResp,
    UploadFolderRecommendationResp,
    UploadFolderRecommendFileReq,
)
from bisheng.knowledge.domain.services.clinic_department_bind import (
    CLINIC_BIND_DENIED_MSG,
    filter_clinic_bind_tree_departments,
    is_clinic_bindable_department,
    resolve_clinic_bind_scope_departments,
)
from bisheng.knowledge.domain.services.department_file_view_access_service import (
    DepartmentFileAccessDecision,
    DepartmentFileAccessSource,
    DepartmentFileAccessStatus,
)
from bisheng.knowledge.domain.services.favorite_notify import (
    FAVORITE_SOURCE_BUSINESS_DOMAIN_UPDATED,
    FAVORITE_SOURCE_DELETED,
    FAVORITE_SOURCE_MOVED,
    FAVORITE_SOURCE_RENAMED,
    FAVORITE_SOURCE_SUBCATEGORY_UPDATED,
    FAVORITE_SOURCE_TAGS_UPDATED,
    can_user_view_favorite_source,
    collect_favorite_recipient_snapshots,
    enqueue_favorite_change_events,
)
from bisheng.knowledge.domain.services.file_classification_label_service import (
    FileClassificationLabelService,
)
from bisheng.knowledge.domain.services.free_space_migration_service import (
    FreeSpaceMigrationService,
)
from bisheng.knowledge.domain.services.knowledge_audit_telemetry_service import (
    KnowledgeAuditTelemetryService,
)
from bisheng.knowledge.domain.services.knowledge_service import KnowledgeService
from bisheng.knowledge.domain.services.knowledge_space_name_guard import serialize_space_name_write
from bisheng.knowledge.domain.services.knowledge_space_pin_service import KnowledgeSpacePinService
from bisheng.knowledge.domain.services.knowledge_space_tag_library_service import (
    DEFAULT_TAG_LIBRARY_NAME,
    KnowledgeSpaceTagLibraryService,
)
from bisheng.knowledge.domain.services.knowledge_utils import KnowledgeUtils
from bisheng.knowledge.domain.services.portal_recommendation_behavior_service import (
    PortalRecommendationBehaviorService,
)
from bisheng.knowledge.domain.services.portal_recommendation_pool_recovery_service import (
    PortalRecommendationPoolRecoveryService,
)
from bisheng.knowledge.domain.services.portal_recommendation_pool_service import (
    PortalRecommendationPoolService,
)
from bisheng.knowledge.domain.services.portal_recommendation_projection_service import (
    PortalRecommendationProjectionService,
)
from bisheng.knowledge.domain.services.portal_recommendation_service import (
    PortalRecommendationAuthorizationState,
    PortalRecommendationCandidate,
    PortalRecommendationPermissionContextUnavailable,
    PortalRecommendationScoringConfig,
    PortalRecommendationService,
)
from bisheng.knowledge.domain.services.space_list_cache import SpaceListCache
from bisheng.knowledge.domain.services.space_reorder_auth import (
    assert_can_reorder_folders,
    assert_neighbours_in_workset,
    assert_space_in_workset,
    attach_can_reorder_flags,
    can_reorder_folders,
    folder_parent_id,
    is_system_admin,
    resolve_space_reorder_workset_ids,
)
from bisheng.knowledge.domain.services.tag_library_tag_service import TagLibraryTagService
from bisheng.knowledge.domain.services.web_link_import_service import (
    KnowledgeWebLinkImportService,
    WebLinkImportResult,
)
from bisheng.knowledge.domain.upload_extensions import (
    UnsupportedUploadFileExtensionError,
    validate_knowledge_upload_file_extension,
)
from bisheng.knowledge.rag.shared_space_storage import get_shared_storage_conf
from bisheng.llm.domain import LLMService
from bisheng.message.domain.services.notification_content import build_notify_content
from bisheng.permission.domain.knowledge_space_permission_template import (
    default_permission_ids_for_relation,
)
from bisheng.permission.domain.schemas.permission_schema import (
    AuthorizeGrantItem,
    AuthorizeRevokeItem,
)
from bisheng.permission.domain.schemas.tuple_operation import TupleOperation
from bisheng.permission.domain.services.fine_grained_permission_service import (
    _LEVEL_UNSET,
    FineGrainedPermissionService,
)
from bisheng.permission.domain.services.owner_service import OwnerService
from bisheng.permission.domain.services.permission_read_context import PermissionReadContext
from bisheng.permission.domain.services.permission_service import PermissionService
from bisheng.role.domain.services.quota_service import QuotaService
from bisheng.sensitive_word.domain.schemas import SensitiveWordBusinessType
from bisheng.sensitive_word.domain.services.sensitive_word_policy_service import SensitiveWordPolicyService
from bisheng.share_link.domain.models.share_link import (
    ResourceTypeEnum as ShareResourceTypeEnum,
)
from bisheng.share_link.domain.models.share_link import (
    ShareLink,
    ShareLinkStatusEnum,
)
from bisheng.share_link.domain.repositories.implementations.share_link_repository_impl import ShareLinkRepositoryImpl
from bisheng.shougang_portal_config.domain.repositories.implementations.portal_department_repository_impl import (
    PortalDepartmentRepositoryImpl,
)
from bisheng.shougang_portal_config.domain.services.department_business_domain_service import (
    DepartmentBusinessDomainService,
)
from bisheng.shougang_portal_config.domain.services.portal_config_service import (
    ShougangPortalConfigService,
)
from bisheng.telemetry.domain.mid_table.knowledge_space_content import KnowledgeSpaceContentStat
from bisheng.user.domain.models.user import UserDao
from bisheng.user.domain.services.platform_operator import has_platform_operator_role
from bisheng.utils import get_request_ip
from bisheng.workstation.domain.services.workstation_service import WorkStationService

if TYPE_CHECKING:
    from bisheng.knowledge.domain.repositories.interfaces.department_space_binding_repository import (
        DepartmentSpaceBindingRepository,
        DepartmentSpaceRebindPlan,
    )
    from bisheng.knowledge.domain.repositories.interfaces.knowledge_document_repository import (
        KnowledgeDocumentRepository,
    )
    from bisheng.knowledge.domain.repositories.interfaces.knowledge_document_version_repository import (
        KnowledgeDocumentVersionRepository,
    )
    from bisheng.knowledge.domain.repositories.interfaces.knowledge_file_repository import (
        KnowledgeFileRepository,
    )
    from bisheng.knowledge.domain.repositories.interfaces.knowledge_file_similarity_candidate_repository import (
        KnowledgeFileSimilarityCandidateRepository,
    )
    from bisheng.knowledge.domain.repositories.interfaces.knowledge_space_scope_repository import (
        KnowledgeSpaceScopeRepository,
    )
    from bisheng.knowledge.domain.services.knowledge_document_distribution_service import (
        KnowledgeDocumentDistributionService,
    )
    from bisheng.knowledge.domain.services.knowledge_document_entry_resolver import (
        KnowledgeDocumentDurableReferenceResolver,
        KnowledgeDocumentEntryResolver,
    )
    from bisheng.knowledge.domain.services.knowledge_fulltext_search_service import (
        KnowledgeFulltextSearchService,
    )
    from bisheng.message.domain.services.message_service import MessageService
    from bisheng.user.domain.repositories.interfaces.user_repository import UserRepository


def _get_space_migrate_task() -> Any:
    from bisheng.worker.knowledge.space_migrate_worker import space_migrate_celery

    return space_migrate_celery


# Maximum number of spaces a user can subscribe to (not as creator)
_MAX_SUBSCRIBE_PER_USER = 50
SPACE_ADMIN_ASSIGNMENT_MESSAGE = "assigned_knowledge_space_admin"
SPACE_ADMIN_REVOKED_MESSAGE = "revoked_knowledge_space_admin"
SPACE_MEMBER_REMOVED_MESSAGE = "removed_knowledge_space_member"
SPACE_MADE_PRIVATE_MESSAGE = "knowledge_space_made_private"
SPACE_DELETED_MESSAGE = "knowledge_space_deleted"
FOLDER_DELETED_MESSAGE = "knowledge_folder_deleted"
_SPACE_MEMBER_ROLE_TO_RELATION = {
    UserRoleEnum.CREATOR: "owner",
    UserRoleEnum.ADMIN: "manager",
    UserRoleEnum.MEMBER: "viewer",
}
_SPACE_RELATION_LEVEL = {
    "can_read": 1,
    "can_edit": 2,
    "can_manage": 3,
    "can_delete": 4,
}
_SPACE_MEMBER_RELATION_LEVEL = {
    "viewer": 1,
    "editor": 2,
    "manager": 3,
    "owner": 4,
}

_logger = logging.getLogger(__name__)

_PERMISSION_LEVEL_TO_RELATION = {
    "owner": "owner",
    "can_manage": "manager",
    "can_edit": "editor",
    "can_read": "viewer",
}

_CHILD_PERMISSION_SCAN_BATCH_SIZE = 100
_CHILD_PERMISSION_CHECK_CONCURRENCY = 8
_UPLOAD_FILE_TO_SPACE_PERMISSION_ID = "upload_file_to_space"
_UPLOAD_FILE_TO_FOLDER_PERMISSION_ID = "upload_file_to_folder"

PORTAL_SEARCH_ES_RECALL_LIMIT = 80
PORTAL_SEARCH_VECTOR_RECALL_LIMIT = 24
PORTAL_SEARCH_FINAL_LIMIT = 50
PORTAL_SEARCH_PERMISSION_BATCH_SIZE = 50
PORTAL_LIST_CURSOR_SCAN_BATCH_SIZE = 100
PORTAL_HOT_READ_CURSOR_SCAN_BATCH_SIZE = 100
PORTAL_HOT_READ_SEARCH_FILE_ID_LIMIT = 500
PORTAL_SEARCH_OVERSAMPLE_FACTOR = 3
PORTAL_SEARCH_RRF_K = 60
PORTAL_SEARCH_ES_WEIGHT = 1.0
PORTAL_SEARCH_VECTOR_WEIGHT = 1.0
PORTAL_SEARCH_RERANK_MODEL_ID = ""
PORTAL_SEARCH_RERANK_MODEL_ID_ENV = "BISHENG_PORTAL_SEARCH_RERANK_MODEL_ID"
SHOUGANG_PORTAL_RECOMMENDATION_LATEST_SELECTED = "latest_selected"
SHOUGANG_PORTAL_QA_DISABLED_REASON = "申请后可用于问答"
_PORTAL_RECOMMENDATION_DISPLAY_PERMISSION_IDS = frozenset({"view_file"})
PORTAL_SEARCH_TITLE_MATCH_STOPWORDS = (
    "如何",
    "怎么",
    "怎样",
    "什么",
    "哪些",
    "是否",
    "有没有",
    "关于",
    "相关",
    "文档",
    "文件",
    "资料",
    "的",
)
_PORTAL_VISIBLE_SPACE_CACHE_TTL = 5.0
_PORTAL_VISIBLE_SPACE_CACHE: dict[tuple, tuple[float, list[Knowledge], dict[int, bool]]] = {}
_PORTAL_VISIBLE_SPACE_CACHE_LOCK = asyncio.Lock()

_AUDIO_FILE_EXTENSIONS = {"mp3", "wav", "m4a", "aac", "flac", "ogg"}
_VIDEO_FILE_EXTENSIONS = {"mp4", "mov", "avi", "mkv", "webm"}
_WEB_LINK_SEPARATORS = ["\n\n", "\n", "。", "\\.", "，", ",", "；", ";", "、", "\\s+", ""]
_WEB_LINK_SEPARATOR_RULES = ["after" for _ in _WEB_LINK_SEPARATORS]


@dataclass
class PortalSearchChunk:
    file_id: int
    knowledge_id: int
    canonical_document_id: int
    canonical_version_id: int
    chunk_index: int
    content_generation: int
    entry_generation: int
    content: str
    source: str
    retriever: str
    rank: int
    score: float
    metadata: dict[str, Any]


@dataclass
class PortalFileCandidate:
    file_id: int
    knowledge_id: int
    canonical_document_id: int = 0
    canonical_version_id: int = 0
    es_best_rank: int | None = None
    vector_best_rank: int | None = None
    es_best_score: float | None = None
    vector_best_score: float | None = None
    chunks: list[Any] = field(default_factory=list)
    fusion_score: float = 0.0
    rerank_score: float | None = None
    title_match_tier: int = 0
    title_match_score: float = 0.0
    title_match_reason: str = ""
    final_score: float = 0.0


@dataclass
class PortalSearchPerfContext:
    started_at: float
    stage: str = "start"
    keyword: str = ""
    sort: str = ""
    tag_enabled: bool = False
    file_ext: str = ""
    document_type: str = ""
    file_subcategory_code: str = ""
    space_count: int = 0
    es_chunk_count: int = 0
    vector_chunk_count: int = 0
    candidate_count: int = 0
    visible_candidate_count: int = 0
    final_count: int = 0
    visible_check_count: int = 0
    fast_path_public_space_count: int = 0
    rerank_model_id: str = ""
    rerank_enabled: bool = False
    rerank_attempted: bool = False
    rerank_error: str = ""
    top_results: list[dict[str, Any]] = field(default_factory=list)
    success: bool = False
    error: str = ""


_portal_search_perf_var: contextvars.ContextVar[PortalSearchPerfContext | None] = contextvars.ContextVar(
    "portal_search_perf",
    default=None,
)


def _get_portal_search_perf() -> PortalSearchPerfContext | None:
    return _portal_search_perf_var.get()


def _set_portal_search_stage(stage: str) -> None:
    perf = _get_portal_search_perf()
    if perf is not None:
        perf.stage = stage


def _increment_portal_search_perf(field: str, amount: int = 1) -> None:
    perf = _get_portal_search_perf()
    if perf is not None:
        setattr(perf, field, getattr(perf, field) + amount)


@dataclass(frozen=True)
class FileSyncTargetAccess:
    root_space_ids: set[int] | None
    selectable_folder_ids: set[int] | None
    visible_folder_ids: set[int] | None
    folder_space_ids: set[int] | None


@dataclass(frozen=True)
class FileSyncTargetSpaceItem:
    id: int
    name: str
    space_type: str
    selectable: bool
    has_children: bool
    business_domain_codes: tuple[str, ...] = ()


@dataclass(frozen=True)
class FileSyncTargetSpacePage:
    items: list[FileSyncTargetSpaceItem]
    has_more: bool
    next_cursor: str | None


@dataclass(frozen=True)
class FileSyncTargetFolderItem:
    id: int
    name: str
    selectable: bool
    has_children: bool


@dataclass(frozen=True)
class FileSyncTargetFolderPage:
    items: list[FileSyncTargetFolderItem]
    has_more: bool
    next_cursor: str | None


@dataclass(frozen=True)
class FileSyncTargetDisplayData:
    knowledge_id: int
    knowledge_name: str | None
    folder_id: int | None
    folder_path: list[tuple[int, str]]
    stale: bool


@dataclass(frozen=True)
class FavoriteDeletePlan:
    expanded_file_ids: list[int]
    version_ids: list[int]
    document_ids: list[int]


@dataclass(frozen=True)
class PortalDiscoveryResult:
    discoverable_space_ids: list[int]
    explicitly_visible_space_ids: list[int]
    explicitly_visible_file_ids: list[int]
    explicit_file_space_by_id: dict[int, int]
    grant_parent_space_ids: list[int]
    query_space_ids: list[int]
    space_kind_by_id: dict[int, str]
    snapshot: str


async def _require_not_write_frozen(tenant_id: int) -> None:
    """F4: Block SPACE writes when the tenant is frozen for shared-storage migration.

    Raises ``SharedStorageContractError(TENANT_WRITE_FROZEN)`` when the tenant's
    routing table has ``write_frozen=True`` AND the config setting
    ``migration_write_block_enabled`` is True (spec 7.4 / risk R17).

    This guard is deliberately at the application layer rather than only in the
    vector writer, so that file upload and space creation are blocked before
    any I/O or DB writes occur.
    """
    from bisheng.knowledge.domain.contracts.errors import (
        SharedStorageContractError,
        SharedStorageErrorCode,
    )

    conf = get_shared_storage_conf()
    if not conf.migration_write_block_enabled:
        return
    row = await KnowledgeSpaceSharedStorageRoutingDao.aget_by_tenant(int(tenant_id))
    if row is not None and bool(row.write_frozen):
        raise SharedStorageContractError(
            SharedStorageErrorCode.TENANT_WRITE_FROZEN,
            f"tenant {tenant_id} SPACE writes are frozen for migration",
            tenant_id=int(tenant_id),
        )


class KnowledgeSpaceService(KnowledgeUtils):
    """Service for Knowledge Space operations.
    Instance-based; each method receives login_user as an argument.
    All business logic is async; DB access is delegated to DAO classes.
    """

    def __init__(self, request: Request, login_user: UserPayload):
        self.request = request
        self.login_user = login_user
        self.message_service: MessageService | None = None
        self.approval_gate: ApprovalGate | None = None
        # Injected by DI factory after construction (same pattern as message_service).
        # When set, list_space_children will exclude non-primary version files and
        # return version enrichment fields.
        self.version_repo: KnowledgeDocumentVersionRepository | None = None
        # Injected by DI factory alongside version_repo. Used by the version-link
        # cascade during file deletion to clear the logical-document anchor
        # whenever the whole chain (or its primary) gets removed.
        self.doc_repo: KnowledgeDocumentRepository | None = None
        self.similar_candidate_repo: KnowledgeFileSimilarityCandidateRepository | None = None
        self.knowledge_file_repo: KnowledgeFileRepository | None = None
        self.user_repository: UserRepository | None = None
        self.knowledge_fulltext_search_service: KnowledgeFulltextSearchService | None = None
        self.department_space_binding_repo: DepartmentSpaceBindingRepository | None = None
        self.knowledge_space_scope_repo: KnowledgeSpaceScopeRepository | None = None
        self._created_space_scope_by_id: dict[
            int,
            tuple[KnowledgeSpaceLevelEnum, KnowledgeSpaceOwnerTypeEnum, int],
        ] = {}
        # space_id -> whether the current user may download files in that space.
        # Derived from the same per-space effective-permission pass used for portal
        # search visibility, so it never drifts from actual download enforcement.
        # Populated by _get_shougang_portal_visible_search_spaces and read back when
        # building each portal file item's can_download flag.
        self._portal_space_download_map: dict[int, bool] = {}
        # file_id -> whether the current user may download that specific file,
        # captured file-level (respects the actual granted permissions, no tier
        # fallback) during the per-file visibility check, so search matches preview.
        self._portal_file_download_map: dict[int, bool] = {}
        self._portal_file_access_decision_map: dict[int, Any] = {}
        self._portal_discovery_result: PortalDiscoveryResult | None = None
        self._portal_explicit_file_ids: set[int] = set()
        self._portal_grant_parent_space_ids: set[int] = set()
        self._portal_space_kind_map: dict[int, str] = {}
        # 登录检索阶段不解析部门文件权限；这些文件在详情、收藏或下载时再校验。
        self._portal_unchecked_department_file_ids: set[int] = set()
        self._entry_permission_ids_by_file: dict[int, set[str]] = {}
        self.department_file_view_access_service = None
        self.department_file_view_lifecycle_service = None
        self.document_distribution_service: KnowledgeDocumentDistributionService | None = None
        self.knowledge_space_retirement_service = None
        self.document_entry_resolver: KnowledgeDocumentEntryResolver | None = None
        self.document_durable_reference_resolver: KnowledgeDocumentDurableReferenceResolver | None = None

    @staticmethod
    def _split_distribution_entries(
        files: list[KnowledgeFile],
    ) -> tuple[list[KnowledgeFile], list[KnowledgeFile]]:
        """分发入口由状态机处理: 管理入口退回或整文档回收, 普通文件直接回收。"""
        live_statuses = {
            KnowledgeFileEntryStatus.PREPARING.value,
            KnowledgeFileEntryStatus.ACTIVE.value,
            KnowledgeFileEntryStatus.DELETING.value,
            KnowledgeFileEntryStatus.INVALID.value,
        }
        distribution: list[KnowledgeFile] = []
        ordinary: list[KnowledgeFile] = []
        for item in files:
            is_entry = (
                item.reference_document_id is not None
                or item.entry_type == KnowledgeFileEntryType.PROJECTION_TOMBSTONE.value
            )
            if is_entry and item.entry_status in live_statuses:
                distribution.append(item)
            else:
                ordinary.append(item)
        return distribution, ordinary

    @staticmethod
    def _ensure_container_has_no_distribution_entries(
        files: list[KnowledgeFile],
    ) -> None:
        protected_statuses = {
            KnowledgeFileEntryStatus.PREPARING.value,
            KnowledgeFileEntryStatus.ACTIVE.value,
            KnowledgeFileEntryStatus.DELETING.value,
        }
        if any(
            (
                file.reference_document_id is not None
                or file.entry_type == KnowledgeFileEntryType.PROJECTION_TOMBSTONE.value
            )
            and file.entry_status in protected_statuses
            for file in files
        ):
            raise KnowledgeDocumentStateConflictError()

    async def _enqueue_container_distribution_cleanup(
        self,
        *,
        tenant_id: int,
        space_id: int,
        folder_prefix: str | None = None,
    ) -> None:
        try:
            from bisheng.worker.knowledge.document_projection import (
                enqueue_container_distribution_cleanup,
            )

            enqueue_container_distribution_cleanup(
                tenant_id=tenant_id,
                space_id=space_id,
                folder_prefix=folder_prefix,
            )
        except Exception:
            logger.exception(
                "F098 container cleanup enqueue failed: tenant_id=%s space_id=%s prefix=%s",
                tenant_id,
                space_id,
                folder_prefix,
            )

    async def _enqueue_document_distribution_projection(
        self,
        *,
        tenant_id: int,
        entry_ids: list[int] | None,
    ) -> None:
        try:
            from bisheng.worker.knowledge.document_projection import (
                enqueue_document_projection_entries,
            )

            enqueue_document_projection_entries(
                tenant_id=tenant_id,
                entry_ids=entry_ids,
            )
        except Exception:
            # The DB state remains the recovery source; Beat will rediscover due rows.
            logger.exception(
                "F059 projection enqueue failed after lifecycle transition: tenant_id=%s entry_ids=%s",
                tenant_id,
                entry_ids,
            )

    async def _handle_distribution_file_delete(
        self,
        file_record: KnowledgeFile,
    ) -> bool:
        from bisheng.knowledge.domain.services.knowledge_document_distribution_service import (
            KnowledgeDocumentDistributionError,
        )

        if file_record.reference_document_id is None:
            return False
        if file_record.entry_status == KnowledgeFileEntryStatus.INVALID.value:
            if self.document_distribution_service is None:
                raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")
            try:
                await self.document_distribution_service.remove_invalid_entry(
                    tenant_id=int(file_record.tenant_id),
                    document_id=int(file_record.reference_document_id),
                    entry_id=int(file_record.id),
                )
            except KnowledgeDocumentDistributionError as exc:
                raise KnowledgeDocumentStateConflictError() from exc
            await self._enqueue_document_distribution_projection(
                tenant_id=int(file_record.tenant_id),
                entry_ids=[int(file_record.id)],
            )
            return True
        if file_record.entry_status != KnowledgeFileEntryStatus.ACTIVE.value:
            raise KnowledgeDocumentStateConflictError()
        if self.document_distribution_service is None:
            raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")

        try:
            if file_record.entry_type == KnowledgeFileEntryType.PUBLISH.value:
                await self.document_distribution_service.remove_publish_entry(
                    tenant_id=int(file_record.tenant_id),
                    document_id=int(file_record.reference_document_id),
                    publish_entry_id=int(file_record.id),
                )
                await self._enqueue_document_distribution_projection(
                    tenant_id=int(file_record.tenant_id),
                    entry_ids=[int(file_record.id)],
                )
                return True
            if file_record.entry_type == KnowledgeFileEntryType.SHARE.value:
                await self.document_distribution_service.remove_share_entry(
                    tenant_id=int(file_record.tenant_id),
                    document_id=int(file_record.reference_document_id),
                    share_entry_id=int(file_record.id),
                    actor_entry_id=int(file_record.id),
                    operator_user_id=int(self.login_user.user_id),
                    operator_user_name=str(self.login_user.user_name),
                )
                await self._enqueue_document_distribution_projection(
                    tenant_id=int(file_record.tenant_id),
                    entry_ids=[int(file_record.id)],
                )
                return True
            if file_record.entry_type == KnowledgeFileEntryType.MANAGER.value:
                result = await self.document_distribution_service.delete_manager(
                    tenant_id=int(file_record.tenant_id),
                    document_id=int(file_record.reference_document_id),
                    manager_file_id=int(file_record.id),
                    actor_id=int(self.login_user.user_id),
                    actor_name=str(self.login_user.user_name),
                )
                logger.info(
                    "F059 manager delete transition tenant_id={} "
                    "document_id={} manager_entry_id={} action={} "
                    "idempotent={}",
                    file_record.tenant_id,
                    result.document_id,
                    result.manager_file_id,
                    result.action,
                    result.idempotent,
                )
                await self._enqueue_document_distribution_projection(
                    tenant_id=int(file_record.tenant_id),
                    entry_ids=None,
                )
                return True
        except KnowledgeDocumentDistributionError as exc:
            raise KnowledgeDocumentStateConflictError() from exc

        raise KnowledgeDocumentEntryTypeInvalidError()

    async def _preflight_distribution_file_delete(
        self,
        file_record: KnowledgeFile,
    ) -> bool:
        if file_record.reference_document_id is None:
            return False
        if file_record.entry_status == KnowledgeFileEntryStatus.INVALID.value and file_record.entry_type in {
            KnowledgeFileEntryType.PUBLISH.value,
            KnowledgeFileEntryType.SHARE.value,
        }:
            if self.document_distribution_service is None:
                raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")
            return True
        if self.document_distribution_service is None:
            raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")

        from bisheng.knowledge.domain.services.knowledge_document_distribution_service import (
            KnowledgeDocumentDistributionError,
        )

        try:
            await self.document_distribution_service.preflight_delete_entry(
                tenant_id=int(file_record.tenant_id),
                document_id=int(file_record.reference_document_id),
                entry_id=int(file_record.id),
            )
        except KnowledgeDocumentDistributionError as exc:
            raise KnowledgeDocumentStateConflictError() from exc
        return True

    async def _preflight_folder_delete(
        self,
        *,
        space_id: int,
        folder_id: int,
    ) -> None:
        folder = await self._get_folder_for_action(space_id, folder_id)
        await self._require_permission_id(
            "folder",
            folder_id,
            "delete_folder",
            space_id=space_id,
        )
        prefix = f"{folder.file_level_path}/{folder.id}"
        children = await SpaceFileDao.get_children_by_prefix(
            folder.knowledge_id,
            prefix,
        )
        for child in children:
            if child.file_type == FileType.DIR.value:
                await self._require_permission_id(
                    "folder",
                    int(child.id),
                    "delete_folder",
                    space_id=space_id,
                )
            else:
                await self._require_permission_id(
                    "knowledge_file",
                    int(child.id),
                    "delete_file",
                    space_id=space_id,
                )

    _PREFLIGHT_SAMPLE_LIMIT = 5

    async def _container_children(
        self,
        *,
        space_id: int,
        folder: KnowledgeFile | None,
    ) -> list[KnowledgeFile]:
        if folder is None:
            async with get_async_db_session() as session:
                result = await session.exec(select(KnowledgeFile).where(KnowledgeFile.knowledge_id == space_id))
                return list(result.all())
        prefix = f"{folder.file_level_path}/{folder.id}"
        return await SpaceFileDao.get_children_by_prefix(space_id, prefix)

    async def preflight_container_delete(
        self,
        *,
        space_id: int,
        folder_id: int | None = None,
    ) -> dict:
        """只读预览容器删除: 管理文档退回或回收, 发布及分享引用移除。"""
        from bisheng.knowledge.domain.services.knowledge_document_distribution_service import (
            KnowledgeDocumentDistributionError,
        )

        if folder_id is None:
            space = await KnowledgeDao.aquery_by_id(space_id)
            if not space or space.type != KnowledgeTypeEnum.SPACE.value:
                raise SpaceNotFoundError()
            await self._require_permission_id("knowledge_space", space_id, "delete_space")
            folder = None
        else:
            folder = await self._get_folder_for_action(space_id, folder_id)
            await self._require_permission_id(
                "folder",
                folder_id,
                "delete_folder",
                space_id=space_id,
            )

        children = await self._container_children(space_id=space_id, folder=folder)
        distribution, ordinary = self._split_distribution_entries(children)

        soft_link_count = sum(1 for item in distribution if item.entry_type == KnowledgeFileEntryType.PUBLISH.value)
        share_count = sum(1 for item in distribution if item.entry_type == KnowledgeFileEntryType.SHARE.value)
        managers = [
            item
            for item in distribution
            if item.entry_type == KnowledgeFileEntryType.MANAGER.value
            and item.entry_status == KnowledgeFileEntryStatus.ACTIVE.value
        ]

        rollback_files: list[KnowledgeFile] = []
        permanent_count = 0
        recycled_manager_count = 0
        for manager in managers:
            action = "final_delete"
            if self.document_distribution_service is not None:
                try:
                    action = await self.document_distribution_service.preflight_delete_entry(
                        tenant_id=int(manager.tenant_id),
                        document_id=int(manager.reference_document_id),
                        entry_id=int(manager.id),
                    )
                except KnowledgeDocumentDistributionError:
                    # An unresolvable chain cannot roll back, so report the
                    # harsher outcome rather than promising a safe landing.
                    action = "final_delete"
            if action == "rollback":
                rollback_files.append(manager)
            elif action == "recycle":
                recycled_manager_count += 1
            else:
                permanent_count += 1

        return {
            "rollback_count": len(rollback_files),
            "permanent_delete_count": permanent_count,
            "soft_link_count": soft_link_count,
            "share_count": share_count,
            "recyclable_count": sum(1 for item in ordinary if item.file_type != FileType.DIR.value)
            + recycled_manager_count,
            "irreversible": bool(rollback_files or soft_link_count or share_count or permanent_count),
            "rollback_samples": [
                {"file_id": int(item.id), "file_name": str(item.file_name or "")}
                for item in rollback_files[: self._PREFLIGHT_SAMPLE_LIMIT]
            ],
        }

    @staticmethod
    def _require_distribution_manager(
        file_record: KnowledgeFile,
    ) -> None:
        if (
            file_record.reference_document_id is None
            or file_record.entry_type != KnowledgeFileEntryType.MANAGER.value
            or file_record.entry_status != KnowledgeFileEntryStatus.ACTIVE.value
        ):
            raise KnowledgeDocumentManagerRequiredError()

    async def list_document_share_entries(
        self,
        *,
        source_file_id: int,
    ) -> dict:
        source = await self._get_file_for_action(source_file_id)
        await self._require_permission_id(
            "knowledge_file",
            source_file_id,
            "share_file",
            space_id=int(source.knowledge_id),
        )
        self._require_distribution_manager(source)
        if self.document_distribution_service is None:
            raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")

        entries = await self.document_distribution_service.file_repository.find_distribution_entries_by_document_id(
            int(source.reference_document_id),
            statuses={
                KnowledgeFileEntryStatus.ACTIVE.value,
                KnowledgeFileEntryStatus.DELETING.value,
            },
        )
        shares = [entry for entry in entries if entry.entry_type == KnowledgeFileEntryType.SHARE.value]
        spaces = await KnowledgeDao.aget_list_by_ids(sorted({int(entry.knowledge_id) for entry in shares}))
        space_names = {int(space.id): str(space.name or "") for space in spaces}
        data = [
            {
                "entry_id": int(entry.id),
                "target_space_id": int(entry.knowledge_id),
                "target_space_name": space_names.get(int(entry.knowledge_id)),
                "allow_download": bool(entry.allow_download),
                "entry_status": str(entry.entry_status),
                "cleanup_status": (
                    "active"
                    if entry.entry_status == KnowledgeFileEntryStatus.ACTIVE.value
                    else "failed"
                    if entry.projection_status == KnowledgeFileProjectionStatus.FAILED.value
                    else "pending"
                ),
                "create_time": (entry.create_time.isoformat() if entry.create_time is not None else None),
            }
            for entry in shares
        ]
        return {"data": data, "total": len(data)}

    async def revoke_document_share(
        self,
        *,
        source_file_id: int,
        share_entry_id: int,
    ) -> dict:
        source = await self._get_file_for_action(source_file_id)
        await self._require_permission_id(
            "knowledge_file",
            source_file_id,
            "share_file",
            space_id=int(source.knowledge_id),
        )
        self._require_distribution_manager(source)
        if self.document_distribution_service is None:
            raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")

        from bisheng.knowledge.domain.services.knowledge_document_distribution_service import (
            KnowledgeDocumentDistributionError,
        )

        try:
            result = await self.document_distribution_service.remove_share_entry(
                tenant_id=int(source.tenant_id),
                document_id=int(source.reference_document_id),
                share_entry_id=int(share_entry_id),
                actor_entry_id=int(source.id),
                operator_user_id=int(self.login_user.user_id),
                operator_user_name=str(self.login_user.user_name),
            )
        except KnowledgeDocumentDistributionError as exc:
            raise KnowledgeDocumentStateConflictError() from exc
        await self._enqueue_document_distribution_projection(
            tenant_id=int(source.tenant_id),
            entry_ids=[int(share_entry_id)],
        )
        return {
            "document_id": int(result.document_id),
            "share_entry_id": int(result.share_entry_id),
            "idempotent": bool(result.idempotent),
        }

    async def _resolve_document_entry(
        self,
        file_record: KnowledgeFile,
        *,
        required_capability: str | None = None,
    ):
        if self.document_entry_resolver is None:
            if file_record.reference_document_id is not None:
                raise KnowledgeDocumentStateConflictError(msg="文档入口解析服务不可用")
            return None

        from bisheng.knowledge.domain.services.knowledge_document_entry_resolver import (
            KnowledgeDocumentEntryResolutionError,
        )

        try:
            resolved = await self.document_entry_resolver.resolve(
                tenant_id=int(self.login_user.tenant_id),
                space_id=int(file_record.knowledge_id),
                file_id=int(file_record.id),
            )
        except KnowledgeDocumentEntryResolutionError as exc:
            resolved = await self._resolve_replaced_publish_entry(file_record)
            if resolved is None:
                raise SpaceFileNotFoundError() from exc
        if required_capability and not bool(getattr(resolved.capabilities, required_capability, False)):
            if required_capability == "can_download":
                raise KnowledgeDocumentDownloadDeniedError()
            raise SpacePermissionDeniedError()
        return resolved

    async def _resolve_replaced_publish_entry(self, file_record: KnowledgeFile):
        """Open the current publish card when a stored id points at a retired one."""
        durable = getattr(self, "document_durable_reference_resolver", None)
        if durable is None:
            return None
        from bisheng.knowledge.domain.services.knowledge_document_entry_resolver import (
            KnowledgeDocumentEntryResolutionError,
        )

        try:
            return await durable.resolve(
                tenant_id=int(self.login_user.tenant_id),
                requested_space_id=int(file_record.knowledge_id),
                durable_file_id=int(file_record.id),
                require_view_permission=True,
            )
        except KnowledgeDocumentEntryResolutionError:
            return None

    async def _resolve_shougang_portal_content_entry(
        self,
        file_record: KnowledgeFile,
        *,
        required_capability: str,
    ):
        resolved = await self._resolve_document_entry(file_record)
        if resolved is None or bool(getattr(resolved.capabilities, required_capability, False)):
            return resolved
        if required_capability not in {"can_view", "can_preview"}:
            raise SpacePermissionDeniedError()

        # 专家问答放行写在 decision map 里. 文档入口的 can_preview 仍是 false,
        # 再走部门权限会把已允许的预览打成无权限. 下载不走这里.
        from bisheng.knowledge.domain.services.expert_qa_content_preview import (
            grant_expert_qa_content_preview,
        )

        qa_granted = grant_expert_qa_content_preview(
            resolved,
            self._portal_file_access_decision_map.get(int(file_record.id)),
            required_capability,
        )
        if qa_granted is not None:
            return qa_granted

        access_service = self.department_file_view_access_service
        if access_service is None:
            raise RuntimeError("DepartmentFileViewAccessService 未注入")
        decision = await access_service.evaluate_file(
            login_user=self.login_user,
            file=file_record,
        )
        if not decision.allowed:
            space = await KnowledgeDao.aquery_by_id(int(file_record.knowledge_id))
            if space and await self._can_dept_admin_preview_member_personal_space(space):
                if resolved is None:
                    return None
                capabilities = resolved.capabilities.model_copy(
                    update={
                        "can_view": True,
                        "can_preview": True,
                    }
                )
                return resolved.model_copy(update={"capabilities": capabilities})
            raise SpacePermissionDeniedError()

        capabilities = resolved.capabilities.model_copy(
            update={
                "can_view": True,
                "can_preview": True,
            }
        )
        return resolved.model_copy(update={"capabilities": capabilities})

    async def _require_document_content_manager(
        self,
        file_record: KnowledgeFile,
    ):
        """Require the active manager entry before changing canonical content."""
        if (
            getattr(file_record, "reference_document_id", None) is None
            and getattr(file_record, "entry_type", None) is None
        ):
            return None
        if getattr(file_record, "entry_type", None) != KnowledgeFileEntryType.MANAGER.value:
            raise KnowledgeDocumentManagerRequiredError()

        resolved = await self._resolve_document_entry(file_record)
        if (
            resolved is None
            or resolved.entry_type != KnowledgeFileEntryType.MANAGER.value
            or int(resolved.entry_file_id) != int(resolved.manager_file_id or 0)
            or int(resolved.content_file_id) != int(resolved.entry_file_id)
        ):
            raise KnowledgeDocumentManagerRequiredError()
        if not resolved.capabilities.can_edit_content:
            raise SpacePermissionDeniedError()
        return resolved

    async def _require_file_metadata_edit_permission(
        self,
        file_record: KnowledgeFile,
    ):
        """Gate metadata edits (encoding, tags) for non-distribution files.

        Distribution manager entries keep the canonical content-manager gate.
        Ordinary files follow upload permission on the file's own parent
        container (folder when present, otherwise the space), matching the
        portal UI and ``update_file_encoding``.
        """
        resolved = await self._require_document_content_manager(file_record)
        if resolved is not None:
            return resolved

        ancestor_folder_ids = [int(part) for part in (file_record.file_level_path or "").split("/") if part]
        parent_folder_id = ancestor_folder_ids[-1] if ancestor_folder_ids else None
        if parent_folder_id:
            await self._require_permission_id(
                "folder",
                parent_folder_id,
                _UPLOAD_FILE_TO_FOLDER_PERMISSION_ID,
                space_id=file_record.knowledge_id,
            )
        else:
            await self._require_permission_id(
                "knowledge_space",
                file_record.knowledge_id,
                _UPLOAD_FILE_TO_SPACE_PERMISSION_ID,
            )
        return None

    async def _mark_document_content_changed(
        self,
        file_record: KnowledgeFile,
    ) -> None:
        if file_record.reference_document_id is None:
            return
        if self.document_distribution_service is None:
            raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")
        try:
            await self.document_distribution_service.touch_manager_content(
                tenant_id=int(file_record.tenant_id),
                document_id=int(file_record.reference_document_id),
                manager_file_id=int(file_record.id),
            )
        except Exception as exc:
            raise KnowledgeDocumentStateConflictError() from exc
        await self._enqueue_document_distribution_projection(
            tenant_id=int(file_record.tenant_id),
            entry_ids=None,
        )

    async def require_rebuild_content_manager(
        self,
        *,
        space_id: int,
        file_id: int,
    ) -> None:
        """Fail closed when a reparse request targets a non-manager entry.

        Ordinary files keep the legacy knowledge-space permission path in
        ``KnowledgeService.rebuild_knowledge_file``. Distributed documents
        must additionally pass the canonical manager gate here.
        """
        file_record = await self._get_file_for_action(
            file_id,
            space_id=space_id,
        )
        await self._require_document_content_manager(file_record)

    async def resolve_shougang_portal_download_content(
        self,
        *,
        space_id: int,
        file_id: int,
    ) -> KnowledgeFile:
        _, content = await self.resolve_shougang_portal_download_reference(
            space_id=space_id,
            file_id=file_id,
        )
        return content

    async def resolve_shougang_portal_download_reference(
        self,
        *,
        space_id: int,
        file_id: int,
        external_share_grant: bool = False,
    ) -> tuple[KnowledgeFile, KnowledgeFile]:
        from bisheng.knowledge.domain.services.knowledge_document_entry_resolver import (
            KnowledgeDocumentEntryResolutionError,
        )

        if self.document_durable_reference_resolver is None:
            entry = await self._get_file_for_action(
                file_id,
                space_id=space_id,
            )
            resolved = await self._resolve_document_entry(
                entry,
                required_capability=(None if external_share_grant else "can_download"),
            )
        else:
            try:
                resolved = await self.document_durable_reference_resolver.resolve(
                    tenant_id=int(self.login_user.tenant_id),
                    requested_space_id=int(space_id),
                    durable_file_id=int(file_id),
                    require_view_permission=not external_share_grant,
                )
            except KnowledgeDocumentEntryResolutionError as exc:
                raise SpaceFileNotFoundError() from exc
            entry = await KnowledgeFileDao.query_by_id(int(resolved.entry_file_id))
            if entry is None:
                raise SpaceFileNotFoundError()
            if not external_share_grant and not resolved.capabilities.can_download:
                raise KnowledgeDocumentDownloadDeniedError()

        if resolved is None:
            return entry, entry
        content = (
            entry
            if int(resolved.content_file_id) == int(entry.id)
            else await KnowledgeFileDao.query_by_id(int(resolved.content_file_id))
        )
        if content is None:
            raise SpaceFileNotFoundError()
        return entry, content

    @staticmethod
    def _coerce_file_sync_permission_ids(values: list[str] | None) -> set[int] | None:
        if values is None:
            return None
        result: set[int] = set()
        for value in values:
            try:
                parsed = int(value)
            except (TypeError, ValueError):
                continue
            if parsed > 0:
                result.add(parsed)
        return result

    @staticmethod
    def _expand_file_sync_folder_visibility(
        selectable_folders: list[KnowledgeFile],
    ) -> tuple[set[int], set[int], set[int]]:
        selectable_ids: set[int] = set()
        visible_ids: set[int] = set()
        space_ids: set[int] = set()
        for folder in selectable_folders:
            if folder.id is None:
                continue
            folder_id = int(folder.id)
            selectable_ids.add(folder_id)
            visible_ids.add(folder_id)
            visible_ids.update(
                int(part) for part in str(folder.file_level_path or "").split("/") if part.isdigit() and int(part) > 0
            )
            space_ids.add(int(folder.knowledge_id))
        return selectable_ids, visible_ids, space_ids

    @classmethod
    async def _file_sync_upload_allowed(
        cls,
        login_user: UserPayload,
        object_type: str,
        object_id: int,
        *,
        lineage: list[tuple[str, int]],
        read_context: PermissionReadContext | None = None,
    ) -> bool:
        is_folder = object_type == "folder"
        permissions = await FineGrainedPermissionService.get_effective_permission_ids_async(
            login_user,
            object_type,
            object_id,
            lineage=lineage,
            nearest_binding_wins=is_folder,
            use_permission_level_fallback=not is_folder,
            read_context=read_context,
        )
        upload_permission = _UPLOAD_FILE_TO_FOLDER_PERMISSION_ID if is_folder else _UPLOAD_FILE_TO_SPACE_PERMISSION_ID
        return upload_permission in permissions

    @classmethod
    async def _file_sync_uploadable_ids(
        cls,
        *,
        login_user: UserPayload,
        object_type: str,
        lineages: dict[int, list[tuple[str, int]]],
        read_context: PermissionReadContext,
    ) -> set[int]:
        allowed_ids: set[int] = set()
        ids = list(lineages)
        for start in range(0, len(ids), 16):
            batch = ids[start : start + 16]
            tasks = [
                asyncio.create_task(
                    cls._file_sync_upload_allowed(
                        login_user,
                        object_type,
                        object_id,
                        lineage=lineages[object_id],
                        read_context=read_context,
                    )
                )
                for object_id in batch
            ]
            try:
                decisions = await asyncio.gather(*tasks)
                allowed_ids.update(object_id for object_id, allowed in zip(batch, decisions, strict=True) if allowed)
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                # 主异常继续传播, 这里仅回收同批任务。
                await asyncio.gather(*tasks, return_exceptions=True)
        return allowed_ids

    @classmethod
    async def _load_file_sync_target_access(
        cls,
        *,
        login_user: UserPayload,
        knowledge_repository: KnowledgeRepositoryImpl,
        file_repository: KnowledgeFileRepositoryImpl,
        candidate_spaces: list[tuple[Knowledge, str]] | None = None,
        keyword: str | None = None,
    ) -> FileSyncTargetAccess:
        if candidate_spaces is None:
            candidate_spaces = []
            after = None
            while True:
                rows = await knowledge_repository.find_file_sync_spaces(
                    allowed_space_ids=None,
                    keyword=keyword,
                    after=after,
                    limit=200,
                )
                candidate_spaces.extend(rows)
                if len(rows) < 200:
                    break
                last_space, last_level = rows[-1]
                after = (0 if last_level == "public" else 1, str(last_space.name or ""), int(last_space.id))
        space_ids = {int(space.id) for space, _ in candidate_spaces}
        if not space_ids:
            return FileSyncTargetAccess(set(), set(), set(), set())

        folders = await file_repository.find_file_sync_folder_candidates(space_ids=space_ids)
        context = PermissionReadContext(tenant_id=login_user.tenant_id, user_id=login_user.user_id)
        context.spaces = {int(space.id): space for space, _ in candidate_spaces}
        context.scopes = {int(space.id): SimpleNamespace(level=level) for space, level in candidate_spaces}
        context.files = {int(folder.id): folder for folder in folders}
        try:
            root_space_ids = await cls._file_sync_uploadable_ids(
                login_user=login_user,
                object_type="knowledge_space",
                lineages={space_id: [("knowledge_space", space_id)] for space_id in space_ids},
                read_context=context,
            )
            folder_ids = await cls._file_sync_uploadable_ids(
                login_user=login_user,
                object_type="folder",
                lineages={
                    int(folder.id): cls._build_item_lineage(folder, int(folder.knowledge_id)) for folder in folders
                },
                read_context=context,
            )
        finally:
            await context.close()
        selectable_ids, visible_ids, folder_space_ids = cls._expand_file_sync_folder_visibility(
            [folder for folder in folders if int(folder.id) in folder_ids],
        )
        return FileSyncTargetAccess(
            root_space_ids=root_space_ids,
            selectable_folder_ids=selectable_ids,
            visible_folder_ids=visible_ids,
            folder_space_ids=folder_space_ids,
        )

    @classmethod
    async def list_file_sync_target_spaces(
        cls,
        *,
        login_user: UserPayload,
        cursor: str | None,
        page_size: int,
        keyword: str | None,
    ) -> FileSyncTargetSpacePage:
        context = (
            "developer-token-file-sync-spaces"
            f"|tenant={get_current_tenant_id()}|user={login_user.user_id}|keyword={keyword or ''}"
        )
        cursor_key = decode_cursor(
            cursor,
            expected_key_len=3,
            expected_context=context,
        )
        after = None
        if cursor_key is not None:
            try:
                after = (int(cursor_key[0]), str(cursor_key[1]), int(cursor_key[2]))
            except (TypeError, ValueError) as exc:
                raise CursorDecodeError("file sync space cursor key is invalid") from exc

        async with get_async_db_session() as session:
            knowledge_repository = KnowledgeRepositoryImpl(session)
            file_repository = KnowledgeFileRepositoryImpl(session)
            access = await cls._load_file_sync_target_access(
                login_user=login_user,
                knowledge_repository=knowledge_repository,
                file_repository=file_repository,
                keyword=keyword,
            )
            if access.root_space_ids is None or access.folder_space_ids is None:
                allowed_space_ids = None
            else:
                allowed_space_ids = access.root_space_ids | access.folder_space_ids
            rows = await knowledge_repository.find_file_sync_spaces(
                allowed_space_ids=allowed_space_ids,
                keyword=keyword,
                after=after,
                limit=page_size + 1,
            )
            page_rows = list(rows[:page_size])
            page_space_ids = {int(space.id) for space, _level in page_rows if space.id is not None}
            spaces_with_children = await file_repository.find_file_sync_space_ids_with_folders(
                space_ids=page_space_ids,
                visible_folder_ids=access.visible_folder_ids,
            )

        items = [
            FileSyncTargetSpaceItem(
                id=int(space.id),
                name=str(space.name or ""),
                space_type=level,
                selectable=access.root_space_ids is None or int(space.id) in access.root_space_ids,
                has_children=int(space.id) in spaces_with_children,
                business_domain_codes=tuple(
                    code
                    for value in (getattr(space, "business_domain_codes", None) or [])
                    if (code := normalize_business_domain_code(value)) is not None
                ),
            )
            for space, level in page_rows
        ]
        has_more = len(rows) > page_size
        next_cursor = None
        if has_more and page_rows:
            last_space, last_level = page_rows[-1]
            level_rank = 0 if last_level == KnowledgeSpaceLevelEnum.PUBLIC.value else 1
            next_cursor = encode_cursor(
                [level_rank, str(last_space.name or ""), int(last_space.id)],
                context=context,
            )
        return FileSyncTargetSpacePage(
            items=items,
            has_more=has_more,
            next_cursor=next_cursor,
        )

    @classmethod
    async def list_file_sync_target_folders(
        cls,
        *,
        login_user: UserPayload,
        knowledge_id: int,
        parent_id: int | None,
        cursor: str | None,
        page_size: int,
    ) -> FileSyncTargetFolderPage:
        context = (
            "developer-token-file-sync-folders"
            f"|tenant={get_current_tenant_id()}|user={login_user.user_id}"
            f"|space={knowledge_id}|parent={parent_id or 0}"
        )
        cursor_key = decode_cursor(
            cursor,
            expected_key_len=2,
            expected_context=context,
        )
        after = None
        if cursor_key is not None:
            try:
                after = (str(cursor_key[0]), int(cursor_key[1]))
            except (TypeError, ValueError) as exc:
                raise CursorDecodeError("file sync folder cursor key is invalid") from exc

        async with get_async_db_session() as session:
            knowledge_repository = KnowledgeRepositoryImpl(session)
            file_repository = KnowledgeFileRepositoryImpl(session)
            spaces = await knowledge_repository.find_file_sync_spaces_by_ids({knowledge_id})
            if not spaces:
                raise SpaceNotFoundError()
            access = await cls._load_file_sync_target_access(
                login_user=login_user,
                knowledge_repository=knowledge_repository,
                file_repository=file_repository,
                candidate_spaces=list(spaces),
            )
            parent_path = ""
            if parent_id is not None:
                parent_records = await file_repository.find_file_sync_folders_by_ids({parent_id})
                parent = parent_records[0] if parent_records else None
                if (
                    parent is None
                    or int(parent.knowledge_id) != knowledge_id
                    or (access.visible_folder_ids is not None and parent_id not in access.visible_folder_ids)
                ):
                    raise SpaceFolderNotFoundError()
                parent_path = f"{parent.file_level_path or ''}/{parent_id}"

            rows = await file_repository.list_file_sync_direct_children(
                knowledge_id=knowledge_id,
                parent_path=parent_path,
                visible_folder_ids=access.visible_folder_ids,
                after=after,
                limit=page_size + 1,
            )
            page_rows = list(rows[:page_size])
            child_paths = {
                f"{folder.file_level_path or ''}/{int(folder.id)}" for folder in page_rows if folder.id is not None
            }
            paths_with_children = await file_repository.find_file_sync_parent_paths_with_children(
                knowledge_id=knowledge_id,
                parent_paths=child_paths,
                visible_folder_ids=access.visible_folder_ids,
            )

        items = [
            FileSyncTargetFolderItem(
                id=int(folder.id),
                name=str(folder.file_name or ""),
                selectable=(access.selectable_folder_ids is None or int(folder.id) in access.selectable_folder_ids),
                has_children=f"{folder.file_level_path or ''}/{int(folder.id)}" in paths_with_children,
            )
            for folder in page_rows
        ]
        has_more = len(rows) > page_size
        next_cursor = None
        if has_more and page_rows:
            last = page_rows[-1]
            next_cursor = encode_cursor(
                [str(last.file_name or ""), int(last.id)],
                context=context,
            )
        return FileSyncTargetFolderPage(
            items=items,
            has_more=has_more,
            next_cursor=next_cursor,
        )

    @classmethod
    async def validate_file_sync_target(
        cls,
        *,
        login_user: UserPayload,
        knowledge_id: int,
        folder_id: int | None,
        strict_catalog: bool = True,
    ) -> Knowledge:
        async with get_async_db_session() as session:
            knowledge_repository = KnowledgeRepositoryImpl(session)
            file_repository = KnowledgeFileRepositoryImpl(session)
            if strict_catalog:
                spaces = await knowledge_repository.find_file_sync_spaces_by_ids({knowledge_id})
                if not spaces:
                    raise SpaceNotFoundError()
                space = spaces[0][0]
            else:
                space = await knowledge_repository.find_space_by_id(knowledge_id)
                if space is None:
                    raise SpaceNotFoundError()
            object_type = "knowledge_space"
            object_id = knowledge_id
            lineage = [("knowledge_space", knowledge_id)]
            if folder_id is not None:
                folders = await file_repository.find_file_sync_folders_by_ids({folder_id})
                folder = folders[0] if folders else None
                if folder is None or int(folder.knowledge_id) != knowledge_id:
                    raise SpaceFolderNotFoundError()
                object_type = "folder"
                object_id = folder_id
                lineage = cls._build_item_lineage(folder, knowledge_id)
        allowed = await cls._file_sync_upload_allowed(
            login_user,
            object_type,
            object_id,
            lineage=lineage,
        )
        if not allowed:
            raise SpacePermissionDeniedError()
        return space

    @classmethod
    async def resolve_file_sync_target_displays(
        cls,
        targets: dict[int, tuple[int, int | None]],
    ) -> dict[int, FileSyncTargetDisplayData]:
        if not targets:
            return {}
        space_ids = {knowledge_id for knowledge_id, _folder_id in targets.values()}
        target_folder_ids = {folder_id for _knowledge_id, folder_id in targets.values() if folder_id is not None}
        async with get_async_db_session() as session:
            knowledge_repository = KnowledgeRepositoryImpl(session)
            file_repository = KnowledgeFileRepositoryImpl(session)
            spaces = await knowledge_repository.find_file_sync_spaces_by_ids(space_ids)
            target_folders = await file_repository.find_file_sync_folders_by_ids(target_folder_ids)
            ancestor_ids = {
                int(part)
                for folder in target_folders
                for part in str(folder.file_level_path or "").split("/")
                if part.isdigit() and int(part) > 0
            }
            ancestors = await file_repository.find_file_sync_folders_by_ids(ancestor_ids)

        space_map = {int(space.id): space for space, _level in spaces if space.id is not None}
        folder_map = {int(folder.id): folder for folder in [*target_folders, *ancestors] if folder.id is not None}
        displays: dict[int, FileSyncTargetDisplayData] = {}
        for token_id, (knowledge_id, folder_id) in targets.items():
            space = space_map.get(knowledge_id)
            if folder_id is None:
                displays[token_id] = FileSyncTargetDisplayData(
                    knowledge_id=knowledge_id,
                    knowledge_name=str(space.name or "") if space else None,
                    folder_id=None,
                    folder_path=[],
                    stale=space is None,
                )
                continue
            folder = folder_map.get(folder_id)
            path_ids = [
                int(part)
                for part in str(getattr(folder, "file_level_path", "") or "").split("/")
                if part.isdigit() and int(part) > 0
            ]
            path_ids.append(folder_id)
            path_records = [folder_map.get(path_id) for path_id in path_ids]
            stale = (
                space is None
                or folder is None
                or int(getattr(folder, "knowledge_id", 0) or 0) != knowledge_id
                or any(
                    record is None or int(getattr(record, "knowledge_id", 0) or 0) != knowledge_id
                    for record in path_records
                )
            )
            displays[token_id] = FileSyncTargetDisplayData(
                knowledge_id=knowledge_id,
                knowledge_name=str(space.name or "") if space else None,
                folder_id=folder_id,
                folder_path=[
                    (int(record.id), str(record.file_name or ""))
                    for record in path_records
                    if record is not None and record.id is not None
                ],
                stale=stale,
            )
        return displays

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
    _SHOUGANG_PORTAL_SHARE_SECRET_ALGORITHM = "pbkdf2_sha256"
    _SHOUGANG_PORTAL_SHARE_SECRET_ITERATIONS = 120_000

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

    def _resolve_space_list_user_role(
        self,
        space: Knowledge,
        *,
        membership_map: dict[int, SpaceChannelMember],
        permission_levels: dict[int, str | None],
    ) -> UserRoleEnum | None:
        """Resolve the current user's role for a space list item.

        Mirrors the role assignment in ``_format_accessible_spaces`` without
        permission filtering or subscription metadata.
        """
        if space.user_id == self.login_user.user_id:
            return UserRoleEnum.CREATOR
        member_conf = membership_map.get(int(space.id))
        if member_conf is not None:
            return member_conf.user_role
        return self._permission_level_to_space_user_role(
            permission_levels.get(int(space.id)),
        )

    async def _get_tenant_root_department_id(self) -> int:
        tenant = await TenantDao.aget_by_id(int(self.login_user.tenant_id))
        root_dept_id = int(getattr(tenant, "root_dept_id", 0) or 0) if tenant else 0
        if not root_dept_id:
            raise SpaceInvalidScopeOwnerError(msg="Tenant root department does not exist")
        dept = await DepartmentDao.aget_by_id(root_dept_id)
        if dept is None or getattr(dept, "status", "active") != "active":
            raise SpaceInvalidScopeOwnerError(msg="Tenant root department does not exist")
        return root_dept_id

    @staticmethod
    def _normalize_space_level(level: KnowledgeSpaceLevelEnum | str | None) -> KnowledgeSpaceLevelEnum:
        if level is None:
            return KnowledgeSpaceLevelEnum.PERSONAL
        if isinstance(level, KnowledgeSpaceLevelEnum):
            return level
        try:
            return KnowledgeSpaceLevelEnum(str(level))
        except ValueError:
            raise SpaceInvalidLevelError()

    async def _admin_department_ids(self) -> set[int]:
        departments = await DepartmentDao.aget_user_admin_departments(self.login_user.user_id)
        ids: set[int] = set()
        for dept in departments:
            if getattr(dept, "id", None) is None:
                continue
            ids.add(int(dept.id))
            path = getattr(dept, "path", None)
            if path:
                ids.update(int(i) for i in await DepartmentDao.aget_subtree_ids(path))
        return ids

    async def _user_group_ids_for_create(self) -> set[int]:
        if self.login_user.is_admin():
            groups, _ = await GroupDao.aget_all_groups(1, 2000, "")
            return {int(group.id) for group in groups or [] if getattr(group, "id", None) is not None}

        member_groups = await UserGroupDao.aget_user_group(self.login_user.user_id)
        admin_groups = await UserGroupDao.aget_user_admin_group(self.login_user.user_id)
        return {
            int(link.group_id)
            for link in [*(member_groups or []), *(admin_groups or [])]
            if getattr(link, "group_id", None) is not None
        }

    @staticmethod
    def _paginate_options(items: list, page: int, page_size: int) -> tuple[list, int]:
        total = len(items)
        safe_page = max(int(page or 1), 1)
        safe_page_size = min(max(int(page_size or 20), 1), 100)
        offset = (safe_page - 1) * safe_page_size
        return items[offset : offset + safe_page_size], total

    @staticmethod
    def _department_path_name(dept, department_name_map: dict[int, str]) -> str | None:
        path_ids = [int(part) for part in str(getattr(dept, "path", "") or "").split("/") if part.isdigit()]
        names = [department_name_map.get(dept_id) for dept_id in path_ids if department_name_map.get(dept_id)]
        if not names and getattr(dept, "name", None):
            names = [dept.name]
        return "/".join(names) if names else None

    async def _visible_departments_for_create(self, *, approval_request: bool = False) -> list[Any]:
        """Return departments visible to the current user for space creation.

        Global admins (and approval delegates) see every active department in the
        tenant; other users see the departments they belong to or administer,
        plus their descendants.
        """
        if self.login_user.is_admin() or approval_request:
            return await DepartmentDao.aget_active_by_tenant(int(self.login_user.tenant_id))

        user_departments, admin_department_ids = await asyncio.gather(
            UserDepartmentDao.aget_user_departments(self.login_user.user_id),
            DepartmentAdminGrantDao.aget_department_ids_by_user_id(self.login_user.user_id),
        )
        root_department_ids = {
            int(row.department_id) for row in user_departments if getattr(row, "department_id", None) is not None
        }
        root_department_ids.update(int(department_id) for department_id in admin_department_ids)
        if not root_department_ids:
            return []

        all_departments = await DepartmentDao.aget_active_by_tenant(int(self.login_user.tenant_id))
        visible_root_paths = {
            dept.path for dept in all_departments if int(dept.id) in root_department_ids and getattr(dept, "path", None)
        }
        if not visible_root_paths:
            return []

        return [
            dept
            for dept in all_departments
            if getattr(dept, "path", None) and any(dept.path.startswith(path) for path in visible_root_paths)
        ]

    async def _department_options_for_create(
        self, *, approval_request: bool = False
    ) -> list[KnowledgeSpaceCreateOptionDepartment]:
        departments = await self._visible_departments_for_create(approval_request=approval_request)

        dept_name_map = {int(dept.id): dept.name for dept in departments if getattr(dept, "id", None) is not None}
        dept_display_name_map = {
            int(dept.id): get_department_display_name(dept.name, getattr(dept, "short_name", None))
            for dept in departments
            if getattr(dept, "id", None) is not None
        }
        options = [
            KnowledgeSpaceCreateOptionDepartment(
                id=int(dept.id),
                name=dept.name,
                short_name=build_department_name_projection(dept).short_name,
                display_name=dept_display_name_map[int(dept.id)],
                path_name=self._department_path_name(dept, dept_name_map),
                display_path_name=self._department_path_name(dept, dept_display_name_map),
            )
            for dept in departments
            if getattr(dept, "id", None) is not None
        ]
        return sorted(options, key=lambda item: (item.display_name, item.name, item.id))

    async def _department_tree_for_create(self, *, approval_request: bool = False) -> list[dict]:
        departments = await self._visible_departments_for_create(approval_request=approval_request)
        return await self._build_department_tree(departments)

    async def _build_department_tree(self, departments: list[Any]) -> list[dict]:
        """Build a sorted department tree from a list of Department rows."""
        if not departments:
            return []

        dept_ids = [int(dept.id) for dept in departments if getattr(dept, "id", None) is not None]
        count_map: dict[int, int] = {}
        if dept_ids:
            async with get_async_db_session() as session:
                count_result = await session.exec(
                    select(
                        UserDepartment.department_id,
                        func.count(UserDepartment.id),
                    )
                    .where(UserDepartment.department_id.in_(dept_ids))
                    .group_by(UserDepartment.department_id)
                )
                count_map = {int(dept_id): int(count) for dept_id, count in count_result.all()}

        nodes = {}
        for dept in departments:
            if getattr(dept, "id", None) is None:
                continue
            projection = build_department_name_projection(dept)
            nodes[int(dept.id)] = {
                "id": int(dept.id),
                "dept_id": getattr(dept, "dept_id", "") or "",
                "name": dept.name,
                "short_name": projection.short_name,
                "display_name": projection.display_name,
                "parent_id": int(dept.parent_id) if getattr(dept, "parent_id", None) is not None else None,
                "member_count": count_map.get(int(dept.id), 0),
                "sort_order": int(getattr(dept, "sort_order", 0) or 0),
                "org_level": str(getattr(dept, "org_level", None) or "") or None,
                "children": [],
            }
        roots: list[dict] = []
        for node in nodes.values():
            parent_id = node["parent_id"]
            if parent_id and parent_id in nodes:
                nodes[parent_id]["children"].append(node)
            else:
                roots.append(node)

        def _sort_tree(items: list[dict]) -> list[dict]:
            items.sort(
                key=lambda item: (
                    item.get("display_name", ""),
                    item.get("name", ""),
                    item.get("id", 0),
                )
            )
            for item in items:
                item["children"] = _sort_tree(item.get("children", []))
                item.pop("sort_order", None)
            return items

        return _sort_tree(roots)

    async def _bound_department_ids(
        self,
        department_ids: set[int],
        *,
        exclude_space_id: int | None = None,
    ) -> set[int]:
        """Return department IDs already bound to knowledge spaces.

        When ``exclude_space_id`` is provided, only departments bound *solely*
        to that space are treated as unbound, so the caller can re-select the
        currently bound department while still seeing other bindings.
        """
        if not department_ids:
            return set()
        bindings = await DepartmentKnowledgeSpaceDao.aget_by_department_ids(list(department_ids))
        bound = {int(binding.department_id) for binding in bindings}
        if exclude_space_id is not None:
            excluded_id = int(exclude_space_id)
            space_ids_by_department: dict[int, set[int]] = {}
            for binding in bindings:
                dept_id = int(binding.department_id)
                space_id = int(binding.space_id)
                space_ids_by_department.setdefault(dept_id, set()).add(space_id)
            only_excluded = {
                dept_id for dept_id, space_ids in space_ids_by_department.items() if space_ids == {excluded_id}
            }
            bound -= only_excluded
        return bound

    async def _clinic_visible_departments(self) -> list[Any]:
        """科室绑定范围：管理员授权子树并集，班组及以下补入最近上级科室。

        下拉与提交校验共用裁剪结果，不含仅因组织归属获得的范围。
        """
        all_departments = [
            dept
            for dept in await DepartmentDao.aget_active_by_tenant(int(self.login_user.tenant_id))
            if getattr(dept, "status", "active") == "active" and not int(getattr(dept, "is_deleted", 0) or 0)
        ]
        if self.login_user.is_admin():
            return filter_clinic_bind_tree_departments(all_departments)

        grant_ids = {
            int(department_id)
            for department_id in await DepartmentAdminGrantDao.aget_department_ids_by_user_id(self.login_user.user_id)
        }
        if not grant_ids:
            return []

        visible = resolve_clinic_bind_scope_departments(all_departments, grant_ids)
        return filter_clinic_bind_tree_departments(visible)

    async def _can_bind_clinic_department(self, department_id: int) -> bool:
        """创建/改绑目标须为候选范围内的有效科室，包含班组最近上级科室。"""
        dept = await DepartmentDao.aget_by_id(int(department_id))
        if dept is None or getattr(dept, "status", "active") != "active":
            return False
        if int(getattr(dept, "is_deleted", 0) or 0) == 1:
            return False
        if not is_clinic_bindable_department(dept):
            return False
        if self.login_user.is_admin():
            return True
        visible = await self._clinic_visible_departments()
        return any(int(getattr(row, "id", None) or 0) == int(department_id) for row in visible)

    async def get_my_department_tree_for_create(
        self,
        *,
        exclude_space_id: int | None = None,
    ) -> dict[str, Any]:
        """科室库绑定下拉：授权子树并集，班组及以下补入最近科室，展示最多到 office。

        超管看租户全部活跃组织后再裁剪. 已绑定 ID 只返回树上的 office,
        公司/部门即使已绑知识库也不标已绑定.
        """
        departments = await self._clinic_visible_departments()
        tree = await self._build_department_tree(departments)

        office_ids = {
            int(dept.id)
            for dept in departments
            if getattr(dept, "id", None) is not None and is_clinic_bindable_department(dept)
        }
        bound_ids = await self._bound_department_ids(
            office_ids,
            exclude_space_id=exclude_space_id,
        )
        bound_ids &= office_ids

        return {"data": tree, "bound_department_ids": sorted(bound_ids)}

    async def _user_group_options_for_create(self) -> list[KnowledgeSpaceCreateOptionUserGroup]:
        user_group_ids = await self._user_group_ids_for_create()
        groups = await GroupDao.aget_group_by_ids(list(user_group_ids)) if user_group_ids else []
        options = [
            KnowledgeSpaceCreateOptionUserGroup(id=int(group.id), group_name=group.group_name)
            for group in groups
            if getattr(group, "id", None) is not None
        ]
        return sorted(options, key=lambda item: item.group_name or "")

    async def _can_bind_department_on_create(self, department_id: int) -> bool:
        """Return True if the current user may bind the given department on create.

        Global admins may bind any department; other users may only bind departments
        they belong to or their descendants.
        """
        if self.login_user.is_admin():
            return True
        visible = await self._visible_departments_for_create()
        return any(int(getattr(dept, "id", None)) == int(department_id) for dept in visible)

    async def _resolve_space_scope_on_create(
        self,
        *,
        space_level: KnowledgeSpaceLevelEnum | str | None,
        department_id: int | None,
        user_group_id: int | None,
        approval_request: bool = False,
        is_clinic: bool = False,
    ) -> tuple[KnowledgeSpaceLevelEnum, KnowledgeSpaceOwnerTypeEnum, int]:
        level = self._normalize_space_level(space_level)

        # Clinic spaces are created from the team-space entry but bound to a
        # department. They are stored as TEAM-level spaces (so they appear under
        # "团队/科室知识库") with an additional department_knowledge_space row.
        if is_clinic:
            if user_group_id is not None:
                raise SpaceInvalidScopeOwnerError()
            if department_id is None:
                raise SpaceInvalidScopeOwnerError()
            dept = await DepartmentDao.aget_by_id(int(department_id))
            if dept is None or getattr(dept, "status", "active") != "active":
                raise SpaceInvalidScopeOwnerError(msg="Department does not exist or is archived")
            if not await self._can_bind_clinic_department(int(department_id)):
                raise SpaceCreateDepartmentDeniedError(msg=CLINIC_BIND_DENIED_MSG)
            return KnowledgeSpaceLevelEnum.TEAM_KS, KnowledgeSpaceOwnerTypeEnum.USER, int(self.login_user.user_id)

        if level == KnowledgeSpaceLevelEnum.PUBLIC:
            if department_id is not None or user_group_id is not None:
                raise SpaceInvalidScopeOwnerError()
            if not self.login_user.is_admin():
                raise SpaceCreatePublicDeniedError()
            return (
                level,
                KnowledgeSpaceOwnerTypeEnum.TENANT_ROOT_DEPARTMENT,
                await self._get_tenant_root_department_id(),
            )

        if level == KnowledgeSpaceLevelEnum.DEPARTMENT:
            if user_group_id is not None:
                raise SpaceInvalidScopeOwnerError()
            if department_id is None:
                raise SpaceInvalidScopeOwnerError()
            dept = await DepartmentDao.aget_by_id(int(department_id))
            if dept is None or getattr(dept, "status", "active") != "active":
                raise SpaceInvalidScopeOwnerError(msg="Department does not exist or is archived")
            if not await self._can_bind_department_on_create(int(department_id)):
                raise SpaceCreateDepartmentDeniedError()
            return level, KnowledgeSpaceOwnerTypeEnum.DEPARTMENT, int(department_id)

        if level == KnowledgeSpaceLevelEnum.TEAM:
            if user_group_id is not None or department_id is not None:
                raise SpaceInvalidScopeOwnerError()
            return level, KnowledgeSpaceOwnerTypeEnum.USER, int(self.login_user.user_id)

        if level == KnowledgeSpaceLevelEnum.PERSONAL:
            if department_id is not None or user_group_id is not None:
                raise SpaceInvalidScopeOwnerError()
            return level, KnowledgeSpaceOwnerTypeEnum.USER, int(self.login_user.user_id)

        raise SpaceInvalidScopeOwnerError()

    async def _create_space_scope(
        self,
        *,
        space_id: int,
        level: KnowledgeSpaceLevelEnum,
        owner_type: KnowledgeSpaceOwnerTypeEnum,
        owner_id: int,
    ) -> KnowledgeSpaceScope:
        portal_discovery_enabled = self._portal_discovery_default_for_scope(
            level=level,
            is_clinic=level == KnowledgeSpaceLevelEnum.TEAM_KS,
        )
        if self.knowledge_space_scope_repo is not None:
            return await self.knowledge_space_scope_repo.save(
                KnowledgeSpaceScope(
                    tenant_id=int(self.login_user.tenant_id),
                    space_id=space_id,
                    level=level,
                    owner_type=owner_type,
                    owner_id=owner_id,
                    created_by=int(self.login_user.user_id),
                    portal_discovery_enabled=portal_discovery_enabled,
                )
            )
        return await KnowledgeSpaceScopeDao.acreate(
            tenant_id=int(self.login_user.tenant_id),
            space_id=space_id,
            level=level,
            owner_type=owner_type,
            owner_id=owner_id,
            created_by=int(self.login_user.user_id),
            portal_discovery_enabled=portal_discovery_enabled,
        )

    @staticmethod
    def _portal_discovery_default_for_scope(
        *,
        level: KnowledgeSpaceLevelEnum,
        is_clinic: bool,
    ) -> bool:
        if is_clinic:
            return False
        return level in {
            KnowledgeSpaceLevelEnum.PUBLIC,
            KnowledgeSpaceLevelEnum.DEPARTMENT,
        }

    @staticmethod
    def _normalize_space_name(name: str) -> str:
        return name.strip()

    async def _ensure_space_name_unique_in_scope(
        self,
        *,
        name: str,
        level: KnowledgeSpaceLevelEnum,
        owner_type: KnowledgeSpaceOwnerTypeEnum,
        owner_id: int,
        exclude_id: int | None = None,
        tenant_id: int | None = None,
    ) -> None:
        normalized_name = self._normalize_space_name(name)
        level = self._normalize_space_level(level)
        if level == KnowledgeSpaceLevelEnum.PERSONAL:
            existing_space = await KnowledgeDao.async_get_personal_space_by_owner_name(
                owner_id=owner_id,
                name=normalized_name,
                exclude_id=exclude_id,
            )
        else:
            existing_space = await KnowledgeDao.async_get_non_personal_space_by_name(
                name=normalized_name,
                exclude_id=exclude_id,
            )
        if existing_space:
            raise SpaceNameDuplicateError()

    async def _grant_default_scope_permissions(
        self,
        *,
        level: KnowledgeSpaceLevelEnum,
        owner_id: int,
        space_id: int,
    ) -> None:
        grant: AuthorizeGrantItem | None = None
        if level == KnowledgeSpaceLevelEnum.PUBLIC:
            grant = AuthorizeGrantItem(
                subject_type="department",
                subject_id=owner_id,
                relation="viewer",
                include_children=True,
            )
        elif level == KnowledgeSpaceLevelEnum.DEPARTMENT:
            grant = AuthorizeGrantItem(
                subject_type="department",
                subject_id=owner_id,
                relation="viewer",
                include_children=True,
            )
        if grant is None:
            return
        await PermissionService.authorize(
            object_type="knowledge_space",
            object_id=str(space_id),
            grants=[grant],
            enforce_fga_success=True,
        )

    def build_created_space_info(
        self,
        space: Knowledge,
        *,
        level: KnowledgeSpaceLevelEnum | str | None = None,
        owner_type: KnowledgeSpaceOwnerTypeEnum | str | None = None,
        owner_id: int | None = None,
    ) -> KnowledgeSpaceInfoResp:
        result = KnowledgeSpaceInfoResp(**space.model_dump())
        result.user_name = self.login_user.user_name
        result.user_role = UserRoleEnum.CREATOR
        result.follower_num = 1
        result.file_num = 0
        result.can_unsubscribe = False
        cached_scope = self._created_space_scope_by_id.get(int(space.id)) if space.id else None
        if cached_scope is not None:
            cached_level, cached_owner_type, cached_owner_id = cached_scope
            level = level or cached_level
            owner_type = owner_type or cached_owner_type
            owner_id = owner_id if owner_id is not None else cached_owner_id
        result.space_level = self._normalize_space_level(level)
        if owner_type is not None and not isinstance(owner_type, KnowledgeSpaceOwnerTypeEnum):
            owner_type = KnowledgeSpaceOwnerTypeEnum(owner_type)
        result.owner_type = owner_type
        result.owner_id = owner_id
        result.is_clinic = result.space_level == KnowledgeSpaceLevelEnum.TEAM_KS
        result.portal_discovery_enabled = (
            self._portal_discovery_default_for_scope(
                level=result.space_level,
                is_clinic=result.is_clinic,
            )
            if result.space_level
            in {
                KnowledgeSpaceLevelEnum.PUBLIC,
                KnowledgeSpaceLevelEnum.DEPARTMENT,
                KnowledgeSpaceLevelEnum.TEAM_KS,
            }
            else None
        )
        if owner_type == KnowledgeSpaceOwnerTypeEnum.USER:
            result.owner_name = self.login_user.user_name
        self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
        return result

    @staticmethod
    def _enqueue_knowledge_space_index_init(space_id: int, invoke_user_id: int) -> None:
        try:
            from bisheng.worker.knowledge.space_init_worker import init_knowledge_space_indices

            init_knowledge_space_indices.delay(space_id, invoke_user_id)
        except Exception:
            _logger.exception(
                "Failed to enqueue knowledge space index init: space_id=%s user_id=%s",
                space_id,
                invoke_user_id,
            )
            raise

    @staticmethod
    def _enqueue_default_scope_permissions(
        *,
        level: KnowledgeSpaceLevelEnum,
        owner_id: int,
        space_id: int,
    ) -> None:
        if level not in {
            KnowledgeSpaceLevelEnum.PUBLIC,
            KnowledgeSpaceLevelEnum.DEPARTMENT,
        }:
            return
        try:
            from bisheng.worker.knowledge.space_init_worker import grant_knowledge_space_scope_permissions

            grant_knowledge_space_scope_permissions.delay(
                space_id=space_id,
                level=level.value,
                owner_id=owner_id,
            )
        except Exception:
            _logger.exception(
                "Failed to enqueue knowledge space scope permissions: space_id=%s level=%s owner_id=%s",
                space_id,
                level.value,
                owner_id,
            )
            raise

    async def get_create_options(self) -> KnowledgeSpaceCreateOptionsResp:
        # Department-level spaces are available to global admins as well as
        # department admins (e.g. clinic knowledge bases created from the team
        # entry). Regular users only see team/personal options.
        can_create_department = bool(self.login_user.is_admin() or await self._admin_department_ids())
        return KnowledgeSpaceCreateOptionsResp(
            can_create_public=bool(self.login_user.is_admin()),
            can_create_department=can_create_department,
            can_create_team=True,
            can_create_personal=True,
            departments=[],
            user_groups=[],
            default_space_level=KnowledgeSpaceLevelEnum.PERSONAL,
        )

    async def get_create_departments(
        self,
        *,
        keyword: str = "",
        page: int = 1,
        page_size: int = 20,
        approval_request: bool = False,
    ) -> KnowledgeSpaceCreateOptionDepartmentsResp:
        tree = await self._department_tree_for_create(approval_request=approval_request)
        normalized_keyword = str(keyword or "").strip().casefold()
        if normalized_keyword:

            def _filter_tree(nodes: list[dict]) -> list[dict]:
                filtered: list[dict] = []
                for node in nodes:
                    children = _filter_tree(node.get("children", []))
                    search_text = " ".join(
                        str(node.get(field) or "") for field in ("name", "short_name", "display_name")
                    ).casefold()
                    if normalized_keyword in search_text or children:
                        filtered.append({**node, "children": children})
                return filtered

            tree = _filter_tree(tree)
        return KnowledgeSpaceCreateOptionDepartmentsResp(data=tree, total=len(tree))

    async def get_create_user_groups(
        self,
        *,
        keyword: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> KnowledgeSpaceCreateOptionUserGroupsResp:
        options = await self._user_group_options_for_create()
        normalized_keyword = (keyword or "").strip().lower()
        if normalized_keyword:
            options = [item for item in options if normalized_keyword in (item.group_name or "").lower()]
        page_items, total = self._paginate_options(options, page, page_size)
        return KnowledgeSpaceCreateOptionUserGroupsResp(data=page_items, total=total)

    async def _decorate_department_metadata(
        self,
        spaces: list[KnowledgeSpaceInfoResp],
    ) -> list[KnowledgeSpaceInfoResp]:
        if not spaces:
            return spaces
        space_ids = [int(space.id) for space in spaces]
        bindings = await DepartmentKnowledgeSpaceDao.aget_by_space_ids(space_ids)
        try:
            scopes = await KnowledgeSpaceScopeDao.aget_map_by_space_ids(space_ids)
        except Exception as e:
            _logger.debug("Failed to load knowledge space scope metadata: %s", e)
            scopes = {}
        binding_map = {binding.space_id: binding for binding in bindings}
        department_ids = {
            int(binding.department_id) for binding in bindings if getattr(binding, "department_id", None) is not None
        }
        for scope in scopes.values():
            if scope.owner_type in {
                KnowledgeSpaceOwnerTypeEnum.DEPARTMENT,
                KnowledgeSpaceOwnerTypeEnum.TENANT_ROOT_DEPARTMENT,
            }:
                department_ids.add(int(scope.owner_id))
        departments = await DepartmentDao.aget_by_ids(list(department_ids))
        department_map = {int(dept.id): build_department_name_projection(dept) for dept in departments}

        group_ids = [
            int(scope.owner_id)
            for scope in scopes.values()
            if scope.owner_type == KnowledgeSpaceOwnerTypeEnum.USER_GROUP
        ]
        try:
            groups = await GroupDao.aget_group_by_ids(group_ids) if group_ids else []
        except Exception as e:
            _logger.debug("Failed to load knowledge space owner groups: %s", e)
            groups = []
        group_name_map = {int(group.id): group.group_name for group in groups}

        user_ids = {
            int(scope.owner_id) for scope in scopes.values() if scope.owner_type == KnowledgeSpaceOwnerTypeEnum.USER
        }
        user_ids.update(int(space.user_id) for space in spaces if int(space.id) not in scopes)
        try:
            users = await UserDao.aget_user_by_ids(list(user_ids)) if user_ids else []
        except Exception as e:
            _logger.debug("Failed to load knowledge space owner users: %s", e)
            users = []
        user_name_map = {int(user.user_id): user.user_name for user in users}

        for space in spaces:
            binding = binding_map.get(int(space.id))
            scope = scopes.get(int(space.id))
            if scope is None:
                if binding is not None:
                    space.space_level = KnowledgeSpaceLevelEnum.DEPARTMENT
                    space.owner_type = KnowledgeSpaceOwnerTypeEnum.DEPARTMENT
                    space.owner_id = int(binding.department_id)
                else:
                    space.space_level = KnowledgeSpaceLevelEnum.PERSONAL
                    space.owner_type = KnowledgeSpaceOwnerTypeEnum.USER
                    space.owner_id = int(space.user_id or 0)
            else:
                space.space_level = scope.level
                space.owner_type = scope.owner_type
                space.owner_id = int(scope.owner_id)

            discovery_kind = self._portal_discovery_kind(scope, binding)
            space.portal_discovery_enabled = (
                bool(scope.portal_discovery_enabled) if scope is not None and discovery_kind is not None else None
            )

            if space.owner_type in {
                KnowledgeSpaceOwnerTypeEnum.DEPARTMENT,
                KnowledgeSpaceOwnerTypeEnum.TENANT_ROOT_DEPARTMENT,
            }:
                projection = department_map.get(int(space.owner_id or 0))
                space.owner_name = projection.name if projection else None
                space.owner_display_name = projection.display_name if projection else None
            elif space.owner_type == KnowledgeSpaceOwnerTypeEnum.USER_GROUP:
                space.owner_name = group_name_map.get(int(space.owner_id or 0))
            elif space.owner_type == KnowledgeSpaceOwnerTypeEnum.USER:
                space.owner_name = user_name_map.get(int(space.owner_id or 0))

            if binding is not None or space.space_level == KnowledgeSpaceLevelEnum.DEPARTMENT:
                dept_id = int(binding.department_id) if binding is not None else int(space.owner_id or 0)
                space.space_kind = "department"
                space.department_id = dept_id
                projection = department_map.get(dept_id)
                space.department_name = projection.name if projection else None
                space.department_short_name = projection.short_name if projection else None
                space.department_display_name = projection.display_name if projection else None
                if binding is not None:
                    space.approval_enabled = binding.approval_enabled
                    space.sensitive_check_enabled = binding.sensitive_check_enabled
                    # Clinic spaces are stored as TEAM_KS (or legacy TEAM) with a
                    # department binding.
                    scope = scopes.get(int(space.id))
                    if (
                        scope is not None
                        and scope.owner_type == KnowledgeSpaceOwnerTypeEnum.USER
                        and KnowledgeSpaceLevelEnum.is_team_level(scope.level)
                    ):
                        space.is_clinic = True
        return spaces

    @staticmethod
    def _portal_discovery_kind(
        scope: KnowledgeSpaceScope | None,
        binding: Any | None,
    ) -> str | None:
        if scope is None:
            return None
        if scope.level == KnowledgeSpaceLevelEnum.PUBLIC:
            return "public"
        binding_matches_space = binding is not None and int(getattr(binding, "space_id", 0) or 0) == int(scope.space_id)
        if (
            scope.level == KnowledgeSpaceLevelEnum.DEPARTMENT
            and scope.owner_type == KnowledgeSpaceOwnerTypeEnum.DEPARTMENT
            and binding_matches_space
            and int(scope.owner_id) == int(binding.department_id)
        ):
            return "department"
        if (
            KnowledgeSpaceLevelEnum.is_team_level(scope.level)
            and scope.owner_type == KnowledgeSpaceOwnerTypeEnum.USER
            and binding_matches_space
        ):
            return "clinic"
        return None

    async def resolve_portal_discovery(
        self,
        *,
        scope: str,
        persist_result: bool = True,
    ) -> PortalDiscoveryResult:
        if scope not in {"portal_public", "portal_configured", "portal_enabled"}:
            raise ValueError(f"Unsupported portal discovery scope: {scope}")
        if self.knowledge_space_scope_repo is None:
            raise RuntimeError("KnowledgeSpaceScopeRepository is not configured")
        if self.department_space_binding_repo is None:
            raise RuntimeError("DepartmentSpaceBindingRepository is not configured")

        tenant_id = int(self.login_user.tenant_id)
        scopes = await self.knowledge_space_scope_repo.list_portal_candidates(tenant_id=tenant_id)
        space_ids = sorted({int(item.space_id) for item in scopes})
        bindings = await self.department_space_binding_repo.find_by_space_ids(space_ids)
        bindings_by_space: dict[int, list[Any]] = {}
        for binding in bindings:
            bindings_by_space.setdefault(int(binding.space_id), []).append(binding)

        department_ids = {
            int(binding.department_id) for binding in bindings if getattr(binding, "department_id", None) is not None
        }
        departments = await DepartmentDao.aget_by_ids(sorted(department_ids))
        valid_department_ids = {
            int(department.id)
            for department in departments
            if getattr(department, "status", "active") == "active"
            and int(getattr(department, "is_deleted", 0) or 0) == 0
            and int(getattr(department, "tenant_id", tenant_id) or tenant_id) == tenant_id
        }

        space_kind_by_id: dict[int, str] = {}
        configurable_scope_rows: list[tuple[str, int, bool]] = []
        discoverable_space_ids: set[int] = set()
        valid_binding_by_space_id: dict[int, Any] = {}
        scope_by_space_id = {int(item.space_id): item for item in scopes}
        for item in scopes:
            space_id = int(item.space_id)
            matching_bindings = bindings_by_space.get(space_id, [])
            binding = matching_bindings[0] if len(matching_bindings) == 1 else None
            if binding is not None:
                binding_tenant_id = int(getattr(binding, "tenant_id", tenant_id) or tenant_id)
                if binding_tenant_id != tenant_id or int(binding.department_id) not in valid_department_ids:
                    binding = None
                else:
                    valid_binding_by_space_id[space_id] = binding
            kind = self._portal_discovery_kind(item, binding)
            if kind is None:
                if item.level == KnowledgeSpaceLevelEnum.TEAM:
                    kind = "team"
                elif item.level == KnowledgeSpaceLevelEnum.PERSONAL:
                    kind = "personal"
                else:
                    logger.warning(
                        "portal discovery ignored invalid scope: tenant_id={} space_id={}",
                        tenant_id,
                        space_id,
                    )
                    continue
            space_kind_by_id[space_id] = kind
            if kind in {"public", "department", "clinic"}:
                enabled = bool(item.portal_discovery_enabled)
                configurable_scope_rows.append((kind, space_id, enabled))
                if enabled and (scope in {"portal_configured", "portal_enabled"} or kind == "public"):
                    discoverable_space_ids.add(space_id)

        explicit_space_ids: set[int] = set()
        explicit_file_ids: set[int] = set()
        explicit_file_space_by_id: dict[int, int] = {}
        grant_parent_space_ids: set[int] = set()
        if scope == "portal_configured":
            is_global_admin = bool(self.login_user.is_admin())
            if is_global_admin:
                memberships = await SpaceChannelMemberDao.async_get_user_space_members(int(self.login_user.user_id))
                readable_ids: list[str] = []
                manageable_ids: list[str] = []
            else:
                memberships, readable_ids, manageable_ids = await asyncio.gather(
                    SpaceChannelMemberDao.async_get_user_space_members(int(self.login_user.user_id)),
                    PermissionService.list_accessible_ids(
                        user_id=int(self.login_user.user_id),
                        relation="can_read",
                        object_type="knowledge_space",
                        login_user=self.login_user,
                    ),
                    PermissionService.list_accessible_ids(
                        user_id=int(self.login_user.user_id),
                        relation="can_manage",
                        object_type="knowledge_space",
                        login_user=self.login_user,
                    ),
                )

            explicit_space_ids.update(
                int(member.business_id)
                for member in memberships
                if str(getattr(member, "business_id", "")).isdigit()
                and int(member.business_id) in scope_by_space_id
                and (not is_global_admin or space_kind_by_id.get(int(member.business_id)) != "personal")
            )
            explicit_space_ids.update(
                int(item.space_id)
                for item in scopes
                if int(getattr(item, "created_by", 0) or 0) == int(self.login_user.user_id)
            )

            if is_global_admin:
                binding_candidate_ids = sorted(
                    {space_id for space_id, kind in space_kind_by_id.items() if kind != "personal"}
                    - discoverable_space_ids
                    - explicit_space_ids
                )
                if binding_candidate_ids:
                    explicit_space_ids.update(
                        int(space_id)
                        for space_id in await FineGrainedPermissionService.filter_object_ids_by_explicit_binding_async(
                            self.login_user,
                            "knowledge_space",
                            binding_candidate_ids,
                        )
                    )
            else:
                manageable_space_ids = {
                    int(space_id)
                    for space_id in manageable_ids or []
                    if str(space_id).isdigit() and int(space_id) in scope_by_space_id
                }
                explicit_space_ids.update(manageable_space_ids)
                readable_space_ids = {
                    int(space_id)
                    for space_id in readable_ids or []
                    if str(space_id).isdigit() and int(space_id) in scope_by_space_id
                }
                closed_public_readable_ids = sorted(
                    space_id
                    for space_id in readable_space_ids - explicit_space_ids
                    if space_kind_by_id.get(space_id) == "public"
                    and not bool(scope_by_space_id[space_id].portal_discovery_enabled)
                )
                if closed_public_readable_ids:
                    explicit_space_ids.update(
                        int(space_id)
                        for space_id in await FineGrainedPermissionService.filter_object_ids_by_explicit_binding_async(
                            self.login_user,
                            "knowledge_space",
                            closed_public_readable_ids,
                        )
                    )
                explicit_space_ids.update(
                    space_id
                    for space_id in readable_space_ids
                    if space_kind_by_id.get(space_id) != "public"
                    or bool(scope_by_space_id[space_id].portal_discovery_enabled)
                )

            access_service = self.department_file_view_access_service
            grant_repository = getattr(access_service, "grant_repository", None)
            if grant_repository is not None:
                grants = await grant_repository.list_active_by_user(
                    tenant_id=tenant_id,
                    user_id=int(self.login_user.user_id),
                )
                candidate_grants = []
                for grant in grants:
                    parent_space_id = int(grant.space_id)
                    if space_kind_by_id.get(parent_space_id) not in {"department", "clinic"}:
                        continue
                    binding = valid_binding_by_space_id.get(parent_space_id)
                    if binding is None or int(binding.department_id) != int(grant.department_id):
                        continue
                    candidate_grants.append(grant)

                if candidate_grants and access_service is not None:
                    granted_files = await KnowledgeFileDao.aget_file_by_ids(
                        sorted({int(grant.file_id) for grant in candidate_grants})
                    )
                    file_by_id = {int(file.id): file for file in granted_files if getattr(file, "id", None) is not None}
                    try:
                        decisions = await access_service.evaluate_files(
                            login_user=self.login_user,
                            files=list(file_by_id.values()),
                        )
                    except Exception as exc:
                        logger.warning(
                            "portal discovery grant revalidation failed closed: tenant_id={} user_id={} error={}",
                            tenant_id,
                            int(self.login_user.user_id),
                            type(exc).__name__,
                        )
                        decisions = {}
                    for grant in candidate_grants:
                        file_id = int(grant.file_id)
                        parent_space_id = int(grant.space_id)
                        file = file_by_id.get(file_id)
                        decision = decisions.get(file_id)
                        if (
                            file is None
                            or int(getattr(file, "knowledge_id", 0) or 0) != parent_space_id
                            or getattr(decision, "status", None) != "allowed"
                        ):
                            continue
                        explicit_file_ids.add(file_id)
                        explicit_file_space_by_id[file_id] = parent_space_id
                        grant_parent_space_ids.add(parent_space_id)

        query_space_ids = sorted(discoverable_space_ids | explicit_space_ids | grant_parent_space_ids)
        snapshot = self.knowledge_space_scope_repo.build_discovery_snapshot(
            scopes=configurable_scope_rows,
            explicit_space_ids=sorted(explicit_space_ids),
            explicit_file_ids=sorted(explicit_file_ids),
        )
        result = PortalDiscoveryResult(
            discoverable_space_ids=sorted(discoverable_space_ids),
            explicitly_visible_space_ids=sorted(explicit_space_ids),
            explicitly_visible_file_ids=sorted(explicit_file_ids),
            explicit_file_space_by_id=dict(sorted(explicit_file_space_by_id.items())),
            grant_parent_space_ids=sorted(grant_parent_space_ids),
            query_space_ids=query_space_ids,
            space_kind_by_id=space_kind_by_id,
            snapshot=snapshot,
        )
        if persist_result:
            self._portal_discovery_result = result
            self._portal_explicit_file_ids = set(explicit_file_ids)
            self._portal_grant_parent_space_ids = set(grant_parent_space_ids)
            self._portal_space_kind_map = dict(space_kind_by_id)
        return result

    async def _format_accessible_spaces(
        self,
        space_ids: list[int],
        order_by: str,
        *,
        memberships: list[SpaceChannelMember] | None = None,
        exclude_created: bool = False,
        required_permission_id: str | None = None,
        include_file_count: bool = True,
        apply_user_pins: bool = True,
        precomputed_permission_levels: dict[int, str | None] | None = None,
    ) -> list[KnowledgeRead]:
        t0 = time.perf_counter()
        if not space_ids:
            return []

        membership_map = {int(member.business_id): member for member in (memberships or [])}
        spaces = await KnowledgeDao.async_get_spaces_by_ids(space_ids, order_by)
        # KnowledgeState.DELETING means retirement has started: the delete API
        # already returned success, but the hard-delete Celery task may still
        # be running. async_get_spaces_by_ids does not filter by state, so
        # without this skip the sidebar would keep showing a "deleted" space.
        spaces = [
            space
            for space in spaces
            if int(getattr(space, "state", KnowledgeState.PUBLISHED.value) or 0) != KnowledgeState.DELETING.value
        ]
        if exclude_created:
            spaces = [space for space in spaces if space.user_id != self.login_user.user_id]
        if not spaces:
            return []

        permission_space_ids = [
            space.id for space in spaces if space.user_id != self.login_user.user_id and space.id not in membership_map
        ]
        permission_id_space_ids = [space.id for space in spaces if space.user_id != self.login_user.user_id]
        permission_levels = dict(precomputed_permission_levels or {})
        permission_ids_map: dict[int, set[str]] = {}
        levels_ms = 0.0
        effective_ms = 0.0
        is_global_admin = bool(self.login_user.is_admin())
        if is_global_admin:
            # PermissionService.check() treats a global administrator as the
            # effective owner of every resource.  Avoid a per-space OpenFGA
            # lookup merely to reconstruct that already-known result.
            permission_levels = dict.fromkeys(permission_space_ids, "owner")
        elif permission_space_ids:
            permission_level_ids_to_resolve = [
                space_id for space_id in permission_space_ids if space_id not in permission_levels
            ]
            if permission_level_ids_to_resolve:
                _t_levels = time.perf_counter()
                level_map = await PermissionService.get_permission_levels(
                    user_id=self.login_user.user_id,
                    object_type="knowledge_space",
                    object_ids=permission_level_ids_to_resolve,
                    login_user=self.login_user,
                )
                levels_ms = (time.perf_counter() - _t_levels) * 1000
                permission_levels.update(
                    {space_id: level_map.get(str(space_id)) for space_id in permission_level_ids_to_resolve}
                )
        if required_permission_id and permission_id_space_ids:
            # ``memberships`` comes from async_get_user_space_members(), which
            # only returns ACTIVE rows.  An active membership always supplies
            # the built-in viewer permission.  Likewise, the batched
            # permission level is sufficient for resources without a custom
            # permission model: every standard ``can_read`` level includes
            # ``view_space``.  Rechecking either case one space at a time via
            # OpenFGA is redundant and becomes very expensive for large team
            # or department listings.
            trusted_permission_space_ids: set[int] = set()
            if is_global_admin:
                trusted_permission_space_ids.update(permission_id_space_ids)
            elif required_permission_id == "view_space":
                trusted_permission_space_ids.update(
                    space_id for space_id in permission_id_space_ids if space_id in membership_map
                )
                level_granted_space_ids = {
                    space_id for space_id in permission_space_ids if permission_levels.get(space_id) is not None
                }
                if level_granted_space_ids:
                    models, bindings = await asyncio.gather(
                        self._get_relation_models_map(),
                        self._get_relation_bindings(),
                    )
                    custom_model_space_ids = {
                        int(binding["resource_id"])
                        for binding in bindings
                        if (
                            binding.get("resource_type") == "knowledge_space"
                            and str(binding.get("resource_id", "")).isdigit()
                            and (model := models.get(binding.get("model_id"))) is not None
                            and not model.get("is_system")
                        )
                    }
                    trusted_permission_space_ids.update(level_granted_space_ids - custom_model_space_ids)

            permission_ids_map = {space_id: {required_permission_id} for space_id in trusted_permission_space_ids}
            permission_ids_to_resolve = [
                space_id for space_id in permission_id_space_ids if space_id not in trusted_permission_space_ids
            ]
            if permission_ids_to_resolve:
                shared_tuple_cache: dict[str, list[dict]] = {}
                _t_effective = time.perf_counter()
                permission_ids = await asyncio.gather(
                    *[
                        self._get_effective_permission_ids(
                            "knowledge_space",
                            space_id,
                            tuple_cache=shared_tuple_cache,
                            precomputed_permission_level=permission_levels.get(space_id, _LEVEL_UNSET),
                        )
                        for space_id in permission_ids_to_resolve
                    ]
                )
                effective_ms = (time.perf_counter() - _t_effective) * 1000
                permission_ids_map.update(dict(zip(permission_ids_to_resolve, permission_ids, strict=True)))

        normal_spaces = []
        for space in spaces:
            # 『我的收藏』是每个用户私有的系统知识库，只对归属者本人可见，
            # 绝不出现在他人（包括拥有全局可见权限的管理员）的知识空间列表中。
            if getattr(space, "is_favorite", False) and space.user_id != self.login_user.user_id:
                continue
            member_conf = membership_map.get(space.id)
            result = KnowledgeSpaceInfoResp(
                **space.model_dump(),
                is_pinned=False,
            )

            if space.user_id == self.login_user.user_id:
                result.user_role = UserRoleEnum.CREATOR
                self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
            elif member_conf:
                if required_permission_id and required_permission_id not in permission_ids_map.get(space.id, set()):
                    continue
                result.user_role = member_conf.user_role
                self._apply_subscription_flags(result, self._resolve_subscription_status(member_conf))
                result.can_unsubscribe = await self._can_unsubscribe_space(space, member_conf)
            else:
                effective_permission_ids = permission_ids_map.get(space.id, set())
                if required_permission_id and required_permission_id not in effective_permission_ids:
                    continue
                result.user_role = self._permission_level_to_space_user_role(
                    permission_levels.get(space.id),
                )
                if (
                    result.user_role is None
                    and required_permission_id == "view_space"
                    and "view_space" in effective_permission_ids
                ):
                    result.user_role = UserRoleEnum.MEMBER
                if result.user_role is None:
                    continue
                self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)

            normal_spaces.append(result)

        ordered_spaces = normal_spaces
        file_count_ms = 0.0
        if include_file_count and ordered_spaces:
            _t_file_count = time.perf_counter()
            file_count_map = await KnowledgeFileDao.async_count_success_files_batch(
                [space.id for space in ordered_spaces]
            )
            file_count_ms = (time.perf_counter() - _t_file_count) * 1000
            for space in ordered_spaces:
                space.file_num = int(file_count_map.get(space.id, 0) or 0)
        elif ordered_spaces:
            # The level-specific lightweight list does not need file totals.
            # Avoid exposing the schema's non-zero default as a real count.
            for space in ordered_spaces:
                space.file_num = 0

        _t_decorate = time.perf_counter()
        result = await self._decorate_department_metadata(ordered_spaces)
        if apply_user_pins:
            result = await KnowledgeSpacePinService.apply_pins(result, self.login_user.user_id)
        decorate_ms = (time.perf_counter() - _t_decorate) * 1000

        _logger.info(
            "grouped_spaces_perf user_id=%s n_spaces=%s levels_ms=%.1f effective_ms=%.1f "
            "file_count_ms=%.1f decorate_ms=%.1f total_ms=%.1f",
            self.login_user.user_id,
            len(spaces),
            levels_ms,
            effective_ms,
            file_count_ms,
            decorate_ms,
            (time.perf_counter() - t0) * 1000,
        )
        return await self._attach_space_reorder_flags(result)

    async def _require_write_permission(self, space_id: int) -> None:
        """
        Verify that the current user has can_edit permission on the space
        via explicit ReBAC or active space membership.
        """
        allowed = await PermissionService.check(
            user_id=self.login_user.user_id,
            relation="can_edit",
            object_type="knowledge_space",
            object_id=str(space_id),
            login_user=self.login_user,
        )
        if not allowed:
            allowed = await self._membership_satisfies_relation(space_id, "can_edit")
        if not allowed:
            raise SpacePermissionDeniedError()

    async def _require_manage_permission(self, space_id: int) -> None:
        """
        Verify that the current user has can_manage permission on the space
        (required for member management operations).
        """
        allowed = await PermissionService.check(
            user_id=self.login_user.user_id,
            relation="can_manage",
            object_type="knowledge_space",
            object_id=str(space_id),
            login_user=self.login_user,
        )
        if not allowed:
            allowed = await self._membership_satisfies_relation(space_id, "can_manage")
        if not allowed:
            raise SpacePermissionDeniedError()

    async def _require_delete_permission(self, space_id: int) -> Knowledge:
        """
        Verify that the current user has can_delete permission on the space.
        """
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value or space.state == KnowledgeState.DELETING.value:
            raise SpaceNotFoundError()
        allowed = await PermissionService.check(
            user_id=self.login_user.user_id,
            relation="can_delete",
            object_type="knowledge_space",
            object_id=str(space_id),
            login_user=self.login_user,
        )
        if not allowed:
            allowed = await self._membership_satisfies_relation(space_id, "can_delete")
        if not allowed:
            raise SpacePermissionDeniedError()
        return space

    async def _require_resource_permission(
        self,
        relation: str,
        object_type: str,
        object_id: int,
    ) -> None:
        if relation == "can_read" and object_type in {"folder", "knowledge_file"}:
            permission_ids = await self._get_effective_permission_ids(object_type, object_id)
            required_permission = "view_folder" if object_type == "folder" else "view_file"
            if required_permission in permission_ids:
                return
            raise SpacePermissionDeniedError()

        allowed = await PermissionService.check(
            user_id=self.login_user.user_id,
            relation=relation,
            object_type=object_type,
            object_id=str(object_id),
            login_user=self.login_user,
        )
        if not allowed:
            space_id = await self._space_id_for_resource(object_type, object_id)
            if space_id is not None:
                allowed = await self._membership_satisfies_relation(space_id, relation)
        if not allowed:
            raise SpacePermissionDeniedError()

    @staticmethod
    def _dedupe_ids(resource_ids: list[int]) -> list[int]:
        return list(dict.fromkeys(resource_ids))

    @staticmethod
    def _build_minio_deletion_snapshots(files: list[KnowledgeFile]) -> list[dict]:
        return [
            {
                "id": file.id,
                "file_name": file.file_name,
                "object_name": file.object_name,
                "preview_file_object_name": file.preview_file_object_name,
                "bbox_object_name": file.bbox_object_name,
                "thumbnails": file.thumbnails,
                "user_metadata": file.user_metadata or {},
            }
            for file in files
        ]

    @classmethod
    async def _load_minio_deletion_snapshots(
        cls,
        file_ids: list[int],
        known_files: list[KnowledgeFile],
    ) -> list[dict]:
        files_by_id = {int(file.id): file for file in known_files if file.id is not None}
        missing_ids = [file_id for file_id in file_ids if int(file_id) not in files_by_id]
        if missing_ids:
            for file in await KnowledgeFileDao.aget_file_by_ids(missing_ids):
                files_by_id[int(file.id)] = file
        return cls._build_minio_deletion_snapshots(
            [files_by_id[int(file_id)] for file_id in file_ids if int(file_id) in files_by_id]
        )

    def _check_name_sensitive_words(self, name: str) -> None:
        """Raise SpaceNameSensitiveWordError if name hits the knowledge-space sensitive-word policy."""
        result = SensitiveWordPolicyService.check_text(
            tenant_id=self.login_user.tenant_id,
            business_type=SensitiveWordBusinessType.KNOWLEDGE_SPACE_FILE_PARSE,
            text=name,
            space_word_boundaries=True,
        )
        if result.enabled and result.hits:
            raise SpaceNameSensitiveWordError()

    def _check_filename_sensitive_words(self, filename: str) -> None:
        """Raise SpaceFileNameSensitiveWordError if file name hits the sensitive-word policy."""
        result = SensitiveWordPolicyService.check_text(
            tenant_id=self.login_user.tenant_id,
            business_type=SensitiveWordBusinessType.KNOWLEDGE_SPACE_FILE_PARSE,
            text=filename,
            space_word_boundaries=True,
        )
        if result.enabled and result.hits:
            raise SpaceFileNameSensitiveWordError()

    @staticmethod
    def _ensure_space_folder(folder: KnowledgeFile | None, space_id: int) -> KnowledgeFile:
        if (
            not folder
            or folder.file_type != FileType.DIR.value
            or folder.knowledge_id != space_id
            or getattr(folder, "deleted_at", None) is not None
        ):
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
        if getattr(file_record, "deleted_at", None) is not None:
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

    async def _require_folder_relation(
        self,
        space_id: int,
        folder_id: int,
        relation: str,
    ) -> KnowledgeFile:
        await self._require_read_permission(space_id)
        folder = await KnowledgeFileDao.query_by_id(folder_id)
        folder = self._ensure_space_folder(folder, space_id)
        await self._require_resource_permission(relation, "folder", folder.id)
        return folder

    async def _get_folder_for_action(self, space_id: int, folder_id: int) -> KnowledgeFile:
        folder = await KnowledgeFileDao.query_by_id(folder_id)
        return self._ensure_space_folder(folder, space_id)

    async def _require_file_relation(
        self,
        file_id: int,
        relation: str,
        *,
        space_id: int | None = None,
    ) -> KnowledgeFile:
        file_record = await KnowledgeFileDao.query_by_id(file_id)
        if not file_record:
            raise SpaceFileNotFoundError()
        actual_space_id = space_id or file_record.knowledge_id
        await self._require_read_permission(actual_space_id)
        file_record = self._ensure_space_file(file_record, actual_space_id)
        await self._require_resource_permission(relation, "knowledge_file", file_record.id)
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

    async def _require_file_or_folder_relation(
        self,
        space_id: int,
        resource_id: int,
        relation: str,
    ) -> KnowledgeFile:
        resource = await KnowledgeFileDao.query_by_id(resource_id)
        if not resource:
            raise SpaceFileNotFoundError()
        if resource.file_type == FileType.DIR.value:
            return await self._require_folder_relation(space_id, resource_id, relation)
        return await self._require_file_relation(resource_id, relation, space_id=space_id)

    async def _get_active_space_membership(self, space_id: int) -> SpaceChannelMember | None:
        member = await SpaceChannelMemberDao.async_find_member(space_id, self.login_user.user_id)
        if member and member.is_active:
            return member
        return None

    async def _membership_satisfies_relation(self, space_id: int, relation: str) -> bool:
        required_level = _SPACE_RELATION_LEVEL.get(relation)
        if required_level is None:
            return False
        member = await self._get_active_space_membership(space_id)
        if not member:
            return False
        member_relation = _SPACE_MEMBER_ROLE_TO_RELATION.get(member.user_role)
        return _SPACE_MEMBER_RELATION_LEVEL.get(member_relation or "", 0) >= required_level

    async def _membership_permission_ids(self, space_id: int) -> set[str]:
        member = await self._get_active_space_membership(space_id)
        if not member:
            return set()
        relation = _SPACE_MEMBER_ROLE_TO_RELATION.get(member.user_role)
        return default_permission_ids_for_relation(relation or "")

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

    async def _write_resource_parent_tuple(
        self,
        object_type: str,
        object_id: int,
        parent_type: str,
        parent_id: int,
    ) -> None:
        try:
            await PermissionService.batch_write_tuples(
                [
                    TupleOperation(
                        action="write",
                        user=f"{parent_type}:{parent_id}",
                        relation="parent",
                        object=f"{object_type}:{object_id}",
                    ),
                ],
                crash_safe=True,
                raise_on_failure=True,
                stop_on_failure=True,
            )
        except Exception as e:
            _logger.exception(
                "Failed to write parent tuple %s:%s -> %s:%s: %s",
                parent_type,
                parent_id,
                object_type,
                object_id,
                e,
            )
            raise

    async def _initialize_child_resource_permissions(
        self,
        object_type: str,
        object_id: int,
        parent_type: str,
        parent_id: int,
    ) -> None:
        await self._write_resource_parent_tuple(object_type, object_id, parent_type, parent_id)
        try:
            await OwnerService.write_owner_tuple(
                self.login_user.user_id,
                object_type,
                str(object_id),
                enforce_fga_success=True,
            )
        except Exception as e:
            _logger.exception(
                "Failed to write owner tuple for %s %s: %s",
                object_type,
                object_id,
                e,
            )
            raise

    async def _cleanup_resource_tuples(self, resources: list[tuple[str, int]]) -> None:
        for resource_type, resource_id in resources:
            try:
                await OwnerService.delete_resource_tuples(resource_type, str(resource_id))
            except Exception as e:
                _logger.warning(
                    "Failed to delete FGA tuples for %s %s: %s",
                    resource_type,
                    resource_id,
                    e,
                )

    async def _get_relation_models_map(self) -> dict[str, dict]:
        if hasattr(self, "_relation_models_map_cache"):
            return self._relation_models_map_cache
        from bisheng.permission.api.endpoints.resource_permission import (
            _get_relation_models,
            _normalize_model_dict,
        )

        raw_models = await _get_relation_models()
        self._relation_models_map_cache = {m["id"]: _normalize_model_dict(m) for m in raw_models}
        return self._relation_models_map_cache

    async def _get_relation_bindings(self) -> list[dict]:
        if hasattr(self, "_relation_bindings_cache"):
            return self._relation_bindings_cache
        from bisheng.permission.api.endpoints.resource_permission import _get_bindings

        self._relation_bindings_cache = await _get_bindings()
        return self._relation_bindings_cache

    @staticmethod
    def _is_direct_space_user_binding(binding: dict, space_id: int, user_id: int) -> bool:
        return (
            binding.get("resource_type") == "knowledge_space"
            and str(binding.get("resource_id")) == str(space_id)
            and binding.get("subject_type") == "user"
            and str(binding.get("subject_id")) == str(user_id)
        )

    @staticmethod
    def _is_default_join_relation_mirror(
        binding: dict,
        membership: SpaceChannelMember,
    ) -> bool:
        expected_relation = _SPACE_MEMBER_ROLE_TO_RELATION.get(membership.user_role)
        if expected_relation not in {"viewer", "manager"}:
            return False
        return (
            binding.get("subject_type") == "user"
            and binding.get("relation") == expected_relation
            and (binding.get("model_id") or expected_relation) == expected_relation
        )

    def _binding_grants_view_space(
        self,
        binding: dict,
        models: dict[str, dict],
    ) -> bool:
        model_id = binding.get("model_id")
        model = models.get(model_id) if model_id else None
        permission_ids = self._permission_ids_for_relation(
            binding.get("relation") or "",
            model,
        )
        return "view_space" in permission_ids

    async def _has_unsubscribe_rebac_coverage(
        self,
        space_id: int,
        membership: SpaceChannelMember,
    ) -> bool:
        bindings = [
            binding
            for binding in await self._get_relation_bindings()
            if (binding.get("resource_type") == "knowledge_space" and str(binding.get("resource_id")) == str(space_id))
        ]
        if not bindings:
            return False

        models: dict[str, dict] | None = None
        user_subject_strings: set[str] | None = None
        binding_department_paths: dict[int, str] | None = None
        user_department_paths: dict[int, str] | None = None

        for binding in bindings:
            subject_type = binding.get("subject_type")
            if subject_type == "user":
                if not self._is_direct_space_user_binding(binding, space_id, self.login_user.user_id):
                    continue
                if self._is_default_join_relation_mirror(binding, membership):
                    continue
                if models is None:
                    models = await self._get_relation_models_map()
                if self._binding_grants_view_space(binding, models):
                    return True
                continue

            if subject_type not in {"department", "user_group"}:
                continue
            if user_subject_strings is None:
                user_subject_strings = await self._get_current_user_subject_strings()
            if binding_department_paths is None:
                binding_department_paths = await self._get_binding_department_paths(bindings)
            if user_department_paths is None:
                user_department_paths = await FineGrainedPermissionService.get_current_user_department_paths(
                    user_subject_strings,
                )
            if not FineGrainedPermissionService._binding_matches_current_user(
                binding,
                user_subject_strings,
                binding_department_paths,
                user_department_paths,
            ):
                continue
            if models is None:
                models = await self._get_relation_models_map()
            if self._binding_grants_view_space(binding, models):
                return True

        return False

    async def _can_unsubscribe_space(
        self,
        space: Knowledge,
        membership: SpaceChannelMember | None,
    ) -> bool:
        if not membership or not membership.is_active:
            return False
        if space.user_id == self.login_user.user_id or membership.user_role == UserRoleEnum.CREATOR:
            return False
        if (membership.membership_source or "manual") != "manual":
            return False
        return not await self._has_unsubscribe_rebac_coverage(int(space.id), membership)

    @classmethod
    async def sync_direct_space_user_permissions(
        cls,
        space_id: int,
        user_id: int,
        user_role: UserRoleEnum | None,
        *,
        is_active: bool,
    ) -> None:
        """Keep direct space memberships and ReBAC grants in sync."""
        from bisheng.permission.api.endpoints.resource_permission import (
            _binding_key_with_scope,
            _get_bindings,
            _save_bindings,
        )

        desired_relation = None
        if is_active and user_role is not None:
            desired_relation = _SPACE_MEMBER_ROLE_TO_RELATION.get(user_role)
            if desired_relation == "owner":
                desired_relation = None

        relations_to_revoke = {"viewer", "editor", "manager"}
        if desired_relation:
            relations_to_revoke.discard(desired_relation)

        revokes = [
            AuthorizeRevokeItem(
                subject_type="user",
                subject_id=int(user_id),
                relation=relation,
                include_children=False,
            )
            for relation in sorted(relations_to_revoke)
        ]
        grants = []
        if desired_relation:
            grants.append(
                AuthorizeGrantItem(
                    subject_type="user",
                    subject_id=int(user_id),
                    relation=desired_relation,
                    include_children=False,
                    model_id=desired_relation,
                )
            )

        await PermissionService.authorize(
            object_type="knowledge_space",
            object_id=str(space_id),
            grants=grants,
            revokes=revokes,
            enforce_fga_success=True,
        )

        bindings = await _get_bindings()
        updated_bindings = [
            binding for binding in bindings if not cls._is_direct_space_user_binding(binding, space_id, user_id)
        ]
        if desired_relation:
            key = _binding_key_with_scope(
                "knowledge_space",
                str(space_id),
                "user",
                int(user_id),
                desired_relation,
                None,
            )
            updated_bindings.append(
                {
                    "key": key,
                    "resource_type": "knowledge_space",
                    "resource_id": str(space_id),
                    "subject_type": "user",
                    "subject_id": int(user_id),
                    "relation": desired_relation,
                    "include_children": None,
                    "model_id": desired_relation,
                }
            )
        await _save_bindings(updated_bindings)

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

    @classmethod
    async def clear_space_authorization_for_private(
        cls,
        *,
        space: Knowledge,
        child_resources: list[tuple[str, int]],
    ) -> None:
        """Remove non-owner space permissions when a space becomes private."""
        from bisheng.permission.api.endpoints.resource_permission import (
            _get_bindings,
            _save_bindings,
        )

        resources = [("knowledge_space", int(space.id))] + list(child_resources)
        resource_keys = {(resource_type, str(resource_id)) for resource_type, resource_id in resources}

        bindings = await _get_bindings()
        await _save_bindings(
            [
                binding
                for binding in bindings
                if (binding.get("resource_type"), str(binding.get("resource_id"))) not in resource_keys
            ]
        )

        fga = await PermissionService._aget_fga()
        if fga is None:
            raise RuntimeError("FGAClient not available while clearing private-space permissions")

        operations: list[TupleOperation] = []
        for resource_type, resource_id in resources:
            tuples = await fga.read_tuples(object=f"{resource_type}:{resource_id}")
            for tuple_item in tuples:
                if cls._should_preserve_private_space_tuple(space.user_id, resource_type, tuple_item):
                    continue
                operations.append(
                    TupleOperation(
                        action="delete",
                        user=tuple_item["user"],
                        relation=tuple_item["relation"],
                        object=tuple_item["object"],
                    )
                )

        if operations:
            await PermissionService.batch_write_tuples(
                operations,
                crash_safe=True,
                raise_on_failure=True,
                stop_on_failure=True,
            )

        await OwnerService.write_owner_tuple(
            space.user_id,
            "knowledge_space",
            str(space.id),
            enforce_fga_success=True,
        )

    async def _revoke_direct_space_user_permissions(self, space_id: int, user_id: int) -> None:
        """Remove direct ReBAC grants and UI binding metadata for a space user."""
        await self.__class__.sync_direct_space_user_permissions(
            space_id,
            user_id,
            None,
            is_active=False,
        )
        if hasattr(self, "_relation_bindings_cache"):
            delattr(self, "_relation_bindings_cache")

    async def _get_current_user_subject_strings(self) -> set[str]:
        if hasattr(self, "_current_user_subjects_cache"):
            return self._current_user_subjects_cache

        self._current_user_subjects_cache = await FineGrainedPermissionService.get_current_user_subject_strings(
            self.login_user,
        )
        return self._current_user_subjects_cache

    async def _get_binding_department_paths(self, bindings: list[dict]) -> dict[int, str]:
        if hasattr(self, "_binding_department_paths_cache"):
            return self._binding_department_paths_cache

        department_ids = {
            int(binding["subject_id"])
            for binding in bindings
            if binding.get("subject_type") == "department" and binding.get("include_children")
        }
        departments = await DepartmentDao.aget_by_ids(list(department_ids))
        self._binding_department_paths_cache = {dept.id: dept.path or "" for dept in departments}
        return self._binding_department_paths_cache

    @staticmethod
    def _permission_ids_for_relation(
        relation: str,
        model: dict | None = None,
    ) -> set[str]:
        # Runtime is permission-first. If a relation model explicitly defines
        # permissions[], those ids are authoritative for action checks.
        if model is not None:
            permissions = model.get("permissions") or []
            if permissions:
                return set(permissions)
            # Built-in system models still rely on their canonical defaults.
            if model.get("is_system"):
                return default_permission_ids_for_relation(model.get("relation"))
            return set()
        # Legacy tuples without binding metadata fall back to system defaults so
        # old data remains readable during migration.
        return default_permission_ids_for_relation(relation)

    @staticmethod
    def _user_matches_binding(
        binding: dict,
        tuple_user: str,
        user_subject_strings: set[str],
    ) -> bool:
        if tuple_user not in user_subject_strings:
            return False

        expected = (
            f"user:{binding['subject_id']}"
            if binding.get("subject_type") == "user"
            else f"{binding.get('subject_type')}:{binding['subject_id']}#member"
        )
        return tuple_user == expected

    async def _resolve_binding_for_tuple(
        self,
        resource_type: str,
        resource_id: int,
        tuple_user: str,
        relation: str,
        bindings: list[dict],
        binding_department_paths: dict[int, str],
        user_subject_strings: set[str],
    ) -> dict | None:
        exact_subject_type = "user"
        exact_subject_id = None
        if tuple_user.startswith("user_group:"):
            exact_subject_type = "user_group"
            exact_subject_id = int(tuple_user.split(":", 1)[1].split("#", 1)[0])
        elif tuple_user.startswith("department:"):
            exact_subject_type = "department"
            exact_subject_id = int(tuple_user.split(":", 1)[1].split("#", 1)[0])
        elif tuple_user.startswith("user:"):
            exact_subject_id = int(tuple_user.split(":", 1)[1])

        for binding in bindings:
            if binding.get("resource_type") != resource_type or str(binding.get("resource_id")) != str(resource_id):
                continue
            if binding.get("relation") != relation:
                continue
            if exact_subject_id is not None and not binding.get("include_children"):
                if (
                    binding.get("subject_type") == exact_subject_type
                    and int(binding.get("subject_id")) == exact_subject_id
                    and self._user_matches_binding(
                        binding,
                        tuple_user,
                        user_subject_strings,
                    )
                ):
                    return binding

        if tuple_user.startswith("department:"):
            tuple_department_id = int(tuple_user.split(":", 1)[1].split("#", 1)[0])
            tuple_department_rows = await DepartmentDao.aget_by_ids([tuple_department_id])
            tuple_department_path = tuple_department_rows[0].path if tuple_department_rows else ""
            for binding in bindings:
                if binding.get("resource_type") != resource_type or str(binding.get("resource_id")) != str(resource_id):
                    continue
                if binding.get("relation") != relation:
                    continue
                if binding.get("subject_type") != "department" or not binding.get("include_children"):
                    continue
                binding_path = binding_department_paths.get(int(binding.get("subject_id")))
                if binding_path and tuple_department_path and tuple_department_path.startswith(binding_path):
                    return binding
        return None

    async def _build_resource_lineage(
        self,
        object_type: str,
        object_id: int,
        *,
        space_id: int | None = None,
    ) -> list[tuple[str, int]]:
        if object_type == "knowledge_space":
            return [("knowledge_space", object_id)]

        if object_type == "folder":
            folder = await KnowledgeFileDao.query_by_id(object_id)
            folder = self._ensure_space_folder(folder, space_id or folder.knowledge_id)
            ancestor_ids = [int(part) for part in (folder.file_level_path or "").split("/") if part]
            return (
                [("folder", folder.id)]
                + [("folder", fid) for fid in reversed(ancestor_ids)]
                + [
                    ("knowledge_space", folder.knowledge_id),
                ]
            )

        if object_type == "knowledge_file":
            file_record = await KnowledgeFileDao.query_by_id(object_id)
            file_record = self._ensure_space_file(file_record, space_id or file_record.knowledge_id)
            ancestor_ids = [int(part) for part in (file_record.file_level_path or "").split("/") if part]
            return (
                [("knowledge_file", file_record.id)]
                + [("folder", fid) for fid in reversed(ancestor_ids)]
                + [
                    ("knowledge_space", file_record.knowledge_id),
                ]
            )

        return [(object_type, object_id)]

    async def _get_effective_permission_ids(
        self,
        object_type: str,
        object_id: int,
        *,
        space_id: int | None = None,
        tuple_cache: dict[str, list[dict]] | None = None,
        precomputed_permission_level=_LEVEL_UNSET,
    ) -> set[str]:
        # Evaluate permissions across the resource lineage from child -> parent.
        # For a tuple backed by a custom relation model, permissions[] controls
        # runtime actions. Relation-only defaults are kept only as a legacy
        # fallback for old tuples or built-in system models.
        lineage = await self._build_resource_lineage(object_type, object_id, space_id=space_id)
        lineage_binding_can_override = object_type in {"folder", "knowledge_file"}
        user_subject_strings = await self._get_current_user_subject_strings()
        bindings = await self._get_relation_bindings()
        binding_department_paths = await self._get_binding_department_paths(bindings)
        models = await self._get_relation_models_map()
        (
            effective_permissions,
            matched_lineage_binding,
        ) = await FineGrainedPermissionService.get_effective_permission_ids_async(
            self.login_user,
            object_type,
            object_id,
            models=models,
            bindings=bindings,
            binding_department_paths=binding_department_paths,
            user_subject_strings=user_subject_strings,
            lineage=lineage,
            nearest_binding_wins=lineage_binding_can_override,
            return_match_metadata=True,
            use_permission_level_fallback=not lineage_binding_can_override,
            tuple_cache=tuple_cache,
            precomputed_permission_level=precomputed_permission_level,
        )
        for lineage_type, lineage_id in lineage:
            if lineage_type == "knowledge_space":
                if not (lineage_binding_can_override and matched_lineage_binding):
                    effective_permissions.update(await self._membership_permission_ids(int(lineage_id)))
                break
        effective_permissions.update(await self._public_space_viewer_permission_ids(lineage))
        return effective_permissions

    async def batch_qa_file_view_permissions(self, files: list[KnowledgeFile]) -> dict[int, bool]:
        """候选阶段复用已加载入口和业务权限上下文，不重查全部所选空间。"""
        if not files:
            return {}
        if not hasattr(self, "_qa_permission_context"):
            subjects = await self._get_current_user_subject_strings()
            bindings = await self._get_relation_bindings()
            paths = await self._get_binding_department_paths(bindings)
            models = await self._get_relation_models_map()
            members = await SpaceChannelMemberDao.async_get_user_space_members(self.login_user.user_id)
            self._qa_permission_context = {
                "models": models,
                "bindings": bindings,
                "binding_department_paths": paths,
                "user_subject_strings": subjects,
                "tuple_cache": {},
                "tuple_department_paths": {},
            }
            self._qa_memberships = {
                int(member.business_id): default_permission_ids_for_relation(
                    _SPACE_MEMBER_ROLE_TO_RELATION.get(member.user_role, "")
                )
                for member in members
                if member.is_active
            }
        decisions = {}
        # 复用已加载入口路径和祖先 tuple；隐式业务权限仍由原服务判断。
        for file in files:
            permissions, matched = await FineGrainedPermissionService.get_effective_permission_ids_async(
                self.login_user,
                "knowledge_file",
                int(file.id),
                lineage=self._build_item_lineage(file, int(file.knowledge_id)),
                nearest_binding_wins=True,
                return_match_metadata=True,
                use_permission_level_fallback=False,
                **self._qa_permission_context,
            )
            if not matched:
                permissions.update(self._qa_memberships.get(int(file.knowledge_id), set()))
            decisions[int(file.id)] = "view_file" in permissions
        return decisions

    async def _space_user_can_view_all_statuses(self, space_id: int) -> bool:
        """Managers (owner / can_manage, incl. global admin & space creator) see
        files in any status; regular members only see restricted-status files
        (parse-failed / timeout / violation) they uploaded themselves."""
        space_permissions = await self._get_effective_permission_ids("knowledge_space", space_id)
        return "manage_space_relation" in space_permissions

    async def _build_child_permission_context(self, space_id: int) -> dict:
        user_subject_strings = await self._get_current_user_subject_strings()
        bindings = await self._get_relation_bindings()
        binding_department_paths = await self._get_binding_department_paths(bindings)
        models = await self._get_relation_models_map()
        membership_permission_ids = await self._membership_permission_ids(space_id)
        public_space_permission_ids = await self._public_space_viewer_permission_ids([("knowledge_space", space_id)])
        can_view_all_statuses = await self._space_user_can_view_all_statuses(space_id)
        return {
            "models": models,
            "bindings": bindings,
            "binding_department_paths": binding_department_paths,
            "user_subject_strings": user_subject_strings,
            "membership_permission_ids": membership_permission_ids,
            "public_space_permission_ids": public_space_permission_ids,
            "can_view_all_statuses": can_view_all_statuses,
            "tuple_cache": {},
            "tuple_department_paths": {},
        }

    async def _get_child_item_effective_permission_ids(
        self,
        item: KnowledgeFile,
        *,
        space_id: int,
        context: dict,
    ) -> set[str]:
        object_type = "folder" if item.file_type == FileType.DIR.value else "knowledge_file"
        lineage = self._build_item_lineage(item, space_id)
        (
            effective_permissions,
            matched_lineage_binding,
        ) = await FineGrainedPermissionService.get_effective_permission_ids_async(
            self.login_user,
            object_type,
            item.id,
            models=context["models"],
            bindings=context["bindings"],
            binding_department_paths=context["binding_department_paths"],
            user_subject_strings=context["user_subject_strings"],
            lineage=lineage,
            nearest_binding_wins=True,
            return_match_metadata=True,
            tuple_cache=context["tuple_cache"],
            tuple_department_paths=context["tuple_department_paths"],
        )
        if not matched_lineage_binding:
            effective_permissions.update(context["membership_permission_ids"])
        effective_permissions.update(context["public_space_permission_ids"])
        return effective_permissions

    async def get_public_space_file_permissions(
        self,
        space_id: int,
        file_ids: list[int],
    ) -> dict[str, list[dict[str, Any]]]:
        """Batch-resolve portal edit actions without changing public-list read semantics.

        The public-space list deliberately exposes only read access.  This
        endpoint is called after the portal has rendered its current page and
        uses the same child-item evaluator as read/write operations, including
        custom relation models, member roles, and child-level overrides.
        """
        await self._require_read_permission(space_id)
        scope = await KnowledgeSpaceScopeDao.aget_by_space_id(space_id)
        if not scope or self._space_level_value(scope.level) != KnowledgeSpaceLevelEnum.PUBLIC.value:
            raise SpaceInvalidLevelError()

        files = await self._get_space_files_or_raise(space_id, file_ids)

        def action_permission_ids(file_record: KnowledgeFile) -> tuple[str, ...]:
            if file_record.file_type == FileType.DIR.value:
                return (
                    "rename_folder",
                    "download_folder",
                    "delete_folder",
                    "move_folder",
                    "manage_folder_relation",
                )
            return (
                "rename_file",
                "download_file",
                "delete_file",
                "move_file",
                "manage_file_relation",
            )

        is_admin = self.login_user.is_admin() if callable(getattr(self.login_user, "is_admin", None)) else False
        if is_admin:
            return {
                "permissions": [
                    {
                        "file_id": file_record.id,
                        "permission_ids": list(action_permission_ids(file_record)),
                    }
                    for file_record in files
                ]
            }

        context = await self._build_child_permission_context(space_id)
        visible_files = await self._filter_visible_child_items(
            files,
            space_id=space_id,
            context=context,
        )
        if len(visible_files) != len(files):
            # Do not turn this endpoint into a way to probe hidden files.
            raise SpaceFileNotFoundError()

        permission_sets = await asyncio.gather(
            *[
                self._get_child_item_effective_permission_ids(
                    file_record,
                    space_id=space_id,
                    context=context,
                )
                for file_record in files
            ]
        )
        return {
            "permissions": [
                {
                    "file_id": file_record.id,
                    "permission_ids": [
                        permission_id
                        for permission_id in action_permission_ids(file_record)
                        if permission_id in permission_ids
                    ],
                }
                for file_record, permission_ids in zip(files, permission_sets)
            ]
        }

    async def _public_space_viewer_permission_ids(self, lineage: list[tuple[str, int]]) -> set[str]:
        space_id = next(
            (lineage_id for lineage_type, lineage_id in lineage if lineage_type == "knowledge_space"),
            None,
        )
        if space_id is None:
            return set()
        space = await KnowledgeDao.aquery_by_id(int(space_id))
        if not space or space.type != KnowledgeTypeEnum.SPACE.value or space.state == KnowledgeState.DELETING.value:
            return set()
        space_level = getattr(space, "space_level", None)
        if space_level is None:
            scope = await KnowledgeSpaceScopeDao.aget_by_space_id(int(space_id))
            space_level = scope.level if scope else None
        if getattr(space_level, "value", space_level) == KnowledgeSpaceLevelEnum.PUBLIC.value:
            return default_permission_ids_for_relation("viewer")
        return set()

    async def _require_permission_id(
        self,
        object_type: str,
        object_id: int,
        permission_id: str,
        *,
        space_id: int | None = None,
    ) -> None:
        effective_permissions = await self._get_effective_permission_ids(
            object_type,
            object_id,
            space_id=space_id,
        )
        if permission_id not in effective_permissions:
            raise SpacePermissionDeniedError()

    async def require_root_upload_permission(self, space_id: int) -> None:
        """Require upload permission on a knowledge-space root."""
        await self._require_permission_id(
            "knowledge_space",
            space_id,
            _UPLOAD_FILE_TO_SPACE_PERMISSION_ID,
        )

    async def _list_space_child_resources(self, space_id: int) -> list[tuple[str, int]]:
        async with get_async_db_session() as session:
            result = await session.exec(
                select(KnowledgeFile).where(
                    KnowledgeFile.knowledge_id == space_id,
                )
            )
            files = list(result.all())
        self._ensure_container_has_no_distribution_entries(files)
        return [
            ("folder", int(file.id)) if file.file_type == FileType.DIR.value else ("knowledge_file", int(file.id))
            for file in files
        ]

    async def _require_read_permission(self, space_id: int) -> Knowledge:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value or space.state == KnowledgeState.DELETING.value:
            raise SpaceNotFoundError()
        effective_permissions = await self._get_effective_permission_ids("knowledge_space", space_id)
        if "view_space" not in effective_permissions:
            raise SpacePermissionDeniedError()
        return space

    async def _require_no_active_shared_managers(self, space: Knowledge) -> None:
        """B5.2: Block deletion of a shared-storage space with active MANAGER entries.

        When the tenant is routed to shared SPACE storage, the MANAGER entry
        is the canonical content owner for the document's primary version.
        Deleting the manager would orphan the shared-store content projection
        (risk R7: the shared store lifecycle is not per-space). The user must
        first reassign the manager role to another entry in another space, or
        delete the document entirely.

        This check is scoped to the shared-storage path only; legacy per-space
        storage is unaffected.
        """
        from bisheng.knowledge.rag.shared_space_storage import resolve_space_shared_routing

        if (
            resolve_space_shared_routing(
                int(getattr(space, "tenant_id", None) or DEFAULT_TENANT_ID),
                space.type,
            )
            is None
        ):
            return  # Legacy per-space storage: no shared-store manager protection

        # Query active MANAGER entries in this space.
        from bisheng.knowledge.domain.models.knowledge_file import (
            KnowledgeFileEntryStatus,
            KnowledgeFileEntryType,
        )

        async with get_async_db_session() as session:
            statement = (
                select(KnowledgeFile)
                .where(
                    KnowledgeFile.knowledge_id == int(space.id),
                    KnowledgeFile.entry_type == KnowledgeFileEntryType.MANAGER.value,
                    KnowledgeFile.entry_status == KnowledgeFileEntryStatus.ACTIVE.value,
                    KnowledgeFile.reference_document_id.is_not(None),
                    col(KnowledgeFile.deleted_at).is_(None),
                )
                .limit(1)
            )
            result = await session.exec(statement)
            manager_entry = result.first()
            if manager_entry is not None:
                raise KnowledgeDocumentManagerRequiredError(
                    msg=(
                        f"空间 {space.name}（ID={space.id}）中存在活跃的文档管理入口，"
                        "共享存储下文档内容由管理入口持有。请先将管理角色转移至其他空间的入口，"
                        "或删除对应文档后再删除空间。"
                    )
                )

    async def require_parse_queue_read(self, space_id: int) -> Knowledge:
        """Public authorization boundary for parse queue position queries."""
        return await self._require_read_permission(space_id)

    async def filter_visible_files(
        self,
        *,
        space_id: int,
        files: list[KnowledgeFile],
    ) -> list[KnowledgeFile]:
        """Expose the same batched effective visibility used by file listings."""
        return await self._filter_visible_child_items(files, space_id=space_id)

    @staticmethod
    def _is_square_preview_space(space: Knowledge) -> bool:
        return space.is_released and space.auth_type in {
            AuthTypeEnum.PUBLIC,
            AuthTypeEnum.APPROVAL,
        }

    async def _require_space_info_permission(self, space_id: int) -> tuple[Knowledge, bool]:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value or space.state == KnowledgeState.DELETING.value:
            raise SpaceNotFoundError()
        effective_permissions = await self._get_effective_permission_ids("knowledge_space", space_id)
        if "view_space" in effective_permissions:
            return space, True
        if self._is_square_preview_space(space):
            return space, False
        if await self._can_dept_admin_preview_member_personal_space(space):
            return space, False
        raise SpacePermissionDeniedError()

    async def _can_dept_admin_preview_member_personal_space(self, space: Knowledge) -> bool:
        """Dept admin read-only metadata/preview for personal spaces owned by scoped members."""
        from bisheng.knowledge.domain.services.department_admin_member_access import is_dept_admin_of_user

        owner_id = int(getattr(space, "user_id", 0) or 0)
        if not owner_id or owner_id == int(self.login_user.user_id):
            return False
        level = await self._get_space_level(int(space.id))
        if level != KnowledgeSpaceLevelEnum.PERSONAL:
            return False
        return await is_dept_admin_of_user(int(self.login_user.user_id), owner_id)

    async def _resolve_file_preview_access(
        self,
        file_id: int,
        file_record: KnowledgeFile,
    ) -> tuple[bool, bool]:
        """Return (allowed, can_download) for preview; dept-admin member scope is read-only."""
        effective_permissions = await self._get_effective_permission_ids(
            "knowledge_file",
            file_id,
            space_id=file_record.knowledge_id,
        )
        if "view_file" in effective_permissions:
            return True, "download_file" in effective_permissions

        space = await KnowledgeDao.aquery_by_id(int(file_record.knowledge_id))
        if space and await self._can_dept_admin_preview_member_personal_space(space):
            return True, False
        return False, False

    # ──────────────────────────── Space CRUD ──────────────────────────────────

    @staticmethod
    async def _is_auto_tag_feature_visible() -> bool:
        (
            cfg,
            _inherited,
            _src,
            _has_override,
        ) = await WorkStationService.get_knowledge_space_config_with_meta()
        return bool(getattr(cfg, "auto_tag_visible", True)) if cfg else True

    @staticmethod
    async def _is_review_tag_feature_enabled() -> bool:
        (
            cfg,
            _inherited,
            _src,
            _has_override,
        ) = await WorkStationService.get_knowledge_space_config_with_meta()
        return bool(getattr(cfg, "review_tag_visible", True)) if cfg else True

    @staticmethod
    async def _require_review_tag_feature_enabled() -> None:
        if not await KnowledgeSpaceService._is_review_tag_feature_enabled():
            raise ReviewTagFeatureDisabledError()

    @staticmethod
    def _resolve_requested_library_ids(
        auto_tag_library_id: int | None,
        auto_tag_library_ids: list[int] | None = None,
    ) -> list[int]:
        if auto_tag_library_ids is not None:
            return list(dict.fromkeys(int(item) for item in auto_tag_library_ids if item))
        if auto_tag_library_id is not None:
            return [int(auto_tag_library_id)]
        return []

    @staticmethod
    async def _decorate_auto_tag_for_info(result: KnowledgeSpaceInfoResp) -> None:
        """Populate auto-tag wire fields and mask private-library ids."""
        library_ids = await KnowledgeTagLibraryLinkDao.alist_library_ids_by_knowledge(result.id)

        public_ids: list[int] = []
        custom_tags: list[str] = []
        for library_id in library_ids:
            library = await KnowledgeSpaceTagLibraryDao.aget(library_id)
            if not library:
                continue
            if library.owner_knowledge_id is not None and library.owner_knowledge_id == result.id:
                system, manual, _ai = await TagLibraryTagService.list_tag_names(library_id)
                custom_tags.extend(TagLibraryTagService.non_ai_tag_names(system, manual) or list(library.tags or []))
            else:
                public_ids.append(library_id)

        result.auto_tag_library_ids = public_ids or library_ids
        if custom_tags and not public_ids:
            result.auto_tag_mode = "custom"
            result.auto_tag_custom_tags = custom_tags
            result.auto_tag_library_id = None
            result.auto_tag_library_ids = []
            return

        result.auto_tag_mode = "library"
        result.auto_tag_custom_tags = None
        result.auto_tag_library_id = public_ids[0] if public_ids else (library_ids[0] if library_ids else None)
        result.auto_tag_library_ids = public_ids or library_ids

    @classmethod
    async def _apply_auto_tag_binding(
        cls,
        *,
        knowledge: Knowledge,
        auto_tag_enabled: bool,
        auto_tag_library_id: int | None,
        auto_tag_library_ids: list[int] | None = None,
        auto_tag_custom_tags: list[str] | None,
        user_id: int,
        tenant_id: int | None,
        validate_libraries: bool = True,
    ) -> tuple[bool, int | None]:
        """Resolve auto-tag state and sync knowledge↔library links.

        ``validate_libraries=False`` skips the non-empty-library check. Used for
        system-managed spaces (e.g. the lazily created personal space), which bind the
        default library up front — possibly before any tag has been added to it.
        """
        library_update_requested = auto_tag_library_ids is not None or auto_tag_library_id is not None
        if not auto_tag_enabled:
            await KnowledgeSpaceTagLibraryDao.adelete_private_for_knowledge(knowledge.id)
            if library_update_requested:
                requested_ids = cls._resolve_requested_library_ids(
                    auto_tag_library_id,
                    auto_tag_library_ids,
                )
                if requested_ids and validate_libraries:
                    await KnowledgeSpaceTagLibraryService.validate_bindable_libraries(requested_ids)
                await KnowledgeTagLibraryLinkDao.areplace_for_knowledge(
                    knowledge.id,
                    tenant_id,
                    requested_ids,
                )
                primary = requested_ids[0] if requested_ids else None
            else:
                existing_ids = await KnowledgeTagLibraryLinkDao.alist_library_ids_by_knowledge(
                    knowledge.id,
                )
                primary = existing_ids[0] if existing_ids else None
            return False, primary

        requested_ids = cls._resolve_requested_library_ids(
            auto_tag_library_id,
            auto_tag_library_ids,
        )
        if auto_tag_custom_tags is not None and requested_ids:
            raise KnowledgeSpaceTagLibraryInvalidError(msg="不能同时指定标签库与自定义标签")

        if auto_tag_custom_tags is not None:
            normalized = KnowledgeSpaceTagLibraryService.normalize_tags(auto_tag_custom_tags)
            if not normalized:
                raise KnowledgeSpaceTagLibraryInvalidError(msg="开启自动标签时必须提供至少一个自定义标签")
            private = await KnowledgeSpaceTagLibraryDao.aupsert_private(
                knowledge_id=knowledge.id,
                tenant_id=tenant_id,
                user_id=user_id,
                tags=normalized,
            )
            await KnowledgeTagLibraryLinkDao.areplace_for_knowledge(
                knowledge.id,
                tenant_id,
                [int(private.id)],
            )
            return True, int(private.id)

        if requested_ids and validate_libraries:
            await KnowledgeSpaceTagLibraryService.validate_bindable_libraries(requested_ids)
        await KnowledgeSpaceTagLibraryDao.adelete_private_for_knowledge(knowledge.id)
        await KnowledgeTagLibraryLinkDao.areplace_for_knowledge(
            knowledge.id,
            tenant_id,
            requested_ids,
        )
        primary = requested_ids[0] if requested_ids else None
        return True, primary

    async def validate_knowledge_space_create(
        self,
        name: str,
        description: str | None = None,
        icon: str | None = None,
        auth_type: AuthTypeEnum = AuthTypeEnum.PUBLIC,
        is_released: bool = False,
        space_level: KnowledgeSpaceLevelEnum | str | None = KnowledgeSpaceLevelEnum.PERSONAL,
        department_id: int | None = None,
        user_group_id: int | None = None,
        auto_tag_enabled: bool = False,
        auto_tag_library_id: int | None = None,
        auto_tag_library_ids: list[int] | None = None,
        auto_tag_custom_tags: list[str] | None = None,
        skip_user_limit: bool = False,
        approval_request: bool = False,
        is_clinic: bool = False,
    ) -> tuple[KnowledgeSpaceLevelEnum, KnowledgeSpaceOwnerTypeEnum, int]:
        name = self._normalize_space_name(name)
        workbench_llm = await LLMService.get_workbench_llm()
        if not workbench_llm or not workbench_llm.embedding_model:
            raise WorkbenchEmbeddingError()

        level, owner_type, owner_id = await self._resolve_space_scope_on_create(
            space_level=space_level,
            department_id=department_id,
            user_group_id=user_group_id,
            approval_request=approval_request,
            is_clinic=is_clinic,
        )
        await self._ensure_space_name_unique_in_scope(
            name=name,
            level=level,
            owner_type=owner_type,
            owner_id=owner_id,
        )

        auto_tag_touched = (
            auto_tag_enabled
            or auto_tag_library_id is not None
            or auto_tag_library_ids is not None
            or auto_tag_custom_tags is not None
        )
        if auto_tag_custom_tags is not None:
            normalized = KnowledgeSpaceTagLibraryService.normalize_tags(auto_tag_custom_tags)
            if not normalized:
                raise KnowledgeSpaceTagLibraryInvalidError(msg="开启自动标签时必须提供至少一个自定义标签")
        elif auto_tag_touched:
            requested_ids = self._resolve_requested_library_ids(
                auto_tag_library_id,
                auto_tag_library_ids,
            )
            if requested_ids:
                await KnowledgeSpaceTagLibraryService.validate_bindable_libraries(requested_ids)

        return level, owner_type, owner_id

    @serialize_space_name_write()
    async def create_knowledge_space(
        self,
        name: str,
        description: str | None = None,
        icon: str | None = None,
        auth_type: AuthTypeEnum = AuthTypeEnum.PUBLIC,
        is_released: bool = False,
        space_level: KnowledgeSpaceLevelEnum | str | None = KnowledgeSpaceLevelEnum.PERSONAL,
        department_id: int | None = None,
        user_group_id: int | None = None,
        is_clinic: bool = False,
        auto_tag_enabled: bool = False,
        auto_tag_library_id: int | None = None,
        auto_tag_library_ids: list[int] | None = None,
        auto_tag_custom_tags: list[str] | None = None,
        skip_user_limit: bool = False,
        system_managed: bool = False,
        validate_tag_libraries: bool = True,
    ) -> Knowledge:
        """Create a new knowledge space without a per-user count limit.

        ``skip_user_limit`` is retained for compatibility with existing callers.

        ``validate_tag_libraries=False`` binds the requested libraries without the
        non-empty check — for system-managed spaces that bind a default library which
        may not have tags yet.
        """

        await _require_not_write_frozen(int(self.login_user.tenant_id))
        perf_start = time.perf_counter()
        perf_last = perf_start

        def log_perf_stage(stage: str) -> None:
            nonlocal perf_last
            now = time.perf_counter()
            _logger.info(
                "knowledge_space_create_perf stage=%s elapsed_ms=%.2f total_ms=%.2f user_id=%s",
                stage,
                (now - perf_last) * 1000,
                (now - perf_start) * 1000,
                self.login_user.user_id,
            )
            perf_last = now

        name = self._normalize_space_name(name)
        if not system_managed and self._normalize_space_level(space_level) == KnowledgeSpaceLevelEnum.PERSONAL:
            raise SpacePersonalCreateForbiddenError()
        workbench_llm = await LLMService.get_workbench_llm()
        if not workbench_llm or not workbench_llm.embedding_model:
            raise WorkbenchEmbeddingError()

        level, owner_type, owner_id = await self._resolve_space_scope_on_create(
            space_level=space_level,
            department_id=department_id,
            user_group_id=user_group_id,
            is_clinic=is_clinic,
        )
        if system_managed and level == KnowledgeSpaceLevelEnum.PERSONAL and name == self.personal_default_space_name():
            name = await self._allocate_personal_default_space_name()
        await self._ensure_space_name_unique_in_scope(
            name=name,
            level=level,
            owner_type=owner_type,
            owner_id=owner_id,
        )
        if not system_managed and auto_tag_custom_tags is None:
            requested_ids = self._resolve_requested_library_ids(
                auto_tag_library_id,
                auto_tag_library_ids,
            )
            if requested_ids:
                await KnowledgeSpaceTagLibraryService.validate_bindable_libraries(requested_ids)
        log_perf_stage("validate")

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
        )

        knowledge_space = await KnowledgeService.acreate_knowledge_base(
            self.request,
            self.login_user,
            db_knowledge,
            skip_hook=True,
            initialize_indices=False,
        )
        log_perf_stage("db_create")
        self._enqueue_knowledge_space_index_init(
            int(knowledge_space.id),
            int(self.login_user.user_id),
        )
        log_perf_stage("enqueue_index_init")

        if (
            not system_managed
            or auto_tag_enabled
            or auto_tag_library_id is not None
            or auto_tag_library_ids is not None
            or auto_tag_custom_tags is not None
        ):
            resolved_enabled, resolved_library_id = await self._apply_auto_tag_binding(
                knowledge=knowledge_space,
                auto_tag_enabled=auto_tag_enabled,
                auto_tag_library_id=auto_tag_library_id,
                auto_tag_library_ids=auto_tag_library_ids,
                auto_tag_custom_tags=auto_tag_custom_tags,
                user_id=self.login_user.user_id,
                tenant_id=self.login_user.tenant_id,
                validate_libraries=validate_tag_libraries,
            )
            if resolved_enabled or resolved_library_id is not None:
                # The library binding itself lives in knowledge_tag_library_link,
                # written by _apply_auto_tag_binding above. Only the on/off flag
                # belongs on the space row.
                knowledge_space.auto_tag_enabled = resolved_enabled
                knowledge_space = await KnowledgeDao.async_update_space(knowledge_space)
            log_perf_stage("auto_tag")

        member = SpaceChannelMember(
            business_id=str(knowledge_space.id),
            business_type=BusinessTypeEnum.SPACE,
            user_id=self.login_user.user_id,
            user_role=UserRoleEnum.CREATOR,
            status=MembershipStatusEnum.ACTIVE,
        )
        await SpaceChannelMemberDao.async_insert_member(member)

        # F008: Write owner tuple to OpenFGA (INV-2)
        try:
            await OwnerService.write_owner_tuple(
                self.login_user.user_id,
                "knowledge_space",
                str(knowledge_space.id),
            )
        except Exception as e:
            _logger.warning(
                "Failed to write owner tuple for knowledge_space %s: %s",
                knowledge_space.id,
                e,
            )
        log_perf_stage("owner_tuple")

        await self._create_space_scope(
            space_id=int(knowledge_space.id),
            level=level,
            owner_type=owner_type,
            owner_id=owner_id,
        )
        self._created_space_scope_by_id[int(knowledge_space.id)] = (level, owner_type, owner_id)
        log_perf_stage("scope_create")

        # Department spaces and clinic spaces both require one canonical
        # department binding. Portal discovery and department-file approval
        # intentionally fail closed when scope and binding disagree.
        should_create_department_binding = department_id is not None and (
            level == KnowledgeSpaceLevelEnum.DEPARTMENT or (is_clinic and KnowledgeSpaceLevelEnum.is_team_level(level))
        )
        if should_create_department_binding:
            try:
                await DepartmentKnowledgeSpaceDao.acreate(
                    tenant_id=int(self.login_user.tenant_id),
                    department_id=int(department_id),
                    space_id=int(knowledge_space.id),
                    created_by=int(self.login_user.user_id),
                )
                log_perf_stage("department_binding")
            except Exception as e:
                _logger.exception(
                    "Failed to write department_knowledge_space binding for space %s: %s",
                    knowledge_space.id,
                    e,
                )
                raise

            if is_clinic:
                await self._grant_default_scope_permissions(
                    level=KnowledgeSpaceLevelEnum.DEPARTMENT,
                    owner_id=int(department_id),
                    space_id=int(knowledge_space.id),
                )

        self._enqueue_default_scope_permissions(
            level=level,
            owner_id=owner_id,
            space_id=int(knowledge_space.id),
        )
        log_perf_stage("enqueue_scope_permission")

        # Audit log for knowledge space creation
        await KnowledgeAuditTelemetryService.audit_create_knowledge_space(
            self.login_user, self.request, knowledge_space
        )
        log_perf_stage("audit")
        _logger.info(
            "knowledge_space_create_perf stage=total total_ms=%.2f user_id=%s space_id=%s",
            (time.perf_counter() - perf_start) * 1000,
            self.login_user.user_id,
            knowledge_space.id,
        )

        return knowledge_space

    async def get_space_info(self, space_id: int) -> KnowledgeSpaceInfoResp:
        from bisheng.worker import rebuild_knowledge_celery

        space, has_content_permission = await self._require_space_info_permission(space_id)

        result = KnowledgeSpaceInfoResp(**space.model_dump())
        member_info = None
        if space.user_id != self.login_user.user_id:
            create_user = await UserDao.aget_user(space.user_id)
            result.user_name = create_user.user_name if create_user else str(space.user_id)
        else:
            result.user_name = self.login_user.user_name
        if space.user_id == self.login_user.user_id:
            result.user_role = UserRoleEnum.CREATOR
            self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
        else:
            member_info = await SpaceChannelMemberDao.async_find_member(
                space_id=space.id,
                user_id=self.login_user.user_id,
            )
            if member_info:
                self._apply_subscription_flags(result, self._resolve_subscription_status(member_info))
                if member_info.is_active:
                    result.user_role = member_info.user_role
            elif has_content_permission and not self.login_user.is_admin():
                self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
            if result.user_role is None and has_content_permission:
                level = await PermissionService.get_permission_level(
                    user_id=self.login_user.user_id,
                    object_type="knowledge_space",
                    object_id=str(space_id),
                    login_user=self.login_user,
                )
                result.user_role = self._permission_level_to_space_user_role(level)
                is_global_admin = False
                is_admin = getattr(self.login_user, "is_admin", None)
                if callable(is_admin):
                    is_global_admin = bool(is_admin())
                if result.user_role is not None and not is_global_admin:
                    self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
            if result.user_role is None and has_content_permission:
                result.user_role = UserRoleEnum.MEMBER
        result.can_unsubscribe = await self._can_unsubscribe_space(space, member_info)
        await self._decorate_department_metadata([result])
        await self._decorate_auto_tag_for_info(result)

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

        await self._attach_space_reorder_flags([result])
        return result

    async def get_shougang_portal_space_levels(self) -> list[dict]:
        return [
            {"value": KnowledgeSpaceLevelEnum.PUBLIC.value, "label": "公共空间"},
            {"value": KnowledgeSpaceLevelEnum.DEPARTMENT.value, "label": "部门空间"},
            {"value": KnowledgeSpaceLevelEnum.TEAM.value, "label": "团队空间"},
            {"value": KnowledgeSpaceLevelEnum.PERSONAL.value, "label": "个人空间"},
        ]

    async def get_shougang_portal_personal_spaces(self) -> dict:
        grouped = await self.get_grouped_spaces()
        fav_space_id: int | None = None
        try:
            fav = await self._ensure_favorite_space()
            fav_space_id = int(fav.id)
        except Exception as exc:  # best-effort：收藏库懒创建失败不应阻断个人库列表
            logger.warning("ensure favorite space failed in personal-spaces: {}", exc)
        items: list[ShougangPortalPersonalSpaceItemResp] = []
        for space in getattr(grouped, "personal_spaces", []) or []:
            if getattr(space, "space_level", KnowledgeSpaceLevelEnum.PERSONAL) != KnowledgeSpaceLevelEnum.PERSONAL:
                continue
            is_fav = bool(getattr(space, "is_favorite", False)) or (
                fav_space_id is not None and int(space.id) == fav_space_id
            )
            permission_ids = await self._get_effective_permission_ids("knowledge_space", int(space.id))
            if _UPLOAD_FILE_TO_SPACE_PERMISSION_ID not in permission_ids and not is_fav:
                continue
            items.append(
                ShougangPortalPersonalSpaceItemResp(
                    id=int(space.id),
                    name=str(space.name or ""),
                    description=str(space.description or ""),
                    file_count=int(getattr(space, "file_num", 0) or 0),
                    updated_at=self._serialize_datetime(getattr(space, "update_time", None)),
                    is_favorite=is_fav,
                )
            )
        # 收藏库若刚建、尚未出现在 grouped 里，补进列表
        if fav_space_id is not None and not any(it.id == fav_space_id for it in items):
            fav_row = await KnowledgeDao.aquery_by_id(fav_space_id)
            if fav_row:
                items.append(
                    ShougangPortalPersonalSpaceItemResp(
                        id=fav_space_id,
                        name=str(fav_row.name or "我的收藏"),
                        description=str(fav_row.description or ""),
                        file_count=0,
                        updated_at=self._serialize_datetime(getattr(fav_row, "update_time", None)),
                        is_favorite=True,
                    )
                )
        items.sort(key=lambda x: not x.is_favorite)  # 收藏库排首位
        data = [item.model_dump(mode="json") for item in items]
        return {"data": data, "total": len(data)}

    FAVORITE_SPACE_NAME = "我的收藏"

    async def _find_favorite_space(self) -> Knowledge | None:
        return await KnowledgeDao.aget_user_favorite_space(self.login_user.user_id)

    async def _adopt_existing_favorite_space(self) -> Knowledge | None:
        """收编：用户已有同名个人库（含本功能上线前手动创建的『我的收藏』）时，
        将其标记为 is_favorite 复用，避免创建撞名(SpaceNameDuplicateError)。"""
        space = await KnowledgeDao.async_get_personal_space_by_owner_name(
            owner_id=self.login_user.user_id,
            name=self.FAVORITE_SPACE_NAME,
        )
        if not space:
            return None
        if not getattr(space, "is_favorite", False):
            space.is_favorite = True
            space = await KnowledgeDao.async_update_space(space)
        return space

    async def _create_favorite_space(self) -> Knowledge:
        space = await self.create_knowledge_space(
            name=self.FAVORITE_SPACE_NAME,
            description="系统默认收藏知识库",
            auth_type=AuthTypeEnum.PRIVATE,
            space_level=KnowledgeSpaceLevelEnum.PERSONAL,
            skip_user_limit=True,
            system_managed=True,
        )
        space.is_favorite = True
        try:
            await KnowledgeDao.async_update_space(space)
        except Exception:
            # 并发下他人已抢先建成收藏库（唯一索引 uq_knowledge_favorite_user 冲突）：
            # 清理本次刚建的孤儿空间并上抛，交由 _ensure_favorite_space 回查复用赢家。
            try:
                await KnowledgeDao.async_delete_knowledge(int(space.id), only_clear=False)
            except Exception as cleanup_exc:
                logger.warning("cleanup orphan favorite space {} failed: {}", getattr(space, "id", None), cleanup_exc)
            raise
        return space

    async def _ensure_favorite_space(self) -> Knowledge:
        """懒创建、幂等：已有收藏库→返回；有同名个人库→收编；否则创建；并发/撞名兜底回查+收编。"""
        existing = await self._find_favorite_space()
        if existing:
            return existing
        adopted = await self._adopt_existing_favorite_space()
        if adopted:
            return adopted
        try:
            return await self._create_favorite_space()
        except Exception:
            again = await self._find_favorite_space()
            if again:
                return again
            adopted_again = await self._adopt_existing_favorite_space()
            if adopted_again:
                return adopted_again
            raise

    def personal_default_space_name(self) -> str:
        return f"{self.login_user.user_name.strip()[:196]}的知识库"

    async def _allocate_personal_default_space_name(self) -> str:
        """调用方持有全局名称锁, 按原名、账号后缀、随机数字顺序分配。"""
        async with get_async_db_session() as session:
            repository = KnowledgeRepositoryImpl(session)
            name = self.personal_default_space_name()
            if not await repository.personal_space_name_exists_globally(name):
                return name
            user = await UserDao.aget_user(self.login_user.user_id)
            external_id = str(getattr(user, "external_id", None) or "").strip()
            suffix = (external_id or str(self.login_user.user_id))[-4:]

            def candidate(extra: str = "") -> str:
                ending = f"{suffix}{extra}的知识库"
                return f"{self.login_user.user_name.strip()[: 200 - len(ending)]}{ending}"

            name = candidate()
            if not await repository.personal_space_name_exists_globally(name):
                return name
            for _ in range(20):
                name = candidate(str(100000 + secrets.randbelow(900000)))
                if not await repository.personal_space_name_exists_globally(name):
                    return name
        raise SpaceNameAllocationBusyError()

    async def _resolve_default_tag_library_id(self) -> int | None:
        """Resolve the tag library auto-bound to a newly created personal space.

        Prefers the builtin library named ``DEFAULT_TAG_LIBRARY_NAME``; falls back to
        the earliest builtin one (smallest id) so a rename never leaves new spaces
        unbound. Returns None only when no builtin library exists — the space is then
        created without one. An empty library still binds: the caller skips the
        non-empty check for system-managed spaces.
        """
        libraries = await KnowledgeSpaceTagLibraryDao.alist_by_one()
        if not libraries:
            return None
        ordered = sorted(libraries, key=lambda library: int(library.id))
        chosen = next(
            (library for library in ordered if (library.name or "").strip() == DEFAULT_TAG_LIBRARY_NAME),
            ordered[0],
        )
        return int(chosen.id)

    async def _find_personal_default_space(self) -> Knowledge | None:
        existing = await KnowledgeDao.async_get_personal_space_by_owner_name(
            owner_id=self.login_user.user_id,
            name=self.personal_default_space_name(),
        )
        if existing:
            return existing
        # 随机后缀、人员更名不改变库的所属人, 不能因显示名变化再创建一份。
        async with get_async_db_session() as session:
            return await KnowledgeRepositoryImpl(session).find_personal_default_space_by_owner(self.login_user.user_id)

    async def _ensure_personal_default_space(self) -> Knowledge:
        """复用已有默认库, 缺失时按租户和用户串行创建。"""
        from bisheng.knowledge.domain.services.personal_default_space_creation_guard import (
            PersonalDefaultSpaceCreationGuard,
        )

        existing = await self._find_personal_default_space()
        if existing:
            return existing
        guard = PersonalDefaultSpaceCreationGuard(self.login_user.tenant_id, self.login_user.user_id)
        return await guard.run(self._create_personal_default_space_if_missing)

    async def _create_personal_default_space_if_missing(self) -> Knowledge:
        # 等待锁时其他请求可能已经建成, 必须在锁内重新查询。
        existing = await self._find_personal_default_space()
        if existing:
            return existing
        # Bind the default tag library at creation time; None means no builtin library
        # exists and the space is created without one.
        default_library_id = await self._resolve_default_tag_library_id()
        try:
            return await self.create_knowledge_space(
                name=self.personal_default_space_name(),
                description="个人默认知识库",
                auth_type=AuthTypeEnum.PRIVATE,
                space_level=KnowledgeSpaceLevelEnum.PERSONAL,
                skip_user_limit=True,
                system_managed=True,
                auto_tag_library_ids=[default_library_id] if default_library_id else None,
                # System-managed space: bind the default library even when it has no
                # tags yet, instead of failing the user's first portal visit.
                validate_tag_libraries=False,
            )
        except Exception:
            logger.exception("Personal default space creation failed user_id={}", self.login_user.user_id)
            again = await self._find_personal_default_space()
            if again:
                return again
            raise

    async def ensure_personal_default_space(self) -> Knowledge:
        """Get or create the login user's default personal knowledge space."""
        return await self._ensure_personal_default_space()

    async def ensure_personal_default_space_for_owner(self, owner: UserPayload) -> Knowledge:
        """Get or create the default personal knowledge space for ``owner``.

        Temporarily switches ``login_user`` so the space is named, owned, and
        authorized as that user, then restores the previous identity.
        """
        previous = self.login_user
        self.login_user = owner
        try:
            return await self._ensure_personal_default_space()
        finally:
            self.login_user = previous

    async def _ensure_personal_spaces(self) -> tuple[Knowledge, Knowledge]:
        """确保并返回当前用户固定的『我的收藏』和默认个人知识库。"""
        favorite_space = await self._ensure_favorite_space()
        default_space = await self._ensure_personal_default_space()
        return favorite_space, default_space

    async def _get_personal_spaces(self) -> list[KnowledgeSpaceInfoResp]:
        """Return the current user's two fixed personal spaces without ReBAC checks.

        Personal spaces are system-managed, private resources: the only valid
        entries are the user's favorite space and ``{username}的知识库``.  They
        are therefore not part of the all-accessible-space permission fan-out.
        """
        favorite_space, default_space = await self._ensure_personal_spaces()
        spaces_by_id = {
            int(space.id): space for space in (favorite_space, default_space) if getattr(space, "id", None) is not None
        }
        spaces = list(spaces_by_id.values())
        if not spaces:
            return []

        file_count_map = await KnowledgeFileDao.async_count_success_files_batch([int(space.id) for space in spaces])
        result: list[KnowledgeSpaceInfoResp] = []
        for space in spaces:
            item = KnowledgeSpaceInfoResp(
                **space.model_dump(),
                is_pinned=False,
                user_name=self.login_user.user_name,
                file_num=int(file_count_map.get(int(space.id), 0) or 0),
                space_level=KnowledgeSpaceLevelEnum.PERSONAL,
                owner_type=KnowledgeSpaceOwnerTypeEnum.USER,
                owner_id=int(self.login_user.user_id),
                owner_name=self.login_user.user_name,
            )
            item.user_role = UserRoleEnum.CREATOR
            self._apply_subscription_flags(item, SpaceSubscriptionStatusEnum.SUBSCRIBED)
            result.append(item)

        result.sort(key=lambda space: not bool(getattr(space, "is_favorite", False)))
        return result

    @staticmethod
    def _favorite_ref_meta(
        source_space_id: int,
        source_file_id: int,
        canonical_document_id: int | None = None,
    ) -> dict:
        reference = {
            "source_space_id": int(source_space_id),
            "source_file_id": int(source_file_id),
        }
        if canonical_document_id is not None:
            reference["canonical_document_id"] = int(canonical_document_id)
        return {"favorite_reference": reference}

    async def _resolve_favorite_durable_target(
        self,
        *,
        source_space_id: int,
        source_file_id: int,
        require_view_permission: bool,
    ) -> tuple[int, int | None]:
        resolver = getattr(
            self,
            "document_durable_reference_resolver",
            None,
        )
        if resolver is None:
            return int(source_file_id), None
        from bisheng.knowledge.domain.services.knowledge_document_entry_resolver import (
            KnowledgeDocumentEntryResolutionError,
        )

        try:
            resolved = await resolver.resolve(
                tenant_id=int(self.login_user.tenant_id),
                requested_space_id=int(source_space_id),
                durable_file_id=int(source_file_id),
                require_view_permission=require_view_permission,
            )
        except KnowledgeDocumentEntryResolutionError:
            return int(source_file_id), None
        return (
            int(resolved.entry_file_id),
            (int(resolved.canonical_document_id) if resolved.canonical_document_id is not None else None),
        )

    async def _find_favorite_reference(
        self,
        fav_space_id,
        source_space_id,
        source_file_id,
        canonical_document_id: int | None = None,
    ):
        rows, _ = await KnowledgeFileDao.aget_references_by_knowledge_id(int(fav_space_id))
        for row in rows:
            meta = (row.user_metadata or {}).get("favorite_reference") or {}
            stored_space_id = int(meta.get("source_space_id") or 0)
            stored_file_id = int(meta.get("source_file_id") or 0)
            if stored_space_id == int(source_space_id) and stored_file_id == int(source_file_id):
                return row
            if canonical_document_id is None or stored_space_id != int(source_space_id):
                continue
            stored_document_id = (
                int(meta["canonical_document_id"]) if meta.get("canonical_document_id") is not None else None
            )
            if stored_document_id is None and stored_file_id > 0:
                _, stored_document_id = await self._resolve_favorite_durable_target(
                    source_space_id=stored_space_id,
                    source_file_id=stored_file_id,
                    require_view_permission=False,
                )
            if stored_document_id == int(canonical_document_id):
                return row
        return None

    async def _create_favorite_reference(
        self,
        fav_space,
        source_space,
        source_file,
        *,
        canonical_document_id: int | None,
    ):
        ref = KnowledgeFile(
            tenant_id=int(self.login_user.tenant_id),
            knowledge_id=int(fav_space.id),
            user_id=self.login_user.user_id,
            file_name=source_file.file_name,
            file_type=source_file.file_type,
            md5=source_file.md5,
            status=KnowledgeFileStatus.SUCCESS.value,
            file_source="favorite_reference",
            user_metadata=self._favorite_ref_meta(
                int(source_space.id),
                int(source_file.id),
                canonical_document_id,
            ),
        )
        return await KnowledgeFileDao.aadd_file(ref)

    async def create_shougang_portal_favorite(
        self,
        req: ShougangPortalFavoriteCreateReq,
    ) -> ShougangPortalFavoriteCreateResp:
        source_space = await KnowledgeDao.aquery_by_id(req.source_space_id)
        if not source_space or source_space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        source_file_id, canonical_document_id = await self._resolve_favorite_durable_target(
            source_space_id=req.source_space_id,
            source_file_id=req.source_file_id,
            require_view_permission=False,
        )
        source_file, _ = await self._get_authorized_shougang_portal_file(
            space_id=req.source_space_id,
            file_id=source_file_id,
        )
        source_file = self._ensure_space_file(source_file, req.source_space_id)
        source_file_id = int(source_file.id)

        fav_space = await self._ensure_favorite_space()
        existing = await self._find_favorite_reference(
            int(fav_space.id),
            req.source_space_id,
            source_file_id,
            canonical_document_id,
        )
        if existing:
            title = Path(existing.file_name or source_file.file_name or "").stem
            return ShougangPortalFavoriteCreateResp(
                favorite_file_id=int(existing.id),
                space_id=int(fav_space.id),
                source_space_id=req.source_space_id,
                source_file_id=source_file_id,
                title=title,
            )

        ref_file = await self._create_favorite_reference(
            fav_space,
            source_space,
            source_file,
            canonical_document_id=canonical_document_id,
        )
        await KnowledgeDao.async_update_knowledge_update_time_by_id(int(fav_space.id))
        # 积分旁路：首次收藏计入 G3 去重人数；已存在收藏的 early-return 不触发。
        try:
            from bisheng.points.domain.services.points_award_hooks import notify_favorite_changed

            await notify_favorite_changed(
                tenant_id=int(
                    getattr(source_file, "tenant_id", None)
                    or getattr(source_space, "tenant_id", None)
                    or self.login_user.tenant_id
                    or 1
                ),
                source_file_id=source_file_id,
                source_space_id=int(req.source_space_id),
                uploader_id=int(source_file.user_id) if getattr(source_file, "user_id", None) else None,
            )
        except Exception:
            _logger.exception(
                "points.award.hooks favorite notify failed source_file_id=%s",
                source_file_id,
            )
        try:
            await KnowledgeSpaceContentStat.enqueue_success_event_async(
                file_id=source_file_id,
                user_id=self.login_user.user_id,
                event_type=BaseTelemetryTypeEnum.PORTAL_FAVORITE.value,
                record_type="favorite_daily",
                source_app="shougang_portal",
                scene="document_favorite",
                entry_point="favorite_action",
            )
        except Exception:
            _logger.exception(
                "knowledge content favorite projection failed source_file_id=%s",
                source_file_id,
            )
        title = Path(ref_file.file_name or source_file.file_name or "").stem
        return ShougangPortalFavoriteCreateResp(
            favorite_file_id=int(ref_file.id),
            space_id=int(fav_space.id),
            source_space_id=req.source_space_id,
            source_file_id=source_file_id,
            title=title,
        )

    async def remove_shougang_portal_favorite(
        self, req: ShougangPortalFavoriteRemoveReq
    ) -> ShougangPortalFavoriteRemoveResp:
        fav_space = await self._find_favorite_space()
        if not fav_space:
            return ShougangPortalFavoriteRemoveResp(removed=False)
        source_file_id, canonical_document_id = await self._resolve_favorite_durable_target(
            source_space_id=req.source_space_id,
            source_file_id=req.source_file_id,
            require_view_permission=False,
        )
        ref = await self._find_favorite_reference(
            int(fav_space.id),
            req.source_space_id,
            source_file_id,
            canonical_document_id,
        )
        if not ref:
            return ShougangPortalFavoriteRemoveResp(removed=False)
        await KnowledgeFileDao.adelete_batch([int(ref.id)])
        await KnowledgeDao.async_update_knowledge_update_time_by_id(int(fav_space.id))
        return ShougangPortalFavoriteRemoveResp(removed=True)

    async def get_shougang_portal_favorite_status(
        self, req: ShougangPortalFavoriteStatusReq
    ) -> ShougangPortalFavoriteStatusResp:
        fav_space = await self._find_favorite_space()
        data = []
        for item in req.items:
            favorited = False
            if fav_space:
                source_file_id, canonical_document_id = await self._resolve_favorite_durable_target(
                    source_space_id=item.space_id,
                    source_file_id=item.file_id,
                    require_view_permission=True,
                )
                favorited = (
                    await self._find_favorite_reference(
                        int(fav_space.id),
                        item.space_id,
                        source_file_id,
                        canonical_document_id,
                    )
                    is not None
                )
            data.append(
                ShougangPortalFavoriteStatusResultItem(
                    space_id=item.space_id,
                    file_id=item.file_id,
                    favorited=favorited,
                )
            )
        return ShougangPortalFavoriteStatusResp(data=data)

    async def list_shougang_portal_favorites(
        self, page: int = 1, page_size: int = 20
    ) -> ShougangPortalFavoriteFilesResp:
        fav_space = await self._find_favorite_space()
        if not fav_space:
            return ShougangPortalFavoriteFilesResp(data=[], total=0, page=page, page_size=page_size)
        rows, total = await KnowledgeFileDao.aget_references_by_knowledge_id(
            int(fav_space.id), page=page, page_size=page_size
        )
        data: list[ShougangPortalFavoriteFileItem] = []
        for ref in rows:
            meta = (ref.user_metadata or {}).get("favorite_reference") or {}
            src_space = int(meta.get("source_space_id") or 0)
            src_file = int(meta.get("source_file_id") or 0)
            current_file_id, _ = await self._resolve_favorite_durable_target(
                source_space_id=src_space,
                source_file_id=src_file,
                require_view_permission=True,
            )
            alive = False
            current_file = None
            if current_file_id:
                current_file = await KnowledgeFileDao.query_by_id(current_file_id)
                alive = (
                    current_file is not None
                    and int(current_file.knowledge_id) == src_space
                    and getattr(current_file, "deleted_at", None) is None
                )
            data.append(
                ShougangPortalFavoriteFileItem(
                    favorite_file_id=int(ref.id),
                    source_space_id=src_space,
                    source_file_id=(current_file_id if alive else src_file),
                    title=Path((current_file.file_name if current_file is not None else ref.file_name) or "").stem,
                    file_name=str((current_file.file_name if current_file is not None else ref.file_name) or ""),
                    status="valid" if alive else "invalid",
                    invalid_reason=None if alive else "source_deleted",
                    updated_at=self._serialize_datetime(getattr(ref, "update_time", None)),
                )
            )
        return ShougangPortalFavoriteFilesResp(data=data, total=total, page=page, page_size=page_size)

    @staticmethod
    def _enum_value(value) -> str:
        raw = getattr(value, "value", value)
        return str(raw or "")

    @classmethod
    def _hash_shougang_portal_share_secret(cls, secret: str) -> str:
        normalized = str(secret or "")
        if not normalized:
            return ""
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            normalized.encode("utf-8"),
            salt.encode("utf-8"),
            cls._SHOUGANG_PORTAL_SHARE_SECRET_ITERATIONS,
        ).hex()
        return (
            f"{cls._SHOUGANG_PORTAL_SHARE_SECRET_ALGORITHM}$"
            f"{cls._SHOUGANG_PORTAL_SHARE_SECRET_ITERATIONS}${salt}${digest}"
        )

    @classmethod
    def _verify_shougang_portal_share_secret(cls, secret: str, secret_hash: str) -> bool:
        if not secret_hash:
            return True
        parts = str(secret_hash).split("$")
        if len(parts) != 4 or parts[0] != cls._SHOUGANG_PORTAL_SHARE_SECRET_ALGORITHM:
            return False
        try:
            iterations = int(parts[1])
        except ValueError:
            return False
        salt = parts[2]
        expected = parts[3]
        actual = hashlib.pbkdf2_hmac(
            "sha256",
            str(secret or "").encode("utf-8"),
            salt.encode("utf-8"),
            iterations,
        ).hex()
        return hmac.compare_digest(actual, expected)

    @staticmethod
    def _generate_shougang_portal_invite_code() -> str:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        return "".join(secrets.choice(alphabet) for _ in range(6))

    @staticmethod
    def _is_shougang_portal_share_expired(share_link: ShareLink) -> bool:
        expire_time = int(getattr(share_link, "expire_time", 0) or 0)
        create_time = getattr(share_link, "create_time", None)
        if expire_time <= 0 or not create_time:
            return False
        return create_time + timedelta(seconds=expire_time) < datetime.now()

    @staticmethod
    def _shougang_portal_share_not_after(share_link: ShareLink) -> int | None:
        expire_time = int(getattr(share_link, "expire_time", 0) or 0)
        create_time = getattr(share_link, "create_time", None)
        if expire_time <= 0 or not create_time:
            return None
        return int((create_time + timedelta(seconds=expire_time)).timestamp())

    @staticmethod
    def _shougang_portal_share_permissions(meta_data: dict) -> ShougangPortalSharePermissions:
        permissions = meta_data.get("permissions") or {}
        return ShougangPortalSharePermissions(
            view=True,
            download=bool(permissions.get("download")),
            upload=False,
        )

    async def _save_shougang_portal_share_link(self, share_link: ShareLink) -> ShareLink:
        async with get_async_db_session() as session:
            repository = ShareLinkRepositoryImpl(session)
            return await repository.save(share_link)

    async def _get_shougang_portal_share_link(self, share_token: str) -> ShareLink:
        async with get_async_db_session() as session:
            repository = ShareLinkRepositoryImpl(session)
            share_link = await repository.find_one(share_token=share_token)
        if not share_link:
            raise NotFoundError()
        return share_link

    def _require_shougang_portal_file_share_link(self, share_link: ShareLink) -> dict:
        resource_type = self._enum_value(getattr(share_link, "resource_type", ""))
        if resource_type not in {
            ShareResourceTypeEnum.KNOWLEDGE_SPACE_FILE.value,
            ShareResourceTypeEnum.KNOWLEDGE_SPACE_FILE.name,
        }:
            raise NotFoundError()
        status = self._enum_value(getattr(share_link, "status", ""))
        if status not in {
            ShareLinkStatusEnum.ACTIVE.value,
            ShareLinkStatusEnum.ACTIVE.name,
        }:
            raise NotFoundError()
        meta_data = getattr(share_link, "meta_data", None) or {}
        if not isinstance(meta_data, dict):
            raise NotFoundError()
        return meta_data

    async def _resolve_shougang_portal_space_department_id(self, space_id: int) -> int:
        binding = await DepartmentKnowledgeSpaceDao.aget_by_space_id(space_id)
        if binding and getattr(binding, "department_id", None) is not None:
            return int(binding.department_id)

        scope = await KnowledgeSpaceScopeDao.aget_by_space_id(space_id)
        scope_level = self._enum_value(getattr(scope, "level", "")) if scope else ""
        if (
            scope
            and scope_level == KnowledgeSpaceLevelEnum.DEPARTMENT.value
            and self._enum_value(getattr(scope, "owner_type", "")) == KnowledgeSpaceOwnerTypeEnum.DEPARTMENT.value
            and getattr(scope, "owner_id", None) is not None
        ):
            return int(scope.owner_id)
        return 0

    async def _resolve_shougang_portal_create_share_department_id(self, source_space: Knowledge) -> int:
        space_id = int(source_space.id)
        scope = await KnowledgeSpaceScopeDao.aget_by_space_id(space_id)
        scope_level = self._enum_value(getattr(scope, "level", "")) if scope else ""
        if scope and scope_level == KnowledgeSpaceLevelEnum.PERSONAL.value:
            return await self._resolve_shougang_portal_current_user_department_id()
        if (
            scope
            and scope_level == KnowledgeSpaceLevelEnum.DEPARTMENT.value
            and self._enum_value(getattr(scope, "owner_type", "")) == KnowledgeSpaceOwnerTypeEnum.DEPARTMENT.value
            and getattr(scope, "owner_id", None) is not None
        ):
            return int(scope.owner_id)
        space_department_id = await self._resolve_shougang_portal_space_department_id(space_id)
        if space_department_id:
            return space_department_id
        return await self._resolve_shougang_portal_current_user_department_id()

    async def _resolve_shougang_portal_current_user_department_id(self) -> int:
        login_user_id = self._normalize_shougang_portal_user_id(getattr(self.login_user, "user_id", None))
        if login_user_id is None:
            return 0
        primary_department = await UserDepartmentDao.aget_user_primary_department(login_user_id)
        if primary_department and getattr(primary_department, "department_id", None) is not None:
            return int(primary_department.department_id)
        departments = await UserDepartmentDao.aget_user_departments(login_user_id)
        for department in departments or []:
            if getattr(department, "department_id", None) is not None:
                return int(department.department_id)
        return 0

    @staticmethod
    def _normalize_shougang_portal_user_id(user_id) -> int | None:
        if user_id is None or user_id == "":
            return None
        try:
            return int(user_id)
        except (TypeError, ValueError):
            return None

    async def _require_shougang_portal_share_create_permission(
        self,
        source_space: Knowledge,
        source_file: KnowledgeFile,
    ) -> None:
        try:
            await self._require_permission_id(
                "knowledge_file",
                int(source_file.id),
                "share_file",
                space_id=int(source_space.id),
            )
            return
        except SpacePermissionDeniedError:
            pass

        login_user_id = self._normalize_shougang_portal_user_id(getattr(self.login_user, "user_id", None))
        if login_user_id is None:
            raise SpacePermissionDeniedError(msg="当前账号没有分享该文档的权限")

        if self._normalize_shougang_portal_user_id(getattr(source_file, "user_id", None)) == login_user_id:
            return
        if self._normalize_shougang_portal_user_id(getattr(source_space, "user_id", None)) == login_user_id:
            return

        membership = await SpaceChannelMemberDao.async_find_member(int(source_space.id), login_user_id)
        if (
            membership
            and membership.is_active
            and self._enum_value(membership.user_role) in {UserRoleEnum.CREATOR.value, UserRoleEnum.ADMIN.value}
        ):
            return

        raise SpacePermissionDeniedError(msg="当前账号没有分享该文档的权限")

    async def _get_department_file_share_access_decision(
        self,
        source_file: KnowledgeFile,
    ):
        access_service = self.department_file_view_access_service
        if access_service is None:
            scope = await KnowledgeSpaceScopeDao.aget_by_space_id(int(source_file.knowledge_id))
            if self._enum_value(getattr(scope, "level", "")) == KnowledgeSpaceLevelEnum.DEPARTMENT.value:
                raise RuntimeError("DepartmentFileViewAccessService 未注入")
            return None
        decision = await access_service.evaluate_file(
            login_user=self.login_user,
            file=source_file,
        )
        if decision.status == DepartmentFileAccessStatus.NOT_APPLICABLE:
            return None
        return decision

    async def create_shougang_portal_share_link(
        self,
        req: ShougangPortalShareLinkCreateReq,
    ) -> ShougangPortalShareLinkCreateResp:
        raise KnowledgeShareCreationDisabledError()

    async def get_shougang_portal_share_link_meta(
        self,
        share_token: str,
        *,
        for_anonymous_portal: bool = False,
    ) -> ShougangPortalShareLinkMetaResp:
        share_link = await self._get_shougang_portal_share_link(share_token)
        meta_data = self._require_shougang_portal_file_share_link(share_link)
        if for_anonymous_portal:
            guarded_marker = meta_data.get("department_file_view_guarded")
            guarded = guarded_marker is True
            if guarded_marker is None:
                source_file = await KnowledgeFileDao.query_by_id(int(meta_data.get("file_id") or 0))
                if source_file is not None:
                    guarded = (await self._get_department_file_share_access_decision(source_file)) is not None
            if guarded:
                raise KnowledgeDepartmentShareLoginRequiredError()
        share_type = self._enum_value(meta_data.get("share_type")) or ShougangPortalShareType.LINK.value
        visibility = self._enum_value(meta_data.get("visibility")) or ShougangPortalShareVisibility.DEPARTMENT.value
        return ShougangPortalShareLinkMetaResp(
            share_token=share_link.share_token,
            file_name=str(meta_data.get("file_name") or ""),
            share_type=share_type,
            visibility=visibility,
            permissions=self._shougang_portal_share_permissions(meta_data),
            requires_password=bool(meta_data.get("password_hash")),
            requires_invite_code=(
                share_type == ShougangPortalShareType.INVITE_CODE.value or bool(meta_data.get("invite_code_hash"))
            ),
            expired=self._is_shougang_portal_share_expired(share_link),
        )

    async def verify_shougang_portal_share_link(
        self,
        share_token: str,
        req: ShougangPortalShareLinkVerifyReq,
    ) -> ShougangPortalShareLinkAccessResp:
        share_link = await self._get_shougang_portal_share_link(share_token)
        meta_data = self._require_shougang_portal_file_share_link(share_link)
        if self._is_shougang_portal_share_expired(share_link):
            raise SpacePermissionDeniedError(msg="Share link has expired")

        password_hash = str(meta_data.get("password_hash") or "")
        if password_hash and not self._verify_shougang_portal_share_secret(req.password, password_hash):
            raise SpacePermissionDeniedError(msg="Invalid share password")

        share_type = self._enum_value(meta_data.get("share_type"))
        invite_code_hash = str(meta_data.get("invite_code_hash") or "")
        if share_type == ShougangPortalShareType.INVITE_CODE.value:
            invite_code = str(req.invite_code or "").strip().upper()
            if not invite_code or not self._verify_shougang_portal_share_secret(invite_code, invite_code_hash):
                raise SpacePermissionDeniedError(msg="Invalid invite code")

        space_id = int(meta_data.get("space_id") or 0)
        file_id = int(meta_data.get("file_id") or 0)
        if not space_id or not file_id:
            raise NotFoundError()

        durable_reference = None
        if self.document_durable_reference_resolver is not None:
            from bisheng.knowledge.domain.services.knowledge_document_entry_resolver import (
                KnowledgeDocumentEntryResolutionError,
            )

            try:
                durable_reference = await self.document_durable_reference_resolver.resolve(
                    tenant_id=int(self.login_user.tenant_id),
                    requested_space_id=space_id,
                    durable_file_id=file_id,
                    require_view_permission=False,
                )
            except KnowledgeDocumentEntryResolutionError as exc:
                raise NotFoundError() from exc

        visibility = self._enum_value(meta_data.get("visibility"))
        if visibility == ShougangPortalShareVisibility.DEPARTMENT.value:
            await self._require_shougang_portal_share_department_access(
                space_id=space_id,
                share_link=share_link,
                meta_data=meta_data,
            )

        permissions = self._shougang_portal_share_permissions(meta_data)
        department_decision = None
        if meta_data.get("department_file_view_guarded") is not False:
            current_entry_file_id = int(getattr(durable_reference, "entry_file_id", file_id))
            source_file = await KnowledgeFileDao.query_by_id(current_entry_file_id)
            source_file = self._ensure_space_file(source_file, space_id)
            department_decision = await self._get_department_file_share_access_decision(source_file)
        if (
            department_decision is not None
            and department_decision.status == DepartmentFileAccessStatus.APPROVAL_REQUIRED
        ):
            raise KnowledgeDepartmentFileViewApprovalRequiredError()
        if department_decision is not None and department_decision.status == DepartmentFileAccessStatus.UNAVAILABLE:
            raise KnowledgeDepartmentFileUnavailableError()
        if department_decision is not None:
            permissions = ShougangPortalSharePermissions(
                view=True,
                download=False,
                upload=False,
            )
        download_grant = ""
        download_grant_expires_at = None
        if (
            bool(getattr(req, "issue_download_grant", False))
            and permissions.download
            and int(getattr(self.login_user, "user_id", 0) or 0) > 0
        ):
            from bisheng.common.services.config_service import settings
            from bisheng.knowledge.domain.services.portal_share_download_grant_service import (
                PortalShareDownloadGrantService,
            )

            issued = PortalShareDownloadGrantService(secret=settings.jwt_secret).issue(
                user_id=int(self.login_user.user_id),
                tenant_id=int(getattr(self.login_user, "tenant_id", DEFAULT_TENANT_ID) or DEFAULT_TENANT_ID),
                share_token=share_token,
                space_id=space_id,
                file_id=file_id,
                allow_download=True,
                not_after=self._shougang_portal_share_not_after(share_link),
            )
            download_grant = issued.token
            download_grant_expires_at = issued.expires_at

        return ShougangPortalShareLinkAccessResp(
            share_token=share_token,
            space_id=space_id,
            file_id=file_id,
            entry_file_id=(int(durable_reference.entry_file_id) if durable_reference is not None else file_id),
            canonical_document_id=(
                int(durable_reference.canonical_document_id) if durable_reference is not None else None
            ),
            canonical_version_id=(
                int(durable_reference.canonical_version_id)
                if durable_reference is not None and durable_reference.canonical_version_id is not None
                else None
            ),
            desired_content_generation=int(
                getattr(
                    durable_reference,
                    "desired_content_generation",
                    0,
                )
            ),
            applied_content_generation=int(
                getattr(
                    durable_reference,
                    "applied_content_generation",
                    0,
                )
            ),
            desired_entry_generation=int(
                getattr(
                    durable_reference,
                    "desired_entry_generation",
                    0,
                )
            ),
            applied_entry_generation=int(
                getattr(
                    durable_reference,
                    "applied_entry_generation",
                    0,
                )
            ),
            allow_download=permissions.download,
            download_grant=download_grant,
            download_grant_expires_at=download_grant_expires_at,
        )

    async def require_shougang_portal_share_download(
        self,
        *,
        share_token: str,
        space_id: int,
        file_id: int,
    ) -> None:
        try:
            share_link = await self._get_shougang_portal_share_link(share_token)
            meta_data = self._require_shougang_portal_file_share_link(share_link)
            if self._is_shougang_portal_share_expired(share_link):
                raise PortalShareDownloadGrantInvalidError()
            if int(meta_data.get("space_id") or 0) != int(space_id):
                raise PortalShareDownloadGrantInvalidError()
            if int(meta_data.get("file_id") or 0) != int(file_id):
                raise PortalShareDownloadGrantInvalidError()
            permissions = self._shougang_portal_share_permissions(meta_data)
            if not permissions.download:
                raise PortalShareDownloadGrantInvalidError()
            source_file = None
            if self.document_durable_reference_resolver is not None:
                source_file, _ = await self.resolve_shougang_portal_download_reference(
                    space_id=space_id,
                    file_id=file_id,
                    external_share_grant=True,
                )
            if meta_data.get("department_file_view_guarded") is not False:
                if source_file is None:
                    source_file, _ = await self.resolve_shougang_portal_download_reference(
                        space_id=space_id,
                        file_id=file_id,
                        external_share_grant=True,
                    )
                if (await self._get_department_file_share_access_decision(source_file)) is not None:
                    raise PortalShareDownloadGrantInvalidError()
            visibility = self._enum_value(meta_data.get("visibility"))
            if visibility == ShougangPortalShareVisibility.DEPARTMENT.value:
                await self._require_shougang_portal_share_department_access(
                    space_id=int(space_id),
                    share_link=share_link,
                    meta_data=meta_data,
                )
        except PortalShareDownloadGrantInvalidError:
            raise
        except Exception:
            raise PortalShareDownloadGrantInvalidError() from None

    async def _require_shougang_portal_share_department_access(
        self,
        *,
        space_id: int,
        share_link: ShareLink,
        meta_data: dict,
    ) -> None:
        if await self._can_shougang_portal_department_share_access(
            space_id=space_id,
            share_link=share_link,
            meta_data=meta_data,
        ):
            return
        raise SpacePermissionDeniedError(
            msg="Share link is limited to the owning department, sub-departments, reviewers, or creator",
        )

    async def _can_shougang_portal_department_share_access(
        self,
        *,
        space_id: int,
        share_link: ShareLink,
        meta_data: dict,
    ) -> bool:
        user_id = int(getattr(self.login_user, "user_id", 0) or 0)
        if not user_id:
            return False

        if str(getattr(share_link, "create_user_id", "") or "") == str(user_id):
            return True

        department_id = int(meta_data.get("department_id") or 0)
        if not department_id:
            department_id = await self._resolve_shougang_portal_space_department_id(space_id)
        if not department_id:
            return False

        if await self._is_shougang_portal_user_in_department_scope(department_id):
            return True
        if await self._is_shougang_portal_user_department_admin(department_id):
            return True
        if await self._is_shougang_portal_share_reviewer(space_id):
            return True
        return False

    async def _get_shougang_portal_department_scope_ids(self, department_id: int) -> set[int]:
        dept = await DepartmentDao.aget_by_id(department_id)
        if dept and getattr(dept, "path", None):
            return {int(department_id)} | {int(item) for item in await DepartmentDao.aget_subtree_ids(dept.path)}
        return {int(department_id)}

    async def _is_shougang_portal_user_in_department_scope(self, department_id: int) -> bool:
        allowed_department_ids = await self._get_shougang_portal_department_scope_ids(department_id)
        user_departments = await UserDepartmentDao.aget_user_departments(int(self.login_user.user_id))
        user_department_ids = {int(row.department_id) for row in user_departments}
        return bool(allowed_department_ids & user_department_ids)

    async def _is_shougang_portal_user_department_admin(self, department_id: int) -> bool:
        admin_departments = await DepartmentDao.aget_user_admin_departments(int(self.login_user.user_id))
        if not admin_departments:
            return False

        admin_department_ids = {int(row.id) for row in admin_departments if getattr(row, "id", None) is not None}
        if int(department_id) in admin_department_ids:
            return True

        target_dept = await DepartmentDao.aget_by_id(department_id)
        target_path = str(getattr(target_dept, "path", "") or "")
        if not target_path:
            return False
        return any(
            bool(getattr(row, "path", None)) and target_path.startswith(str(row.path)) for row in admin_departments
        )

    async def _is_shougang_portal_share_reviewer(self, space_id: int) -> bool:
        from bisheng.approval.domain.services.approval_service import ApprovalService

        try:
            reviewer_ids = await ApprovalService.get_department_space_reviewer_user_ids(
                request=self.request,
                login_user=self.login_user,
                space_id=space_id,
                parent_folder_id=None,
            )
        except Exception:
            logger.warning(
                "Failed to resolve shougang portal share reviewers for space_id={}",
                space_id,
            )
            return False
        return int(self.login_user.user_id) in {int(user_id) for user_id in reviewer_ids}

    async def _get_space_level(self, space_id: int) -> KnowledgeSpaceLevelEnum:
        scopes = await KnowledgeSpaceScopeDao.aget_map_by_space_ids([space_id])
        scope = scopes.get(space_id)
        if scope:
            return scope.level
        department_bindings = await DepartmentKnowledgeSpaceDao.aget_by_space_ids([space_id])
        if any(int(binding.space_id) == int(space_id) for binding in department_bindings):
            return KnowledgeSpaceLevelEnum.DEPARTMENT
        return KnowledgeSpaceLevelEnum.PERSONAL

    async def search_shougang_portal_tags(
        self,
        space_ids: list[int],
        space_level: KnowledgeSpaceLevelEnum | None,
        business_domain_code: str | None = None,
        *,
        discovery_scope: str = "legacy",
    ) -> list[str]:
        spaces = await self._get_shougang_portal_request_spaces(
            requested_space_ids=space_ids,
            space_level=space_level,
            discovery_scope=discovery_scope,
        )
        if not spaces:
            return []
        tag_map = await TagLibraryTagService.collect_space_portal_tag_map([int(space.id) for space in spaces])
        tag_names = {str(tag.name) for tags in tag_map.values() for tag in tags if tag.name}
        normalized_business_domain_code = self._normalize_shougang_portal_business_domain_code(business_domain_code)
        if normalized_business_domain_code:
            return await self._filter_shougang_portal_tag_names_by_business_domain_code(
                tag_map=tag_map,
                spaces=spaces,
                business_domain_code=normalized_business_domain_code,
                discovery_scope=discovery_scope,
            )
        return sorted(tag_names)

    async def _filter_shougang_portal_tag_names_by_business_domain_code(
        self,
        *,
        tag_map: dict[str, list[Any]],
        spaces: list[Knowledge],
        business_domain_code: str,
        discovery_scope: str = "legacy",
    ) -> list[str]:
        all_tags = [
            tag
            for tags in tag_map.values()
            for tag in tags
            if getattr(tag, "id", None) is not None and getattr(tag, "name", None)
        ]
        if not all_tags:
            return []

        space_ids = [int(space.id) for space in spaces]
        files = await KnowledgeFileDao.aget_file_by_space_filters(
            knowledge_ids=space_ids,
            status=[KnowledgeFileStatus.SUCCESS.value],
            order_by="update_time",
            order_sort="desc",
        )
        files = self._filter_shougang_portal_files_by_business_domain_code(files, business_domain_code)
        visible_files = await self._filter_shougang_portal_search_files(
            files,
            spaces=spaces,
            defer_department_access=discovery_scope == "portal_enabled",
        )
        visible_file_ids = {str(int(file.id)) for file in visible_files if file.id is not None}
        if not visible_file_ids:
            return []

        tag_ids = [int(tag.id) for tag in all_tags if tag.id is not None]
        resources = await TagDao.aget_resources_by_tags(tag_ids, ResourceTypeEnum.SPACE_FILE)
        visible_tag_ids = {
            int(resource.tag_id)
            for resource in resources
            if str(resource.resource_id or "") in visible_file_ids and resource.tag_id is not None
        }
        return sorted({str(tag.name) for tag in all_tags if int(tag.id) in visible_tag_ids and tag.name})

    async def count_shougang_portal_domain_files(
        self,
        domains: list[ShougangPortalDomainFileCountItem],
        *,
        discovery_scope: str = "legacy",
    ) -> dict[str, int]:
        """首页与业务域列表复用相同的库存、可见性和逻辑文档去重规则。"""
        counts: dict[str, int] = {}
        for domain in domains:
            if discovery_scope != "portal_enabled" and not domain.space_ids:
                counts[domain.code] = 0
                continue
            result = await self.count_shougang_portal_files(
                ShougangPortalFileCountReq(
                    query_type="browse",
                    business_domain_code=domain.code,
                    space_ids=[] if discovery_scope == "portal_enabled" else domain.space_ids,
                    discovery_scope=discovery_scope,
                )
            )
            counts[domain.code] = result["total"]
        return counts

    async def count_shougang_portal_category_files(
        self,
        categories: list[ShougangPortalCategoryFileCountItem],
        *,
        discovery_scope: str = "legacy",
    ) -> dict[str, int]:
        """首页与分类列表复用相同的库存、可见性和逻辑文档去重规则。"""
        counts: dict[str, int] = {}
        for category in categories:
            if discovery_scope != "portal_enabled" and not category.space_ids:
                counts[category.code] = 0
                continue
            result = await self.count_shougang_portal_files(
                ShougangPortalFileCountReq(
                    query_type="browse",
                    document_type=category.code,
                    space_ids=[] if discovery_scope == "portal_enabled" else category.space_ids,
                    discovery_scope=discovery_scope,
                )
            )
            counts[category.code] = result["total"]
        return counts

    async def count_shougang_portal_files(
        self,
        req: ShougangPortalFileCountReq,
    ) -> dict[str, Any]:
        """Count the exact traversable result set without blocking the list request."""
        # 数量接口统计完整结果。首页展示场景不能改变计数。
        if req.response_scene != "list":
            req = req.model_copy(update={"response_scene": "list"})
        if req.query_type == "keyword":
            search_payload = req.model_dump(
                exclude={"query_type", "conditions"},
            )
            search_payload["limit"] = PORTAL_SEARCH_FINAL_LIMIT
            search_payload["cursor"] = None
            result = await self.search_shougang_portal_files(ShougangPortalFileSearchReq.model_validate(search_payload))
            discovery = getattr(self, "_portal_discovery_result", None)
            return {
                "total": len(result.get("data") or []),
                "discovery_snapshot": discovery.snapshot if discovery else "",
            }

        if req.query_type == "advanced":
            advanced_payload = req.model_dump(
                exclude={"query_type", "q", "filter_tag", "retrieval_profile"},
                exclude_unset=True,
            )
            advanced_payload["limit"] = 100
            advanced_payload["cursor"] = None
            total = 0
            seen_cursors: set[str] = set()
            while True:
                result = await self.advanced_search_shougang_portal_files(
                    ShougangPortalAdvancedFileSearchReq.model_validate(advanced_payload)
                )
                total += len(result.get("data") or [])
                next_cursor = str(result.get("next_cursor") or "")
                if not result.get("has_more") or not next_cursor:
                    break
                if next_cursor in seen_cursors:
                    logger.warning("portal advanced count stopped on repeated cursor")
                    break
                seen_cursors.add(next_cursor)
                advanced_payload["cursor"] = next_cursor
            discovery = getattr(self, "_portal_discovery_result", None)
            return {
                "total": total,
                "discovery_snapshot": discovery.snapshot if discovery else "",
            }

        if req.query_type == "recommendation":
            browse_payload = req.model_dump(
                exclude={
                    "retrieval_profile",
                    "query_type",
                    "q",
                    "conditions",
                    "filter_tag",
                    "all_keywords",
                    "exact_phrase",
                    "any_keywords",
                    "exclude_keywords",
                    "search_field",
                    "original_uploader_id",
                    "original_knowledge_id",
                    "preview_count_min",
                    "preview_count_max",
                    "download_count_min",
                    "download_count_max",
                    "updated_from",
                    "updated_to",
                }
            )
            browse_payload["limit"] = 100
            browse_payload["cursor"] = None
            seen_documents: set[tuple] = set()
            seen_cursors: set[str] = set()
            while True:
                if req.q and req.recommendation == "latest_selected":
                    result = await self.search_shougang_portal_files(
                        ShougangPortalFileSearchReq.model_validate({**browse_payload, "q": req.q})
                    )
                else:
                    result = await self.browse_shougang_portal_files(
                        ShougangPortalFileBrowseReq.model_validate(browse_payload)
                    )
                for item in result.get("data") or []:
                    canonical_id = int(item.get("canonical_document_id") or 0)
                    file_id = int(item.get("id") or 0)
                    if file_id > 0:
                        seen_documents.add(
                            ("document", canonical_id)
                            if canonical_id
                            else ("file", int(item.get("space_id") or 0), file_id)
                        )
                next_cursor = str(result.get("next_cursor") or "")
                if not result.get("has_more") or not next_cursor:
                    break
                if next_cursor in seen_cursors:
                    logger.warning("portal recommendation count stopped on repeated cursor")
                    break
                seen_cursors.add(next_cursor)
                browse_payload["cursor"] = next_cursor
            discovery = getattr(self, "_portal_discovery_result", None)
            return {
                "total": len(seen_documents),
                "discovery_snapshot": discovery.snapshot if discovery else "",
            }

        if req.query_type == "browse" and (
            self._normalize_shougang_document_type_code(req.document_type)
            or self._normalize_shougang_portal_business_domain_code(req.business_domain_code)
        ):
            # 导航计数复用数据库浏览的精确编码与可见性过滤，避免 LIKE 候选虚高。
            browse_payload = req.model_dump(
                exclude={
                    "retrieval_profile",
                    "query_type",
                    "q",
                    "conditions",
                    "all_keywords",
                    "exact_phrase",
                    "any_keywords",
                    "exclude_keywords",
                    "search_field",
                    "original_uploader_id",
                    "original_knowledge_id",
                    "preview_count_min",
                    "preview_count_max",
                    "download_count_min",
                    "download_count_max",
                    "updated_from",
                    "updated_to",
                },
                exclude_unset=True,
            )
            browse_payload["limit"] = 1
            browse_payload["cursor"] = None
            total = 0
            seen_cursors: set[str] = set()
            while True:
                result = await self.browse_shougang_portal_files(
                    ShougangPortalFileBrowseReq.model_validate(browse_payload),
                    count_only=True,
                )
                if result.get("total") is not None:
                    total = int(result["total"])
                    break
                total += len(result.get("data") or [])
                next_cursor = str(result.get("next_cursor") or "")
                if not result.get("has_more") or not next_cursor:
                    break
                if next_cursor in seen_cursors:
                    logger.warning("portal document_type browse count stopped on repeated cursor")
                    break
                seen_cursors.add(next_cursor)
                browse_payload["cursor"] = next_cursor
            discovery = getattr(self, "_portal_discovery_result", None)
            return {
                "total": total,
                "discovery_snapshot": discovery.snapshot if discovery else "",
            }

        effective_discovery_scope = (
            req.discovery_scope
            if req.discovery_scope in {"portal_public", "portal_configured", "portal_enabled"}
            else "public"
            if req.public_only
            else req.discovery_scope
        )
        spaces = await self._get_shougang_portal_request_spaces(
            requested_space_ids=req.space_ids,
            space_level=req.space_level,
            discovery_scope=effective_discovery_scope,
        )
        discovery = getattr(self, "_portal_discovery_result", None)
        if not spaces:
            return {
                "total": 0,
                "discovery_snapshot": discovery.snapshot if discovery else "",
            }

        space_ids = [int(space.id) for space in spaces]
        tag_file_ids = await self._get_shougang_portal_tag_file_ids(space_ids, req.tag)
        if req.tag and not tag_file_ids:
            return {
                "total": 0,
                "discovery_snapshot": discovery.snapshot if discovery else "",
            }
        filter_tag_file_ids = await self._get_shougang_portal_tag_file_ids(
            space_ids,
            req.filter_tag,
        )
        if req.filter_tag and not filter_tag_file_ids:
            return {
                "total": 0,
                "discovery_snapshot": discovery.snapshot if discovery else "",
            }
        if tag_file_ids is not None and filter_tag_file_ids is not None:
            filter_tag_file_id_set = set(filter_tag_file_ids)
            tag_file_ids = [file_id for file_id in tag_file_ids if file_id in filter_tag_file_id_set]
        elif filter_tag_file_ids is not None:
            tag_file_ids = filter_tag_file_ids

        full_space_ids: list[int] | None = None
        explicit_file_ids: list[int] | None = None
        if req.discovery_scope in {"portal_public", "portal_configured", "portal_enabled"} and discovery is not None:
            full_space_id_set = set(discovery.discoverable_space_ids) | set(discovery.explicitly_visible_space_ids)
            full_space_ids = sorted(full_space_id_set)
            grant_only_parent_ids = set(discovery.grant_parent_space_ids) - full_space_id_set
            explicit_file_ids = sorted(
                file_id
                for file_id, parent_space_id in discovery.explicit_file_space_by_id.items()
                if parent_space_id in grant_only_parent_ids
            )
        total = await KnowledgeFileDao.acount_portal_files(
            knowledge_ids=space_ids,
            status=[KnowledgeFileStatus.SUCCESS.value],
            file_ids=tag_file_ids,
            file_ext=req.file_ext,
            document_type=req.document_type,
            file_subcategory_code=req.file_subcategory_code,
            business_domain_code=req.business_domain_code,
            full_space_ids=full_space_ids,
            explicit_file_ids=explicit_file_ids,
        )
        return {
            "total": total,
            "discovery_snapshot": discovery.snapshot if discovery else "",
        }

    async def get_shougang_portal_home(self, req: ShougangPortalHomeReq) -> dict:
        result = await self._get_shougang_portal_home_sections(req)
        result["hot_searches"] = await self._list_shougang_portal_hot_searches()
        return result

    async def list_shougang_portal_discoverable_spaces(
        self,
        *,
        discovery_scope: str,
    ) -> list[dict]:
        spaces = await self._get_shougang_portal_request_spaces(
            requested_space_ids=[],
            space_level=None,
            discovery_scope=discovery_scope,
        )
        discovery = self._portal_discovery_result
        if discovery is not None and discovery_scope in {"portal_public", "portal_configured", "portal_enabled"}:
            discoverable_ids = set(discovery.discoverable_space_ids)
            explicit_space_ids = set(discovery.explicitly_visible_space_ids)
            grant_parent_ids = set(discovery.grant_parent_space_ids)
            return [
                {
                    "id": int(space.id),
                    "name": str(space.name or ""),
                    "space_level": (
                        KnowledgeSpaceLevelEnum.TEAM.value
                        if discovery.space_kind_by_id.get(int(space.id)) == "clinic"
                        else discovery.space_kind_by_id.get(int(space.id), "personal")
                    ),
                    "is_clinic": discovery.space_kind_by_id.get(int(space.id)) == "clinic",
                    "grant_only": (
                        int(space.id) in grant_parent_ids
                        and int(space.id) not in discoverable_ids
                        and int(space.id) not in explicit_space_ids
                    ),
                }
                for space in spaces
            ]
        department_space_ids = await self._get_valid_department_space_ids({int(space.id) for space in spaces})
        return [
            {
                "id": int(space.id),
                "name": str(space.name or ""),
                "space_level": (
                    KnowledgeSpaceLevelEnum.DEPARTMENT.value
                    if int(space.id) in department_space_ids
                    else KnowledgeSpaceLevelEnum.PUBLIC.value
                ),
            }
            for space in spaces
        ]

    async def _list_shougang_portal_hot_searches(self) -> list:
        """Best-effort hot-search read; never blocks the home page (F048)."""
        from bisheng.common.services.config_service import settings
        from bisheng.knowledge.domain.repositories.implementations.portal_hot_search_redis_repository_impl import (
            PortalHotSearchRedisRepositoryImpl,
        )
        from bisheng.knowledge.domain.repositories.implementations.portal_hot_search_repository_impl import (
            PortalHotSearchRepositoryImpl,
        )
        from bisheng.knowledge.domain.services.portal_hot_search_read_service import (
            PortalHotSearchReadService,
        )

        config = settings.portal_hot_search
        if not config.enabled:
            return []
        tenant_id = int(get_current_tenant_id() or DEFAULT_TENANT_ID)
        try:
            async with get_async_db_session() as session:
                read_service = PortalHotSearchReadService(
                    redis_repository=PortalHotSearchRedisRepositoryImpl(
                        cache_ttl=config.redis_ttl,
                        lock_ttl=config.lock_ttl,
                    ),
                    snapshot_repository=PortalHotSearchRepositoryImpl(session),
                    top_k=config.top_k,
                )
                return await read_service.list_for_home(tenant_id)
        except Exception:
            logger.warning("portal hot-search home read failed tenant={}", tenant_id)
            return []

    async def _get_shougang_portal_home_sections(self, req: ShougangPortalHomeReq) -> dict:
        spaces = await self._get_shougang_portal_request_spaces(
            requested_space_ids=req.space_ids,
            space_level=req.space_level,
            discovery_scope=req.discovery_scope,
        )
        section_tags = list(dict.fromkeys(section.tag for section in req.sections if section.tag))
        empty_sections = {section.tag: [] for section in req.sections}
        if not spaces:
            return {"sections": empty_sections, "tags": []}

        space_ids = [int(space.id) for space in spaces]
        tag_map = await TagLibraryTagService.collect_space_portal_tag_map(space_ids)
        all_space_tags = [tag for tags in tag_map.values() for tag in tags if tag.id is not None and tag.name]
        hot_tags = list(dict.fromkeys(str(tag.name) for tag in all_space_tags))[: req.hot_tags_limit]
        if not section_tags:
            return {"sections": empty_sections, "tags": hot_tags}

        sections: dict[str, list[dict]] = {section.tag: [] for section in req.sections}
        hot_read_item_cache: dict[int, list[ShougangPortalFileItemResp]] = {}
        # 每个 latest_selected 区块用自己的 page_size; <1 时回落门户配置. 循环外没有 section.
        fallback_page_size: int | None = None
        for section in req.sections:
            if not self._is_shougang_portal_latest_selected_home_section(section):
                continue
            page_size = int(section.page_size or 0)
            if page_size < 1:
                if fallback_page_size is None:
                    config = await ShougangPortalConfigService.get_config()
                    fallback_page_size = 6
                    if config:
                        fallback_page_size = config.portal.display.home.section_page_size or 6
                page_size = fallback_page_size
            page_size = min(max(page_size, 1), 100)
            if page_size not in hot_read_item_cache:
                hot_read_item_cache[page_size] = await self._get_shougang_portal_hot_read_file_items(
                    spaces=spaces,
                    limit=page_size,
                )
            sections[section.tag] = [
                item.model_dump(mode="json") for item in hot_read_item_cache[page_size][:page_size]
            ]

        tag_section_tags = [
            section.tag
            for section in req.sections
            if section.tag and not self._is_shougang_portal_latest_selected_home_section(section)
        ]
        tag_section_tags = list(dict.fromkeys(tag_section_tags))
        if not tag_section_tags:
            return {"sections": sections, "tags": hot_tags}

        space_name_map = {int(space.id): str(space.name or space.id) for space in spaces}
        # Look up section tags directly by name so that file-level tags (not attached to spaces)
        # are also found. Merge with space-level tags to avoid duplicate IDs.
        file_level_tags = await TagDao.aget_tags_by_names(tag_section_tags)
        merged_tag_pool = {int(t.id): t for t in all_space_tags + file_level_tags if t.id is not None and t.name}
        all_tags = list(merged_tag_pool.values())

        section_tag_ids_by_name: dict[str, list[int]] = {
            tag_name: [int(tag.id) for tag in all_tags if tag.name == tag_name and tag.id is not None]
            for tag_name in tag_section_tags
        }
        section_tag_ids = [tag_id for tag_ids in section_tag_ids_by_name.values() for tag_id in tag_ids]
        if not section_tag_ids:
            return {"sections": sections, "tags": hot_tags}

        links = await TagDao.aget_resources_by_tags(section_tag_ids, ResourceTypeEnum.SPACE_FILE)
        file_ids_by_section: dict[str, list[int]] = {tag_name: [] for tag_name in tag_section_tags}
        tag_name_by_id = {
            tag_id: tag_name for tag_name, tag_ids in section_tag_ids_by_name.items() for tag_id in tag_ids
        }
        all_file_ids: list[int] = []
        for link in links:
            tag_name = tag_name_by_id.get(int(link.tag_id))
            resource_id = str(link.resource_id or "")
            if tag_name is None or not resource_id.isdigit():
                continue
            file_id = int(resource_id)
            file_ids_by_section.setdefault(tag_name, []).append(file_id)
            all_file_ids.append(file_id)

        unique_file_ids = list(dict.fromkeys(all_file_ids))
        if not unique_file_ids:
            return {"sections": sections, "tags": hot_tags}

        files = await KnowledgeFileDao.aget_file_by_space_filters(
            knowledge_ids=space_ids,
            status=[KnowledgeFileStatus.SUCCESS.value],
            file_ids=unique_file_ids,
            order_by="update_time",
            order_sort="desc",
        )
        visible_files = await self._filter_shougang_portal_visible_files(files, spaces=spaces)
        enriched_items = await self._handle_file_folder_extra_info(visible_files)
        item_map: dict[int, ShougangPortalFileItemResp] = {}
        for item in enriched_items:
            space_id = int(item.get("knowledge_id") or 0)
            item["knowledge_name"] = space_name_map.get(space_id, str(space_id))
            if self._is_shougang_portal_file_item(item, None):
                mapped = self._map_shougang_portal_file_item(space_id, item)
                item_map[mapped.id] = mapped

        for section in req.sections:
            if self._is_shougang_portal_latest_selected_home_section(section):
                continue
            ids = list(dict.fromkeys(file_ids_by_section.get(section.tag, [])))
            items = [item_map[file_id] for file_id in ids if file_id in item_map]
            items = self._sort_shougang_portal_file_items(items, "updated_at", None)
            sections[section.tag] = [item.model_dump(mode="json") for item in items[: section.page_size]]
        return {"sections": sections, "tags": hot_tags}

    async def get_shougang_portal_space_infos(self, space_ids: list[int]) -> list[ShougangPortalSpaceInfoItemResp]:
        if not space_ids:
            return []

        unique_space_ids = list(dict.fromkeys(int(space_id) for space_id in space_ids))
        spaces = await KnowledgeDao.async_get_spaces_by_ids(unique_space_ids, order_by="update_time")
        space_map = {int(space.id): space for space in spaces if int(space.type) == KnowledgeTypeEnum.SPACE.value}

        permission_results = await asyncio.gather(
            *[self._get_effective_permission_ids("knowledge_space", space_id) for space_id in space_map],
            return_exceptions=True,
        )
        permission_map = dict(zip(space_map.keys(), permission_results))

        visible_space_ids: list[int] = []
        has_content_permission_map: dict[int, bool] = {}
        error_map: dict[int, ShougangPortalSpaceInfoError] = {}
        is_admin = self.login_user.is_admin() if callable(getattr(self.login_user, "is_admin", None)) else False
        for space_id in unique_space_ids:
            space = space_map.get(space_id)
            if not space:
                error_map[space_id] = ShougangPortalSpaceInfoError(
                    code=SpaceNotFoundError.Code,
                    message=SpaceNotFoundError.Msg,
                )
                continue
            if is_admin:
                visible_space_ids.append(space_id)
                has_content_permission_map[space_id] = True
                continue
            permission_result = permission_map.get(space_id)
            if isinstance(permission_result, Exception):
                error_map[space_id] = ShougangPortalSpaceInfoError(
                    code=500,
                    message="Failed to get knowledge space info",
                )
                continue
            if "view_space" in permission_result:
                visible_space_ids.append(space_id)
                has_content_permission_map[space_id] = True
                continue
            if self._is_square_preview_space(space):
                visible_space_ids.append(space_id)
                has_content_permission_map[space_id] = False
                continue
            error_map[space_id] = ShougangPortalSpaceInfoError(
                code=SpacePermissionDeniedError.Code,
                message=SpacePermissionDeniedError.Msg,
            )

        if not visible_space_ids:
            return [
                ShougangPortalSpaceInfoItemResp(
                    id=space_id,
                    data={},
                    error=error_map.get(space_id),
                )
                for space_id in space_ids
            ]

        visible_space_id_strings = [str(space_id) for space_id in visible_space_ids]
        creator_ids = list(
            {
                int(space_map[space_id].user_id)
                for space_id in visible_space_ids
                if space_map[space_id].user_id != self.login_user.user_id
            }
        )
        file_count_task = KnowledgeFileDao.async_count_success_files_batch(visible_space_ids)
        follower_count_task = SpaceChannelMemberDao.async_count_members_batch(visible_space_id_strings)
        membership_task = SpaceChannelMemberDao.async_get_all_members_for_spaces(
            self.login_user.user_id,
            visible_space_id_strings,
        )
        creator_task = UserDao.aget_user_by_ids(creator_ids) if creator_ids else None
        if creator_task:
            file_count_map, follower_count_map, memberships, creators = await asyncio.gather(
                file_count_task,
                follower_count_task,
                membership_task,
                creator_task,
            )
        else:
            file_count_map, follower_count_map, memberships = await asyncio.gather(
                file_count_task,
                follower_count_task,
                membership_task,
            )
            creators = []

        creator_map = {int(user.user_id): user for user in (creators or [])}
        member_map = {
            int(member.business_id): member for member in (memberships or []) if str(member.business_id).isdigit()
        }
        is_global_admin = False
        is_admin = getattr(self.login_user, "is_admin", None)
        if callable(is_admin):
            is_global_admin = bool(is_admin())

        permission_level_space_ids = [
            space_id
            for space_id in visible_space_ids
            if space_map[space_id].user_id != self.login_user.user_id
            and not (member_map.get(space_id) and member_map[space_id].is_active)
            and has_content_permission_map.get(space_id)
        ]
        permission_levels: dict[int, str | None] = {}
        if permission_level_space_ids:
            levels = await asyncio.gather(
                *[
                    PermissionService.get_permission_level(
                        user_id=self.login_user.user_id,
                        object_type="knowledge_space",
                        object_id=str(space_id),
                        login_user=self.login_user,
                    )
                    for space_id in permission_level_space_ids
                ]
            )
            permission_levels = {space_id: level for space_id, level in zip(permission_level_space_ids, levels)}

        result_map: dict[int, KnowledgeSpaceInfoResp] = {}
        can_unsubscribe_tasks = []
        for space_id in visible_space_ids:
            space = space_map[space_id]
            result = KnowledgeSpaceInfoResp(**space.model_dump())
            member_info = None
            if space.user_id != self.login_user.user_id:
                create_user = creator_map.get(int(space.user_id))
                result.user_name = create_user.user_name if create_user else str(space.user_id)
            else:
                result.user_name = self.login_user.user_name

            if space.user_id == self.login_user.user_id:
                result.user_role = UserRoleEnum.CREATOR
                self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
            else:
                member_info = member_map.get(space_id)
                if member_info:
                    self._apply_subscription_flags(result, self._resolve_subscription_status(member_info))
                    if member_info.is_active:
                        result.user_role = member_info.user_role
                elif has_content_permission_map.get(space_id) and not is_global_admin:
                    self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
                if result.user_role is None and has_content_permission_map.get(space_id):
                    result.user_role = self._permission_level_to_space_user_role(permission_levels.get(space_id))
                    if result.user_role is not None and not is_global_admin:
                        self._apply_subscription_flags(result, SpaceSubscriptionStatusEnum.SUBSCRIBED)
                if result.user_role is None and has_content_permission_map.get(space_id):
                    result.user_role = UserRoleEnum.MEMBER

            result.follower_num = int(follower_count_map.get(str(space_id), 0) or 0)
            result.file_num = int(file_count_map.get(space_id, 0) or 0)
            result_map[space_id] = result
            can_unsubscribe_tasks.append((space_id, self._can_unsubscribe_space(space, member_info)))

        can_unsubscribe_results = await asyncio.gather(
            *[task for _, task in can_unsubscribe_tasks],
            return_exceptions=True,
        )
        for (space_id, _), can_unsubscribe in zip(can_unsubscribe_tasks, can_unsubscribe_results):
            result_map[space_id].can_unsubscribe = (
                False if isinstance(can_unsubscribe, Exception) else bool(can_unsubscribe)
            )

        await self._decorate_department_metadata(list(result_map.values()))

        items: list[ShougangPortalSpaceInfoItemResp] = []
        for space_id in space_ids:
            result = result_map.get(space_id)
            if result:
                items.append(
                    ShougangPortalSpaceInfoItemResp(
                        id=space_id,
                        data=result.model_dump(mode="json"),
                        error=None,
                    )
                )
            else:
                items.append(
                    ShougangPortalSpaceInfoItemResp(
                        id=space_id,
                        data={},
                        error=error_map.get(space_id),
                    )
                )
        return items

    @classmethod
    def _normalize_shougang_portal_business_domain_codes(cls, codes: list[str]) -> list[str]:
        normalized_codes: list[str] = []
        seen: set[str] = set()
        for raw_code in codes or []:
            code = normalize_business_domain_code(raw_code)
            if code is None:
                raise SpaceBusinessDomainCodeInvalidError()
            if code not in seen:
                normalized_codes.append(code)
                seen.add(code)
        return normalized_codes

    @staticmethod
    def _normalize_shougang_portal_business_domain_code(code: str | None) -> str:
        return normalize_business_domain_code(code) or ""

    @classmethod
    def _space_allowed_business_domain_codes(cls, space: Knowledge | None) -> list[str]:
        if not space:
            return []
        return [
            code
            for code in (
                cls._normalize_shougang_portal_business_domain_code(raw_code)
                for raw_code in (getattr(space, "business_domain_codes", None) or [])
            )
            if code
        ]

    @classmethod
    def _ensure_business_domain_allowed_for_space(
        cls,
        space: Knowledge | None,
        business_domain_code: str | None,
    ) -> None:
        code = cls._normalize_shougang_portal_business_domain_code(business_domain_code)
        if not code:
            return
        allowed_codes = cls._space_allowed_business_domain_codes(space)
        if allowed_codes and code not in allowed_codes:
            raise SpaceBusinessDomainCodeInvalidError()

    @classmethod
    def _extract_business_domain_code_from_encoding(cls, encoding: str) -> str:
        parts = [part.strip() for part in (encoding or "").split("-")]
        if len(parts) < 4:
            return ""
        return cls._normalize_shougang_portal_business_domain_code(parts[2])

    def _sync_split_rule_classification_from_encoding(self, split_rule: Any, encoding: str) -> Any:
        """Write encoding category/domain segments back into split_rule.

        List APIs and FileEncodingTransformer prefer split_rule over encoding segments.
        Editing only file_encoding would leave the upload-time selection stale.
        Implemented here (not via KnowledgeUtils helpers) so unit tests that stub
        KnowledgeUtils still exercise the sync path.
        """
        parsed_encoding = self._parse_shougang_file_encoding_parts(encoding)
        if parsed_encoding is None:
            return split_rule
        _, file_category_code, business_domain_code, _, _ = parsed_encoding
        normalized_category = self.normalize_file_category_code(file_category_code)
        normalized_domain = self._normalize_shougang_portal_business_domain_code(business_domain_code)
        if not normalized_category and not normalized_domain:
            return split_rule

        rule_data: dict[str, Any] = {}
        if isinstance(split_rule, str) and split_rule.strip():
            try:
                parsed_rule = json.loads(split_rule)
                if isinstance(parsed_rule, dict):
                    rule_data = parsed_rule
            except Exception:
                rule_data = {}
        elif isinstance(split_rule, dict):
            rule_data = dict(split_rule)
        if normalized_category:
            rule_data["file_category_code"] = normalized_category
        if normalized_domain:
            rule_data[BUSINESS_DOMAIN_CODE_KEY] = normalized_domain
        return json.dumps(rule_data, ensure_ascii=False)

    @staticmethod
    def _parse_shougang_file_encoding_parts(
        encoding: str,
    ) -> tuple[str, str, str, str, int] | None:
        """Parse SGGF-{category}-{domain}-{YYYYMM}{seq} into structured parts."""
        parts = [part.strip() for part in (encoding or "").split("-") if part.strip()]
        if len(parts) < 4:
            return None
        serial = parts[3]
        if len(serial) < 8:
            return None
        year_month = serial[:6]
        if not year_month.isdigit():
            return None
        try:
            seq = int(serial[6:])
        except ValueError:
            return None
        return parts[0], parts[1], parts[2], year_month, seq

    @staticmethod
    def _compose_shougang_file_encoding(
        prefix: str,
        file_category_code: str,
        business_domain_code: str,
        year_month: str,
        seq: int,
    ) -> str:
        return f"{prefix}-{file_category_code}-{business_domain_code}-{year_month}{seq:08d}"

    async def _ensure_unique_file_encoding(self, encoding: str, file_id: int) -> str:
        """Return a globally-unique encoding, bumping the serial suffix when needed."""
        cleaned = (encoding or "").strip()
        if not cleaned:
            return cleaned
        if await KnowledgeFileDao.acount_by_file_encoding(cleaned, exclude_id=file_id) == 0:
            return cleaned

        parsed = self._parse_shougang_file_encoding_parts(cleaned)
        if parsed is None:
            raise SpaceFileEncodingDuplicateError()

        prefix, file_category_code, business_domain_code, year_month, seq = parsed
        from bisheng.knowledge.rag.pipeline.transformer.file_encoding import SEQ_CAP

        for candidate_seq in range(seq + 1, SEQ_CAP + 1):
            candidate = self._compose_shougang_file_encoding(
                prefix,
                file_category_code,
                business_domain_code,
                year_month,
                candidate_seq,
            )
            if await KnowledgeFileDao.acount_by_file_encoding(candidate, exclude_id=file_id) == 0:
                return candidate
        raise SpaceFileEncodingDuplicateError()

    async def sync_shougang_portal_space_business_domain_codes(
        self,
        req: ShougangPortalSpaceBusinessDomainCodesSyncReq,
    ) -> dict[str, int]:
        if not req.bindings:
            return {"updated": 0}

        bindings: dict[int, list[str]] = {}
        for item in req.bindings:
            bindings[int(item.space_id)] = self._normalize_shougang_portal_business_domain_codes(
                item.business_domain_codes
            )

        spaces = await KnowledgeDao.async_get_spaces_by_ids(list(bindings.keys()), order_by="update_time")
        existing_space_ids = {int(space.id) for space in spaces}
        if existing_space_ids != set(bindings.keys()):
            raise SpaceNotFoundError()

        updated = await KnowledgeDao.async_update_space_business_domain_codes(bindings)
        return {"updated": updated}

    async def list_shougang_portal_domain_bindable_spaces(
        self,
    ) -> list[ShougangPortalDomainBindableSpaceResp]:
        if not self.login_user.is_admin():
            raise UnAuthorizedError()

        public_space_ids, department_space_ids = await asyncio.gather(
            KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.PUBLIC),
            KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.DEPARTMENT),
        )
        space_level_by_id = {int(space_id): KnowledgeSpaceLevelEnum.PUBLIC for space_id in public_space_ids}
        for space_id in department_space_ids:
            space_level_by_id.setdefault(int(space_id), KnowledgeSpaceLevelEnum.DEPARTMENT)
        if not space_level_by_id:
            return []

        spaces = await KnowledgeDao.async_get_spaces_by_ids(
            list(space_level_by_id),
            order_by="name",
        )
        return [
            ShougangPortalDomainBindableSpaceResp(
                id=int(space.id),
                name=str(space.name or ""),
                description=str(space.description or ""),
                space_level=space_level_by_id[int(space.id)],
                business_domain_codes=getattr(space, "business_domain_codes", None) or [],
            )
            for space in spaces
            if int(space.id) in space_level_by_id
        ]

    async def search_shougang_portal_files(self, req: ShougangPortalFileSearchReq) -> dict:
        if not (req.q or "").strip():
            logger.warning("empty portal file search is deprecated; delegating to browse")
            browse_req = ShougangPortalFileBrowseReq.model_validate(req.model_dump(exclude={"q", "rerank_model_id"}))
            return await self.browse_shougang_portal_files(browse_req)

        perf = PortalSearchPerfContext(started_at=time.monotonic())
        perf.keyword = (req.q or "").strip()
        perf.sort = req.sort
        perf.tag_enabled = bool(req.tag)
        perf.file_ext = str(req.file_ext or "")
        perf.document_type = self._normalize_shougang_document_type_code(req.document_type)
        perf.file_subcategory_code = self._normalize_shougang_file_subcategory_code(req.file_subcategory_code)
        perf_token = _portal_search_perf_var.set(perf)
        fga_token = begin_fga_read_stats()
        try:
            result = await self._with_portal_manual_recommendations(req, self._search_shougang_portal_files_impl)
            perf.success = True
            return result
        except Exception as exc:
            perf.error = type(exc).__name__
            raise
        finally:
            fga_stats = finish_fga_read_stats(fga_token)
            duration_ms = int((time.monotonic() - perf.started_at) * 1000)
            payload = {
                "keyword": perf.keyword,
                "sort": perf.sort,
                "tag_enabled": perf.tag_enabled,
                "file_ext": perf.file_ext,
                "document_type": perf.document_type,
                "file_subcategory_code": perf.file_subcategory_code,
                "space_count": perf.space_count,
                "es_chunk_count": perf.es_chunk_count,
                "vector_chunk_count": perf.vector_chunk_count,
                "candidate_count": perf.candidate_count,
                "visible_candidate_count": perf.visible_candidate_count,
                "final_count": perf.final_count,
                "visible_check_count": perf.visible_check_count,
                "fga_read_count": fga_stats.read_count,
                "cache_hit_count": fga_stats.cache_hit_count,
                "singleflight_wait_count": fga_stats.singleflight_wait_count,
                "fast_path_public_space_count": perf.fast_path_public_space_count,
                "rerank_model_id": perf.rerank_model_id,
                "rerank_enabled": perf.rerank_enabled,
                "rerank_attempted": perf.rerank_attempted,
                "rerank_error": perf.rerank_error,
                "top_results": perf.top_results,
                "duration_ms": duration_ms,
                "success": perf.success,
                "stage": perf.stage,
                "error": perf.error,
            }
            try:
                logger.info("[perf][portal.search] {}", payload)
            except Exception:
                pass
            _portal_search_perf_var.reset(perf_token)

    async def advanced_search_shougang_portal_files(
        self,
        req: ShougangPortalAdvancedFileSearchReq,
        *,
        deduplicate_documents: bool = False,
    ) -> dict:
        (
            spaces,
            effective_discovery_scope,
            trusted_public_scope,
        ) = await self._resolve_shougang_portal_advanced_search_spaces(req)
        if not spaces:
            return self._build_shougang_portal_cursor_response([], False, None)

        space_ids = [int(space.id) for space in spaces]
        if req.conditions is not None:
            query = KnowledgeFulltextAdvancedSearchQuery(
                version=req.version,
                space_ids=space_ids,
                conditions=req.conditions,
                sort=req.sort,
            )
        else:
            query = KnowledgeFulltextAdvancedSearchQuery(
                space_ids=space_ids,
                space_level=self._space_level_value(req.space_level),
                business_domain_code=req.business_domain_code,
                document_type=req.document_type,
                file_subcategory_code=req.file_subcategory_code,
                file_ext=req.file_ext,
                tag=req.tag,
                all_keywords=req.all_keywords,
                exact_phrase=req.exact_phrase,
                any_keywords=req.any_keywords,
                exclude_keywords=req.exclude_keywords,
                search_field=req.search_field,
                original_uploader_id=req.original_uploader_id,
                original_knowledge_id=req.original_knowledge_id,
                preview_count_min=req.preview_count_min,
                preview_count_max=req.preview_count_max,
                download_count_min=req.download_count_min,
                download_count_max=req.download_count_max,
                updated_from=req.updated_from,
                updated_to=req.updated_to,
                sort=req.sort,
            )
        limit = min(max(int(req.limit or 20), 1), 100)
        search_service, file_repository = self._require_shougang_portal_fulltext_dependencies()
        if deduplicate_documents:
            session = await search_service.begin(query, cursor=req.cursor, deduplicate_documents=True)
        else:
            session = await search_service.begin(query, cursor=req.cursor)
        seen_documents = set(session.emitted_document_ids) if deduplicate_documents else set()
        visible_files: list[tuple[KnowledgeFile, list[Any]]] = []
        scanned_hits = 0
        scanned_batches = 0
        exhausted = False
        started_at = time.monotonic()
        close_pit = False
        failure_stage = "search"
        try:
            while (
                len(visible_files) <= limit
                and scanned_hits < fulltext_constants.KNOWLEDGE_FULLTEXT_SEARCH_MAX_SCAN_HITS
            ):
                batch_size = min(
                    fulltext_constants.KNOWLEDGE_FULLTEXT_SEARCH_BATCH_SIZE,
                    fulltext_constants.KNOWLEDGE_FULLTEXT_SEARCH_MAX_SCAN_HITS - scanned_hits,
                )
                batch = await search_service.fetch(query, session, size=batch_size)
                scanned_batches += 1
                scanned_hits += len(batch.hits)
                failure_stage = "database_recheck"
                raw_files = list(await file_repository.find_by_ids([hit.file_id for hit in batch.hits]))
                valid_files = self._restore_valid_fulltext_files(
                    raw_files,
                    hits=batch.hits,
                    space_ids=set(space_ids),
                )
                failure_stage = "permission_filter"
                if trusted_public_scope:
                    visible_batch = self._accept_shougang_portal_public_files(valid_files)
                else:
                    visible_batch = await self._filter_shougang_portal_search_files(
                        valid_files,
                        spaces=spaces,
                        defer_department_access=effective_discovery_scope
                        in {"public_and_department", "portal_enabled"},
                    )
                visible_ids = {int(file.id) for file in visible_batch}
                sort_by_file_id = {hit.file_id: list(hit.sort_values) for hit in batch.hits}
                for file in valid_files:
                    file_id = int(file.id)
                    if file_id not in visible_ids:
                        continue
                    if deduplicate_documents:
                        document_id = int(file.reference_document_id or file_id)
                        if document_id in seen_documents:
                            continue
                        seen_documents.add(document_id)
                    visible_files.append((file, sort_by_file_id[file_id]))
                    if len(visible_files) > limit:
                        break
                exhausted = batch.exhausted
                if len(visible_files) > limit or exhausted:
                    break
                failure_stage = "search"

            page_pairs = visible_files[:limit]
            page_files = [file for file, _ in page_pairs]
            if len(visible_files) > limit:
                has_more = True
                cursor_sort = page_pairs[-1][1]
            elif exhausted:
                has_more = False
                cursor_sort = None
                close_pit = True
            else:
                has_more = True
                cursor_sort = list(session.search_after or [])

            failure_stage = "response_mapping"
            page_items = await self._map_shougang_portal_files_to_items(
                files=page_files,
                spaces=spaces,
                file_ext=req.file_ext,
                document_type=req.document_type,
                file_subcategory_code=req.file_subcategory_code,
                include_source_paths=True,
            )
            next_cursor = None
            if has_more and cursor_sort:
                if deduplicate_documents:
                    # 只保存已返回文档。预读的下一篇必须留给下一页。
                    emitted_ids = {int(item.id) for item in page_items}
                    emitted_documents = session.emitted_document_ids | {
                        int(file.reference_document_id or file.id) for file in page_files if int(file.id) in emitted_ids
                    }
                    next_cursor = await search_service.encode_document_cursor(
                        session,
                        sort_values=cursor_sort,
                        emitted_document_ids=emitted_documents,
                    )
                else:
                    next_cursor = search_service.encode_next_cursor(session, sort_values=cursor_sort)
            logger.info(
                "portal advanced fulltext search completed: field={} sort={} "
                "has_keywords={} has_uploader_filter={} has_source_filter={} "
                "has_count_filter={} scanned_hits={} visible_hits={} batches={} "
                "duration_ms={}",
                "conditions" if req.conditions is not None else req.search_field,
                req.sort,
                query.has_keywords,
                req.original_uploader_id is not None,
                req.original_knowledge_id is not None,
                any(
                    value is not None
                    for value in (
                        req.preview_count_min,
                        req.preview_count_max,
                        req.download_count_min,
                        req.download_count_max,
                    )
                ),
                scanned_hits,
                len(page_files),
                scanned_batches,
                int((time.monotonic() - started_at) * 1000),
            )
            return self._build_shougang_portal_cursor_response(
                page_items,
                has_more,
                next_cursor,
            )
        except Exception as exc:
            close_pit = True
            logger.warning(
                "portal advanced fulltext search failed: field={} sort={} "
                "stage={} exception_type={} scanned_hits={} batches={} duration_ms={}",
                "conditions" if req.conditions is not None else req.search_field,
                req.sort,
                failure_stage,
                type(exc).__name__,
                scanned_hits,
                scanned_batches,
                int((time.monotonic() - started_at) * 1000),
            )
            raise
        finally:
            if close_pit:
                await search_service.close(session)

    async def search_shougang_portal_advanced_uploaders(
        self,
        req: ShougangPortalAdvancedUploaderSearchReq,
    ) -> dict:
        (
            spaces,
            effective_discovery_scope,
            trusted_public_scope,
        ) = await self._resolve_shougang_portal_advanced_search_spaces(req)
        if not spaces:
            return {"data": []}
        search_service, file_repository = self._require_shougang_portal_fulltext_dependencies()
        if self.user_repository is None:
            raise RuntimeError("User repository is not initialized")

        users = await self.user_repository.list_active_by_name(
            req.q,
            limit=fulltext_constants.KNOWLEDGE_FULLTEXT_SEARCH_UPLOADER_CANDIDATE_LIMIT,
        )
        if not users:
            return {"data": []}
        space_ids = [int(space.id) for space in spaces]
        supports = await search_service.find_uploader_supports(
            space_ids=space_ids,
            uploader_ids=[int(user.user_id) for user in users],
            per_uploader_limit=fulltext_constants.KNOWLEDGE_FULLTEXT_SEARCH_UPLOADER_SUPPORT_LIMIT,
        )
        support_file_ids = list(dict.fromkeys(file_id for support in supports for file_id in support.file_ids))
        files = list(await file_repository.find_by_ids(support_file_ids))
        valid_files = self._restore_valid_fulltext_files(
            files,
            hits=None,
            space_ids=set(space_ids),
        )
        if trusted_public_scope:
            visible_files = self._accept_shougang_portal_public_files(valid_files)
        else:
            visible_files = await self._filter_shougang_portal_search_files(
                valid_files,
                spaces=spaces,
                defer_department_access=effective_discovery_scope == "portal_enabled",
            )
        visible_ids = {int(file.id) for file in visible_files}
        supported_user_ids = {support.user_id for support in supports if visible_ids.intersection(support.file_ids)}
        candidates = [
            ShougangPortalAdvancedUploaderItemResp(
                user_id=int(user.user_id),
                user_name=str(user.user_name),
            )
            for user in users
            if int(user.user_id) in supported_user_ids
        ]
        candidates.sort(key=lambda item: (item.user_name.casefold(), item.user_id))
        return {
            "data": [
                item.model_dump(mode="json")
                for item in candidates[
                    : min(req.limit, fulltext_constants.KNOWLEDGE_FULLTEXT_SEARCH_UPLOADER_RESULT_LIMIT)
                ]
            ]
        }

    async def _resolve_shougang_portal_advanced_search_spaces(
        self,
        req: ShougangPortalAdvancedFileSearchReq | ShougangPortalAdvancedUploaderSearchReq,
    ) -> tuple[list[Knowledge], str, bool]:
        effective_discovery_scope = (
            req.discovery_scope
            if req.discovery_scope in {"portal_public", "portal_configured", "portal_enabled"}
            else "public"
            if req.public_only
            else req.discovery_scope
        )
        trusted_public_scope = effective_discovery_scope == "public"
        if effective_discovery_scope != "legacy":
            spaces = await self._get_shougang_portal_request_spaces(
                requested_space_ids=req.space_ids,
                space_level=req.space_level,
                discovery_scope=effective_discovery_scope,
            )
        elif req.public_only:
            spaces = await self._get_shougang_portal_public_search_spaces(req.space_ids)
            trusted_public_scope = True
        else:
            spaces = await self._get_shougang_portal_visible_search_spaces(
                req.space_ids,
                req.space_level,
            )
        return spaces, effective_discovery_scope, trusted_public_scope

    def _require_shougang_portal_fulltext_dependencies(self):
        if self.knowledge_fulltext_search_service is None:
            raise RuntimeError("Knowledge fulltext search service is not initialized")
        if self.knowledge_file_repo is None:
            raise RuntimeError("Knowledge file repository is not initialized")
        return self.knowledge_fulltext_search_service, self.knowledge_file_repo

    @staticmethod
    def _restore_valid_fulltext_files(
        files: list[KnowledgeFile],
        *,
        hits: list[Any] | None,
        space_ids: set[int],
    ) -> list[KnowledgeFile]:
        valid_by_id = {
            int(file.id): file
            for file in files
            if file.id is not None
            and int(file.knowledge_id) in space_ids
            and int(file.file_type) == FileType.FILE.value
            and int(file.status) == KnowledgeFileStatus.SUCCESS.value
            and file.deleted_at is None
        }
        if hits is None:
            return [file for file in files if int(file.id) in valid_by_id]
        return [valid_by_id[hit.file_id] for hit in hits if hit.file_id in valid_by_id]

    async def record_shougang_portal_recommendation_behavior(
        self,
        req: ShougangPortalTelemetryEventReq,
    ) -> None:
        """Write only derived recommendation state; common telemetry owns raw ES events."""

        tenant_id = int(get_current_tenant_id() or DEFAULT_TENANT_ID)

        def enqueue_interest_rebuild(**payload: Any) -> None:
            from bisheng.worker.knowledge.portal_recommendation import rebuild_user_interest_celery

            searched_at = payload["searched_at"]
            rebuild_user_interest_celery.apply_async(
                kwargs={
                    "user_id": int(payload["user_id"]),
                    "current_query": str(payload["current_query"]),
                    "searched_at": searched_at.isoformat() if isinstance(searched_at, datetime) else searched_at,
                },
                headers={"tenant_id": int(payload["tenant_id"])},
                queue="celery",
                expires=600,
            )

        behavior_service = PortalRecommendationBehaviorService(
            state_repository=PortalRecommendationRedisRepositoryImpl(),
            telemetry_repository=None,
            enqueue_interest_rebuild=enqueue_interest_rebuild,
        )
        try:
            if req.event_type == BaseTelemetryTypeEnum.PORTAL_SEARCH.value:
                await behavior_service.record_search(
                    tenant_id=tenant_id,
                    user_id=self.login_user.user_id,
                    query=req.normalized_query or req.query or "",
                )
            elif (
                req.event_type == BaseTelemetryTypeEnum.PORTAL_DOCUMENT_READ.value
                and req.space_id is not None
                and req.file_id is not None
            ):
                await behavior_service.record_read(
                    tenant_id=tenant_id,
                    user_id=self.login_user.user_id,
                    space_id=int(req.space_id),
                    file_id=int(req.file_id),
                    read_at=datetime.now(timezone.utc),
                )
        except Exception as exc:
            # Telemetry-derived state is best effort and must not break document access/search.
            logger.warning(
                "portal recommendation behavior write failed tenant={} user={} event={} error={}",
                tenant_id,
                self.login_user.user_id,
                req.event_type,
                type(exc).__name__,
            )

    async def _with_portal_manual_recommendations(self, req, fetch_automatic):
        if req.recommendation not in {"latest_selected", "personalized_v1"}:
            return await fetch_automatic(req)
        try:
            config = await ShougangPortalConfigService.get_config()
        except Exception:
            # 人工配置是可选增强;读取失败时不使用未经确认的人工引用。
            logger.exception("人工推荐配置读取失败,沿用自动推荐")
            return await fetch_automatic(req)
        if config is None or not config.portal.recommendation.manual_items:
            return await fetch_automatic(req)
        from bisheng.knowledge.domain.repositories.implementations.portal_manual_recommendation_repository_impl import (
            PortalManualRecommendationRepositoryImpl,
        )
        from bisheng.knowledge.domain.services.portal_manual_recommendation_service import (
            PortalManualRecommendationService,
        )

        scope_signature = ""
        if req.discovery_scope in {"portal_public", "portal_configured", "portal_enabled"}:
            discovery = await self.resolve_portal_discovery(scope=req.discovery_scope)
            scope_signature = discovery.snapshot
        references = [item.model_dump() for item in config.portal.recommendation.manual_items]
        space_ids = list({item["space_id"] for item in references})
        tag_file_ids = None
        for tag in (req.tag, req.filter_tag):
            if tag:
                ids = set(await self._get_shougang_portal_tag_file_ids(space_ids, tag) or [])
                tag_file_ids = ids if tag_file_ids is None else tag_file_ids & ids

        def accept_record(record):
            file = record.file
            return bool(
                self._filter_shougang_portal_files_by_document_type([file], req.document_type)
                and self._filter_shougang_portal_files_by_business_domain_code([file], req.business_domain_code)
                and self._filter_shougang_portal_files_by_subcategory_code([file], req.file_subcategory_code)
                and (tag_file_ids is None or int(file.id) in tag_file_ids)
            )

        async with get_async_db_session() as session:
            service = PortalManualRecommendationService(PortalManualRecommendationRepositoryImpl(session))
            return await service.recommend(
                req,
                references,
                fetch_automatic,
                config_version=config.version,
                tenant_id=int(self.login_user.tenant_id),
                user_id=int(self.login_user.user_id),
                total_count=config.portal.recommendation.home_total_count,
                display_count=config.portal.display.home.section_page_size,
                accept_record=accept_record,
                scope_signature=scope_signature,
            )

    async def browse_shougang_portal_files(self, req: ShougangPortalFileBrowseReq, *, count_only: bool = False) -> dict:
        perf = PortalSearchPerfContext(started_at=time.monotonic())
        perf.sort = req.sort
        perf.tag_enabled = bool(req.tag)
        perf.file_ext = str(req.file_ext or "")
        perf.document_type = self._normalize_shougang_document_type_code(req.document_type)
        perf.file_subcategory_code = self._normalize_shougang_file_subcategory_code(req.file_subcategory_code)
        perf_token = _portal_search_perf_var.set(perf)
        fga_token = begin_fga_read_stats()
        try:

            async def fetch_automatic(current_req):
                return await self._browse_shougang_portal_files_impl(
                    current_req, **({"count_only": True} if count_only else {})
                )

            result = await self._with_portal_manual_recommendations(req, fetch_automatic)
            perf.success = True
            return result
        except Exception as exc:
            perf.error = type(exc).__name__
            raise
        finally:
            fga_stats = finish_fga_read_stats(fga_token)
            duration_ms = int((time.monotonic() - perf.started_at) * 1000)
            payload = {
                "sort": perf.sort,
                "tag_enabled": perf.tag_enabled,
                "file_ext": perf.file_ext,
                "document_type": perf.document_type,
                "file_subcategory_code": perf.file_subcategory_code,
                "space_count": perf.space_count,
                "visible_candidate_count": perf.visible_candidate_count,
                "final_count": perf.final_count,
                "visible_check_count": perf.visible_check_count,
                "fga_read_count": fga_stats.read_count,
                "cache_hit_count": fga_stats.cache_hit_count,
                "singleflight_wait_count": fga_stats.singleflight_wait_count,
                "fast_path_public_space_count": perf.fast_path_public_space_count,
                "duration_ms": duration_ms,
                "success": perf.success,
                "stage": perf.stage,
                "error": perf.error,
            }
            try:
                logger.info("[perf][portal.browse] {}", payload)
            except Exception:
                pass
            _portal_search_perf_var.reset(perf_token)

    async def _can_read_qa_category_space(self, space_id: int) -> bool:
        """Isolate stale picker entries without masking permission-service failures."""
        try:
            await self._require_read_permission(space_id)
        except (SpaceNotFoundError, SpacePermissionDeniedError) as exc:
            logger.info("qa_category_space_excluded space_id={} code={}", space_id, exc.Code)
            return False
        return True

    async def _load_qa_category_space_metadata(self, space_ids: list[int]) -> list[tuple[Knowledge, str | None]]:
        async with get_async_db_session() as session:
            repository = KnowledgeRepositoryImpl(session)
            rows = await repository.find_qa_spaces_by_ids(space_ids)
            found = {int(space.id) for space, _ in rows}
            missing = sorted(set(space_ids) - found)
            # 关联表的租户条件可能漏掉无范围记录的旧库；仅补查缺失项，不将其视为公共库。
            for start in range(0, len(missing), 500):
                for space in await repository.find_by_ids(missing[start : start + 500]):
                    if space.type == KnowledgeTypeEnum.SPACE.value and space.state != KnowledgeState.DELETING.value:
                        rows.append((space, None))
            return rows

    async def _resolve_qa_category_spaces(
        self,
        space_ids: list[int],
        discovery_scope: str,
    ) -> tuple[dict[int, Knowledge], set[int]]:
        if not space_ids:
            return {}, set()
        rows = await self._load_qa_category_space_metadata(list(dict.fromkeys(space_ids)))
        requested = set(space_ids)
        public = {
            int(space.id): space
            for space, level in rows
            if int(space.id) in requested and level == KnowledgeSpaceLevelEnum.PUBLIC.value
        }
        if discovery_scope == "public":
            return public, set(public)
        private_ids = [int(space.id) for space, _ in rows if int(space.id) in requested and int(space.id) not in public]
        # 先实时鉴权，避免旧可见性解析器吞掉上游异常。
        readable_ids = [sid for sid in private_ids if await self._can_read_qa_category_space(sid)]
        private_spaces = (
            await self._get_shougang_portal_request_spaces(
                requested_space_ids=readable_ids,
                space_level=None,
                discovery_scope=discovery_scope,
            )
            if readable_ids
            else []
        )
        allowed_ids = set(readable_ids)
        return {**public, **{int(space.id): space for space in private_spaces if int(space.id) in allowed_ids}}, set(
            public
        )

    async def _filter_qa_category_visible_files(
        self,
        files: list[KnowledgeFile],
        spaces: dict[int, Knowledge],
        public_ids: set[int],
    ) -> list[KnowledgeFile]:
        by_space: dict[int, list[KnowledgeFile]] = {}
        for file in files:
            if int(file.knowledge_id) in spaces:
                by_space.setdefault(int(file.knowledge_id), []).append(file)
        visible: list[KnowledgeFile] = []
        public_permissions = default_permission_ids_for_relation("viewer")
        for space_id, items in by_space.items():
            if space_id in public_ids:
                # 公共库默认读取不依赖用户的 FGA 关系。
                for file in items:
                    self._entry_permission_ids_by_file[int(file.id)] = set(public_permissions)
                    self._portal_file_download_map[int(file.id)] = "download_file" in public_permissions
                visible.extend(items)
            else:
                visible.extend(await self._filter_visible_child_items(items, space_id=space_id))
        return visible

    async def _load_qa_category_files(
        self,
        req: ShougangPortalQaCategoryFilesReq,
    ) -> tuple[list[KnowledgeFile], dict[int, str]]:
        if not req.space_ids:
            return [], {}
        scoped = bool(req.document_type or req.file_subcategory_code)
        if scoped:
            if self.knowledge_file_repo is None:
                raise RuntimeError("Knowledge file repository is not initialized")
            files = await self.knowledge_file_repo.list_qa_category_candidates(
                space_ids=req.space_ids,
                document_type=req.document_type,
                file_subcategory_code=req.file_subcategory_code,
                before_id=None,
                limit=None,
            )
            files = self._filter_shougang_portal_files_by_document_type(files, req.document_type)
            files = self._filter_shougang_portal_files_by_subcategory_code(files, req.file_subcategory_code)
            requested = set(req.space_ids)
            files = [file for file in files if int(file.knowledge_id) in requested]
            matched_ids = list(dict.fromkeys(int(file.knowledge_id) for file in files))
            spaces, public_ids = await self._resolve_qa_category_spaces(matched_ids, req.discovery_scope)
        else:
            # 保留无分类条件的旧统计查询契约。
            spaces, public_ids = await self._resolve_qa_category_spaces(req.space_ids, req.discovery_scope)
            if not spaces:
                return [], {}
            files = await KnowledgeFileDao.aget_file_by_space_filters(
                knowledge_ids=list(spaces),
                status=[KnowledgeFileStatus.SUCCESS.value],
                order_by="update_time",
                order_sort="desc",
            )
        if not spaces:
            return [], {}
        excluded_ids: set[int] = set()
        if self.version_repo is not None:
            excluded_ids.update(await self.version_repo.find_non_primary_file_ids_by_knowledge_ids(list(spaces)) or [])
        if not scoped:
            from bisheng.knowledge.domain.services.knowledge_recycle_service import KnowledgeRecycleService

            for space_id in spaces:
                excluded_ids.update(await KnowledgeRecycleService.list_recycled_file_ids(space_id) or [])
        candidates = [
            file
            for file in files
            if int(file.id) not in excluded_ids
            and int(file.file_type) == FileType.FILE.value
            and int(file.status) == KnowledgeFileStatus.SUCCESS.value
        ]
        visible = await self._filter_qa_category_visible_files(candidates, spaces, public_ids)
        return visible, {sid: str(space.name or sid) for sid, space in spaces.items()}

    async def _scan_qa_category_page(
        self,
        req: ShougangPortalQaCategoryFilesReq | ShougangPortalQaCategoryFileRefsReq,
    ) -> tuple[list[KnowledgeFile], dict[int, Knowledge], bool, str | None]:
        if not req.space_ids:
            return [], {}, False, None
        if self.knowledge_file_repo is None:
            raise RuntimeError("Knowledge file repository is not initialized")
        checked_spaces: set[int] = set()
        spaces: dict[int, Knowledge] = {}
        public_ids: set[int] = set()
        excluded_ids: set[int] = set()
        visible: list[KnowledgeFile] = []
        before_id = int(req.cursor) if req.cursor else None
        batch_size = max(50, req.page_size + 1)
        requested = set(req.space_ids)
        exhausted = False
        # 权限拒绝较多时限制单次扫描量，由游标继续扫描。
        for _ in range(5):
            candidates = await self.knowledge_file_repo.list_qa_category_candidates(
                space_ids=req.space_ids,
                document_type=req.document_type,
                file_subcategory_code=req.file_subcategory_code,
                before_id=before_id,
                limit=batch_size,
            )
            if not candidates:
                exhausted = True
                break
            before_id = int(candidates[-1].id)
            exhausted = len(candidates) < batch_size
            matched = self._filter_shougang_portal_files_by_document_type(candidates, req.document_type)
            matched = self._filter_shougang_portal_files_by_subcategory_code(matched, req.file_subcategory_code)
            matched = [file for file in matched if int(file.knowledge_id) in requested]
            new_ids = list(
                dict.fromkeys(
                    int(file.knowledge_id) for file in matched if int(file.knowledge_id) not in checked_spaces
                )
            )
            if new_ids:
                new_spaces, new_public = await self._resolve_qa_category_spaces(new_ids, req.discovery_scope)
                checked_spaces.update(new_ids)
                spaces.update(new_spaces)
                public_ids.update(new_public)
                if new_spaces and self.version_repo is not None:
                    excluded_ids.update(
                        await self.version_repo.find_non_primary_file_ids_by_knowledge_ids(list(new_spaces)) or []
                    )
            current = [file for file in matched if int(file.id) not in excluded_ids]
            allowed = await self._filter_qa_category_visible_files(current, spaces, public_ids)
            visible.extend(sorted(allowed, key=lambda file: int(file.id), reverse=True))
            if len(visible) > req.page_size or exhausted:
                break
        page = visible[: req.page_size]
        has_more = len(visible) > req.page_size or not exhausted
        cursor = str(page[-1].id if len(visible) > req.page_size else before_id) if has_more else None
        return page, spaces, has_more, cursor

    async def _get_qa_category_page(self, req: ShougangPortalQaCategoryFilesReq) -> dict:
        page, spaces, has_more, cursor = await self._scan_qa_category_page(req)
        result = {"counts": {}, "data": [], "has_more": has_more, "next_cursor": cursor}
        for item in await self._handle_file_folder_extra_info(page) if page else []:
            space_id = int(item["knowledge_id"])
            item["knowledge_name"] = str(spaces[space_id].name or space_id)
            result["data"].append(self._map_shougang_portal_file_item(space_id, item))
        return result

    async def get_shougang_portal_qa_category_files(self, req: ShougangPortalQaCategoryFilesReq) -> dict:
        if not req.stats_only:
            return await self._get_qa_category_page(req)
        files, _ = await self._load_qa_category_files(req)
        counts: dict[str, int] = {}
        for file in files:
            document_type = self._get_shougang_document_type_code(file)
            subcategory = self._get_shougang_file_subcategory_code(file)
            if document_type:
                key = f"l1:{document_type}"
                counts[key] = counts.get(key, 0) + 1
                if subcategory:
                    key = f"l2:{document_type}:{subcategory}"
                    counts[key] = counts.get(key, 0) + 1
        return {"counts": counts, "data": [], "has_more": False, "next_cursor": None}

    async def get_shougang_portal_qa_category_file_refs(self, req: ShougangPortalQaCategoryFileRefsReq) -> dict:
        page, _, has_more, cursor = await self._scan_qa_category_page(req)
        refs = []
        for file in page:
            is_department, content_access = self._get_portal_file_access_state(int(file.id))
            if not is_department or content_access == "allowed":
                refs.append({"space_id": int(file.knowledge_id), "file_id": int(file.id)})
        return {"data": refs, "has_more": has_more, "next_cursor": cursor}

    async def search_shougang_portal_qa_files_by_name(self, req: ShougangPortalQaFileSearchReq) -> dict:
        keyword = (req.q or "").strip()
        if not keyword:
            return self._build_shougang_portal_qa_paged_response([], req.page, req.page_size)
        spaces = await self._get_shougang_portal_request_spaces(
            requested_space_ids=req.space_ids,
            space_level=None,
            discovery_scope=req.discovery_scope,
        )
        if not spaces:
            return self._build_shougang_portal_qa_paged_response([], req.page, req.page_size)

        space_ids = [int(space.id) for space in spaces]
        files = await KnowledgeFileDao.aget_file_by_space_filters(
            knowledge_ids=space_ids,
            file_name=keyword,
            status=[KnowledgeFileStatus.SUCCESS.value],
            order_by="update_time",
            order_sort="desc",
            match_file_encoding=True,
        )
        if not files:
            return self._build_shougang_portal_qa_paged_response([], req.page, req.page_size)

        if req.discovery_scope == "legacy":
            excluded_file_ids: set[int] = set()
            if self.version_repo is not None:
                excluded_file_ids.update(
                    await self.version_repo.find_non_primary_file_ids_by_knowledge_ids(space_ids) or []
                )
            from bisheng.knowledge.domain.services.knowledge_recycle_service import (
                KnowledgeRecycleService,
            )

            recycled_groups = await asyncio.gather(
                *(KnowledgeRecycleService.list_recycled_file_ids(space_id) for space_id in space_ids)
            )
            for recycled_ids in recycled_groups:
                excluded_file_ids.update(recycled_ids or [])

            files_by_space: dict[int, list[KnowledgeFile]] = {}
            for file in files:
                if int(file.id) in excluded_file_ids:
                    continue
                files_by_space.setdefault(int(file.knowledge_id), []).append(file)
            visible_files = []
            for space_id, candidate_files in files_by_space.items():
                visible_files.extend(
                    await self._filter_visible_child_items(
                        candidate_files,
                        space_id=space_id,
                    )
                )
        else:
            visible_files = await self._filter_shougang_portal_visible_files(
                files,
                spaces=spaces,
            )
        if not visible_files:
            return self._build_shougang_portal_qa_paged_response([], req.page, req.page_size)

        space_name_map = {int(space.id): str(space.name or space.id) for space in spaces}
        enriched_items = await self._handle_file_folder_extra_info(visible_files)
        folder_path_map, source_path_map = await self._resolve_shougang_portal_source_paths(enriched_items)
        items: list[ShougangPortalFileItemResp] = []
        for item in enriched_items:
            space_id = int(item.get("knowledge_id") or 0)
            item_id = int(item.get("id") or 0)
            item["knowledge_name"] = space_name_map.get(space_id, str(space_id))
            item["folder_path"] = folder_path_map.get(item_id, "")
            item["source_path"] = source_path_map.get(item_id, "")
            if self._is_shougang_portal_file_item(item, None):
                items.append(self._map_shougang_portal_file_item(space_id, item))

        sorted_items = self._sort_shougang_portal_file_items(items, "relevance", keyword)
        return self._build_shougang_portal_qa_paged_response(sorted_items, req.page, req.page_size)

    async def _get_shougang_portal_qa_space(
        self,
        *,
        space_id: int,
        discovery_scope: str,
    ) -> tuple[Knowledge, bool]:
        """按当前 discovery_scope 取空间；不在可见集合里则拒绝展开目录。"""
        spaces = await self._get_shougang_portal_request_spaces(
            requested_space_ids=[space_id],
            space_level=None,
            discovery_scope=discovery_scope,
        )
        if not spaces:
            raise SpacePermissionDeniedError()
        department_space_ids = await self._get_valid_department_space_ids({int(space_id)})
        return spaces[0], int(space_id) in department_space_ids

    async def _filter_shougang_portal_qa_authorized_files(
        self,
        *,
        files: list[KnowledgeFile],
        is_department_space: bool,
    ) -> tuple[list[KnowledgeFile], dict[int, Any]]:
        valid_files = [
            file
            for file in files
            if int(getattr(file, "file_type", -1)) == FileType.FILE.value
            and int(getattr(file, "status", -1)) == KnowledgeFileStatus.SUCCESS.value
        ]
        if not valid_files or not is_department_space:
            return valid_files, {}

        access_service = self.department_file_view_access_service
        if access_service is None:
            raise RuntimeError("DepartmentFileViewAccessService 未注入")
        decisions = await access_service.evaluate_files(
            login_user=self.login_user,
            files=valid_files,
        )
        authorized = [
            file
            for file in valid_files
            if getattr(decisions.get(int(file.id)), "status", None) == DepartmentFileAccessStatus.ALLOWED
        ]
        return authorized, decisions

    async def _load_shougang_portal_qa_folder_counts(
        self,
        *,
        space_id: int,
        folders: list[KnowledgeFile],
        is_department_space: bool,
    ) -> dict[int, tuple[int, int]]:
        if not folders:
            return {}
        descendant_groups = await asyncio.gather(
            *(
                SpaceFileDao.get_children_by_prefix(
                    space_id,
                    f"{folder.file_level_path or ''}/{int(folder.id)}",
                    file_status=KnowledgeFileStatus.SUCCESS,
                )
                for folder in folders
            )
        )
        all_files_by_id: dict[int, KnowledgeFile] = {}
        for descendants in descendant_groups:
            for file in descendants or []:
                if int(getattr(file, "file_type", -1)) == FileType.FILE.value:
                    all_files_by_id[int(file.id)] = file
        authorized_files, _ = await self._filter_shougang_portal_qa_authorized_files(
            files=list(all_files_by_id.values()),
            is_department_space=is_department_space,
        )
        authorized_ids = {int(file.id) for file in authorized_files}

        counts: dict[int, tuple[int, int]] = {}
        for folder, descendants in zip(folders, descendant_groups, strict=True):
            candidate_files = [
                file
                for file in descendants or []
                if int(getattr(file, "file_type", -1)) == FileType.FILE.value
                and int(getattr(file, "status", -1)) == KnowledgeFileStatus.SUCCESS.value
            ]
            counts[int(folder.id)] = (
                len(candidate_files),
                sum(1 for file in candidate_files if int(file.id) in authorized_ids),
            )
        return counts

    async def list_qa_favorite_children(
        self,
        *,
        space_id: int,
        parent_id: int | None,
        cursor: str | None,
        page_size: int,
    ) -> dict | None:
        """收藏以自身 ID 展示，源文件授权通过后才能选择；普通库继续原目录链路。"""
        from bisheng.knowledge.domain.services.portal_qa_favorites import create_qa_favorites

        async with get_async_db_session() as session:
            favorites = create_qa_favorites(session, self.login_user)
            space = await favorites.space(space_id)
            if not space or not getattr(space, "is_favorite", False):
                return None
            if not await favorites.owns(space_id):
                raise SpacePermissionDeniedError()
            if parent_id is not None:
                raise SpaceFolderNotFoundError()
            context = f"qa_favorites|space={space_id}|user={self.login_user.user_id}"
            try:
                decoded = decode_cursor(cursor, expected_key_len=1, expected_context=context)
                after = int(decoded[0]) if decoded else 0
            except (CursorDecodeError, ValueError, TypeError) as exc:
                raise KnowledgeInvalidCursorError(exception=exc)
            limit = min(max(page_size, 1), 100)
            rows = await favorites.files.list_qa_favorite_page(space_id=space_id, after_id=after, limit=limit + 1)
            more, rows = len(rows) > limit, rows[:limit]
            bindings, sources = {}, {}
            for row in rows:
                binding = await favorites.resolve(space_id, int(row.id))
                if binding is not None:
                    bindings[int(row.id)] = binding
                    sources[binding.source_file_id] = await favorites.files.find_by_id(binding.source_file_id)
            allowed = set()
            for sid in {int(file.knowledge_id) for file in sources.values()}:
                visible = await self._filter_visible_child_items(
                    [file for file in sources.values() if int(file.knowledge_id) == sid],
                    space_id=sid,
                )
                department = sid in await self._get_valid_department_space_ids({sid})
                authorized, _ = await self._filter_shougang_portal_qa_authorized_files(
                    files=visible,
                    is_department_space=department,
                )
                allowed.update(int(file.id) for file in authorized)
            data = []
            for row in rows:
                binding = bindings.get(int(row.id))
                selectable = bool(binding and binding.source_file_id in allowed)
                data.append(
                    {
                        "id": int(row.id),
                        "knowledge_id": space_id,
                        "file_type": FileType.FILE.value,
                        "file_name": str(row.file_name or ""),
                        "status": int(row.status),
                        "selectable": selectable,
                        "disabled_reason": "" if selectable else "源文件已失效或无访问权限",
                        "resolved_file_count": int(selectable),
                        "has_children": False,
                    }
                )
            return {
                "data": data,
                "page_size": limit,
                "has_more": more,
                "next_cursor": encode_cursor([int(rows[-1].id)], context=context) if more else None,
                "can_reorder_folders": False,
            }

    async def list_shougang_portal_qa_children(
        self,
        *,
        space_id: int,
        parent_id: int | None,
        cursor: str | None,
        page_size: int,
        discovery_scope: str,
    ) -> dict:
        from bisheng.knowledge.domain.models.knowledge_space_file import (
            build_child_order_cursor_key,
            child_order_cursor_key_len,
        )

        _, is_department_space = await self._get_shougang_portal_qa_space(
            space_id=space_id,
            discovery_scope=discovery_scope,
        )
        if parent_id is not None:
            parent = await KnowledgeFileDao.query_by_id(parent_id)
            if not self._is_qa_scope_folder(parent, space_id):
                raise SpaceFolderNotFoundError()

        safe_page_size = min(max(int(page_size or 10), 1), 100)
        context = f"shougang_portal_qa_children|scope={discovery_scope}|space={space_id}|parent={parent_id or 0}"
        try:
            decoded = decode_cursor(
                cursor,
                expected_key_len=child_order_cursor_key_len("file_type"),
                expected_context=context,
            )
        except CursorDecodeError as exc:
            raise KnowledgeInvalidCursorError(exception=exc)

        raw_items = await SpaceFileDao.async_list_children(
            knowledge_id=space_id,
            parent_id=parent_id,
            order_field="file_type",
            order_sort="asc",
            file_status=[KnowledgeFileStatus.SUCCESS.value],
            page=0,
            page_size=safe_page_size + 1,
            cursor=decoded,
        )
        has_more = len(raw_items) > safe_page_size
        page_items = list(raw_items[:safe_page_size])
        page_files = [item for item in page_items if int(item.file_type) == FileType.FILE.value]
        _, decisions = await self._filter_shougang_portal_qa_authorized_files(
            files=page_files,
            is_department_space=is_department_space,
        )
        page_folders = [item for item in page_items if int(item.file_type) == FileType.DIR.value]
        folder_counts = await self._load_shougang_portal_qa_folder_counts(
            space_id=space_id,
            folders=page_folders,
            is_department_space=is_department_space,
        )
        authorized_files = [
            item
            for item in page_files
            if (
                decisions.get(int(item.id)) is None
                or str(decisions[int(item.id)].status) == DepartmentFileAccessStatus.ALLOWED
            )
        ]
        authorized_metadata_by_id: dict[int, dict] = {}
        if authorized_files:
            try:
                await self._enrich_with_version_info(authorized_files)
            except Exception:
                logger.exception(
                    "Failed to enrich authorized portal QA files with version metadata space_id=%s file_count=%s",
                    space_id,
                    len(authorized_files),
                )
            try:
                authorized_metadata = await self._handle_file_folder_extra_info(
                    authorized_files,
                    include_folder_counts=False,
                    enrich_files=True,
                )
                authorized_metadata_by_id = {
                    int(item.get("id") or 0): item for item in authorized_metadata if int(item.get("id") or 0) > 0
                }
            except Exception:
                logger.exception(
                    "Failed to enrich authorized portal QA files with readonly metadata space_id=%s file_count=%s",
                    space_id,
                    len(authorized_files),
                )
        path_items = [
            {
                "id": int(item.id),
                "knowledge_id": int(item.knowledge_id),
                "file_level_path": str(item.file_level_path or ""),
                "file_name": str(item.file_name or ""),
            }
            for item in page_items
        ]
        folder_path_map, _ = await self._resolve_shougang_portal_source_paths(path_items)

        data: list[dict] = []
        for item in page_items:
            item_id = int(item.id)
            is_file = int(item.file_type) == FileType.FILE.value
            decision = decisions.get(item_id)
            content_access = str(decision.status) if decision is not None else "allowed"
            selectable = (
                content_access == DepartmentFileAccessStatus.ALLOWED
                if is_file
                else folder_counts.get(item_id, (0, 0))[1] > 0
            )
            candidate_count, authorized_count = folder_counts.get(
                item_id,
                (0, 0),
            )
            response_item = {
                "id": item_id,
                "knowledge_id": int(item.knowledge_id),
                "parent_id": parent_id,
                "file_name": str(item.file_name or ""),
                "file_type": int(item.file_type),
                "status": int(item.status or 0),
                "folder_path": folder_path_map.get(item_id, ""),
                "file_ext": self._get_file_ext(str(item.file_name or "")) if is_file else "",
                "selectable": selectable,
                "disabled_reason": ("" if selectable else SHOUGANG_PORTAL_QA_DISABLED_REASON),
                "has_children": (not is_file) and candidate_count > 0,
                "resolved_file_count": (1 if is_file and selectable else authorized_count),
                "content_access": content_access,
                "can_download": bool(decision.can_download if decision is not None else False),
                "is_department_file": bool(is_file and is_department_space),
            }
            if is_file and content_access == DepartmentFileAccessStatus.ALLOWED:
                enriched = authorized_metadata_by_id.get(item_id, {})
                for field in (
                    "tags",
                    "summary",
                    "file_size",
                    "version_no",
                    "capabilities",
                    "file_encoding",
                    "file_subcategory_code",
                    "user_name",
                    "updater_name",
                    "create_time",
                    "update_time",
                    "entry_type",
                    "entry_status",
                    "source_department_name",
                    "source_department_short_name",
                    "source_department_display_name",
                    "source_space_id",
                    "source_space_name",
                    "source_folder_path",
                    "source_path",
                ):
                    if field in enriched:
                        response_item[field] = enriched[field]
            data.append(response_item)

        next_cursor = None
        if has_more and page_items:
            next_cursor = encode_cursor(
                build_child_order_cursor_key(page_items[-1], "file_type"),
                context=context,
            )
        return {
            "data": data,
            "page_size": safe_page_size,
            "has_more": has_more,
            "next_cursor": next_cursor,
        }

    async def get_shougang_portal_qa_folder_stats(
        self,
        *,
        space_id: int,
        folder_ids: list[int],
        discovery_scope: str,
    ) -> dict:
        _, is_department_space = await self._get_shougang_portal_qa_space(
            space_id=space_id,
            discovery_scope=discovery_scope,
        )
        unique_folder_ids = self._dedupe_ids([int(folder_id) for folder_id in folder_ids or []])
        folders = await KnowledgeFileDao.aget_file_by_ids(unique_folder_ids)
        folder_map = {int(folder.id): folder for folder in folders if self._is_qa_scope_folder(folder, space_id)}
        if set(folder_map) != set(unique_folder_ids):
            raise SpaceFolderNotFoundError()
        ordered_folders = [folder_map[folder_id] for folder_id in unique_folder_ids]
        counts = await self._load_shougang_portal_qa_folder_counts(
            space_id=space_id,
            folders=ordered_folders,
            is_department_space=is_department_space,
        )
        return {
            "stats": [
                {
                    "folder_id": folder_id,
                    "file_num": counts.get(folder_id, (0, 0))[0],
                    "success_file_num": counts.get(folder_id, (0, 0))[0],
                    "resolved_file_count": counts.get(folder_id, (0, 0))[1],
                }
                for folder_id in unique_folder_ids
            ]
        }

    async def resolve_shougang_portal_qa_scope_file_ids(
        self,
        *,
        mode: str,
        knowledge_space_ids: list[int],
        folder_refs: list,
        file_refs: list,
        max_files: int | None = None,
        subtree_page_size: int | None = None,
        defer_authorization: bool = False,
    ) -> dict[int, list[int]]:
        """解析门户问答知识范围。

        max_files 为 None 时不限制文件数（门户已改为软提示）；传入正整数时仍做上限校验。
        """
        resolved: dict[int, list[int]] = {}
        seen: set[tuple[int, int]] = set()
        readable_spaces: dict[int, bool] = {}
        denied_space_count = 0
        denied_resource_count = 0

        async def can_read_space(space_id: int) -> bool:
            nonlocal denied_space_count
            if defer_authorization:
                return True
            if space_id in readable_spaces:
                return readable_spaces[space_id]
            try:
                await self._require_read_permission(space_id)
            except (SpaceNotFoundError, SpacePermissionDeniedError):
                readable_spaces[space_id] = False
                denied_space_count += 1
                return False
            readable_spaces[space_id] = True
            return True

        async def current_visible_files(
            space_id: int,
            files: list[KnowledgeFile],
        ) -> list[KnowledgeFile]:
            candidates = [file for file in files if self._is_qa_scope_file(file, space_id)]
            if not candidates:
                return []
            if defer_authorization:
                return candidates

            excluded_ids: set[int] = set()
            if self.version_repo is not None:
                excluded_ids.update(
                    await self.version_repo.find_non_primary_file_ids_by_knowledge_ids([space_id]) or []
                )
            from bisheng.knowledge.domain.services.knowledge_recycle_service import (
                KnowledgeRecycleService,
            )

            excluded_ids.update(await KnowledgeRecycleService.list_recycled_file_ids(space_id) or [])
            current_candidates = [file for file in candidates if int(file.id) not in excluded_ids]
            if not current_candidates:
                return []
            return await self._filter_visible_child_items(
                current_candidates,
                space_id=space_id,
            )

        def add_file(space_id: int, file_id: int) -> None:
            key = (space_id, file_id)
            if key in seen:
                return
            seen.add(key)
            resolved.setdefault(space_id, []).append(file_id)

        if mode == "files":
            file_ids = self._dedupe_ids(
                [
                    self._scope_ref_int(ref, "file_id")
                    for ref in file_refs or []
                    if self._scope_ref_int(ref, "file_id") > 0
                ]
            )
            file_map = {int(file.id): file for file in await KnowledgeFileDao.aget_file_by_ids(file_ids)}
            for ref in file_refs or []:
                space_id = self._scope_ref_int(ref, "knowledge_space_id")
                file_id = self._scope_ref_int(ref, "file_id")
                if space_id <= 0 or file_id <= 0 or not await can_read_space(space_id):
                    continue
                file = file_map.get(file_id)
                if self.document_durable_reference_resolver is not None and file_id > 0 and space_id > 0:
                    from bisheng.knowledge.domain.services.knowledge_document_entry_resolver import (
                        KnowledgeDocumentEntryResolutionError,
                    )

                    try:
                        durable = await self.document_durable_reference_resolver.resolve(
                            tenant_id=int(self.login_user.tenant_id),
                            requested_space_id=space_id,
                            durable_file_id=file_id,
                            require_view_permission=not defer_authorization,
                        )
                    except KnowledgeDocumentEntryResolutionError:
                        denied_resource_count += 1
                        continue
                    file_id = int(durable.entry_file_id)
                    file = await KnowledgeFileDao.query_by_id(file_id)
                if not self._is_qa_scope_file(file, space_id):
                    continue
                try:
                    if not defer_authorization:
                        await self._require_permission_id(
                            "knowledge_file",
                            file_id,
                            "view_file",
                            space_id=space_id,
                        )
                except SpacePermissionDeniedError:
                    denied_resource_count += 1
                    continue
                add_file(space_id, file_id)

            folder_ids = self._dedupe_ids(
                [
                    self._scope_ref_int(ref, "folder_id")
                    for ref in folder_refs or []
                    if self._scope_ref_int(ref, "folder_id") > 0
                ]
            )
            folder_map = {int(folder.id): folder for folder in await KnowledgeFileDao.aget_file_by_ids(folder_ids)}
            for ref in folder_refs or []:
                space_id = self._scope_ref_int(ref, "knowledge_space_id")
                folder_id = self._scope_ref_int(ref, "folder_id")
                if space_id <= 0 or folder_id <= 0 or not await can_read_space(space_id):
                    continue
                folder = folder_map.get(folder_id)
                if not self._is_qa_scope_folder(folder, space_id):
                    continue
                try:
                    if not defer_authorization:
                        await self._require_permission_id(
                            "folder",
                            folder_id,
                            "view_folder",
                            space_id=space_id,
                        )
                except SpacePermissionDeniedError:
                    denied_resource_count += 1
                    continue
                prefix = f"{folder.file_level_path or ''}/{folder.id}"
                if subtree_page_size is not None:
                    if self.knowledge_file_repo is None:
                        raise RuntimeError("QA subtree repository unavailable")
                    after_id = 0
                    while True:
                        page = await self.knowledge_file_repo.list_qa_subtree_page(
                            space_id=space_id,
                            prefix=prefix,
                            after_id=after_id,
                            limit=subtree_page_size,
                        )
                        if not page:
                            break
                        for file in await current_visible_files(space_id, page):
                            add_file(space_id, int(file.id))
                        after_id = max(int(file.id) for file in page)
                    continue
                descendants = await SpaceFileDao.get_children_by_prefix(
                    space_id,
                    prefix,
                    file_status=KnowledgeFileStatus.SUCCESS,
                )
                for file in await current_visible_files(
                    space_id,
                    list(descendants or []),
                ):
                    add_file(space_id, int(file.id))
        else:
            for space_id in self._dedupe_ids([int(space_id) for space_id in knowledge_space_ids or []]):
                if not await can_read_space(space_id):
                    continue
                files = await KnowledgeFileDao.aget_file_by_filters(
                    space_id,
                    status=[KnowledgeFileStatus.SUCCESS.value],
                    file_type=FileType.FILE.value,
                )
                for file in await current_visible_files(space_id, list(files)):
                    add_file(space_id, int(file.id))

        deduped_count = len(seen)
        if mode == "files" and max_files is not None and deduped_count > max_files:
            raise ValueError(f"一次最多可选择{max_files}个文件进行问答。")
        if denied_resource_count:
            logger.info(
                f"Portal QA filtered resources outside workbench scope denied_resource_count={denied_resource_count}"
            )
        if denied_space_count:
            logger.info(f"Portal QA filtered spaces outside workbench scope denied_space_count={denied_space_count}")
        if deduped_count == 0:
            logger.info(
                "Portal QA scope resolved to no authorized files; "
                "continue with empty reference context "
                f"mode={mode} knowledge_space_count={len(knowledge_space_ids or [])} "
                f"folder_ref_count={len(folder_refs or [])} "
                f"file_ref_count={len(file_refs or [])}"
            )
        return {space_id: file_ids for space_id, file_ids in sorted(resolved.items())}

    async def get_shougang_portal_file(
        self,
        *,
        space_id: int,
        file_id: int,
        qa_question_id: int | None = None,
        qa_doc_source: str | None = None,
    ) -> ShougangPortalFileItemResp | None:
        file, spaces = await self._get_authorized_shougang_portal_file(
            space_id=space_id,
            file_id=file_id,
            qa_question_id=qa_question_id,
            qa_doc_source=qa_doc_source,
        )
        if file is None:
            return None
        items = await self._map_shougang_portal_files_to_items(
            files=[file],
            spaces=spaces,
            file_ext=None,
            document_type=None,
            file_subcategory_code=None,
            include_source_paths=True,
        )
        return items[0] if items else None

    async def get_shougang_portal_file_preview(
        self,
        *,
        space_id: int,
        file_id: int,
        qa_question_id: int | None = None,
        qa_doc_source: str | None = None,
    ) -> dict:
        file, _ = await self._get_authorized_shougang_portal_file(
            space_id=space_id,
            file_id=file_id,
            qa_question_id=qa_question_id,
            qa_doc_source=qa_doc_source,
        )
        if file is None:
            return {}
        asyncio.create_task(self._log_file_preview_success(file))  # noqa: RUF006
        resolved = await self._resolve_shougang_portal_content_entry(
            file,
            required_capability="can_preview",
        )
        content_file = file
        if resolved is not None and int(resolved.content_file_id) != int(file.id):
            content_file = await KnowledgeFileDao.query_by_id(int(resolved.content_file_id))
            if content_file is None:
                return {}
        detail = KnowledgeService.get_file_share_detail(content_file)
        if resolved is None:
            allowed, can_download = await self._resolve_file_preview_access(int(file.id), file)
            if allowed:
                detail["can_download"] = can_download
            else:
                effective_permissions = await self._get_effective_permission_ids(
                    "knowledge_file",
                    int(file.id),
                    space_id=space_id,
                )
                detail["can_download"] = "download_file" in effective_permissions
        else:
            detail.update(
                {
                    "entry_file_id": int(resolved.entry_file_id),
                    "entry_type": resolved.entry_type,
                    "canonical_document_id": (resolved.canonical_document_id),
                    "canonical_version_id": (resolved.canonical_version_id),
                    "manager_file_id": (
                        int(resolved.manager_file_id) if resolved.capabilities.can_edit_content else None
                    ),
                    "manager_space_id": int(resolved.manager_space_id),
                    "projection_status": resolved.projection_status,
                    "projection_ready": resolved.projection_ready,
                    "capabilities": (resolved.capabilities.model_dump()),
                    "can_download": (resolved.capabilities.can_download),
                }
            )
        return detail

    async def get_shougang_portal_file_chunks(
        self,
        *,
        space_id: int,
        file_id: int,
        page: int,
        limit: int,
        qa_question_id: int | None = None,
        qa_doc_source: str | None = None,
    ) -> dict:
        file, spaces = await self._get_authorized_shougang_portal_file(
            space_id=space_id,
            file_id=file_id,
            qa_question_id=qa_question_id,
            qa_doc_source=qa_doc_source,
        )
        qa_decision = self._portal_file_access_decision_map.get(int(file.id)) if file is not None else None
        if file is None or (not spaces and not (qa_decision and qa_decision.allowed)):
            return {"data": [], "total": 0}
        resolved = await self._resolve_shougang_portal_content_entry(
            file,
            required_capability="can_view",
        )
        if resolved is None or resolved.canonical_document_id is None or resolved.canonical_version_id is None:
            raise KnowledgeChunkError()
        from bisheng.core.search.elasticsearch.manager import get_es_connection
        from bisheng.knowledge.rag.shared_space_storage import aresolve_space_shared_routing

        route = await aresolve_space_shared_routing(int(file.tenant_id or 1), KnowledgeTypeEnum.SPACE.value)
        safe_page = max(int(page or 1), 1)
        safe_limit = min(max(int(limit or 100), 1), 100)
        filters = [
            {"term": {"metadata.canonical_document_id": int(resolved.canonical_document_id)}},
            {"term": {"metadata.canonical_version_id": int(resolved.canonical_version_id)}},
            {"term": {"metadata.content_generation": int(resolved.content_generation)}},
            {"term": {"metadata.knowledge_ids": int(space_id)}},
        ]
        try:
            client = await get_es_connection()
            result = await client.search(
                index=route.index_name,
                query={"bool": {"filter": filters}},
                from_=(safe_page - 1) * safe_limit,
                size=safe_limit,
                sort=[{"metadata.chunk_index": "asc"}],
                track_total_hits=True,
            )
        except Exception as exc:
            logger.warning("act=get_shougang_portal_file_chunks error=%s", exc)
            raise KnowledgeChunkError() from exc

        hits = ((result or {}).get("hits") or {}).get("hits") or []
        items: list[dict] = []
        for hit in hits:
            source = hit.get("_source") if isinstance(hit, dict) else None
            metadata = source.get("metadata") if isinstance(source, dict) else None
            if not isinstance(metadata, dict):
                continue
            metadata = {**metadata, "document_id": int(file.id), "knowledge_id": int(space_id)}
            chunk_text = str(source.get("text") or "")
            if chunk_text.startswith("{<file_title>"):
                chunk_text = chunk_text.split("<paragraph_content>")[-1]
                chunk_text = chunk_text.split("</paragraph_content>")[0]
            else:
                chunk_text = chunk_text.split("\n----------\n")[-1]
            items.append(
                {
                    "text": chunk_text,
                    "metadata": metadata,
                    "parse_type": file.parse_type,
                }
            )
        raw_total = ((result or {}).get("hits") or {}).get("total", 0)
        total = int(raw_total.get("value") or 0) if isinstance(raw_total, dict) else int(raw_total or 0)
        return {"data": items, "total": total}

    async def list_shougang_portal_related_files(
        self,
        *,
        space_id: int,
        file_id: int,
        limit: int,
    ) -> dict:
        safe_limit = max(int(limit or 3), 0)
        if safe_limit <= 0:
            return {"data": [], "total": 0}

        file, spaces = await self._get_authorized_shougang_portal_file(
            space_id=space_id,
            file_id=file_id,
        )
        if file is None:
            return {"data": [], "total": 0}

        current_items = await self._map_shougang_portal_files_to_items(
            files=[file],
            spaces=spaces,
            file_ext=None,
            document_type=None,
            file_subcategory_code=None,
            include_source_paths=False,
        )
        if not current_items or not current_items[0].tag_infos:
            return {"data": [], "total": 0}

        score_map: dict[int, int] = {}
        for tag_info in current_items[0].tag_infos:
            tag_name = tag_info.tag_name
            tag_ids = await TagLibraryTagService.resolve_tag_ids_by_name_for_space(space_id, tag_name)
            if not tag_ids:
                continue
            resources = await TagDao.aget_resources_by_tags(tag_ids, ResourceTypeEnum.SPACE_FILE)
            matched_file_ids: set[int] = set()
            for resource in resources:
                resource_id = str(resource.resource_id or "")
                if not resource_id.isdigit():
                    continue
                candidate_id = int(resource_id)
                if candidate_id == int(file.id):
                    continue
                matched_file_ids.add(candidate_id)
            for candidate_id in matched_file_ids:
                score_map[candidate_id] = score_map.get(candidate_id, 0) + 1

        if not score_map:
            return {"data": [], "total": 0}

        candidate_files = await KnowledgeFileDao.aget_file_by_ids(list(score_map.keys()))
        candidate_files = [
            candidate
            for candidate in candidate_files
            if int(candidate.knowledge_id) == space_id
            and int(candidate.file_type) == FileType.FILE.value
            and int(candidate.status) == KnowledgeFileStatus.SUCCESS.value
        ]
        visible_files = await self._filter_shougang_portal_visible_files(candidate_files, spaces=spaces)
        sorted_files = sorted(
            visible_files,
            key=lambda candidate: (
                -score_map.get(int(candidate.id or 0), 0),
                self._serialize_datetime(candidate.update_time),
            ),
        )
        selected_files = sorted_files[:safe_limit]
        items = await self._map_shougang_portal_files_to_items(
            files=selected_files,
            spaces=spaces,
            file_ext=None,
            document_type=None,
            file_subcategory_code=None,
            include_source_paths=True,
        )
        return {"data": items, "total": len(items)}

    async def _get_visible_shougang_portal_file(
        self,
        *,
        space_id: int,
        file_id: int,
    ) -> tuple[KnowledgeFile | None, list[Knowledge]]:
        spaces = await self._get_shougang_portal_request_spaces(
            requested_space_ids=[space_id],
            space_level=None,
            discovery_scope="public_and_department",
        )
        if not spaces:
            return None, []

        file = await KnowledgeFileDao.query_by_id(file_id)
        if (
            file is None
            or int(file.knowledge_id) != space_id
            or int(file.file_type) != FileType.FILE.value
            or int(file.status) != KnowledgeFileStatus.SUCCESS.value
        ):
            return None, spaces

        visible_files = await self._filter_shougang_portal_visible_files([file], spaces=spaces)
        return (visible_files[0], spaces) if visible_files else (None, spaces)

    async def _portal_access_via_expert_qa_context(
        self,
        *,
        file: KnowledgeFile,
        space_id: int,
        qa_question_id: int | None,
        qa_doc_source: str | None,
    ) -> tuple[KnowledgeFile, list[Knowledge]] | None:
        """专家问答关联文档只读预览：不走部门审批与空间 discover，禁止下载。"""
        if not qa_question_id or qa_doc_source not in {"question", "answer"}:
            return None
        from bisheng.knowledge.domain.services.department_file_view_access_service import (
            DepartmentFileAccessDecision,
            DepartmentFileAccessSource,
            DepartmentFileAccessStatus,
        )
        from bisheng.qa_expert.domain.qa_related_doc_context_access import (
            check_qa_related_doc_context_access,
        )

        allowed = await check_qa_related_doc_context_access(
            self.login_user,
            question_id=int(qa_question_id),
            space_id=int(space_id),
            file_id=int(file.id),
            doc_source=qa_doc_source,  # type: ignore[arg-type]
        )
        if not allowed:
            return None
        decision = DepartmentFileAccessDecision(
            file_id=int(file.id),
            space_id=int(space_id),
            status=DepartmentFileAccessStatus.ALLOWED,
            source=DepartmentFileAccessSource.EXPERT_QA,
            can_download=False,
        )
        self._portal_file_access_decision_map[int(file.id)] = decision
        self._portal_file_download_map[int(file.id)] = False
        space = await KnowledgeDao.aquery_by_id(int(space_id))
        return (file, [space] if space else [])

    async def _get_authorized_shougang_portal_file(
        self,
        *,
        space_id: int,
        file_id: int,
        qa_question_id: int | None = None,
        qa_doc_source: str | None = None,
    ) -> tuple[KnowledgeFile | None, list[Knowledge]]:
        if self.document_durable_reference_resolver is not None:
            from bisheng.knowledge.domain.services.knowledge_document_entry_resolver import (
                KnowledgeDocumentEntryResolutionError,
            )

            try:
                durable = await self.document_durable_reference_resolver.resolve(
                    tenant_id=int(self.login_user.tenant_id),
                    requested_space_id=int(space_id),
                    durable_file_id=int(file_id),
                    require_view_permission=False,
                )
                file_id = int(durable.entry_file_id)
            except KnowledgeDocumentEntryResolutionError:
                return None, []
        file = await KnowledgeFileDao.query_by_id(file_id)
        if (
            file is None
            or int(file.knowledge_id) != int(space_id)
            or int(file.file_type) != FileType.FILE.value
            or int(file.status) != KnowledgeFileStatus.SUCCESS.value
        ):
            return None, []

        qa_access = await self._portal_access_via_expert_qa_context(
            file=file,
            space_id=int(space_id),
            qa_question_id=qa_question_id,
            qa_doc_source=qa_doc_source,
        )
        if qa_access is not None:
            return qa_access

        access_service = self.department_file_view_access_service
        if access_service is None:
            raise RuntimeError("DepartmentFileViewAccessService 未注入")
        decision = await access_service.evaluate_file(
            login_user=self.login_user,
            file=file,
        )
        if decision.status == DepartmentFileAccessStatus.APPROVAL_REQUIRED:
            raise KnowledgeDepartmentFileViewApprovalRequiredError()
        if decision.status == DepartmentFileAccessStatus.UNAVAILABLE:
            raise KnowledgeDepartmentFileUnavailableError()

        if decision.status == DepartmentFileAccessStatus.ALLOWED:
            self._portal_file_access_decision_map[int(file.id)] = decision
            self._portal_file_download_map[int(file.id)] = bool(decision.can_download)
            spaces = await self._get_shougang_portal_request_spaces(
                requested_space_ids=[space_id],
                space_level=None,
                discovery_scope="public_and_department",
            )
            if spaces:
                return file, spaces
            if decision.source == DepartmentFileAccessSource.APPROVAL_GRANT:
                # Clinic spaces are stored as team spaces with a department
                # binding, so the legacy public/department discovery scope can
                # omit them even after a file-view grant has been approved.
                space = await KnowledgeDao.aquery_by_id(int(space_id))
                if (
                    space is not None
                    and int(space.type) == KnowledgeTypeEnum.SPACE.value
                    and int(getattr(space, "tenant_id", 0) or 0) == int(self.login_user.tenant_id)
                ):
                    return file, [space]
            return None, []

        if decision.status == DepartmentFileAccessStatus.NOT_APPLICABLE:
            space = await KnowledgeDao.aquery_by_id(int(space_id))
            if space and await self._can_dept_admin_preview_member_personal_space(space):
                bypass_decision = DepartmentFileAccessDecision(
                    file_id=int(file.id),
                    space_id=int(space_id),
                    status=DepartmentFileAccessStatus.ALLOWED,
                    source=DepartmentFileAccessSource.DEPARTMENT_APPROVER,
                    can_download=False,
                )
                self._portal_file_access_decision_map[int(file.id)] = bypass_decision
                self._portal_file_download_map[int(file.id)] = False
                return (file, [])

        spaces = await self._get_shougang_portal_visible_search_spaces(
            [space_id],
            None,
        )
        if not spaces:
            return None, []
        visible_files = await self._filter_shougang_portal_visible_files(
            [file],
            spaces=spaces,
        )
        return (visible_files[0], spaces) if visible_files else (None, spaces)

    async def _search_shougang_portal_files_impl(self, req: ShougangPortalFileSearchReq) -> dict:
        _set_portal_search_stage("resolve_spaces")
        keyword = (req.q or "").strip()
        is_public_latest_selected = bool(req.public_only) and self._is_shougang_portal_latest_selected_recommendation(
            req.recommendation
        )
        effective_discovery_scope = (
            req.discovery_scope
            if req.discovery_scope in {"portal_public", "portal_configured", "portal_enabled"}
            else "public"
            if req.public_only
            else req.discovery_scope
        )
        if effective_discovery_scope != "legacy":
            spaces = await self._get_shougang_portal_request_spaces(
                requested_space_ids=req.space_ids,
                space_level=req.space_level,
                discovery_scope=effective_discovery_scope,
            )
        elif is_public_latest_selected:
            spaces = await self._get_shougang_portal_public_search_spaces()
        else:
            spaces = await self._get_shougang_portal_visible_search_spaces(req.space_ids, req.space_level)
        perf = _get_portal_search_perf()
        if perf is not None:
            perf.space_count = len(spaces)
        if not spaces:
            if req.recommendation == "personalized_v1":
                logger.info(
                    "[diag][portal.recommendation] {}",
                    json.dumps(
                        {
                            "empty_reason": "no_visible_space",
                            "result_count": 0,
                            "stage": "resolve_spaces",
                            "tenant_id": int(get_current_tenant_id() or DEFAULT_TENANT_ID),
                            "user_id": int(self.login_user.user_id),
                            "visible_space_count": 0,
                        },
                        sort_keys=True,
                    ),
                )
            return self._build_shougang_portal_search_response([])

        if (
            self._is_shougang_portal_latest_selected_recommendation(req.recommendation)
            and not keyword
            and not self._is_shougang_portal_updated_at_sort(req.sort)
        ):
            _set_portal_search_stage("list_hot_read_files")
            return await self._list_shougang_portal_hot_read_files(
                req=req,
                spaces=spaces,
                trusted_public_scope=is_public_latest_selected,
            )

        _set_portal_search_stage("resolve_tag")
        space_ids = [int(space.id) for space in spaces]
        if req.retrieval_profile == "portal_global_shared" and req.tag:
            tag_file_ids = await self.knowledge_file_repo.find_portal_tag_file_ids(space_ids, req.tag)
        else:
            tag_file_ids = await self._get_shougang_portal_tag_file_ids(space_ids, req.tag)
        if req.tag and not tag_file_ids:
            return self._build_shougang_portal_search_response([])

        semantic_filter_file_ids = tag_file_ids
        if keyword and self._is_shougang_portal_latest_selected_recommendation(req.recommendation):
            hot_read_file_ids = await self._collect_shougang_portal_hot_read_search_file_ids(
                req=req,
                spaces=spaces,
                trusted_public_scope=is_public_latest_selected,
            )
            if not hot_read_file_ids:
                return self._build_shougang_portal_search_response([])
            semantic_filter_file_ids = self._merge_shougang_portal_semantic_filter_file_ids(
                tag_file_ids,
                hot_read_file_ids,
            )
            if semantic_filter_file_ids is not None and not semantic_filter_file_ids:
                return self._build_shougang_portal_search_response([])

        if keyword:
            _set_portal_search_stage("semantic_search")
            return await self._semantic_search_shougang_portal_files(
                req=req,
                spaces=spaces,
                tag_file_ids=semantic_filter_file_ids,
            )

        _set_portal_search_stage("list_files")
        return await self._list_shougang_portal_files_without_keyword(
            req=req,
            spaces=spaces,
            tag_file_ids=tag_file_ids,
            trusted_public_scope=is_public_latest_selected,
        )

    async def _browse_shougang_portal_files_impl(
        self, req: ShougangPortalFileBrowseReq, *, count_only: bool = False
    ) -> dict:
        _set_portal_search_stage("resolve_spaces")
        trusted_public_scope = bool(req.public_only)
        effective_discovery_scope = (
            req.discovery_scope
            if req.discovery_scope in {"portal_public", "portal_configured", "portal_enabled"}
            else "public"
            if req.public_only
            else req.discovery_scope
        )
        if effective_discovery_scope != "legacy":
            spaces = await self._get_shougang_portal_request_spaces(
                requested_space_ids=req.space_ids,
                space_level=req.space_level,
                discovery_scope=effective_discovery_scope,
            )
            trusted_public_scope = effective_discovery_scope == "public"
        elif trusted_public_scope:
            requested_public_space_ids = (
                None if self._is_shougang_portal_latest_selected_recommendation(req.recommendation) else req.space_ids
            )
            spaces = await self._get_shougang_portal_public_search_spaces(requested_public_space_ids)
        else:
            spaces = await self._get_shougang_portal_visible_search_spaces(req.space_ids, req.space_level)
        perf = _get_portal_search_perf()
        if perf is not None:
            perf.space_count = len(spaces)
        if not spaces:
            if req.recommendation == "personalized_v1":
                logger.info(
                    "[diag][portal.recommendation] {}",
                    json.dumps(
                        {
                            "empty_reason": "no_visible_space",
                            "result_count": 0,
                            "stage": "resolve_spaces",
                            "tenant_id": int(get_current_tenant_id() or DEFAULT_TENANT_ID),
                            "user_id": int(self.login_user.user_id),
                            "visible_space_count": 0,
                        },
                        sort_keys=True,
                    ),
                )
            return self._build_shougang_portal_search_response([])

        if req.recommendation == "personalized_v1":
            _set_portal_search_stage("personalized_recommendation")
            return await self._recommend_shougang_portal_files(req=req, spaces=spaces)

        if self._is_shougang_portal_latest_selected_recommendation(
            req.recommendation
        ) and not self._is_shougang_portal_updated_at_sort(req.sort):
            _set_portal_search_stage("list_hot_read_files")
            return await self._list_shougang_portal_hot_read_files(
                req=req,
                spaces=spaces,
                trusted_public_scope=trusted_public_scope,
            )

        _set_portal_search_stage("resolve_tag")
        space_ids = [int(space.id) for space in spaces]
        tag_file_ids = await self._get_shougang_portal_tag_file_ids(space_ids, req.tag)
        if req.tag and not tag_file_ids:
            return self._build_shougang_portal_search_response([])

        if req.filter_tag:
            filter_tag_ids = await self._get_shougang_portal_tag_file_ids(space_ids, req.filter_tag)
            if not filter_tag_ids:
                return self._build_shougang_portal_cursor_response([], False, None, total=0)
            allowed_ids = set(filter_tag_ids)
            tag_file_ids = (
                [file_id for file_id in tag_file_ids if file_id in allowed_ids]
                if tag_file_ids is not None
                else filter_tag_ids
            )

        _set_portal_search_stage("list_files")
        return await self._list_shougang_portal_files_without_keyword(
            req=req,
            spaces=spaces,
            tag_file_ids=tag_file_ids,
            trusted_public_scope=trusted_public_scope,
            **({"count_only": True} if count_only else {}),
        )

    @classmethod
    async def _filter_non_personal_recommendation_spaces(
        cls,
        spaces: list[Knowledge],
    ) -> tuple[list[Knowledge], int, int]:
        space_ids = [int(space.id) for space in spaces if getattr(space, "id", None) is not None]
        scopes = await KnowledgeSpaceScopeDao.aget_map_by_space_ids(space_ids)
        retained: list[Knowledge] = []
        personal_count = 0
        unknown_scope_count = 0
        for space in spaces:
            space_id = int(getattr(space, "id", 0) or 0)
            scope = scopes.get(space_id)
            if scope is None:
                unknown_scope_count += 1
                continue
            if cls._space_level_value(scope.level) == KnowledgeSpaceLevelEnum.PERSONAL.value:
                personal_count += 1
                continue
            retained.append(space)
        return retained, personal_count, unknown_scope_count

    async def _recommend_shougang_portal_files(
        self,
        *,
        req: ShougangPortalFileBrowseReq,
        spaces: list[Knowledge],
    ) -> dict:
        diagnostic_started_at = time.monotonic()
        tenant_id = int(get_current_tenant_id() or DEFAULT_TENANT_ID)
        requested_space_count = len(spaces)
        (
            spaces,
            personal_space_excluded_count,
            space_scope_unknown_count,
        ) = await self._filter_non_personal_recommendation_spaces(spaces)
        if not spaces:
            logger.info(
                "[diag][portal.recommendation] {}",
                json.dumps(
                    {
                        "duration_ms": round(
                            (time.monotonic() - diagnostic_started_at) * 1000,
                            2,
                        ),
                        "empty_reason": (
                            "only_personal_spaces" if personal_space_excluded_count else "space_scope_unknown"
                        ),
                        "personal_space_excluded_count": personal_space_excluded_count,
                        "requested_space_count": requested_space_count,
                        "result_count": 0,
                        "space_scope_unknown_count": space_scope_unknown_count,
                        "stage": "filter_space_scope",
                        "tenant_id": tenant_id,
                        "user_id": int(self.login_user.user_id),
                        "visible_space_count": 0,
                    },
                    sort_keys=True,
                ),
            )
            return self._build_shougang_portal_search_response([])
        space_ids = [int(space.id) for space in spaces]
        visible_space_ids = set(space_ids)
        config = await ShougangPortalConfigService.get_config(tenant_id=tenant_id)
        config_version = int(config.version) if config is not None else 0
        configured_count = int(config.portal.recommendation.home_total_count) if config is not None else 20
        target_count = self._personalized_recommendation_target_count(
            configured_count=configured_count,
            request_limit=req.limit,
        )
        shuffle_gap = float(config.portal.recommendation.stable_shuffle_score_gap) if config is not None else 5.0
        shuffle_days = int(config.portal.recommendation.stable_shuffle_cycle_days) if config is not None else 7
        cache_scope = self._personalized_recommendation_cache_scope(req)
        uses_top_n_cache = cache_scope is not None
        redis_state_available = True
        pool_ready = False
        fallback_used = False
        first_candidate_count = 0
        ordered_candidate_count = 0

        redis_repository = PortalRecommendationRedisRepositoryImpl()
        behavior_version = 0
        pool_version = "projection"
        interest_entries: list[tuple[str, float]] = []
        cached_top_n_ids: list[tuple[int, int]] = []
        cached_top_n_hit = False
        domain_pool_candidates: dict[str, list[PortalRecommendationCandidate]] = {}
        generic_pool_candidates: list[PortalRecommendationCandidate] = []
        active_pool_version: str | None = None
        try:
            behavior_version = await redis_repository.get_behavior_version(tenant_id, self.login_user.user_id)
            pool_state = await redis_repository.get_pool_state(tenant_id)
            pool_ready = bool(
                pool_state.active_pool_version
                and await redis_repository.is_pool_version_ready(
                    tenant_id,
                    pool_state.active_pool_version,
                )
            )
            if not pool_ready:
                await PortalRecommendationPoolRecoveryService.trigger_if_needed(redis_repository, tenant_id)
            if pool_ready:
                active_pool_version = pool_state.active_pool_version
                pool_version = active_pool_version
            cached_payload = (
                await redis_repository.get_top_n(
                    tenant_id,
                    self.login_user.user_id,
                    config_version,
                    pool_version,
                    behavior_version,
                    scope=cache_scope or "base",
                )
                if uses_top_n_cache
                else None
            )
            cached_top_n_hit = cached_payload is not None
            cached_top_n_ids = cached_payload or []
        except Exception:
            logger.warning("portal recommendation Redis state unavailable; using projection cold start")
            redis_state_available = False
            behavior_version = 0
            pool_version = "projection"
            active_pool_version = None
            cached_top_n_ids = []
            cached_top_n_hit = False

        authorization = None
        cache_probe_started_at = time.monotonic()
        if cached_top_n_ids:
            cached_result, authorization = await self._try_personalized_recommendation_cache(
                req=req,
                spaces=spaces,
                cached_ids=cached_top_n_ids,
                config=config,
                redis_repository=redis_repository,
                tenant_id=tenant_id,
                config_version=config_version,
                pool_version=pool_version,
                behavior_version=behavior_version,
                cache_scope=cache_scope or "base",
                request_started_at=diagnostic_started_at,
            )
            if cached_result is not None:
                return cached_result
        cache_probe_ms = (time.monotonic() - cache_probe_started_at) * 1000

        try:
            user_domains = await redis_repository.get_user_domains(tenant_id, self.login_user.user_id)
        except Exception:
            user_domains = None
        if user_domains is None:
            async with get_async_db_session() as session:
                domain_service = DepartmentBusinessDomainService(PortalDepartmentRepositoryImpl(session))
                user_domains = await domain_service.get_user_business_domain_codes(
                    self.login_user.user_id,
                    config.portal.domains if config is not None else [],
                )
            try:
                await redis_repository.set_user_domains(
                    tenant_id,
                    self.login_user.user_id,
                    user_domains,
                )
            except Exception:
                logger.warning("portal recommendation user-domain cache unavailable")
        user_domains = sorted(set(user_domains or []))

        if redis_state_available:
            try:
                interest_entries = await redis_repository.get_interest(tenant_id, self.login_user.user_id)
                if pool_ready and not user_domains:
                    generic_pool_candidates = await redis_repository.get_pool(
                        tenant_id,
                        pool_version,
                        "generic",
                        limit=500,
                    )
                if pool_ready and pool_state.active_pool_version:
                    reserved_keys: set[tuple[int, int]] = set()
                    for member, _score in interest_entries:
                        try:
                            key = tuple(int(value) for value in member.split(":", 1))
                        except (TypeError, ValueError):
                            continue
                        if key[0] in visible_space_ids:
                            reserved_keys.add(key)

                    async def load_domain_page(
                        domain_code: str,
                        offset: int,
                        limit: int,
                    ) -> list[PortalRecommendationCandidate]:
                        return await redis_repository.get_pool(
                            tenant_id,
                            pool_version,
                            f"domain:{domain_code}",
                            limit=limit,
                            offset=offset,
                        )

                    domain_pool_candidates = await PortalRecommendationService.load_unique_domain_pool_candidates(
                        user_domains,
                        load_page=load_domain_page,
                        reserved_keys=reserved_keys,
                        accept_candidate=lambda candidate: candidate.space_id in visible_space_ids,
                    )
            except Exception:
                logger.warning("portal recommendation Redis candidates unavailable; using projection cold start")
                redis_state_available = False
                behavior_version = 0
                pool_version = "projection"
                interest_entries = []
                domain_pool_candidates = {}
                generic_pool_candidates = []
                active_pool_version = None
                cached_top_n_ids = []
                cached_top_n_hit = False

        interest_scores: dict[tuple[int, int], float] = {}
        for member, score in interest_entries:
            try:
                space_id, file_id = (int(value) for value in member.split(":", 1))
            except (TypeError, ValueError):
                continue
            if space_id in visible_space_ids:
                interest_scores[(space_id, file_id)] = max(float(score), 0.0)
        max_interest_score = max(interest_scores.values(), default=0.0)

        pool_signal_map: dict[tuple[int, int], PortalRecommendationCandidate] = {}
        for pool in [*domain_pool_candidates.values(), generic_pool_candidates]:
            for candidate in pool:
                if candidate.space_id not in visible_space_ids:
                    continue
                existing = pool_signal_map.get(candidate.key)
                if existing is None:
                    pool_signal_map[candidate.key] = candidate
                else:
                    pool_signal_map[candidate.key] = PortalRecommendationCandidate(
                        space_id=candidate.space_id,
                        file_id=candidate.file_id,
                        domain_score=max(existing.domain_score, candidate.domain_score),
                        interest_score=max(existing.interest_score, candidate.interest_score),
                        hot_score=max(existing.hot_score, candidate.hot_score),
                        fresh_score=max(existing.fresh_score, candidate.fresh_score),
                    )

        tag_file_ids = await self._get_shougang_portal_tag_file_ids(space_ids, req.tag)
        if req.tag and not tag_file_ids:
            logger.info(
                "[diag][portal.recommendation] {}",
                json.dumps(
                    {
                        "duration_ms": round((time.monotonic() - diagnostic_started_at) * 1000, 2),
                        "empty_reason": "tag_has_no_candidate",
                        "interest_entry_count": len(interest_entries),
                        "result_count": 0,
                        "stage": "candidate_filter",
                        "tenant_id": tenant_id,
                        "user_domain_count": len(user_domains),
                        "user_id": int(self.login_user.user_id),
                        "visible_space_count": len(visible_space_ids),
                    },
                    sort_keys=True,
                ),
            )
            return self._build_shougang_portal_search_response([])
        allowed_tag_file_ids = set(tag_file_ids or []) if req.tag else None

        async with get_async_db_session() as session:
            projection_repository = PortalRecommendationRepositoryImpl(session)
            domain_records_by_code: dict[str, list] = {code: [] for code in user_domains}
            reserved_count = len(set(pool_signal_map) | set(interest_scores))
            cold_domain_codes = [
                domain_code for domain_code in user_domains if not domain_pool_candidates.get(domain_code)
            ]
            domain_record_budget = max(
                PortalRecommendationService.MAX_LIGHTWEIGHT_CANDIDATES - reserved_count,
                0,
            )
            if cold_domain_codes and domain_record_budget:
                cold_record_map: dict[tuple[int, int], object] = {}

                async def load_cold_domain_page(
                    domain_code: str,
                    offset: int,
                    limit: int,
                ) -> list[PortalRecommendationCandidate]:
                    records = await projection_repository.list_recommendable_by_domains(
                        [domain_code],
                        limit=limit,
                        offset=offset,
                        space_ids=space_ids,
                    )
                    candidates = []
                    for record in records:
                        key = (record.space_id, record.file_id)
                        cold_record_map[key] = record
                        candidates.append(
                            PortalRecommendationCandidate(
                                space_id=record.space_id,
                                file_id=record.file_id,
                            )
                        )
                    return candidates

                cold_domain_candidates = await PortalRecommendationService.load_unique_domain_pool_candidates(
                    cold_domain_codes,
                    load_page=load_cold_domain_page,
                    reserved_keys=set(pool_signal_map) | set(interest_scores),
                    accept_candidate=lambda candidate: (
                        allowed_tag_file_ids is None or candidate.file_id in allowed_tag_file_ids
                    ),
                )
                for domain_code, candidates in cold_domain_candidates.items():
                    domain_records_by_code[domain_code] = [cold_record_map[candidate.key] for candidate in candidates]
            generic_records = []
            if not user_domains:
                generic_records = await projection_repository.list_latest_recommendable(
                    space_ids=space_ids,
                    limit=500,
                )

            pooled_ids = [candidate.file_id for candidate in pool_signal_map.values()]
            interest_ids = [file_id for _space_id, file_id in interest_scores]
            cached_ids = [file_id for _space_id, file_id in cached_top_n_ids]
            extra_records = await projection_repository.find_by_file_ids(
                list(dict.fromkeys([*pooled_ids, *interest_ids, *cached_ids]))
            )

        record_map = {
            (record.space_id, record.file_id): record
            for record in [
                *extra_records,
                *generic_records,
                *(record for records in domain_records_by_code.values() for record in records),
            ]
            if record.space_id in visible_space_ids
            and record.recommendable
            and (allowed_tag_file_ids is None or record.file_id in allowed_tag_file_ids)
        }
        now = datetime.now(timezone.utc)

        def candidate_for(key: tuple[int, int]) -> PortalRecommendationCandidate | None:
            record = record_map.get(key)
            if record is None:
                return None
            pool_signal = pool_signal_map.get(key)
            source_update_time = record.source_update_time
            if source_update_time.tzinfo is None:
                source_update_time = source_update_time.replace(tzinfo=timezone.utc)
            content_age_days = max((now - source_update_time).total_seconds(), 0) / 86400
            fresh_score = 100 * (2 ** (-content_age_days / 45))
            interest_score = 100 * interest_scores.get(key, 0.0) / max_interest_score if max_interest_score > 0 else 0.0
            return PortalRecommendationCandidate(
                space_id=record.space_id,
                file_id=record.file_id,
                domain_score=100.0 if record.business_domain_code in user_domains else 0.0,
                interest_score=interest_score,
                hot_score=pool_signal.hot_score if pool_signal else 0.0,
                fresh_score=max(fresh_score, pool_signal.fresh_score if pool_signal else 0.0),
                # Production public fast-path eligibility is established from
                # request-time file and binding facts inside the batch checker.
                # A projection snapshot must never authorize a file by itself.
                is_public=False,
                normal_acl=False,
                eligible=bool(record.recommendable),
            )

        domain_sources: dict[str, list[PortalRecommendationCandidate]] = {}
        for domain_code in user_domains:
            pool = domain_pool_candidates.get(domain_code) or []
            if pool:
                candidates = [candidate_for(item.key) for item in pool]
            else:
                candidates = [
                    candidate_for((record.space_id, record.file_id))
                    for record in domain_records_by_code.get(domain_code, [])
                ]
            domain_sources[domain_code] = [candidate for candidate in candidates if candidate is not None]
        domain_candidates = PortalRecommendationPoolService.round_robin_limit(domain_sources, limit=10_000)
        interest_candidates = [candidate_for(key) for key in interest_scores]
        interest_candidates = [candidate for candidate in interest_candidates if candidate is not None]
        generic_candidates = PortalRecommendationService.merge_ordered_candidates(
            [candidate for item in generic_pool_candidates if (candidate := candidate_for(item.key)) is not None],
            [
                candidate
                for record in generic_records
                if (candidate := candidate_for((record.space_id, record.file_id))) is not None
            ],
            limit=PortalRecommendationService.MAX_LIGHTWEIGHT_CANDIDATES,
        )

        def merge_sources(*sources: list[PortalRecommendationCandidate]) -> list[PortalRecommendationCandidate]:
            merged: dict[tuple[int, int], PortalRecommendationCandidate] = {}
            for source in sources:
                for candidate in source:
                    existing = merged.get(candidate.key)
                    if existing is None:
                        merged[candidate.key] = candidate
                        continue
                    merged[candidate.key] = PortalRecommendationCandidate(
                        space_id=candidate.space_id,
                        file_id=candidate.file_id,
                        domain_score=max(existing.domain_score, candidate.domain_score),
                        interest_score=max(existing.interest_score, candidate.interest_score),
                        hot_score=max(existing.hot_score, candidate.hot_score),
                        fresh_score=max(existing.fresh_score, candidate.fresh_score),
                        is_public=existing.is_public or candidate.is_public,
                        normal_acl=existing.normal_acl and candidate.normal_acl,
                        eligible=existing.eligible and candidate.eligible,
                    )
            return list(merged.values())

        first_candidates = (
            merge_sources(domain_candidates, interest_candidates)
            if user_domains
            else merge_sources(interest_candidates, generic_candidates)
        )
        first_candidate_count = len(first_candidates)
        try:
            read_at_by_key = await redis_repository.list_recent_reads(
                tenant_id,
                self.login_user.user_id,
                now=now,
            )
        except Exception:
            read_at_by_key = {}

        scoring_config = PortalRecommendationScoringConfig(
            stable_shuffle_score_gap=shuffle_gap,
            stable_shuffle_cycle_days=shuffle_days,
        )
        recommendation_service = PortalRecommendationService()
        authorization = authorization or await self._build_personalized_recommendation_authorizer(
            req=req, spaces=spaces
        )
        authorization_state = authorization["state"]
        paused_at = authorization.pop("paused_at", None)
        if paused_at is not None and authorization_state.started_at is not None:
            # 原路径在候选准备结束后才开始授权计时。回源准备不占用原授权预算。
            authorization_state.started_at += time.monotonic() - paused_at
        build_permission_context = authorization["build"]
        check_permission_batch = authorization["check"]

        def score(candidates: list[PortalRecommendationCandidate]) -> list[PortalRecommendationCandidate]:
            candidates = candidates[: PortalRecommendationService.MAX_LIGHTWEIGHT_CANDIDATES]
            has_domain_signal, has_interest_signal = recommendation_service.active_signal_flags(candidates)
            return recommendation_service.score_candidates(
                candidates,
                tenant_id=tenant_id,
                user_id=self.login_user.user_id,
                has_domain_signal=has_domain_signal,
                has_interest_signal=has_interest_signal,
                read_at_by_key=read_at_by_key,
                config=scoring_config,
                now=now,
                config_version=config_version,
            )

        cached_candidates = [candidate_for(key) for key in cached_top_n_ids]
        cached_candidates = [candidate for candidate in cached_candidates if candidate is not None]
        selected = []
        cache_stable = False
        if cached_candidates:
            selected = await recommendation_service.select_authorized_top_n(
                cached_candidates,
                top_n=len(cached_top_n_ids),
                build_permission_context=build_permission_context,
                check_permission_batch=check_permission_batch,
                state=authorization_state,
            )
            cache_stable = self._personalized_recommendation_cached_selection_is_stable(
                cached_top_n_hit=cached_top_n_hit,
                cached_top_n_ids=cached_top_n_ids,
                cached_candidates=cached_candidates,
                selected=selected,
            )
        if not cache_stable and len(selected) < target_count:
            selected = []
            ordered = score(first_candidates)
            ordered_candidate_count = len(ordered)
            selected = await recommendation_service.select_authorized_top_n(
                ordered,
                top_n=target_count,
                build_permission_context=build_permission_context,
                check_permission_batch=check_permission_batch,
                state=authorization_state,
            )
        if not cache_stable and len(selected) < target_count and user_domains:
            fallback_used = True
            if not generic_candidates:
                lazy_generic_pool: list[PortalRecommendationCandidate] = []
                if active_pool_version:
                    try:
                        lazy_generic_pool = await redis_repository.get_pool(
                            tenant_id,
                            active_pool_version,
                            "generic",
                            limit=500,
                        )
                    except Exception:
                        lazy_generic_pool = []
                async with get_async_db_session() as session:
                    projection_repository = PortalRecommendationRepositoryImpl(session)
                    lazy_generic_records = []
                    if lazy_generic_pool:
                        lazy_generic_records = await projection_repository.find_by_file_ids(
                            [candidate.file_id for candidate in lazy_generic_pool]
                        )
                    projection_fallback_records = await projection_repository.list_latest_recommendable(
                        space_ids=space_ids,
                        limit=500,
                    )
                for record in lazy_generic_records:
                    if (
                        record.space_id in visible_space_ids
                        and record.recommendable
                        and (allowed_tag_file_ids is None or record.file_id in allowed_tag_file_ids)
                    ):
                        record_map[(record.space_id, record.file_id)] = record
                for candidate in lazy_generic_pool:
                    if candidate.space_id in visible_space_ids:
                        pool_signal_map[candidate.key] = candidate
                for record in projection_fallback_records:
                    if (
                        record.space_id in visible_space_ids
                        and record.recommendable
                        and (allowed_tag_file_ids is None or record.file_id in allowed_tag_file_ids)
                    ):
                        record_map[(record.space_id, record.file_id)] = record
                generic_candidates = PortalRecommendationService.merge_ordered_candidates(
                    [candidate for item in lazy_generic_pool if (candidate := candidate_for(item.key)) is not None],
                    [
                        candidate
                        for record in projection_fallback_records
                        if (candidate := candidate_for((record.space_id, record.file_id))) is not None
                    ],
                    limit=PortalRecommendationService.MAX_LIGHTWEIGHT_CANDIDATES,
                )
            ordered = score(merge_sources(first_candidates, generic_candidates))
            ordered_candidate_count = len(ordered)
            selected = await recommendation_service.select_authorized_top_n(
                ordered,
                top_n=target_count,
                build_permission_context=build_permission_context,
                check_permission_batch=check_permission_batch,
                state=authorization_state,
            )

        items, ordered_files, display_count = await self._render_personalized_recommendation(
            req=req,
            spaces=spaces,
            selected=selected,
            config=config,
        )
        cache_write_allowed = (
            uses_top_n_cache
            and len(items) == display_count
            and self._personalized_recommendation_cache_write_allowed(
                selected_count=len(selected),
                result_count=len(ordered_files),
                authorization_state=authorization_state,
            )
        )
        if cache_write_allowed:
            try:
                await redis_repository.set_top_n(
                    tenant_id,
                    self.login_user.user_id,
                    config_version,
                    pool_version,
                    behavior_version,
                    [(candidate.space_id, candidate.file_id) for candidate in selected],
                    scope=cache_scope or "base",
                )
            except Exception:
                logger.warning("portal recommendation Top-N cache unavailable")
        empty_reason = ""
        if not items:
            if authorization_state.unavailable_reason:
                empty_reason = authorization_state.unavailable_reason
            elif authorization_state.time_budget_reached:
                empty_reason = "permission_time_budget_reached"
            elif authorization_state.check_limit_reached:
                empty_reason = "permission_check_limit_reached"
            elif ordered_candidate_count == 0 and not cached_candidates:
                empty_reason = (
                    "generic_pool_empty" if not user_domains and not interest_candidates else "no_eligible_candidate"
                )
            elif authorization_state.error_count > 0 and authorization_state.allowed_count == 0:
                empty_reason = "permission_check_failed_closed"
            elif authorization_state.denied_count > 0 and authorization_state.allowed_count == 0:
                empty_reason = "all_candidates_permission_denied"
            elif selected and not ordered_files:
                empty_reason = "selected_files_no_longer_available"
            elif ordered_files:
                empty_reason = "result_mapping_filtered"
            else:
                empty_reason = "no_authorized_result"
        logger.info(
            "[diag][portal.recommendation] {}",
            json.dumps(
                {
                    "authorization_allowed_count": authorization_state.allowed_count,
                    "authorization_check_count": authorization_state.checks,
                    "authorization_denied_count": authorization_state.denied_count,
                    "authorization_error_count": authorization_state.error_count,
                    "authorization_fast_allowed_count": authorization_state.fast_allowed_count,
                    "authorization_ineligible_count": authorization_state.ineligible_count,
                    "cache_candidate_count": len(cached_candidates),
                    "cache_hit": cached_top_n_hit,
                    "cache_fast_path": False,
                    "cache_probe_ms": round(cache_probe_ms, 2),
                    "response_scene": req.response_scene,
                    "cache_stable": cache_stable,
                    "cache_write_allowed": cache_write_allowed,
                    "candidate_count": ordered_candidate_count,
                    "domain_candidate_count": len(domain_candidates),
                    "duration_ms": round((time.monotonic() - diagnostic_started_at) * 1000, 2),
                    "empty_reason": empty_reason,
                    "fallback_used": fallback_used,
                    "first_candidate_count": first_candidate_count,
                    "generic_candidate_count": len(generic_candidates),
                    "interest_candidate_count": len(interest_candidates),
                    "interest_entry_count": len(interest_entries),
                    "permission_check_limit_reached": authorization_state.check_limit_reached,
                    "permission_time_budget_reached": authorization_state.time_budget_reached,
                    "pool_ready": pool_ready,
                    "pool_source": "redis" if active_pool_version else "projection",
                    "portal_enabled_fast_allowed_count": authorization["metrics"]["portal_enabled_fast_allowed_count"],
                    "portal_enabled_space_count": len(authorization["metrics"]["portal_enabled_space_ids"]),
                    "personal_space_excluded_count": personal_space_excluded_count,
                    "redis_state_available": redis_state_available,
                    "requested_space_count": requested_space_count,
                    "result_count": len(items),
                    "selected_count": len(selected),
                    "stage": "complete",
                    "space_scope_unknown_count": space_scope_unknown_count,
                    "target_count": target_count,
                    "tenant_id": tenant_id,
                    "user_domain_count": len(user_domains),
                    "user_id": int(self.login_user.user_id),
                    "visible_space_count": len(visible_space_ids),
                },
                sort_keys=True,
            ),
        )
        return self._build_shougang_portal_search_response(items, limit=target_count)

    async def _build_personalized_recommendation_authorizer(
        self, *, req: ShougangPortalFileBrowseReq, spaces: list[Knowledge]
    ) -> dict[str, Any]:
        """缓存与回源使用同一套当前文件和权限事实校验。"""
        space_ids = [int(space.id) for space in spaces]
        visible_space_ids = set(space_ids)
        public_space_ids = await self._get_shougang_portal_public_space_ids(space_ids, spaces=spaces)
        try:
            portal_enabled_discovery = await self.resolve_portal_discovery(
                scope="portal_enabled",
                persist_result=False,
            )
            portal_enabled_space_ids = set(portal_enabled_discovery.discoverable_space_ids) & visible_space_ids
        except Exception as exc:
            logger.warning(
                "portal recommendation discovery fast-path unavailable; using normal permission checks: error={}",
                type(exc).__name__,
            )
            portal_enabled_space_ids = set()
        permission_contexts: dict[int, dict] = {}
        public_permissions_by_space: dict[int, set[str]] = {}
        non_primary_file_ids_by_space: dict[int, set[int]] = {}
        metrics = {"portal_enabled_space_ids": portal_enabled_space_ids, "portal_enabled_fast_allowed_count": 0}

        async def build_permission_context() -> dict:
            # The binding snapshot is loaded lazily only if a candidate outside
            # portal_enabled still needs the normal file permission path.
            return {"by_space": permission_contexts, "live_bindings": None}

        async def check_permission_batch(
            _request_context: dict,
            candidates: list[PortalRecommendationCandidate],
        ) -> dict[tuple[int, int], bool | Exception]:
            file_ids = [candidate.file_id for candidate in candidates]
            files = await KnowledgeFileDao.aget_file_by_space_filters(
                knowledge_ids=space_ids,
                status=[KnowledgeFileStatus.SUCCESS.value],
                file_ids=file_ids,
                file_ext=req.file_ext,
                file_subcategory_code=req.file_subcategory_code,
            )
            files = self._filter_shougang_portal_files_by_document_type(files, req.document_type)
            files = self._filter_shougang_portal_files_by_subcategory_code(files, req.file_subcategory_code)
            files = self._filter_shougang_portal_files_by_business_domain_code(files, req.business_domain_code)
            file_map = {(int(file.knowledge_id), int(file.id)): file for file in files}
            result: dict[tuple[int, int], bool | Exception] = {}
            for candidate in candidates:
                item = file_map.get(candidate.key)
                if item is None:
                    result[candidate.key] = False
                    continue
                try:
                    if self.version_repo is not None:
                        non_primary = non_primary_file_ids_by_space.get(candidate.space_id)
                        if non_primary is None:
                            non_primary = set(
                                await self.version_repo.find_non_primary_file_ids_by_knowledge_ids([candidate.space_id])
                            )
                            non_primary_file_ids_by_space[candidate.space_id] = non_primary
                        if candidate.file_id in non_primary:
                            result[candidate.key] = False
                            continue
                    if self._try_fast_allow_portal_enabled_recommendation(
                        item,
                        space_id=candidate.space_id,
                        portal_enabled_space_ids=portal_enabled_space_ids,
                    ):
                        result[candidate.key] = True
                        metrics["portal_enabled_fast_allowed_count"] += 1
                        authorization_state.fast_allowed_count += 1
                        continue
                    if _request_context["live_bindings"] is None:
                        try:
                            _request_context[
                                "live_bindings"
                            ] = await PortalRecommendationProjectionService.load_bindings_strict()
                        except Exception as exc:
                            raise PortalRecommendationPermissionContextUnavailable(
                                "failed to load current permission bindings"
                            ) from exc
                    result[candidate.key] = await self._check_portal_recommendation_item_permission(
                        item,
                        space_id=candidate.space_id,
                        public_space_ids=public_space_ids,
                        live_bindings=_request_context["live_bindings"],
                        permission_contexts=permission_contexts,
                        public_permissions_by_space=public_permissions_by_space,
                    )
                except PortalRecommendationPermissionContextUnavailable:
                    raise
                except Exception as exc:
                    result[candidate.key] = exc
            return result

        authorization_state = PortalRecommendationAuthorizationState()

        return {
            "state": authorization_state,
            "build": build_permission_context,
            "check": check_permission_batch,
            "metrics": metrics,
        }

    async def _render_personalized_recommendation(
        self,
        *,
        req: ShougangPortalFileBrowseReq,
        spaces: list[Knowledge],
        selected: list[PortalRecommendationCandidate],
        config: Any,
    ) -> tuple[list[ShougangPortalFileItemResp], list[KnowledgeFile], int]:
        if not selected:
            return [], [], 0
        files = await KnowledgeFileDao.aget_file_by_space_filters(
            knowledge_ids=[int(space.id) for space in spaces],
            status=[KnowledgeFileStatus.SUCCESS.value],
            file_ids=[candidate.file_id for candidate in selected],
            file_ext=req.file_ext,
            file_subcategory_code=req.file_subcategory_code,
        )
        files = self._filter_shougang_portal_files_by_document_type(files, req.document_type)
        files = self._filter_shougang_portal_files_by_subcategory_code(files, req.file_subcategory_code)
        files = self._filter_shougang_portal_files_by_business_domain_code(files, req.business_domain_code)
        file_map = {
            (int(file.knowledge_id), int(file.id)): file for file in files if file.file_type == FileType.FILE.value
        }
        ordered_files = [file_map[candidate.key] for candidate in selected if candidate.key in file_map]
        home = req.response_scene == "home"
        display_files = ordered_files
        if home:
            display_limit = int(config.portal.display.home.section_page_size) if config is not None else 6
            display_files = ordered_files[:display_limit]
        items = await self._map_shougang_portal_files_to_items(
            files=display_files,
            spaces=spaces,
            file_ext=req.file_ext,
            document_type=req.document_type,
            file_subcategory_code=req.file_subcategory_code,
            include_source_paths=not home,
            **({"home_preview": True} if home else {}),
        )
        return items, ordered_files, len(display_files)

    async def _try_personalized_recommendation_cache(
        self,
        *,
        req: ShougangPortalFileBrowseReq,
        spaces: list[Knowledge],
        cached_ids: list[tuple[int, int]],
        config: Any,
        redis_repository: Any,
        tenant_id: int,
        config_version: int,
        pool_version: str,
        behavior_version: int,
        cache_scope: str,
        request_started_at: float,
    ) -> tuple[dict | None, dict | None]:
        started_at = time.monotonic()
        async with get_async_db_session() as session:
            records = await PortalRecommendationRepositoryImpl(session).find_by_file_ids(
                [file_id for _space_id, file_id in cached_ids],
            )
        visible_ids = {int(space.id) for space in spaces}
        record_map = {
            (record.space_id, record.file_id): record
            for record in records
            if record.space_id in visible_ids and record.recommendable
        }
        candidates = [
            PortalRecommendationCandidate(
                space_id=space_id, file_id=file_id, is_public=False, normal_acl=False, eligible=True
            )
            for space_id, file_id in cached_ids
            if (space_id, file_id) in record_map
        ]
        if len(candidates) != len(cached_ids):
            return None, None
        authorization = await self._build_personalized_recommendation_authorizer(req=req, spaces=spaces)
        state = authorization["state"]
        selected = await PortalRecommendationService().select_authorized_top_n(
            candidates,
            top_n=len(cached_ids),
            state=state,
            build_permission_context=authorization["build"],
            check_permission_batch=authorization["check"],
        )
        authorization["paused_at"] = time.monotonic()
        if not self._personalized_recommendation_cached_selection_is_stable(
            cached_top_n_hit=True,
            cached_top_n_ids=cached_ids,
            cached_candidates=candidates,
            selected=selected,
        ):
            return None, authorization
        items, current_files, display_count = await self._render_personalized_recommendation(
            req=req,
            spaces=spaces,
            selected=selected,
            config=config,
        )
        if len(current_files) != len(selected) or len(items) != display_count:
            return None, authorization
        writable = self._personalized_recommendation_cache_write_allowed(
            selected_count=len(selected),
            result_count=len(current_files),
            authorization_state=state,
        )
        if writable:
            try:
                await redis_repository.set_top_n(
                    tenant_id,
                    self.login_user.user_id,
                    config_version,
                    pool_version,
                    behavior_version,
                    [(candidate.space_id, candidate.file_id) for candidate in selected],
                    scope=cache_scope,
                )
            except Exception:
                logger.warning("portal recommendation Top-N cache unavailable")
        logger.info(
            "[diag][portal.recommendation] {}",
            json.dumps(
                {
                    "stage": "complete",
                    "cache_hit": True,
                    "cache_stable": True,
                    "cache_fast_path": True,
                    "cache_write_allowed": writable,
                    "selected_count": len(selected),
                    "result_count": len(items),
                    "response_scene": req.response_scene,
                    "authorization_check_count": state.checks,
                    "authorization_error_count": state.error_count,
                    "tenant_id": tenant_id,
                    "fallback_used": False,
                    "empty_reason": "",
                    "cache_candidate_count": len(candidates),
                    "user_id": int(self.login_user.user_id),
                    "cache_probe_ms": round((time.monotonic() - started_at) * 1000, 2),
                    "duration_ms": round((time.monotonic() - request_started_at) * 1000, 2),
                },
                sort_keys=True,
            ),
        )
        target_count = int(config.portal.recommendation.home_total_count) if config is not None else 20
        return self._build_shougang_portal_search_response(items, limit=min(max(target_count, 1), 50)), authorization

    @staticmethod
    def _personalized_recommendation_cached_selection_is_stable(
        *,
        cached_top_n_hit: bool,
        cached_top_n_ids: list[tuple[int, int]],
        cached_candidates: list[PortalRecommendationCandidate],
        selected: list[PortalRecommendationCandidate],
    ) -> bool:
        # An empty cached payload can be produced by a transient permission failure.
        # Recompute instead of treating it as a stable empty recommendation.
        return bool(
            cached_top_n_hit and cached_top_n_ids and len(selected) == len(cached_top_n_ids) == len(cached_candidates)
        )

    @staticmethod
    def _personalized_recommendation_cache_write_allowed(
        *,
        selected_count: int,
        result_count: int,
        authorization_state: PortalRecommendationAuthorizationState,
    ) -> bool:
        # Do not replace a usable Top-N with a transient or partially authorized result.
        return bool(
            selected_count > 0
            and result_count == selected_count
            and not authorization_state.unavailable
            and not authorization_state.time_budget_reached
            and not authorization_state.check_limit_reached
            and authorization_state.error_count == 0
        )

    @staticmethod
    def _personalized_recommendation_target_count(
        *,
        configured_count: int,
        request_limit: int | None,
    ) -> int:
        del request_limit
        return min(max(int(configured_count or 20), 1), 50)

    @staticmethod
    def _personalized_recommendation_uses_base_cache(req: ShougangPortalFileBrowseReq) -> bool:
        return not any(
            (
                req.tag,
                req.space_ids,
                req.space_level,
                req.file_ext,
                req.document_type,
                req.file_subcategory_code,
                req.business_domain_code,
            )
        )

    @staticmethod
    def _personalized_recommendation_cache_scope(
        req: ShougangPortalFileBrowseReq,
    ) -> str | None:
        if any(
            (
                req.tag,
                req.file_ext,
                req.document_type,
                req.file_subcategory_code,
                req.business_domain_code,
            )
        ):
            return None
        space_level = req.space_level.value if req.space_level is not None else None
        space_ids = sorted({int(value) for value in req.space_ids})
        if not space_ids and space_level is None:
            return "base"
        canonical = json.dumps(
            {"space_ids": space_ids, "space_level": space_level},
            sort_keys=True,
            separators=(",", ":"),
        )
        return f"spaces-{hashlib.sha256(canonical.encode()).hexdigest()[:16]}"

    @staticmethod
    def _can_fast_allow_public_recommendation(
        file: KnowledgeFile,
        *,
        public_space_ids: set[int],
        live_bindings: list[dict],
    ) -> bool:
        """Use public fast path only when current facts prove normal inherited ACL."""
        return int(file.knowledge_id) in public_space_ids and not PortalRecommendationProjectionService.has_custom_acl(
            file, live_bindings
        )

    @staticmethod
    def _can_fast_allow_portal_enabled_recommendation(
        file: KnowledgeFile,
        *,
        space_id: int,
        portal_enabled_space_ids: set[int],
    ) -> bool:
        """Allow recommendation display only when the live file still belongs to an enabled source space."""
        return int(space_id) in portal_enabled_space_ids and int(file.knowledge_id) == int(space_id)

    def _try_fast_allow_portal_enabled_recommendation(
        self,
        file: KnowledgeFile,
        *,
        space_id: int,
        portal_enabled_space_ids: set[int],
    ) -> bool:
        if not self._can_fast_allow_portal_enabled_recommendation(
            file,
            space_id=space_id,
            portal_enabled_space_ids=portal_enabled_space_ids,
        ):
            return False

        file_id = int(file.id)
        # Cache a display-only capability snapshot so response enrichment does
        # not expand the file ACL again. Preview and download routes still run
        # their own live authorization and approval checks.
        self._entry_permission_ids_by_file[file_id] = set(_PORTAL_RECOMMENDATION_DISPLAY_PERMISSION_IDS)
        self._portal_file_download_map[file_id] = False
        return True

    async def _check_portal_recommendation_item_permission(
        self,
        file: KnowledgeFile,
        *,
        space_id: int,
        public_space_ids: set[int],
        live_bindings: list[dict],
        permission_contexts: dict[int, dict],
        public_permissions_by_space: dict[int, set[str]],
    ) -> bool:
        """Authorize one recommendation and retain its real download capability."""
        if self._can_fast_allow_public_recommendation(
            file,
            public_space_ids=public_space_ids,
            live_bindings=live_bindings,
        ):
            public_permissions = public_permissions_by_space.get(space_id)
            if public_permissions is None:
                public_permissions = await self._public_space_viewer_permission_ids([("knowledge_space", space_id)])
                public_permissions_by_space[space_id] = public_permissions
            # The visible-space list is request-cached briefly. Re-check the
            # current public relation before using the fast path so a
            # public-to-private transition cannot authorize from stale scope.
            if "view_file" in public_permissions:
                self._portal_file_download_map[int(file.id)] = "download_file" in public_permissions
                return True

        context = permission_contexts.get(space_id)
        if context is None:
            try:
                context = await self._build_child_permission_context(space_id)
            except Exception as exc:
                raise PortalRecommendationPermissionContextUnavailable(
                    "failed to build request permission context"
                ) from exc
            permission_contexts[space_id] = context
        permission_ids = await self._get_child_item_effective_permission_ids(
            file,
            space_id=space_id,
            context=context,
        )
        self._portal_file_download_map[int(file.id)] = "download_file" in permission_ids
        return "view_file" in permission_ids

    @staticmethod
    def _enqueue_recommendation_file_refresh(file_id: int) -> None:
        try:
            from bisheng.worker.knowledge.portal_recommendation import (
                enqueue_portal_recommendation_projection_refresh,
            )

            enqueue_portal_recommendation_projection_refresh(file_id=int(file_id))
        except Exception:
            logger.exception("failed to enqueue recommendation file projection refresh id={}", file_id)

    @staticmethod
    def _enqueue_recommendation_files_refresh(file_ids: list[int]) -> None:
        try:
            from bisheng.worker.knowledge.portal_recommendation import (
                enqueue_portal_recommendation_projection_refresh_batch,
            )

            enqueue_portal_recommendation_projection_refresh_batch(
                file_ids=file_ids,
                deleted=False,
            )
        except Exception:
            logger.exception("failed to enqueue recommendation projection refreshes count={}", len(file_ids))

    @staticmethod
    def _enqueue_recommendation_deleted_files(file_ids: list[int]) -> None:
        try:
            from bisheng.worker.knowledge.portal_recommendation import (
                enqueue_portal_recommendation_projection_refresh_batch,
            )

            enqueue_portal_recommendation_projection_refresh_batch(
                file_ids=file_ids,
                deleted=True,
            )
        except Exception:
            logger.exception("failed to enqueue recommendation projection deletes count={}", len(file_ids))

    @staticmethod
    def _enqueue_recommendation_resource_refresh(resource_type: str, resource_id: int) -> None:
        try:
            from bisheng.worker.knowledge.portal_recommendation import (
                enqueue_portal_recommendation_resource_refresh,
            )

            enqueue_portal_recommendation_resource_refresh(
                resource_type=resource_type,
                resource_id=int(resource_id),
            )
        except Exception:
            logger.exception(
                "failed to enqueue recommendation resource projection refresh type={} id={}",
                resource_type,
                resource_id,
            )

    async def _list_shougang_portal_hot_read_files(
        self,
        *,
        req: ShougangPortalFileBrowseReq,
        spaces: list[Knowledge],
        trusted_public_scope: bool = False,
    ) -> dict:
        from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor

        space_ids = [int(space.id) for space in spaces]
        limit = min(max(int(req.limit or 20), 1), 100)
        cursor_context = self._shougang_portal_hot_read_cursor_context(req, space_ids)
        try:
            batch_cursor = decode_cursor(
                req.cursor,
                expected_key_len=1,
                expected_context=cursor_context,
            )
        except CursorDecodeError as exc:
            raise KnowledgeInvalidCursorError(exception=exc)

        start_offset = int(batch_cursor[0]) if batch_cursor else 0
        page_items, has_more, next_offset = await self._collect_shougang_portal_hot_read_file_items(
            spaces=spaces,
            limit=limit,
            start_offset=start_offset,
            file_ext=req.file_ext,
            document_type=req.document_type,
            business_domain_code=req.business_domain_code,
            file_subcategory_code=req.file_subcategory_code,
            include_source_paths=True,
            detect_has_more=True,
            trusted_public_scope=trusted_public_scope,
        )
        next_cursor = (
            encode_cursor((next_offset,), context=cursor_context) if has_more and next_offset is not None else None
        )
        return self._build_shougang_portal_cursor_response(page_items, has_more, next_cursor)

    async def _collect_shougang_portal_hot_read_search_file_ids(
        self,
        *,
        req: ShougangPortalFileBrowseReq,
        spaces: list[Knowledge],
        trusted_public_scope: bool = False,
        max_file_ids: int = PORTAL_HOT_READ_SEARCH_FILE_ID_LIMIT,
    ) -> list[int]:
        """Collect visible hot-read file IDs for latest_selected keyword search."""
        space_ids = [int(space.id) for space in spaces]
        if not space_ids:
            return []

        safe_limit = max(int(max_file_ids or 0), 1)
        collected: list[int] = []
        seen: set[int] = set()
        current_offset = 0
        scan_limit = PORTAL_HOT_READ_CURSOR_SCAN_BATCH_SIZE

        while len(collected) < safe_limit:
            buckets = await PortalTelemetryEventService.list_document_read_counts_by_space_ids(
                space_ids,
                offset=current_offset,
                limit=scan_limit,
            )
            if not buckets:
                break

            bucket_file_ids = [int(bucket["file_id"]) for bucket in buckets if int(bucket.get("file_id") or 0) > 0]
            if bucket_file_ids:
                raw_files = await KnowledgeFileDao.aget_file_by_space_filters(
                    knowledge_ids=space_ids,
                    status=[KnowledgeFileStatus.SUCCESS.value],
                    file_ids=bucket_file_ids,
                    file_ext=req.file_ext,
                    file_subcategory_code=req.file_subcategory_code,
                )
                files = self._filter_shougang_portal_files_by_document_type(raw_files, req.document_type)
                files = self._filter_shougang_portal_files_by_subcategory_code(files, req.file_subcategory_code)
                files = self._filter_shougang_portal_files_by_business_domain_code(files, req.business_domain_code)
                if files:
                    visible_files = (
                        self._accept_shougang_portal_public_files(files)
                        if trusted_public_scope
                        else await self._filter_shougang_portal_visible_files(files, spaces=spaces)
                    )
                    visible_ids = {int(file.id) for file in visible_files if int(file.id or 0) > 0}
                    for file_id in bucket_file_ids:
                        if file_id not in visible_ids or file_id in seen:
                            continue
                        seen.add(file_id)
                        collected.append(file_id)
                        if len(collected) >= safe_limit:
                            return collected

            current_offset += len(buckets)
            if len(buckets) < scan_limit:
                break

        return collected

    @staticmethod
    def _merge_shougang_portal_semantic_filter_file_ids(
        *filters: list[int] | None,
    ) -> list[int] | None:
        active = [
            list(dict.fromkeys(int(file_id) for file_id in items if int(file_id) > 0)) for items in filters if items
        ]
        if not active:
            return None
        merged = set(active[0])
        for items in active[1:]:
            merged &= set(items)
            if not merged:
                return []
        return list(merged)

    async def _get_shougang_portal_hot_read_file_items(
        self,
        *,
        spaces: list[Knowledge],
        limit: int,
    ) -> list[ShougangPortalFileItemResp]:
        items, _, _ = await self._collect_shougang_portal_hot_read_file_items(
            spaces=spaces,
            limit=limit,
            start_offset=0,
            file_ext=None,
            document_type=None,
            business_domain_code=None,
            file_subcategory_code=None,
            include_source_paths=False,
            detect_has_more=False,
        )
        return items

    async def _collect_shougang_portal_hot_read_file_items(
        self,
        *,
        spaces: list[Knowledge],
        limit: int,
        start_offset: int,
        file_ext: str | None,
        document_type: str | None,
        business_domain_code: str | None,
        file_subcategory_code: str | None,
        include_source_paths: bool,
        detect_has_more: bool,
        trusted_public_scope: bool = False,
    ) -> tuple[list[ShougangPortalFileItemResp], bool, int | None]:
        space_ids = [int(space.id) for space in spaces]
        safe_limit = min(max(int(limit or 20), 1), 100)
        target_count = safe_limit + 1 if detect_has_more else safe_limit
        current_offset = max(int(start_offset or 0), 0)
        scan_limit = max(target_count, PORTAL_HOT_READ_CURSOR_SCAN_BATCH_SIZE)
        visible_entries: list[tuple[ShougangPortalFileItemResp, int]] = []

        while len(visible_entries) < target_count:
            buckets = await PortalTelemetryEventService.list_document_read_counts_by_space_ids(
                space_ids,
                offset=current_offset,
                limit=scan_limit,
            )
            if not buckets:
                break

            bucket_file_ids = [int(bucket["file_id"]) for bucket in buckets if int(bucket.get("file_id") or 0) > 0]
            bucket_offset_map = {
                int(bucket["file_id"]): current_offset + index
                for index, bucket in enumerate(buckets)
                if int(bucket.get("file_id") or 0) > 0
            }
            if not bucket_file_ids:
                current_offset += len(buckets)
                if len(buckets) < scan_limit:
                    break
                continue
            raw_files = await KnowledgeFileDao.aget_file_by_space_filters(
                knowledge_ids=space_ids,
                status=[KnowledgeFileStatus.SUCCESS.value],
                file_ids=bucket_file_ids,
                file_ext=file_ext,
                file_subcategory_code=file_subcategory_code,
            )
            files = self._filter_shougang_portal_files_by_document_type(raw_files, document_type)
            files = self._filter_shougang_portal_files_by_subcategory_code(files, file_subcategory_code)
            files = self._filter_shougang_portal_files_by_business_domain_code(files, business_domain_code)
            if files:
                visible_files = (
                    self._accept_shougang_portal_public_files(files)
                    if trusted_public_scope
                    else await self._filter_shougang_portal_visible_files(files, spaces=spaces)
                )
                visible_file_map = {int(file.id): file for file in visible_files}
                ordered_files = [
                    visible_file_map[file_id] for file_id in bucket_file_ids if file_id in visible_file_map
                ]
                page_items = await self._map_shougang_portal_files_to_items(
                    files=ordered_files,
                    spaces=spaces,
                    file_ext=file_ext,
                    document_type=document_type,
                    file_subcategory_code=file_subcategory_code,
                    include_source_paths=include_source_paths,
                )
                for item in page_items:
                    item_offset = bucket_offset_map.get(item.id)
                    if item_offset is None:
                        continue
                    visible_entries.append((item, item_offset))
                    if len(visible_entries) >= target_count:
                        break

            current_offset += len(buckets)
            if len(buckets) < scan_limit:
                break

        page_entries = visible_entries[:safe_limit]
        has_more = detect_has_more and len(visible_entries) > safe_limit
        next_offset = page_entries[-1][1] + 1 if has_more and page_entries else None
        return [item for item, _offset in page_entries], has_more, next_offset

    async def _map_shougang_portal_files_to_items(
        self,
        *,
        files: list[KnowledgeFile],
        spaces: list[Knowledge],
        file_ext: str | None,
        document_type: str | None,
        file_subcategory_code: str | None,
        include_source_paths: bool,
        home_preview: bool = False,
    ) -> list[ShougangPortalFileItemResp]:
        if not files:
            return []
        space_name_map = {int(space.id): str(space.name or space.id) for space in spaces}
        enriched_items = await self._handle_file_folder_extra_info(
            files,
            **({"include_management_details": False} if home_preview else {}),
        )
        folder_path_map: dict[int, str] = {}
        source_path_map: dict[int, str] = {}
        if include_source_paths:
            folder_path_map, source_path_map = await self._resolve_shougang_portal_source_paths(enriched_items)

        items: list[ShougangPortalFileItemResp] = []
        for item in enriched_items:
            space_id = int(item.get("knowledge_id") or 0)
            item_id = int(item.get("id") or 0)
            item["knowledge_name"] = space_name_map.get(space_id, str(space_id))
            item["folder_path"] = folder_path_map.get(item_id, "")
            item["source_path"] = source_path_map.get(item_id, "")
            if self._is_shougang_portal_file_item(item, file_ext, document_type, file_subcategory_code):
                items.append(self._map_shougang_portal_file_item(space_id, item))
        return items

    async def _list_shougang_portal_files_without_keyword(
        self,
        *,
        req: ShougangPortalFileBrowseReq,
        spaces: list[Knowledge],
        tag_file_ids: list[int] | None,
        trusted_public_scope: bool = False,
        count_only: bool = False,
    ) -> dict:
        # 分类和业务域浏览使用业务库存。投影未完成或全文索引缺失不能隐藏已入库文件。
        # 导航先完成精确编码和可见性筛选，再选代表入口；分页和总数共享同一结果集。
        navigation_inventory = bool(
            self._normalize_shougang_document_type_code(req.document_type)
            or self._normalize_shougang_portal_business_domain_code(req.business_domain_code)
        )
        from bisheng.common.cursor import CursorDecodeError, decode_cursor

        space_ids = [int(space.id) for space in spaces]
        limit = min(max(int(req.limit or 20), 1), 100)
        order_sort = self._shougang_portal_order_sort(req.sort)
        cursor_context = self._shougang_portal_file_cursor_context(req, space_ids)
        try:
            batch_cursor = decode_cursor(
                req.cursor,
                expected_key_len=2,
                expected_context=cursor_context,
            )
            if batch_cursor is not None:
                # 游标中的 ISO 字符串恢复为时间类型。避免数据库按字符串比较导致重复或漏页。
                batch_cursor = [datetime.fromisoformat(str(batch_cursor[0])), int(batch_cursor[1])]
        except (CursorDecodeError, TypeError, ValueError) as exc:
            raise KnowledgeInvalidCursorError(exception=exc)

        page_cursor = batch_cursor
        if navigation_inventory:
            batch_cursor = None
        visible_files: list[KnowledgeFile] = []
        fetch_limit = 500 if navigation_inventory else max(limit + 1, PORTAL_LIST_CURSOR_SCAN_BATCH_SIZE)
        discovery = getattr(self, "_portal_discovery_result", None)
        full_space_ids: list[int] | None = None
        explicit_file_ids: list[int] | None = None
        if req.discovery_scope in {"portal_public", "portal_configured", "portal_enabled"} and discovery is not None:
            full_space_ids = sorted(set(discovery.discoverable_space_ids) | set(discovery.explicitly_visible_space_ids))
            explicit_file_ids = list(discovery.explicitly_visible_file_ids)
        while True:
            raw_files = await KnowledgeFileDao.aget_file_by_space_filters_cursor(
                knowledge_ids=space_ids,
                file_name=None,
                status=[KnowledgeFileStatus.SUCCESS.value],
                file_ids=tag_file_ids,
                extra_file_ids=None,
                file_ext=req.file_ext,
                document_type=req.document_type,
                file_subcategory_code=req.file_subcategory_code,
                business_domain_code=req.business_domain_code,
                full_space_ids=full_space_ids,
                explicit_file_ids=explicit_file_ids,
                order_sort=order_sort,
                cursor=batch_cursor,
                limit=fetch_limit,
                **({"deduplicate_documents": False} if navigation_inventory else {}),
            )
            if not raw_files:
                break

            files = self._filter_shougang_portal_files_by_document_type(raw_files, req.document_type)
            files = self._filter_shougang_portal_files_by_subcategory_code(files, req.file_subcategory_code)
            files = self._filter_shougang_portal_files_by_business_domain_code(files, req.business_domain_code)
            if files:
                if trusted_public_scope:
                    visible_batch = self._accept_shougang_portal_public_files(files)
                elif req.discovery_scope == "portal_enabled":
                    visible_batch = await self._filter_shougang_portal_search_files(
                        files,
                        spaces=spaces,
                        defer_department_access=True,
                    )
                else:
                    visible_batch = await self._filter_shougang_portal_visible_files(
                        files,
                        spaces=spaces,
                    )
                visible_ids = {int(file.id) for file in visible_batch}
                for file in files:
                    if int(file.id) not in visible_ids:
                        continue
                    visible_files.append(file)
                    if not navigation_inventory and len(visible_files) > limit:
                        break

            if not navigation_inventory and len(visible_files) > limit:
                break

            last_db_file = raw_files[-1]
            batch_cursor = [last_db_file.update_time, last_db_file.id]
            if len(raw_files) < fetch_limit:
                break

        total = None
        if navigation_inventory:
            space_priority = {space_id: index for index, space_id in enumerate(space_ids)}
            entry_priority = {None: 0, "manager": 0, "publish": 1, "share": 2}

            def representative_priority(file: KnowledgeFile) -> tuple[int, int, int]:
                return (space_priority[int(file.knowledge_id)], entry_priority.get(file.entry_type, 9), int(file.id))

            representatives: dict[int, KnowledgeFile] = {}
            for file in visible_files:
                identity = int(file.reference_document_id or file.id)
                previous = representatives.get(identity)
                if previous is None or representative_priority(file) < representative_priority(previous):
                    representatives[identity] = file
            # 计数和列表共用完整库存规则。数量请求在展示补充之前结束。
            if count_only:
                return self._build_shougang_portal_cursor_response([], False, None, total=len(representatives))
            visible_files = sorted(
                representatives.values(),
                key=lambda file: (file.update_time, int(file.id)),
                reverse=order_sort != "asc",
            )
            total = len(visible_files)
            if page_cursor:
                cursor_key = (page_cursor[0], page_cursor[1])
                visible_files = [
                    file
                    for file in visible_files
                    if (
                        (file.update_time, int(file.id)) > cursor_key
                        if order_sort == "asc"
                        else (file.update_time, int(file.id)) < cursor_key
                    )
                ]

        has_more = len(visible_files) > limit
        page_files = visible_files[:limit]
        if not page_files:
            return self._build_shougang_portal_cursor_response([], False, None, total=total)

        space_name_map = {int(space.id): str(space.name or space.id) for space in spaces}
        enriched_items = await self._handle_file_folder_extra_info(page_files)
        folder_path_map, source_path_map = await self._resolve_shougang_portal_source_paths(enriched_items)
        page_items: list[ShougangPortalFileItemResp] = []
        for item in enriched_items:
            space_id = int(item.get("knowledge_id") or 0)
            item["knowledge_name"] = space_name_map.get(space_id, str(space_id))
            item_id = int(item.get("id") or 0)
            item["folder_path"] = folder_path_map.get(item_id, "")
            item["source_path"] = source_path_map.get(item_id, "")
            if navigation_inventory or self._is_shougang_portal_file_item(
                item,
                req.file_ext,
                req.document_type,
                req.file_subcategory_code,
            ):
                page_items.append(self._map_shougang_portal_file_item(space_id, item))

        next_cursor = None
        if has_more and page_files:
            next_cursor = self._encode_shougang_portal_file_cursor(page_files[-1], cursor_context)
        return self._build_shougang_portal_cursor_response(page_items, has_more, next_cursor, total=total)

    async def _list_shougang_portal_files_via_fulltext_document_type(
        self,
        req: ShougangPortalFileBrowseReq,
    ) -> dict:
        """无关键词浏览在带 document_type 时复用高级全文检索（ES term 过滤）。"""
        sort = self._map_browse_sort_to_fulltext_sort(req.sort)
        payload = req.model_dump()
        payload["sort"] = sort
        payload["document_type"] = self._normalize_shougang_document_type_code(req.document_type)
        advanced_req = ShougangPortalAdvancedFileSearchReq.model_validate(payload)
        return await self.advanced_search_shougang_portal_files(advanced_req, deduplicate_documents=True)

    @staticmethod
    def _map_browse_sort_to_fulltext_sort(sort: str | None) -> str:
        """将 browse 排序映射为全文检索可接受的 sort 字面量。"""
        normalized = (sort or "updated_at_desc").strip().lower()
        if normalized == "updated_at_asc":
            return KnowledgeFulltextSearchSort.UPDATED_AT_ASC.value
        if normalized in {
            KnowledgeFulltextSearchSort.PREVIEW_COUNT_DESC.value,
            KnowledgeFulltextSearchSort.PREVIEW_COUNT_ASC.value,
            KnowledgeFulltextSearchSort.DOWNLOAD_COUNT_DESC.value,
            KnowledgeFulltextSearchSort.DOWNLOAD_COUNT_ASC.value,
            KnowledgeFulltextSearchSort.UPDATED_AT_DESC.value,
            KnowledgeFulltextSearchSort.UPDATED_AT_ASC.value,
        }:
            return normalized
        # browse 默认与历史 updated_at 别名统一为时间倒序
        return KnowledgeFulltextSearchSort.UPDATED_AT_DESC.value

    async def _semantic_search_shougang_portal_files(
        self,
        *,
        req: ShougangPortalFileSearchReq,
        spaces: list[Knowledge],
        tag_file_ids: list[int] | None,
    ) -> dict:
        keyword = (req.q or "").strip()
        perf = _get_portal_search_perf()
        if perf is not None:
            perf.keyword = keyword
            perf.sort = req.sort
            perf.tag_enabled = bool(req.tag)
            perf.file_ext = str(req.file_ext or "")
            perf.document_type = self._normalize_shougang_document_type_code(req.document_type)
            perf.file_subcategory_code = self._normalize_shougang_file_subcategory_code(req.file_subcategory_code)
        metadata_only_files: list[KnowledgeFile] = []
        shared_snapshot = None
        shared_retriever = None
        try:
            from bisheng.knowledge.domain.services.portal_global_search_retrieval import (
                PortalGlobalSearchRetriever,
                resolve_portal_shared_snapshot,
            )

            shared_snapshot = await resolve_portal_shared_snapshot(self, spaces)
            if shared_snapshot is None:
                return {"data": [], "total": 0, "has_more": False, "next_cursor": None}
            shared_retriever = PortalGlobalSearchRetriever(owner=self, req=req, spaces=spaces, snapshot=shared_snapshot)
            recalled = await shared_retriever.retrieve(tag_file_ids=tag_file_ids)
            es_chunks = [chunk for chunk in recalled.chunks if chunk.retriever == "es"]
            vector_chunks = [chunk for chunk in recalled.chunks if chunk.retriever == "vector"]
            metadata_only_files = await self._search_portal_metadata_files(
                req=req, space_ids=recalled.metadata_space_ids, keyword=keyword, tag_file_ids=tag_file_ids
            )
            shared_retriever.context.seed("files", {int(file.id): file for file in metadata_only_files})
            if perf is not None:
                perf.es_chunk_count = len(es_chunks)
                perf.vector_chunk_count = len(vector_chunks)
            # 共享片段已通过 canonical/成员代次校验。
            safe_chunks = es_chunks + vector_chunks
            candidates = self._group_shougang_portal_chunks_by_file(safe_chunks)
            ranked_candidates = self._score_shougang_portal_file_candidates(candidates)
            metadata_candidates: list[PortalFileCandidate] = []
            shared_document_ids = {candidate.canonical_document_id for candidate in candidates.values()}
            for file in metadata_only_files:
                file_id = int(file.id)
                if file_id in candidates:
                    continue
                canonical_id = int(file.reference_document_id or file_id)
                if shared_retriever is not None:
                    if canonical_id in shared_document_ids:
                        continue
                    shared_document_ids.add(canonical_id)
                metadata_candidates.append(
                    PortalFileCandidate(
                        file_id=file_id,
                        knowledge_id=int(file.knowledge_id),
                        canonical_document_id=int(file.reference_document_id or file_id),
                    )
                )
            # 无权文件只能由文件名匹配产生，优先进入候选权限复核，
            # 避免被语义召回数量截断后完全不可发现。
            ranked_candidates = metadata_candidates + ranked_candidates
            _increment_portal_search_perf("candidate_count", len(ranked_candidates))
            if not ranked_candidates:
                return self._build_shougang_portal_search_response([])

            visible_candidates, visible_file_map = await self._collect_visible_shougang_portal_semantic_candidates(
                ranked_candidates=ranked_candidates,
                spaces=spaces,
                tag_file_ids=tag_file_ids,
                file_ext=req.file_ext,
                document_type=req.document_type,
                file_subcategory_code=req.file_subcategory_code,
                business_domain_code=req.business_domain_code,
                sort=req.sort,
                defer_department_access=req.discovery_scope == "public_and_department",
                **({"shared_retriever": shared_retriever} if shared_retriever is not None else {}),
            )
            if not visible_candidates:
                return self._build_shougang_portal_search_response([])
            if (
                shared_retriever is not None
                and not self._is_shougang_portal_updated_at_sort(req.sort)
                and self._resolve_shougang_portal_rerank_model_id(
                    req.rerank_model_id, request_model_id_provided=self._is_pydantic_field_set(req, "rerank_model_id")
                )
            ):
                visible_candidates = await shared_retriever.recheck_content_candidates(
                    visible_candidates, visible_file_map, phase="before_rerank"
                )
            if perf is not None:
                perf.visible_candidate_count = len(visible_candidates)

            if not self._is_shougang_portal_updated_at_sort(req.sort):
                self._score_shougang_portal_candidate_title_matches(
                    keyword=keyword,
                    candidates=visible_candidates,
                    file_map=visible_file_map,
                )
                visible_candidates = await self._rerank_shougang_portal_file_candidates(
                    keyword=keyword,
                    candidates=visible_candidates,
                    file_map=visible_file_map,
                    rerank_model_id=req.rerank_model_id,
                    rerank_model_id_provided=self._is_pydantic_field_set(req, "rerank_model_id"),
                )
            visible_candidates = self._sort_shougang_portal_semantic_candidates(
                candidates=visible_candidates,
                sort=req.sort,
                file_map=visible_file_map,
            )[:PORTAL_SEARCH_FINAL_LIMIT]
            if shared_retriever is not None:
                visible_candidates = await shared_retriever.recheck_content_candidates(
                    visible_candidates, visible_file_map
                )
            page_candidates, has_more, next_cursor = self._paginate_shougang_portal_semantic_candidates(
                candidates=visible_candidates,
                file_map=visible_file_map,
                req=req,
                space_ids=[int(space.id) for space in spaces],
            )
            if perf is not None:
                perf.final_count = len(page_candidates)
                self._set_shougang_portal_search_top_result_debug(
                    page_candidates,
                    visible_file_map,
                )
            items = await self._map_shougang_portal_candidate_items(
                candidates=page_candidates,
                file_map=visible_file_map,
                spaces=spaces,
                file_ext=req.file_ext,
                document_type=req.document_type,
                file_subcategory_code=req.file_subcategory_code,
                business_domain_code=req.business_domain_code,
                **({"search_context": shared_retriever.context} if shared_retriever is not None else {}),
            )
            return self._build_shougang_portal_search_response(
                items,
                limit=len(page_candidates),
                has_more=has_more,
                next_cursor=next_cursor,
            )
        finally:
            if shared_retriever is not None:
                await shared_retriever.context.close()

    async def _search_portal_metadata_files(
        self,
        *,
        req: ShougangPortalFileSearchReq,
        space_ids: list[int],
        keyword: str,
        tag_file_ids: list[int] | None,
    ) -> list[KnowledgeFile]:
        """仅可发现空间复用文件名查询，不进入正文召回。"""
        metadata_files: list[KnowledgeFile] = []
        if space_ids:
            metadata_files = await KnowledgeFileDao.aget_file_by_space_filters_cursor(
                knowledge_ids=space_ids,
                file_name=keyword,
                status=[KnowledgeFileStatus.SUCCESS.value],
                file_ids=tag_file_ids,
                file_ext=req.file_ext,
                document_type=req.document_type,
                file_subcategory_code=req.file_subcategory_code,
                business_domain_code=req.business_domain_code,
                order_sort=self._shougang_portal_order_sort(req.sort),
                limit=500,
            )
        return metadata_files

    async def _collect_visible_shougang_portal_semantic_candidates(
        self,
        *,
        ranked_candidates: list[PortalFileCandidate],
        spaces: list[Knowledge],
        tag_file_ids: list[int] | None,
        file_ext: str | None,
        document_type: str | None,
        file_subcategory_code: str | None,
        business_domain_code: str | None,
        sort: str,
        defer_department_access: bool = False,
        shared_retriever=None,
    ) -> tuple[list[PortalFileCandidate], dict[int, KnowledgeFile]]:
        if shared_retriever is not None:
            return await shared_retriever.collect_candidates(ranked_candidates)
        if self._is_shougang_portal_updated_at_sort(sort):
            return await self._collect_visible_shougang_portal_updated_at_candidates(
                ranked_candidates=ranked_candidates,
                spaces=spaces,
                tag_file_ids=tag_file_ids,
                file_ext=file_ext,
                document_type=document_type,
                file_subcategory_code=file_subcategory_code,
                business_domain_code=business_domain_code,
                sort=sort,
                defer_department_access=defer_department_access,
            )

        visible_candidates: list[PortalFileCandidate] = []
        visible_file_map: dict[int, KnowledgeFile] = {}
        space_ids = [int(space.id) for space in spaces]
        for start in range(0, len(ranked_candidates), PORTAL_SEARCH_PERMISSION_BATCH_SIZE):
            batch_candidates = ranked_candidates[start : start + PORTAL_SEARCH_PERMISSION_BATCH_SIZE]
            batch_file_ids = [candidate.file_id for candidate in batch_candidates]
            files = await KnowledgeFileDao.aget_file_by_space_filters(
                knowledge_ids=space_ids,
                file_name=None,
                status=[KnowledgeFileStatus.SUCCESS.value],
                file_ids=tag_file_ids,
                extra_file_ids=batch_file_ids,
                file_ext=file_ext,
                file_subcategory_code=file_subcategory_code,
                order_by="update_time",
                order_sort=self._shougang_portal_order_sort(sort),
            )
            if not files:
                continue
            files = self._filter_shougang_portal_files_by_document_type(files, document_type)
            files = self._filter_shougang_portal_files_by_subcategory_code(files, file_subcategory_code)
            if not files:
                continue
            files = self._filter_shougang_portal_files_by_business_domain_code(files, business_domain_code)
            if not files:
                continue
            visible_files = await self._filter_shougang_portal_search_files(
                files,
                spaces=spaces,
                defer_department_access=defer_department_access,
            )
            visible_batch_map = {int(file.id): file for file in visible_files}
            for candidate in batch_candidates:
                file = visible_batch_map.get(candidate.file_id)
                if file is None:
                    continue
                visible_candidates.append(candidate)
                visible_file_map[candidate.file_id] = file
                if len(visible_candidates) >= PORTAL_SEARCH_FINAL_LIMIT:
                    return visible_candidates[:PORTAL_SEARCH_FINAL_LIMIT], visible_file_map
        return visible_candidates, visible_file_map

    async def _collect_visible_shougang_portal_updated_at_candidates(
        self,
        *,
        ranked_candidates: list[PortalFileCandidate],
        spaces: list[Knowledge],
        tag_file_ids: list[int] | None,
        file_ext: str | None,
        document_type: str | None,
        file_subcategory_code: str | None,
        business_domain_code: str | None,
        sort: str,
        defer_department_access: bool = False,
    ) -> tuple[list[PortalFileCandidate], dict[int, KnowledgeFile]]:
        space_ids = [int(space.id) for space in spaces]
        candidate_file_ids = [candidate.file_id for candidate in ranked_candidates]
        files = await KnowledgeFileDao.aget_file_by_space_filters(
            knowledge_ids=space_ids,
            file_name=None,
            status=[KnowledgeFileStatus.SUCCESS.value],
            file_ids=tag_file_ids,
            extra_file_ids=candidate_file_ids,
            file_ext=file_ext,
            file_subcategory_code=file_subcategory_code,
            order_by="update_time",
            order_sort=self._shougang_portal_order_sort(sort),
        )
        if not files:
            return [], {}
        files = self._filter_shougang_portal_files_by_document_type(files, document_type)
        files = self._filter_shougang_portal_files_by_subcategory_code(files, file_subcategory_code)
        if not files:
            return [], {}
        files = self._filter_shougang_portal_files_by_business_domain_code(files, business_domain_code)
        if not files:
            return [], {}
        file_map = {int(file.id): file for file in files}
        ordered_candidates = sorted(
            [candidate for candidate in ranked_candidates if candidate.file_id in file_map],
            key=lambda candidate: self._get_shougang_portal_file_update_timestamp(file_map.get(candidate.file_id)),
            reverse=self._shougang_portal_order_sort(sort) == "desc",
        )
        visible_candidates: list[PortalFileCandidate] = []
        visible_file_map: dict[int, KnowledgeFile] = {}
        for start in range(0, len(ordered_candidates), PORTAL_SEARCH_PERMISSION_BATCH_SIZE):
            batch_candidates = ordered_candidates[start : start + PORTAL_SEARCH_PERMISSION_BATCH_SIZE]
            batch_files = [
                file_map[candidate.file_id] for candidate in batch_candidates if candidate.file_id in file_map
            ]
            visible_files = await self._filter_shougang_portal_search_files(
                batch_files,
                spaces=spaces,
                defer_department_access=defer_department_access,
            )
            visible_batch_map = {int(file.id): file for file in visible_files}
            for candidate in batch_candidates:
                file = visible_batch_map.get(candidate.file_id)
                if file is None:
                    continue
                visible_candidates.append(candidate)
                visible_file_map[candidate.file_id] = file
                if len(visible_candidates) >= PORTAL_SEARCH_FINAL_LIMIT:
                    return visible_candidates[:PORTAL_SEARCH_FINAL_LIMIT], visible_file_map
        return visible_candidates, visible_file_map

    @staticmethod
    def _group_shougang_portal_spaces_by_embedding_model(
        spaces: list[Knowledge],
    ) -> dict[str, list[Knowledge]]:
        spaces_by_model: dict[str, list[Knowledge]] = {}
        for space in spaces:
            model_id = str(getattr(space, "model", "") or "").strip()
            if not model_id:
                logger.warning(
                    "skip shougang portal vector search: space_id={} missing embedding model",
                    space.id,
                )
                continue
            spaces_by_model.setdefault(model_id, []).append(space)
        return spaces_by_model

    def _build_shougang_portal_search_chunk(
        self,
        *,
        content: str,
        metadata: dict[str, Any],
        retriever: str,
        rank: int,
        score: float,
        source: str,
        fallback_knowledge_id: int = 0,
    ) -> PortalSearchChunk | None:
        file_id = self._coerce_shougang_portal_int(metadata.get("document_id") or metadata.get("file_id"))
        if not file_id:
            return None
        knowledge_id = self._coerce_shougang_portal_int(metadata.get("knowledge_id")) or fallback_knowledge_id
        user_metadata = metadata.get("user_metadata")
        canonical_metadata = user_metadata if isinstance(user_metadata, dict) else {}

        def _metadata_int(key: str) -> int:
            return self._coerce_shougang_portal_int(metadata.get(key) or canonical_metadata.get(key))

        try:
            chunk_index = max(
                int(
                    metadata.get("chunk_index")
                    if metadata.get("chunk_index") is not None
                    else canonical_metadata.get("chunk_index") or 0
                ),
                0,
            )
        except (TypeError, ValueError):
            chunk_index = 0

        return PortalSearchChunk(
            file_id=file_id,
            knowledge_id=knowledge_id,
            canonical_document_id=_metadata_int("canonical_document_id"),
            canonical_version_id=_metadata_int("canonical_version_id"),
            chunk_index=chunk_index,
            content_generation=_metadata_int("content_generation"),
            entry_generation=_metadata_int("entry_generation"),
            content=content,
            source=source,
            retriever=retriever,
            rank=rank,
            score=score,
            metadata=metadata,
        )

    async def _filter_and_dedupe_portal_search_chunks(
        self,
        *,
        chunks: list[PortalSearchChunk],
        spaces: list[Knowledge],
        defer_department_access: bool = False,
    ) -> list[PortalSearchChunk]:
        if not chunks:
            return []
        file_ids = sorted({int(chunk.file_id) for chunk in chunks if int(chunk.file_id) > 0})
        files = await KnowledgeFileDao.aget_file_by_ids(file_ids)
        allowed_space_ids = {int(space.id) for space in spaces}
        candidate_files = [
            file
            for file in files
            if int(file.knowledge_id) in allowed_space_ids
            and file.file_type == FileType.FILE.value
            and file.status == KnowledgeFileStatus.SUCCESS.value
            and (
                file.reference_document_id is None
                or (
                    file.entry_status == KnowledgeFileEntryStatus.ACTIVE.value
                    and file.entry_type
                    in {
                        KnowledgeFileEntryType.MANAGER.value,
                        KnowledgeFileEntryType.PUBLISH.value,
                        KnowledgeFileEntryType.SHARE.value,
                    }
                )
            )
        ]
        visible_files = await self._filter_shougang_portal_search_files(
            candidate_files,
            spaces=spaces,
            defer_department_access=defer_department_access,
        )
        file_map = {int(file.id): file for file in visible_files}

        document_ids = sorted(
            {int(file.reference_document_id) for file in visible_files if file.reference_document_id is not None}
        )
        expected_version_by_document: dict[int, int] = {}
        if document_ids and self.doc_repo is not None and self.version_repo is not None:
            documents = await self.doc_repo.find_by_ids(document_ids)
            expected_version_by_document = {
                int(document.id): int(document.primary_version_id)
                for document in documents
                if document.primary_version_id is not None
            }

        validated: list[tuple[PortalSearchChunk, KnowledgeFile, int, int]] = []
        for chunk in chunks:
            file = file_map.get(int(chunk.file_id))
            if file is None:
                continue
            if file.reference_document_id is None:
                canonical_document_id = int(chunk.canonical_document_id) or int(file.id)
                canonical_version_id = int(chunk.canonical_version_id) or int(file.id)
            else:
                canonical_document_id = int(file.reference_document_id)
                canonical_version_id = int(chunk.canonical_version_id)
                if (
                    int(chunk.canonical_document_id) != canonical_document_id
                    or canonical_version_id <= 0
                    or int(chunk.content_generation) != int(file.desired_content_generation)
                    or int(chunk.entry_generation) != int(file.desired_entry_generation)
                ):
                    continue
                expected_version_id = expected_version_by_document.get(canonical_document_id)
                if expected_version_id is not None and canonical_version_id != expected_version_id:
                    continue
            validated.append(
                (
                    chunk,
                    file,
                    canonical_document_id,
                    canonical_version_id,
                )
            )

        space_priority = {int(space.id): index for index, space in enumerate(spaces)}
        entry_priority = {
            KnowledgeFileEntryType.MANAGER.value: 0,
            KnowledgeFileEntryType.PUBLISH.value: 1,
            KnowledgeFileEntryType.SHARE.value: 2,
            None: 0,
        }
        best_access_by_document: dict[int, KnowledgeFile] = {}
        for _, file, document_id, _ in validated:
            current = best_access_by_document.get(document_id)
            file_key = (
                space_priority.get(int(file.knowledge_id), 10_000),
                entry_priority.get(file.entry_type, 9),
                int(file.id),
            )
            current_key = (
                (
                    space_priority.get(
                        int(current.knowledge_id),
                        10_000,
                    ),
                    entry_priority.get(current.entry_type, 9),
                    int(current.id),
                )
                if current is not None
                else None
            )
            if current_key is None or file_key < current_key:
                best_access_by_document[document_id] = file

        deduped: dict[
            tuple[int, int, int, str],
            tuple[PortalSearchChunk, KnowledgeFile],
        ] = {}
        for chunk, source_file, document_id, version_id in validated:
            key = (
                document_id,
                version_id,
                int(chunk.chunk_index),
                str(chunk.retriever),
            )
            current = deduped.get(key)
            candidate_key = (
                int(chunk.rank or 10_000),
                -float(chunk.score),
                int(source_file.id),
            )
            current_key = (
                (
                    int(current[0].rank or 10_000),
                    -float(current[0].score),
                    int(current[1].id),
                )
                if current is not None
                else None
            )
            if current_key is None or candidate_key < current_key:
                deduped[key] = (chunk, source_file)

        output: list[PortalSearchChunk] = []
        for key, (chunk, _) in sorted(
            deduped.items(),
            key=lambda item: (
                item[1][0].retriever,
                item[1][0].rank,
                item[0],
            ),
        ):
            document_id, version_id, _, _ = key
            access_file = best_access_by_document[document_id]
            metadata = dict(chunk.metadata)
            metadata["document_id"] = int(access_file.id)
            metadata["knowledge_id"] = int(access_file.knowledge_id)
            output.append(
                replace(
                    chunk,
                    file_id=int(access_file.id),
                    knowledge_id=int(access_file.knowledge_id),
                    canonical_document_id=document_id,
                    canonical_version_id=version_id,
                    metadata=metadata,
                )
            )
        return output

    @staticmethod
    def _coerce_shougang_portal_int(value: Any) -> int:
        try:
            result = int(value)
        except (TypeError, ValueError):
            return 0
        return result if result > 0 else 0

    def _group_shougang_portal_chunks_by_file(
        self,
        chunks: list[Any],
    ) -> dict[int, PortalFileCandidate]:
        candidates: dict[int, PortalFileCandidate] = {}
        for chunk in chunks:
            file_id = int(getattr(chunk, "file_id", 0) or 0)
            if file_id <= 0:
                continue
            knowledge_id = int(getattr(chunk, "knowledge_id", 0) or 0)
            candidate = candidates.setdefault(
                file_id,
                PortalFileCandidate(
                    file_id=file_id,
                    knowledge_id=knowledge_id,
                    canonical_document_id=int(getattr(chunk, "canonical_document_id", 0) or 0),
                    canonical_version_id=int(getattr(chunk, "canonical_version_id", 0) or 0),
                ),
            )
            if not candidate.knowledge_id and knowledge_id:
                candidate.knowledge_id = knowledge_id
            if not candidate.canonical_document_id:
                candidate.canonical_document_id = int(getattr(chunk, "canonical_document_id", 0) or 0)
            if not candidate.canonical_version_id:
                candidate.canonical_version_id = int(getattr(chunk, "canonical_version_id", 0) or 0)
            candidate.chunks.append(chunk)
            retriever = str(getattr(chunk, "retriever", "") or "")
            rank = int(getattr(chunk, "rank", 0) or 0)
            score = float(getattr(chunk, "score", 0.0) or 0.0)
            if retriever == "es" and rank > 0:
                if candidate.es_best_rank is None or rank < candidate.es_best_rank:
                    candidate.es_best_rank = rank
                    candidate.es_best_score = score
            elif retriever == "vector" and rank > 0:
                if candidate.vector_best_rank is None or rank < candidate.vector_best_rank:
                    candidate.vector_best_rank = rank
                    candidate.vector_best_score = score
        return candidates

    def _score_shougang_portal_file_candidates(
        self,
        candidates: dict[int, PortalFileCandidate],
    ) -> list[PortalFileCandidate]:
        for candidate in candidates.values():
            score = 0.0
            if candidate.es_best_rank is not None:
                score += PORTAL_SEARCH_ES_WEIGHT / (PORTAL_SEARCH_RRF_K + candidate.es_best_rank)
            if candidate.vector_best_rank is not None:
                score += PORTAL_SEARCH_VECTOR_WEIGHT / (PORTAL_SEARCH_RRF_K + candidate.vector_best_rank)
            candidate.fusion_score = score
        return sorted(
            candidates.values(),
            key=lambda candidate: (
                candidate.fusion_score,
                -(candidate.es_best_rank or 10_000),
                -(candidate.vector_best_rank or 10_000),
                -candidate.file_id,
            ),
            reverse=True,
        )

    def _score_shougang_portal_candidate_title_matches(
        self,
        *,
        keyword: str,
        candidates: list[PortalFileCandidate],
        file_map: dict[int, KnowledgeFile],
    ) -> None:
        for candidate in candidates:
            file = file_map.get(candidate.file_id)
            tier, score, reason = self._compute_shougang_portal_title_match(
                keyword,
                str(getattr(file, "file_name", "") or ""),
            )
            candidate.title_match_tier = tier
            candidate.title_match_score = score
            candidate.title_match_reason = reason

    @classmethod
    def _compute_shougang_portal_title_match(
        cls,
        keyword: str,
        file_name: str,
    ) -> tuple[int, float, str]:
        title_text = cls._strip_shougang_portal_file_extension(file_name)
        query_compact = cls._compact_shougang_portal_title_match_text(keyword)
        title_compact = cls._compact_shougang_portal_title_match_text(title_text)
        if not query_compact or not title_compact:
            return 0, 0.0, ""
        if title_compact == query_compact:
            return 4, 1.0, "exact"
        if query_compact in title_compact:
            return 3, 0.95, "query_phrase"

        cleaned_query = cls._remove_shougang_portal_title_match_stopwords(query_compact)
        if len(cleaned_query) >= 2 and cleaned_query != query_compact:
            if title_compact == cleaned_query:
                return 4, 1.0, "cleaned_exact"
            if cleaned_query in title_compact:
                return 3, 0.95, "cleaned_query_phrase"

        if len(title_compact) >= 4 and title_compact in query_compact:
            return 3, 0.9, "title_phrase"

        query_units = cls._build_shougang_portal_title_match_units(cleaned_query or query_compact)
        if not query_units:
            return 0, 0.0, ""
        matched_units = [unit for unit in query_units if unit in title_compact]
        matched_count = len(matched_units)
        coverage = matched_count / len(query_units)
        if matched_count >= 3 and coverage >= 0.5:
            return (
                2,
                round(min(0.89, coverage + matched_count / 1000), 6),
                (f"unit_coverage:{matched_count}/{len(query_units)}"),
            )
        if matched_count >= 2 and coverage >= 0.75:
            return (
                2,
                round(min(0.89, coverage + matched_count / 1000), 6),
                (f"unit_coverage:{matched_count}/{len(query_units)}"),
            )
        return 0, 0.0, ""

    @staticmethod
    def _strip_shougang_portal_file_extension(file_name: str) -> str:
        name = str(file_name or "").strip()
        return Path(name).stem or name

    @staticmethod
    def _compact_shougang_portal_title_match_text(text: str) -> str:
        return re.sub(r"[\W_]+", "", str(text or "").lower(), flags=re.UNICODE)

    @staticmethod
    def _remove_shougang_portal_title_match_stopwords(text: str) -> str:
        cleaned = str(text or "")
        for word in PORTAL_SEARCH_TITLE_MATCH_STOPWORDS:
            if len(cleaned) > len(word):
                cleaned = cleaned.replace(word, "")
        return cleaned

    @staticmethod
    def _build_shougang_portal_title_match_units(text: str) -> list[str]:
        units: list[str] = []
        for segment in re.findall(r"[\u4e00-\u9fff]+|[a-z0-9]+", str(text or "").lower()):
            if not segment:
                continue
            if re.fullmatch(r"[\u4e00-\u9fff]+", segment):
                if len(segment) <= 2:
                    units.append(segment)
                    continue
                units.extend(segment[index : index + 2] for index in range(len(segment) - 1))
                continue
            if len(segment) >= 2:
                units.append(segment)
        return list(dict.fromkeys(units))

    async def _rerank_shougang_portal_file_candidates(
        self,
        *,
        keyword: str,
        candidates: list[PortalFileCandidate],
        file_map: dict[int, KnowledgeFile],
        rerank_model_id: str | None = None,
        rerank_model_id_provided: bool = False,
    ) -> list[PortalFileCandidate]:
        model_id = self._resolve_shougang_portal_rerank_model_id(
            rerank_model_id,
            request_model_id_provided=rerank_model_id_provided,
        )
        perf = _get_portal_search_perf()
        if perf is not None:
            perf.rerank_model_id = model_id
        if not model_id or not candidates:
            return candidates
        try:
            if perf is not None:
                perf.rerank_attempted = True
            rerank_model = await LLMService.get_bisheng_rerank(model_id=int(model_id))
            documents = [
                Document(
                    page_content=self._get_shougang_portal_candidate_rerank_text(candidate, file_map),
                    metadata={
                        "file_id": candidate.file_id,
                        "knowledge_id": candidate.knowledge_id,
                        "fusion_score": candidate.fusion_score,
                    },
                )
                for candidate in candidates
            ]
            reranked_docs = await rerank_model.acompress_documents(documents=documents, query=keyword)
        except Exception as exc:
            if perf is not None:
                perf.rerank_error = type(exc).__name__
            logger.warning("skip shougang portal semantic rerank: keyword={} error={}", keyword, exc)
            return candidates

        if not reranked_docs:
            return candidates
        if perf is not None:
            perf.rerank_enabled = True
        candidate_map = {candidate.file_id: candidate for candidate in candidates}
        for doc in reranked_docs:
            file_id = self._coerce_shougang_portal_int((doc.metadata or {}).get("file_id"))
            candidate = candidate_map.get(file_id)
            if not candidate:
                continue
            try:
                candidate.rerank_score = float((doc.metadata or {}).get("relevance_score"))
            except (TypeError, ValueError):
                candidate.rerank_score = None
        return candidates

    @staticmethod
    def _resolve_shougang_portal_rerank_model_id(
        request_model_id: str | None = None,
        *,
        request_model_id_provided: bool = False,
    ) -> str:
        if request_model_id_provided:
            return str(request_model_id or "").strip()
        request_model_id = str(request_model_id or "").strip()
        if request_model_id:
            return request_model_id
        env_model_id = os.getenv(PORTAL_SEARCH_RERANK_MODEL_ID_ENV, "").strip()
        if env_model_id:
            return env_model_id
        return str(PORTAL_SEARCH_RERANK_MODEL_ID or "").strip()

    @staticmethod
    def _is_pydantic_field_set(model: BaseModel, field_name: str) -> bool:
        fields_set = getattr(model, "model_fields_set", None)
        if fields_set is None:
            fields_set = getattr(model, "__fields_set__", set())
        return field_name in fields_set

    def _get_shougang_portal_candidate_rerank_text(
        self,
        candidate: PortalFileCandidate,
        file_map: dict[int, KnowledgeFile],
    ) -> str:
        chunks = sorted(
            candidate.chunks,
            key=lambda chunk: (
                0 if str(getattr(chunk, "content", "") or "").strip() else 1,
                int(getattr(chunk, "rank", 10_000) or 10_000),
            ),
        )
        file = file_map.get(candidate.file_id)
        file_name = str(getattr(file, "file_name", "") or candidate.file_id)
        title_text = self._strip_shougang_portal_file_extension(file_name)
        for chunk in chunks:
            content = str(getattr(chunk, "content", "") or "").strip()
            if content:
                return f"文档名称: {title_text}\n相关内容: {content}" if title_text else content
        return f"文档名称: {title_text}" if title_text else file_name

    def _sort_shougang_portal_semantic_candidates(
        self,
        *,
        candidates: list[PortalFileCandidate],
        sort: str,
        file_map: dict[int, KnowledgeFile],
    ) -> list[PortalFileCandidate]:
        if self._is_shougang_portal_updated_at_sort(sort):
            return sorted(
                candidates,
                key=lambda candidate: (
                    self._get_shougang_portal_file_update_timestamp(file_map.get(candidate.file_id)),
                    self._get_shougang_portal_candidate_canonical_id(
                        candidate,
                        file_map,
                    ),
                ),
                reverse=self._shougang_portal_order_sort(sort) == "desc",
            )
        for candidate in candidates:
            candidate.final_score = self._get_shougang_portal_candidate_final_score(candidate)
        return sorted(
            candidates,
            key=lambda candidate: (
                candidate.final_score,
                self._get_shougang_portal_file_update_timestamp(file_map.get(candidate.file_id)),
                self._get_shougang_portal_candidate_canonical_id(
                    candidate,
                    file_map,
                ),
            ),
            reverse=True,
        )

    @staticmethod
    def _get_shougang_portal_candidate_final_score(
        candidate: PortalFileCandidate,
    ) -> float:
        rerank_score = (
            float(candidate.rerank_score) if candidate.rerank_score is not None else float(candidate.fusion_score)
        )
        bounded_rerank = max(min(rerank_score, 10.0), -10.0)
        return round(
            float(candidate.title_match_tier) * 1_000.0 + float(candidate.title_match_score) * 100.0 + bounded_rerank,
            12,
        )

    @staticmethod
    def _get_shougang_portal_candidate_canonical_id(
        candidate: PortalFileCandidate,
        file_map: dict[int, KnowledgeFile],
    ) -> int:
        if candidate.canonical_document_id > 0:
            return int(candidate.canonical_document_id)
        file = file_map.get(candidate.file_id)
        reference_document_id = getattr(
            file,
            "reference_document_id",
            None,
        )
        return int(reference_document_id or candidate.file_id)

    def _get_shougang_portal_semantic_cursor_key(
        self,
        candidate: PortalFileCandidate,
        file_map: dict[int, KnowledgeFile],
        sort: str,
    ) -> tuple[float, float, int]:
        final_score = 0.0 if self._is_shougang_portal_updated_at_sort(sort) else float(candidate.final_score)
        return (
            final_score,
            self._get_shougang_portal_file_update_timestamp(file_map.get(candidate.file_id)),
            self._get_shougang_portal_candidate_canonical_id(
                candidate,
                file_map,
            ),
        )

    def _paginate_shougang_portal_semantic_candidates(
        self,
        *,
        candidates: list[PortalFileCandidate],
        file_map: dict[int, KnowledgeFile],
        req: ShougangPortalFileSearchReq,
        space_ids: list[int],
    ) -> tuple[list[PortalFileCandidate], bool, str | None]:
        from bisheng.common.cursor import (
            CursorDecodeError,
            decode_cursor,
            encode_cursor,
        )

        context = self._shougang_portal_search_cursor_context(
            req,
            space_ids,
        )
        try:
            decoded = decode_cursor(
                req.cursor,
                expected_key_len=3,
                expected_context=context,
            )
            cursor_key = (
                (
                    float(decoded[0]),
                    float(decoded[1]),
                    int(decoded[2]),
                )
                if decoded is not None
                else None
            )
        except (CursorDecodeError, TypeError, ValueError) as exc:
            raise KnowledgeInvalidCursorError(exception=exc)

        ascending = (
            self._is_shougang_portal_updated_at_sort(req.sort) and self._shougang_portal_order_sort(req.sort) == "asc"
        )
        remaining = [
            candidate
            for candidate in candidates
            if cursor_key is None
            or (
                self._get_shougang_portal_semantic_cursor_key(
                    candidate,
                    file_map,
                    req.sort,
                )
                > cursor_key
                if ascending
                else self._get_shougang_portal_semantic_cursor_key(
                    candidate,
                    file_map,
                    req.sort,
                )
                < cursor_key
            )
        ]
        limit = min(
            max(int(req.limit or 20), 1),
            PORTAL_SEARCH_FINAL_LIMIT,
        )
        page = remaining[:limit]
        has_more = len(remaining) > limit
        next_cursor = (
            encode_cursor(
                self._get_shougang_portal_semantic_cursor_key(
                    page[-1],
                    file_map,
                    req.sort,
                ),
                context=context,
            )
            if has_more and page
            else None
        )
        return page, has_more, next_cursor

    @classmethod
    def _shougang_portal_search_cursor_context(
        cls,
        req: ShougangPortalFileSearchReq,
        space_ids: list[int],
    ) -> str:
        payload = {
            "q": str(req.q or "").strip(),
            "sort": str(req.sort or "relevance"),
            "space_ids": sorted({int(space_id) for space_id in space_ids if int(space_id) > 0}),
            "tag": str(req.tag or ""),
            "file_ext": str(req.file_ext or "").strip().lower().lstrip("."),
            "document_type": cls._normalize_shougang_document_type_code(req.document_type),
            "file_subcategory_code": (cls._normalize_shougang_file_subcategory_code(req.file_subcategory_code)),
            "business_domain_code": (cls._normalize_shougang_portal_business_domain_code(req.business_domain_code)),
            "rerank_model_id": str(req.rerank_model_id or "").strip(),
            "discovery_scope": str(req.discovery_scope),
        }
        signature = hashlib.sha256(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()[:16]
        return f"shougang_portal_search|{signature}"

    def _set_shougang_portal_search_top_result_debug(
        self,
        candidates: list[PortalFileCandidate],
        file_map: dict[int, KnowledgeFile],
    ) -> None:
        perf = _get_portal_search_perf()
        if perf is None:
            return
        top_results: list[dict[str, Any]] = []
        for index, candidate in enumerate(candidates[:5], start=1):
            file = file_map.get(candidate.file_id)
            top_results.append(
                {
                    "rank": index,
                    "file_id": candidate.file_id,
                    "knowledge_id": candidate.knowledge_id,
                    "file_name": str(getattr(file, "file_name", "") or ""),
                    "es_rank": candidate.es_best_rank,
                    "vector_rank": candidate.vector_best_rank,
                    "es_score": candidate.es_best_score,
                    "vector_score": candidate.vector_best_score,
                    "fusion_score": round(float(candidate.fusion_score or 0.0), 6),
                    "rerank_score": candidate.rerank_score,
                    "title_match_tier": candidate.title_match_tier,
                    "title_match_score": candidate.title_match_score,
                    "title_match_reason": candidate.title_match_reason,
                }
            )
        perf.top_results = top_results

    @staticmethod
    def _get_shougang_portal_file_update_timestamp(file: KnowledgeFile | None) -> float:
        value = getattr(file, "update_time", None) if file else None
        if isinstance(value, datetime):
            return value.timestamp()
        if isinstance(value, str) and value:
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except ValueError:
                return 0.0
        return 0.0

    async def _map_shougang_portal_candidate_items(
        self,
        *,
        candidates: list[PortalFileCandidate],
        file_map: dict[int, KnowledgeFile],
        spaces: list[Knowledge],
        file_ext: str | None,
        document_type: str | None,
        file_subcategory_code: str | None,
        business_domain_code: str | None,
        search_context=None,
    ) -> list[ShougangPortalFileItemResp]:
        ordered_files = [file_map[candidate.file_id] for candidate in candidates if candidate.file_id in file_map]
        if not ordered_files:
            return []
        ordered_files = self._filter_shougang_portal_files_by_subcategory_code(ordered_files, file_subcategory_code)
        if not ordered_files:
            return []
        ordered_files = self._filter_shougang_portal_files_by_business_domain_code(ordered_files, business_domain_code)
        if not ordered_files:
            return []
        ordered_file_ids = {int(file.id) for file in ordered_files if file.id is not None}
        space_name_map = {int(space.id): str(space.name or space.id) for space in spaces}
        enriched_items = await self._handle_file_folder_extra_info(
            ordered_files,
            **({"search_context": search_context} if search_context is not None else {}),
        )
        folder_path_map, source_path_map = await self._resolve_shougang_portal_source_paths(
            enriched_items, **({"search_context": search_context} if search_context is not None else {})
        )
        item_map: dict[int, ShougangPortalFileItemResp] = {}
        for item in enriched_items:
            space_id = int(item.get("knowledge_id") or 0)
            item["knowledge_name"] = space_name_map.get(space_id, str(space_id))
            item_id = int(item.get("id") or 0)
            item["folder_path"] = folder_path_map.get(item_id, "")
            item["source_path"] = source_path_map.get(item_id, "")
            if self._is_shougang_portal_file_item(item, file_ext, document_type, file_subcategory_code):
                item_map[item_id] = self._map_shougang_portal_file_item(space_id, item)
        return [
            item_map[candidate.file_id]
            for candidate in candidates
            if candidate.file_id in ordered_file_ids and candidate.file_id in item_map
        ]

    @staticmethod
    def _build_shougang_portal_search_response(
        items: list[ShougangPortalFileItemResp],
        *,
        limit: int = PORTAL_SEARCH_FINAL_LIMIT,
        has_more: bool = False,
        next_cursor: str | None = None,
    ) -> dict:
        final_items = items[:limit]
        return {
            "data": [item.model_dump(mode="json") for item in final_items],
            "has_more": has_more,
            "next_cursor": next_cursor,
        }

    def _build_shougang_portal_cursor_response(
        self,
        items: list[ShougangPortalFileItemResp],
        has_more: bool,
        next_cursor: str | None,
        *,
        total: int | None = None,
    ) -> dict:
        payload = {
            "data": [item.model_dump(mode="json") for item in items],
            "has_more": has_more,
            "next_cursor": next_cursor,
        }
        if total is not None:
            payload["total"] = total
        discovery = getattr(self, "_portal_discovery_result", None)
        if discovery is not None:
            payload["discovery_snapshot"] = discovery.snapshot
        return payload

    @staticmethod
    def _build_shougang_portal_qa_paged_response(
        items: list[ShougangPortalFileItemResp],
        page: int,
        page_size: int,
    ) -> dict:
        safe_page = max(int(page or 1), 1)
        safe_page_size = min(max(int(page_size or 20), 1), 100)
        start = (safe_page - 1) * safe_page_size
        page_items = items[start : start + safe_page_size]
        return {
            "data": [item.model_dump(mode="json") for item in page_items],
            "total": len(items),
            "page": safe_page,
            "page_size": safe_page_size,
        }

    @classmethod
    def _shougang_portal_file_cursor_context(
        cls,
        req: ShougangPortalFileBrowseReq,
        space_ids: list[int],
    ) -> str:
        payload = {
            "sort": req.sort or "relevance",
            "space_ids": sorted({int(space_id) for space_id in space_ids if int(space_id) > 0}),
            "tag": str(req.tag or ""),
            "filter_tag": str(req.filter_tag or ""),
            "file_ext": str(req.file_ext or "").strip().lower().lstrip("."),
            "document_type": cls._normalize_shougang_document_type_code(req.document_type),
            "file_subcategory_code": cls._normalize_shougang_file_subcategory_code(req.file_subcategory_code),
            "business_domain_code": cls._normalize_shougang_portal_business_domain_code(req.business_domain_code),
            "recommendation": str(req.recommendation or "").strip(),
        }
        signature = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()[:16]
        return f"shougang_portal_files|{signature}"

    @classmethod
    def _shougang_portal_advanced_file_cursor_context(
        cls,
        req: ShougangPortalAdvancedFileSearchReq,
        space_ids: list[int],
    ) -> str:
        payload = {
            "sort": req.sort or "updated_at_desc",
            "space_ids": sorted({int(space_id) for space_id in space_ids if int(space_id) > 0}),
            "tag": str(req.tag or ""),
            "file_ext": str(req.file_ext or "").strip().lower().lstrip("."),
            "document_type": cls._normalize_shougang_document_type_code(req.document_type),
            "file_subcategory_code": cls._normalize_shougang_file_subcategory_code(req.file_subcategory_code),
            "business_domain_code": cls._normalize_shougang_portal_business_domain_code(req.business_domain_code),
            "all_keywords": str(req.all_keywords or ""),
            "exact_phrase": str(req.exact_phrase or ""),
            "any_keywords": str(req.any_keywords or ""),
            "exclude_keywords": str(req.exclude_keywords or ""),
            "search_field": req.search_field,
            "updated_from": req.updated_from.isoformat() if req.updated_from else "",
            "updated_to": req.updated_to.isoformat() if req.updated_to else "",
        }
        signature = hashlib.sha256(
            json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()[:16]
        return f"shougang_portal_advanced_files|{signature}"

    @classmethod
    def _shougang_portal_hot_read_cursor_context(
        cls,
        req: ShougangPortalFileBrowseReq,
        space_ids: list[int],
    ) -> str:
        payload = {
            "recommendation": SHOUGANG_PORTAL_RECOMMENDATION_LATEST_SELECTED,
            "space_ids": sorted({int(space_id) for space_id in space_ids if int(space_id) > 0}),
            "file_ext": str(req.file_ext or "").strip().lower().lstrip("."),
            "document_type": cls._normalize_shougang_document_type_code(req.document_type),
            "file_subcategory_code": cls._normalize_shougang_file_subcategory_code(req.file_subcategory_code),
            "business_domain_code": cls._normalize_shougang_portal_business_domain_code(req.business_domain_code),
        }
        signature = hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()[:16]
        return f"shougang_portal_hot_read_files|{signature}"

    @staticmethod
    def _encode_shougang_portal_file_cursor(file: KnowledgeFile, context: str) -> str:
        from bisheng.common.cursor import encode_cursor

        return encode_cursor((file.update_time, int(file.id)), context=context)

    @staticmethod
    def _is_shougang_portal_latest_selected_home_section(section: Any) -> bool:
        return (
            str(getattr(section, "recommendation", "") or "").strip() == SHOUGANG_PORTAL_RECOMMENDATION_LATEST_SELECTED
        )

    @staticmethod
    def _is_shougang_portal_latest_selected_recommendation(recommendation: str | None) -> bool:
        return str(recommendation or "").strip() == SHOUGANG_PORTAL_RECOMMENDATION_LATEST_SELECTED

    async def _get_shougang_portal_public_search_spaces(
        self,
        requested_space_ids: list[int] | None = None,
    ) -> list[Knowledge]:
        """Resolve the current tenant's public spaces without user permission checks."""
        public_space_ids = await KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.PUBLIC)
        unique_space_ids = list(dict.fromkeys(int(space_id) for space_id in public_space_ids if int(space_id) > 0))
        requested_ids = {int(space_id) for space_id in (requested_space_ids or []) if int(space_id) > 0}
        if requested_ids:
            unique_space_ids = [space_id for space_id in unique_space_ids if space_id in requested_ids]
        if not unique_space_ids:
            return []

        spaces = await KnowledgeDao.async_get_spaces_by_ids(unique_space_ids, order_by="update_time")
        space_map = {
            int(space.id): space
            for space in spaces
            if space.id is not None and int(space.type) == KnowledgeTypeEnum.SPACE.value
        }
        return [space_map[space_id] for space_id in unique_space_ids if space_id in space_map]

    async def _get_shougang_portal_request_spaces(
        self,
        *,
        requested_space_ids: list[int],
        space_level: KnowledgeSpaceLevelEnum | None,
        discovery_scope: str,
    ) -> list[Knowledge]:
        if discovery_scope == "legacy":
            return await self._get_shougang_portal_visible_search_spaces(
                requested_space_ids,
                space_level,
            )
        if discovery_scope in {"portal_public", "portal_configured", "portal_enabled"}:
            discovery = await self.resolve_portal_discovery(scope=discovery_scope)
            allowed_ids = set(discovery.query_space_ids)
            requested_ids = list(dict.fromkeys(int(space_id) for space_id in requested_space_ids if int(space_id) > 0))
            ordered_ids = (
                [space_id for space_id in requested_ids if space_id in allowed_ids]
                if requested_ids
                else list(discovery.query_space_ids)
            )
            if space_level is not None:
                expected_kinds = {
                    KnowledgeSpaceLevelEnum.PUBLIC: {"public"},
                    KnowledgeSpaceLevelEnum.DEPARTMENT: {"department"},
                    KnowledgeSpaceLevelEnum.TEAM: {"team", "clinic"},
                    KnowledgeSpaceLevelEnum.TEAM_KS: {"clinic"},
                    KnowledgeSpaceLevelEnum.PERSONAL: {"personal"},
                }.get(space_level, set())
                ordered_ids = [
                    space_id for space_id in ordered_ids if discovery.space_kind_by_id.get(space_id) in expected_kinds
                ]
            if not ordered_ids:
                return []
            spaces = await KnowledgeDao.async_get_spaces_by_ids(
                ordered_ids,
                order_by="update_time",
            )
            space_map = {
                int(space.id): space
                for space in spaces
                if space.id is not None and int(space.type) == KnowledgeTypeEnum.SPACE.value
            }
            public_can_download = "download_file" in default_permission_ids_for_relation("viewer")
            for space_id in ordered_ids:
                self._portal_space_download_map[space_id] = (
                    public_can_download if discovery.space_kind_by_id.get(space_id) == "public" else False
                )
            return [space_map[space_id] for space_id in ordered_ids if space_id in space_map]
        if discovery_scope not in {"public", "public_and_department"}:
            return []

        public_space_ids = await KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.PUBLIC)
        department_space_ids: set[int] = set()
        if discovery_scope == "public_and_department":
            if requested_space_ids:
                candidate_department_ids = {int(space_id) for space_id in requested_space_ids if int(space_id) > 0}
            else:
                candidate_department_ids = {
                    int(binding.space_id) for binding in await DepartmentKnowledgeSpaceDao.aget_all()
                }
            department_space_ids = await self._get_valid_department_space_ids(candidate_department_ids)

        allowed_ids = {int(space_id) for space_id in public_space_ids if int(space_id) > 0} | department_space_ids
        requested_ids = list(dict.fromkeys(int(space_id) for space_id in requested_space_ids if int(space_id) > 0))
        legacy_space_map: dict[int, Knowledge] = {}
        if requested_ids and discovery_scope == "public_and_department":
            legacy_candidate_ids = [space_id for space_id in requested_ids if space_id not in allowed_ids]
            if legacy_candidate_ids:
                legacy_spaces = await self._get_shougang_portal_visible_search_spaces(
                    legacy_candidate_ids,
                    space_level,
                )
                legacy_space_map = {int(space.id): space for space in legacy_spaces if space.id is not None}
        if requested_ids:
            ordered_ids = [
                space_id for space_id in requested_ids if space_id in allowed_ids or space_id in legacy_space_map
            ]
        else:
            ordered_ids = list(
                dict.fromkeys(
                    [
                        *[int(space_id) for space_id in public_space_ids if int(space_id) > 0],
                        *sorted(department_space_ids),
                    ]
                )
            )
        if space_level == KnowledgeSpaceLevelEnum.PUBLIC:
            ordered_ids = [space_id for space_id in ordered_ids if space_id not in department_space_ids]
        elif space_level == KnowledgeSpaceLevelEnum.DEPARTMENT:
            ordered_ids = [space_id for space_id in ordered_ids if space_id in department_space_ids]
        elif space_level is not None:
            ordered_ids = [space_id for space_id in ordered_ids if space_id in legacy_space_map]
        if not ordered_ids:
            return []

        spaces = await KnowledgeDao.async_get_spaces_by_ids(
            ordered_ids,
            order_by="update_time",
        )
        space_map = {
            int(space.id): space
            for space in spaces
            if space.id is not None and int(space.type) == KnowledgeTypeEnum.SPACE.value
        }
        space_map.update(legacy_space_map)
        public_can_download = "download_file" in default_permission_ids_for_relation("viewer")
        for space_id in ordered_ids:
            if space_id in allowed_ids:
                self._portal_space_download_map[space_id] = (
                    public_can_download if space_id not in department_space_ids else False
                )
        return [space_map[space_id] for space_id in ordered_ids if space_id in space_map]

    @classmethod
    async def _get_valid_department_space_ids(
        cls,
        space_ids: set[int],
    ) -> set[int]:
        if not space_ids:
            return set()
        ordered_space_ids = sorted(int(space_id) for space_id in space_ids if int(space_id) > 0)
        scopes = await KnowledgeSpaceScopeDao.aget_map_by_space_ids(ordered_space_ids)
        bindings = await DepartmentKnowledgeSpaceDao.aget_by_space_ids(ordered_space_ids)
        binding_map = {int(binding.space_id): binding for binding in bindings}
        department_ids = {int(binding.department_id) for binding in bindings}
        departments = await DepartmentDao.aget_by_ids(sorted(department_ids))
        department_map = {int(department.id): department for department in departments}
        valid_space_ids: set[int] = set()
        for space_id in ordered_space_ids:
            scope = scopes.get(space_id)
            binding = binding_map.get(space_id)
            if scope is None or binding is None:
                continue
            department = department_map.get(int(binding.department_id))
            if department is None:
                continue
            if (
                cls._space_level_value(scope.level) != KnowledgeSpaceLevelEnum.DEPARTMENT.value
                or cls._space_level_value(scope.owner_type) != KnowledgeSpaceOwnerTypeEnum.DEPARTMENT.value
                or int(scope.owner_id) != int(binding.department_id)
                or getattr(department, "status", "active") != "active"
                or int(getattr(department, "is_deleted", 0) or 0) != 0
            ):
                continue
            tenant_ids = {
                int(value)
                for value in (
                    getattr(scope, "tenant_id", None),
                    getattr(binding, "tenant_id", None),
                    getattr(department, "tenant_id", None),
                )
                if value is not None
            }
            if len(tenant_ids) <= 1:
                valid_space_ids.add(space_id)
        return valid_space_ids

    @classmethod
    async def list_valid_department_space_options(
        cls,
        *,
        keyword: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        """返回审批配置可用的部门知识库候选

        候选与门户可发现部门库复用同一有效性判定, 避免管理端保存一个运行时
        已经失效或归属不一致的知识库 ID。
        """
        if page < 1 or page_size < 1 or page_size > 100:
            raise ValueError("invalid department knowledge space pagination")

        bindings = await DepartmentKnowledgeSpaceDao.aget_all()
        candidate_ids = {int(binding.space_id) for binding in bindings if int(getattr(binding, "space_id", 0) or 0) > 0}
        valid_ids = await cls._get_valid_department_space_ids(candidate_ids)
        if not valid_ids:
            return {
                "items": [],
                "total": 0,
                "page": page,
                "page_size": page_size,
            }

        spaces = await KnowledgeDao.async_get_spaces_by_ids(
            sorted(valid_ids),
            order_by="name",
        )
        space_map = {
            int(space.id): space
            for space in spaces
            if getattr(space, "id", None) is not None
            and int(getattr(space, "type", -1)) == KnowledgeTypeEnum.SPACE.value
        }
        binding_map = {
            int(binding.space_id): binding
            for binding in bindings
            if int(getattr(binding, "space_id", 0) or 0) in valid_ids
        }
        department_ids = sorted({int(binding.department_id) for binding in binding_map.values()})
        departments = await DepartmentDao.aget_by_ids(department_ids)
        department_map = {
            int(department.id): department for department in departments if getattr(department, "id", None) is not None
        }

        normalized_keyword = str(keyword or "").strip().casefold()
        options: list[dict[str, Any]] = []
        for space_id in valid_ids:
            space = space_map.get(space_id)
            binding = binding_map.get(space_id)
            if space is None or binding is None:
                continue
            department = department_map.get(int(binding.department_id))
            if department is None:
                continue
            space_name = str(getattr(space, "name", "") or "")
            projection = build_department_name_projection(department)
            department_name = projection.name
            search_text = " ".join(
                (
                    space_name,
                    department_name,
                    projection.short_name or "",
                    projection.display_name,
                    str(space_id),
                    str(getattr(department, "dept_id", "") or ""),
                )
            ).casefold()
            if normalized_keyword and normalized_keyword not in search_text:
                continue
            label = f"{space_name} ({projection.display_name})" if projection.display_name else space_name
            options.append(
                {
                    "value": str(space_id),
                    "label": label,
                    "department_id": int(binding.department_id),
                    "department_name": department_name,
                    "department_short_name": projection.short_name,
                    "department_display_name": projection.display_name,
                }
            )

        options.sort(
            key=lambda item: (
                str(item["label"]).casefold(),
                int(item["value"]),
            )
        )
        total = len(options)
        offset = (page - 1) * page_size
        return {
            "items": options[offset : offset + page_size],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    @classmethod
    async def is_valid_department_space_id(cls, space_id: int) -> bool:
        if int(space_id) <= 0:
            return False
        valid_ids = await cls._get_valid_department_space_ids({int(space_id)})
        if int(space_id) not in valid_ids:
            return False
        spaces = await KnowledgeDao.async_get_spaces_by_ids([int(space_id)])
        return any(
            int(getattr(space, "id", 0) or 0) == int(space_id)
            and int(getattr(space, "type", -1)) == KnowledgeTypeEnum.SPACE.value
            for space in spaces
        )

    def _accept_shougang_portal_public_files(self, files: list[KnowledgeFile]) -> list[KnowledgeFile]:
        """Accept server-scoped public files without evaluating user permissions."""
        public_can_download = "download_file" in default_permission_ids_for_relation("viewer")
        for file in files:
            self._portal_file_download_map[int(file.id)] = public_can_download
        _increment_portal_search_perf("fast_path_public_space_count", len(files))
        return files

    async def _get_shougang_portal_visible_search_spaces(
        self,
        requested_space_ids: list[int],
        space_level: KnowledgeSpaceLevelEnum | None,
    ) -> list[Knowledge]:
        cache_key = self._shougang_portal_visible_space_cache_key(requested_space_ids, space_level)
        cached = await self._get_cached_shougang_portal_visible_spaces(cache_key)
        if cached is not None:
            spaces, download_map = cached
            self._portal_space_download_map = download_map
            return spaces
        spaces, download_map = await self._compute_shougang_portal_visible_search_spaces(
            requested_space_ids, space_level
        )
        self._portal_space_download_map = download_map
        await self._set_cached_shougang_portal_visible_spaces(cache_key, spaces, download_map)
        return spaces

    def _shougang_portal_visible_space_cache_key(
        self,
        requested_space_ids: list[int],
        space_level: KnowledgeSpaceLevelEnum | None,
    ) -> tuple:
        tenant_id = getattr(self.login_user, "tenant_id", None) or get_current_tenant_id() or ""
        space_ids = tuple(dict.fromkeys(int(space_id) for space_id in requested_space_ids if int(space_id) > 0))
        return (
            str(tenant_id),
            str(self.login_user.user_id),
            space_ids,
            str(self._space_level_value(space_level) or ""),
        )

    async def _get_cached_shougang_portal_visible_spaces(
        self, cache_key: tuple
    ) -> tuple[list[Knowledge], dict[int, bool]] | None:
        try:
            async with _PORTAL_VISIBLE_SPACE_CACHE_LOCK:
                cached = _PORTAL_VISIBLE_SPACE_CACHE.get(cache_key)
                if cached is None:
                    return None
                expires_at, spaces, download_map = cached
                if expires_at <= time.monotonic():
                    _PORTAL_VISIBLE_SPACE_CACHE.pop(cache_key, None)
                    return None
                return list(spaces), dict(download_map)
        except Exception as exc:
            logger.warning("skip shougang portal visible space cache read: error={}", exc)
            return None

    async def _set_cached_shougang_portal_visible_spaces(
        self, cache_key: tuple, spaces: list[Knowledge], download_map: dict[int, bool]
    ) -> None:
        try:
            async with _PORTAL_VISIBLE_SPACE_CACHE_LOCK:
                _PORTAL_VISIBLE_SPACE_CACHE[cache_key] = (
                    time.monotonic() + _PORTAL_VISIBLE_SPACE_CACHE_TTL,
                    list(spaces),
                    dict(download_map),
                )
        except Exception as exc:
            logger.warning("skip shougang portal visible space cache write: error={}", exc)

    async def _compute_shougang_portal_visible_search_spaces(
        self,
        requested_space_ids: list[int],
        space_level: KnowledgeSpaceLevelEnum | None,
    ) -> tuple[list[Knowledge], dict[int, bool]]:
        space_ids = await self._resolve_shougang_portal_search_space_ids(requested_space_ids, space_level)
        if not space_ids:
            return [], {}
        spaces = await KnowledgeDao.async_get_spaces_by_ids(space_ids, order_by="update_time")
        space_map = {int(space.id): space for space in spaces if int(space.type) == KnowledgeTypeEnum.SPACE.value}
        ordered_spaces = [space_map[space_id] for space_id in space_ids if space_id in space_map]
        if not ordered_spaces:
            return [], {}

        is_global_admin = False
        is_admin = getattr(self.login_user, "is_admin", None)
        if callable(is_admin):
            is_global_admin = bool(is_admin())

        public_space_ids = await self._get_shougang_portal_public_space_ids(
            space_ids,
            spaces=ordered_spaces,
        )
        public_can_download = "download_file" in default_permission_ids_for_relation("viewer")
        visible_spaces: list[Knowledge] = []
        # space_id -> can_download. Public spaces use canonical viewer defaults;
        # other spaces use the same effective permission enforced by downloads.
        download_map: dict[int, bool] = {}
        permission_checks = []
        permission_spaces: list[Knowledge] = []
        for space in ordered_spaces:
            space_id = int(space.id)
            if is_global_admin or int(space.user_id or 0) == int(self.login_user.user_id):
                # Global admin / space owner: always visible and downloadable.
                visible_spaces.append(space)
                download_map[space_id] = True
                continue
            if space_id in public_space_ids:
                # Public spaces are visible by business definition. Reuse the
                # canonical public viewer permissions instead of fanning out one
                # user-specific OpenFGA lookup per space.
                visible_spaces.append(space)
                download_map[space_id] = public_can_download
                continue
            # Non-public spaces (including square-preview ones) need their real
            # effective-permission set. Square-preview spaces stay visible regardless
            # of the result, while the permission result still controls download.
            permission_spaces.append(space)
            permission_checks.append(self._get_effective_permission_ids("knowledge_space", space_id))

        if permission_checks:
            permission_results = await asyncio.gather(*permission_checks, return_exceptions=True)
            for space, permission_result in zip(permission_spaces, permission_results):
                space_id = int(space.id)
                if isinstance(permission_result, Exception):
                    logger.warning(
                        "skip shougang portal space search permission check: space_id={} error={}",
                        space.id,
                        permission_result,
                    )
                    # Preserve legacy visibility for square-preview spaces even when the
                    # permission lookup fails; download stays disabled to be safe.
                    if self._is_square_preview_space(space):
                        visible_spaces.append(space)
                    download_map[space_id] = False
                    continue
                if "view_space" in permission_result or self._is_square_preview_space(space):
                    visible_spaces.append(space)
                download_map[space_id] = "download_file" in permission_result

        visible_space_ids = {int(space.id) for space in visible_spaces}
        ordered_visible = [space for space in ordered_spaces if int(space.id) in visible_space_ids]
        visible_download_map = {int(space.id): download_map.get(int(space.id), False) for space in ordered_visible}
        return ordered_visible, visible_download_map

    async def _resolve_shougang_portal_search_space_ids(
        self,
        requested_space_ids: list[int],
        space_level: KnowledgeSpaceLevelEnum | None,
    ) -> list[int]:
        unique_space_ids = list(dict.fromkeys(int(space_id) for space_id in requested_space_ids if int(space_id) > 0))
        if not unique_space_ids:
            return []
        if space_level is None:
            return unique_space_ids
        scopes = await KnowledgeSpaceScopeDao.aget_map_by_space_ids(unique_space_ids)
        department_bindings = await DepartmentKnowledgeSpaceDao.aget_by_space_ids(unique_space_ids)
        department_space_ids = {int(binding.space_id) for binding in department_bindings}
        result = []
        for space_id in unique_space_ids:
            scope = scopes.get(space_id)
            resolved_level = (
                scope.level
                if scope
                else (
                    KnowledgeSpaceLevelEnum.DEPARTMENT
                    if space_id in department_space_ids
                    else KnowledgeSpaceLevelEnum.PERSONAL
                )
            )
            if resolved_level == space_level:
                result.append(space_id)
        return result

    async def _get_shougang_portal_tag_file_ids(self, space_ids: list[int], tag_name: str | None) -> list[int] | None:
        if not tag_name:
            return None
        tag_ids: list[int] = []
        for space_id in space_ids:
            tag_ids.extend(await TagLibraryTagService.resolve_tag_ids_by_name_for_space(space_id, tag_name))
        tag_ids = list(dict.fromkeys(tag_ids))
        if not tag_ids:
            return []
        resources = await TagDao.aget_resources_by_tags(tag_ids, ResourceTypeEnum.SPACE_FILE)
        file_ids: list[int] = []
        for resource in resources:
            resource_id = str(resource.resource_id or "")
            if resource_id.isdigit():
                file_ids.append(int(resource_id))
        return list(dict.fromkeys(file_ids))

    async def _get_shougang_portal_tag_ids_for_spaces(
        self,
        space_ids: list[int],
        tag_name: str | None,
    ) -> list[int] | None:
        if not tag_name:
            return None
        tag_ids: list[int] = []
        for space_id in space_ids:
            tag_ids.extend(
                await TagLibraryTagService.resolve_tag_ids_by_name_for_space(
                    space_id,
                    tag_name,
                )
            )
        return list(dict.fromkeys(int(tag_id) for tag_id in tag_ids if int(tag_id) > 0))

    async def _get_shougang_portal_keyword_file_ids(
        self,
        *,
        spaces: list[Knowledge],
        keyword: str | None,
        filter_file_ids: list[int] | None,
    ) -> list[int]:
        from bisheng.knowledge.domain.services.shared_space_file_queries import search_shared_space_file_ids

        return await search_shared_space_file_ids(
            spaces=spaces,
            keyword=keyword,
            filter_file_ids=filter_file_ids,
        )

    async def _filter_shougang_portal_visible_files(
        self,
        files: list[KnowledgeFile],
        *,
        spaces: list[Knowledge] | None = None,
        search_context=None,
    ) -> list[KnowledgeFile]:
        if search_context is not None:
            return await search_context.filter_visible(self, files)
        grouped_files: dict[int, list[KnowledgeFile]] = {}
        for file in files:
            grouped_files.setdefault(int(file.knowledge_id), []).append(file)

        public_space_ids = await self._get_shougang_portal_public_space_ids(
            list(grouped_files.keys()),
            spaces=spaces,
        )
        department_space_ids = await self._get_valid_department_space_ids(set(grouped_files) - public_space_ids)
        portal_space_kind_map = getattr(self, "_portal_space_kind_map", {})
        guarded_space_ids = department_space_ids | {
            space_id for space_id in grouped_files if portal_space_kind_map.get(space_id) in {"department", "clinic"}
        }
        for space_id, items in grouped_files.items():
            if space_id in getattr(self, "_portal_grant_parent_space_ids", set()):
                discovery = getattr(self, "_portal_discovery_result", None)
                has_full_space_access = bool(
                    discovery
                    and (
                        space_id in discovery.discoverable_space_ids
                        or space_id in discovery.explicitly_visible_space_ids
                    )
                )
                if not has_full_space_access:
                    items = [
                        item for item in items if int(item.id) in getattr(self, "_portal_explicit_file_ids", set())
                    ]
                    grouped_files[space_id] = items
        guarded_files = [
            file
            for space_id, items in grouped_files.items()
            if space_id in guarded_space_ids and space_id not in public_space_ids
            for file in items
        ]
        decisions = {}
        if guarded_files:
            access_service = self.department_file_view_access_service
            if access_service is None:
                logger.error("department file access service missing for portal batch")
            else:
                try:
                    decisions = await access_service.evaluate_files(login_user=self.login_user, files=guarded_files)
                except Exception as exc:
                    logger.warning("retry department portal access by space after batch failure: error={}", exc)
                    # 异常时恢复原来的逐库隔离，避免一个库失败影响其他库。
                    for space_id, items in grouped_files.items():
                        if not items or space_id not in guarded_space_ids or space_id in public_space_ids:
                            continue
                        try:
                            decisions.update(
                                await access_service.evaluate_files(login_user=self.login_user, files=items)
                            )
                        except Exception as space_exc:
                            logger.warning(
                                "skip department portal files after access failure: space_id={} error={}",
                                space_id,
                                space_exc,
                            )
        visible_files: list[KnowledgeFile] = []
        for space_id, items in grouped_files.items():
            if not items:
                continue
            if space_id in public_space_ids:
                visible_files.extend(items)
                _increment_portal_search_perf("fast_path_public_space_count", len(items))
                # 公共库:下载权限统一按公共 viewer 默认,每库算一次
                public_perms = await self._public_space_viewer_permission_ids([("knowledge_space", space_id)])
                public_can_download = "download_file" in public_perms
                for _pf in items:
                    self._portal_file_download_map[int(_pf.id)] = public_can_download
                continue
            if space_id in guarded_space_ids:
                for file in items:
                    decision = decisions.get(int(file.id))
                    if decision is None or decision.status not in {
                        "allowed",
                        "approval_required",
                    }:
                        continue
                    self._portal_file_access_decision_map[int(file.id)] = decision
                    self._portal_file_download_map[int(file.id)] = bool(decision.can_download)
                    visible_files.append(file)
                continue
            try:
                visible_files.extend(await self._filter_visible_child_items(items, space_id=space_id))
            except Exception as exc:
                logger.warning("skip shougang portal file visibility check: space_id={} error={}", space_id, exc)
        return visible_files

    async def _filter_shougang_portal_search_files(
        self,
        files: list[KnowledgeFile],
        *,
        spaces: list[Knowledge] | None = None,
        defer_department_access: bool = False,
    ) -> list[KnowledgeFile]:
        """Filter search candidates while deferring department access until interaction."""
        if not files:
            return []
        if not defer_department_access:
            return await self._filter_shougang_portal_visible_files(
                files,
                spaces=spaces,
            )

        space_ids = {int(file.knowledge_id) for file in files}
        public_space_ids = await self._get_shougang_portal_public_space_ids(
            list(space_ids),
            spaces=spaces,
        )
        department_space_ids = await self._get_valid_department_space_ids(space_ids - public_space_ids)
        portal_space_kind_map = getattr(self, "_portal_space_kind_map", {})
        guarded_space_ids = department_space_ids | {
            space_id for space_id in space_ids if portal_space_kind_map.get(space_id) in {"department", "clinic"}
        }

        public_files: list[KnowledgeFile] = []
        department_files: list[KnowledgeFile] = []
        guarded_files: list[KnowledgeFile] = []
        for file in files:
            space_id = int(file.knowledge_id)
            if space_id in public_space_ids:
                public_files.append(file)
            elif space_id in guarded_space_ids:
                discovery = getattr(self, "_portal_discovery_result", None)
                grant_only = bool(
                    space_id in getattr(self, "_portal_grant_parent_space_ids", set())
                    and discovery
                    and space_id not in discovery.discoverable_space_ids
                    and space_id not in discovery.explicitly_visible_space_ids
                )
                if not grant_only or int(file.id) in getattr(
                    self,
                    "_portal_explicit_file_ids",
                    set(),
                ):
                    department_files.append(file)
            else:
                guarded_files.append(file)

        accepted_ids: set[int] = set()
        if public_files:
            accepted_ids.update(int(file.id) for file in self._accept_shougang_portal_public_files(public_files))
        for file in department_files:
            file_id = int(file.id)
            self._portal_unchecked_department_file_ids.add(file_id)
            self._portal_file_download_map[file_id] = False
            accepted_ids.add(file_id)
        if guarded_files:
            accepted_ids.update(
                int(file.id)
                for file in await self._filter_shougang_portal_visible_files(
                    guarded_files,
                    spaces=spaces,
                )
            )
        return [file for file in files if int(file.id) in accepted_ids]

    async def _get_shougang_portal_public_space_ids(
        self,
        space_ids: list[int],
        *,
        spaces: list[Knowledge] | None = None,
        search_context=None,
    ) -> set[int]:
        unique_space_ids = list(dict.fromkeys(int(space_id) for space_id in space_ids if int(space_id) > 0))
        if not unique_space_ids:
            return set()

        unresolved = set(unique_space_ids)
        public_space_ids: set[int] = set()
        for space in spaces or []:
            space_id = int(space.id)
            if space_id not in unresolved:
                continue
            space_level = getattr(space, "space_level", None)
            if self._space_level_value(space_level) == KnowledgeSpaceLevelEnum.PUBLIC.value:
                public_space_ids.add(space_id)
                unresolved.discard(space_id)
            elif space_level is not None:
                unresolved.discard(space_id)

        if unresolved:
            try:
                scopes = (
                    await search_context.ensure("scopes", unresolved)
                    if search_context is not None
                    else await KnowledgeSpaceScopeDao.aget_map_by_space_ids(list(unresolved))
                )
            except Exception as exc:
                logger.warning("skip shougang portal public fast path scope lookup: error={}", exc)
                return public_space_ids
            for space_id in unresolved:
                scope = scopes.get(space_id)
                if scope and self._space_level_value(scope.level) == KnowledgeSpaceLevelEnum.PUBLIC.value:
                    public_space_ids.add(space_id)
        return public_space_ids

    @staticmethod
    def _space_level_value(space_level: Any) -> Any:
        return getattr(space_level, "value", space_level)

    async def _get_shougang_portal_tag_ids(self, space_id: int, tag_name: str | None) -> list[int] | None:
        if not tag_name:
            return None
        return await TagLibraryTagService.resolve_tag_ids_by_name_for_space(space_id, tag_name)

    def _is_shougang_portal_file_item(
        self,
        item: dict,
        file_ext: str | None,
        document_type: str | None = None,
        file_subcategory_code: str | None = None,
    ) -> bool:
        if int(item.get("file_type", -1)) != FileType.FILE.value:
            return False
        file_name = str(item.get("file_name") or "")
        if file_ext and self._get_file_ext(file_name) != file_ext.strip().lower().lstrip("."):
            return False
        normalized_document_type = self._normalize_shougang_document_type_code(document_type)
        if normalized_document_type and self._get_shougang_document_type_code(item) != normalized_document_type:
            return False
        normalized_file_subcategory_code = self._normalize_shougang_file_subcategory_code(file_subcategory_code)
        if (
            normalized_file_subcategory_code
            and self._get_shougang_file_subcategory_code(item) != normalized_file_subcategory_code
        ):
            return False
        return True

    def _get_portal_file_access_state(self, file_id: int) -> tuple[bool, str]:
        access_decision = self._portal_file_access_decision_map.get(file_id)
        access_unchecked = file_id in getattr(
            self,
            "_portal_unchecked_department_file_ids",
            set(),
        )
        is_department_file = access_decision is not None or access_unchecked
        content_access = (
            str(access_decision.status)
            if access_decision is not None
            else "check_required"
            if access_unchecked
            else "allowed"
        )
        return is_department_file, content_access

    def _map_shougang_portal_file_item(self, space_id: int, item: dict) -> ShougangPortalFileItemResp:
        file_name = str(item.get("file_name") or "")
        file_id = int(item.get("id") or 0)
        capability_payload = item.get("capabilities") if isinstance(item.get("capabilities"), dict) else {}
        access_decision = self._portal_file_access_decision_map.get(file_id)
        is_department_file, content_access = self._get_portal_file_access_state(file_id)
        content_allowed = content_access == "allowed"
        discovery = getattr(self, "_portal_discovery_result", None)
        safe_metadata_only = bool(
            not content_allowed
            and (
                access_decision is not None
                or (discovery is not None and space_id not in discovery.explicitly_visible_space_ids)
            )
        )
        space_kind = getattr(self, "_portal_space_kind_map", {}).get(space_id)
        is_clinic = space_kind == "clinic"
        resolved_space_level = (
            KnowledgeSpaceLevelEnum.TEAM
            if is_clinic
            else KnowledgeSpaceLevelEnum(space_kind)
            if space_kind
            in {
                "public",
                "department",
                "team",
                "personal",
            }
            else KnowledgeSpaceLevelEnum.DEPARTMENT
            if is_department_file
            else None
        )
        tag_infos = [
            {
                "tag_name": str(tag.get("name")),
                "resource_type": str(tag.get("resource_type") or ""),
            }
            for tag in item.get("tags") or []
            if isinstance(tag, dict) and tag.get("name")
        ]
        return ShougangPortalFileItemResp(
            id=file_id,
            space_id=space_id,
            title=Path(file_name).stem or file_name,
            summary=str(item.get("abstract") or ""),
            source=str(item.get("knowledge_name") or item.get("space_name") or space_id),
            updated_at=self._serialize_datetime(item.get("update_time")),
            tag_infos=tag_infos,
            file_ext=self._get_file_ext(file_name),
            file_size=(str(item.get("file_size") or "") if not safe_metadata_only else ""),
            file_encoding=(
                str(
                    item.get("file_encoding")
                    or item.get("fileEncoding")
                    or item.get("document_code")
                    or item.get("file_no")
                    or ""
                )
                if not safe_metadata_only
                else ""
            ),
            file_subcategory_code=self._get_shougang_file_subcategory_code(item),
            folder_path=str(item.get("folder_path") or ""),
            source_path=(str(item.get("source_path") or "") if not safe_metadata_only else ""),
            can_download=bool(
                capability_payload.get("can_download", False)
                if capability_payload
                else self._portal_file_download_map.get(file_id, False)
            )
            if content_allowed
            else False,
            content_access=content_access,
            access_source=(
                str(access_decision.source)
                if access_decision is not None and access_decision.source is not None
                else None
            ),
            is_department_file=is_department_file,
            space_level=resolved_space_level,
            is_clinic=is_clinic,
            entry_type=str(item.get("entry_type") or "normal"),
            entry_status=str(item.get("entry_status") or "active"),
            distribution_invalid_reason=item.get("distribution_invalid_reason"),
            canonical_document_id=(
                int(item["canonical_document_id"]) if item.get("canonical_document_id") is not None else None
            ),
            canonical_version_id=(
                int(item["canonical_version_id"]) if item.get("canonical_version_id") is not None else None
            ),
            manager_file_id=(
                int(item["manager_file_id"])
                if item.get("manager_file_id") is not None and capability_payload.get("can_edit_content", False)
                else None
            ),
            manager_space_id=(int(item["manager_space_id"]) if item.get("manager_space_id") is not None else None),
            desired_content_generation=int(item.get("desired_content_generation") or 0),
            applied_content_generation=int(item.get("applied_content_generation") or 0),
            desired_entry_generation=int(item.get("desired_entry_generation") or 0),
            applied_entry_generation=int(item.get("applied_entry_generation") or 0),
            projection_status=str(item.get("projection_status") or "ready"),
            projection_ready=bool(item.get("projection_ready", True)),
            capabilities=capability_payload,
        )

    @staticmethod
    def _get_file_ext(file_name: str) -> str:
        suffix = Path(file_name).suffix.lower()
        return suffix[1:] if suffix.startswith(".") else suffix

    @staticmethod
    def _serialize_datetime(value) -> str:
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, str):
            return value
        return ""

    @staticmethod
    def _sort_shougang_portal_file_items(
        items: list[ShougangPortalFileItemResp],
        sort: str,
        keyword: str | None,
    ) -> list[ShougangPortalFileItemResp]:
        if KnowledgeSpaceService._shougang_portal_order_sort(sort) == "asc":
            return sorted(items, key=lambda item: item.updated_at)
        if KnowledgeSpaceService._is_shougang_portal_updated_at_sort(sort) or not keyword:
            return sorted(items, key=lambda item: item.updated_at, reverse=True)
        keyword_lower = keyword.lower()

        def score(item: ShougangPortalFileItemResp) -> tuple[int, str]:
            title = item.title.lower()
            summary = item.summary.lower()
            tags = [
                tag_text.lower()
                for tag_text in (KnowledgeSpaceService._shougang_portal_tag_text(tag) for tag in item.tag_infos)
                if tag_text
            ]
            hit_score = 0
            if title == keyword_lower:
                hit_score += 4
            if keyword_lower in title:
                hit_score += 3
            if keyword_lower in summary:
                hit_score += 2
            if any(keyword_lower in tag for tag in tags):
                hit_score += 1
            return hit_score, item.updated_at

        return sorted(items, key=score, reverse=True)

    @staticmethod
    def _is_shougang_portal_updated_at_sort(sort: str) -> bool:
        return sort in {"updated_at", "updated_at_desc", "updated_at_asc"}

    @staticmethod
    def _shougang_portal_order_sort(sort: str) -> str:
        return "asc" if sort == "updated_at_asc" else "desc"

    @staticmethod
    def _normalize_shougang_document_type_code(value: Any) -> str:
        return str(value or "").strip().upper()

    @staticmethod
    def _normalize_shougang_file_subcategory_code(value: Any) -> str:
        return str(value or "").strip().upper()

    @classmethod
    def _filter_shougang_portal_files_by_document_type(
        cls,
        files: list[KnowledgeFile],
        document_type: str | None,
    ) -> list[KnowledgeFile]:
        normalized = cls._normalize_shougang_document_type_code(document_type)
        if not normalized:
            return files
        return [file for file in files if cls._get_shougang_document_type_code(file) == normalized]

    @classmethod
    def _filter_shougang_portal_files_by_subcategory_code(
        cls,
        files: list[KnowledgeFile],
        file_subcategory_code: str | None,
    ) -> list[KnowledgeFile]:
        normalized = cls._normalize_shougang_file_subcategory_code(file_subcategory_code)
        if not normalized:
            return files
        return [file for file in files if cls._get_shougang_file_subcategory_code(file) == normalized]

    @classmethod
    def _filter_shougang_portal_files_by_business_domain_code(
        cls,
        files: list[KnowledgeFile],
        business_domain_code: str | None,
    ) -> list[KnowledgeFile]:
        normalized = cls._normalize_shougang_portal_business_domain_code(business_domain_code)
        if not normalized:
            return files
        return [file for file in files if cls._get_shougang_business_domain_code(file) == normalized]

    @classmethod
    def _get_shougang_business_domain_code(cls, item: Any) -> str:
        _, business_domain_code = cls._parse_shougang_file_encoding_codes(item)
        return business_domain_code

    @classmethod
    def _get_shougang_document_type_code(cls, item: Any) -> str:
        document_type_code, _ = cls._parse_shougang_file_encoding_codes(item)
        return document_type_code

    @classmethod
    def _get_shougang_file_subcategory_code(cls, item: Any) -> str:
        if isinstance(item, dict):
            return cls._normalize_shougang_file_subcategory_code(
                item.get("file_subcategory_code") or item.get("fileSubcategoryCode")
            )
        return cls._normalize_shougang_file_subcategory_code(getattr(item, "file_subcategory_code", None))

    @classmethod
    def _parse_shougang_file_encoding_codes(cls, item: Any) -> tuple[str, str]:
        return parse_shougang_file_encoding_codes(item)

    @staticmethod
    def _get_shougang_file_encoding(item: Any) -> str:
        if isinstance(item, dict):
            return str(
                item.get("file_encoding")
                or item.get("fileEncoding")
                or item.get("document_code")
                or item.get("file_no")
                or ""
            )
        return str(getattr(item, "file_encoding", "") or "")

    @staticmethod
    def _shougang_portal_tag_text(tag: Any) -> str:
        if isinstance(tag, str):
            return tag
        if isinstance(tag, dict):
            return str(tag.get("tag_name") or tag.get("name") or "")
        return str(getattr(tag, "tag_name", None) or getattr(tag, "name", None) or "")

    async def delete_space(self, space_id: int, *, force: bool = False, migrate_free_space: bool = True) -> None:
        """Delete a knowledge space and all of its cascaded resources.

        ``force=True`` is a system-maintenance bypass (used by the personal-space
        cleanup script): it skips the 我的收藏/个人库 protection guards, skips the
        caller permission check, skips 自由库迁移, and suppresses the per-owner
        "space deleted" notification so a bulk cleanup does not spam users. It
        must never be reachable from a user-facing API.

        ``migrate_free_space=False`` skips the free-space migration guard so the
        migration worker can delete the source space after copying without
        re-triggering the guard (avoids recursion).
        """
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await _require_not_write_frozen(int(getattr(space, "tenant_id", None) or DEFAULT_TENANT_ID))
        if not force:
            if getattr(space, "is_favorite", False):
                raise FavoriteSpaceProtectedError()
            scope = await KnowledgeSpaceScopeDao.aget_by_space_id(space_id)
            if scope is not None and scope.level == KnowledgeSpaceLevelEnum.PERSONAL:
                raise PersonalSpaceProtectedError()
            await self._require_permission_id("knowledge_space", space_id, "delete_space")
            # B5.2: tenant-routed shared-storage SPACE must not be deleted while
            # it holds active MANAGER entries that are the canonical content
            # owner for documents distributed to other spaces. Deleting the
            # manager would orphan the shared-store content projection (risk R7:
            # shared store lifecycle is not per-space).
            #
            # Checked here rather than after the free-space branch below: that
            # branch hands the delete to a Celery task and returns, so the caller
            # was told the delete succeeded and only found out otherwise when the
            # space reappeared in the list. One indexed LIMIT 1 up front buys an
            # honest error instead.
            await self._require_no_active_shared_managers(space)
            if migrate_free_space:
                decision = await FreeSpaceMigrationService.pre_delete_guard(space)
                if decision.action == "block":
                    raise {
                        "target_not_found": FreeSpaceMigrationTargetNotFoundError,
                        "ambiguous_target": DepartmentKnowledgeSpaceAmbiguousError,
                        "embedding_mismatch": FreeSpaceMigrationEmbeddingMismatchError,
                        "migrating": FreeSpaceMigratingError,
                    }.get(decision.reason, FreeSpaceMigrationTargetNotFoundError)()
                if decision.action == "migrate":
                    await KnowledgeDao.async_update_state(
                        knowledge_id=space_id,
                        state=KnowledgeState.COPYING,
                    )
                    try:
                        _get_space_migrate_task().delay(
                            {
                                "source_id": space_id,
                                "target_id": decision.target_space_id,
                                "op_user_id": self.login_user.user_id,
                            }
                        )
                    except Exception:
                        await KnowledgeDao.async_update_state(
                            knowledge_id=space_id,
                            state=KnowledgeState.PUBLISHED,
                        )
                        raise
                    return
                # decision.action == "normal_delete" → 继续原清理逻辑
        original_members = await SpaceChannelMemberDao.async_get_members_by_space(space_id)
        original_member_ids = [member.user_id for member in original_members]

        if not force:
            if self.knowledge_space_retirement_service is None:
                raise KnowledgeDocumentStateConflictError(msg="知识库退役服务不可用")
            await self.knowledge_space_retirement_service.retire(
                tenant_id=int(space.tenant_id),
                space_id=space_id,
            )
            try:
                from bisheng.worker.knowledge.document_projection import (
                    enqueue_knowledge_space_retirement,
                )

                # The retirement task sweeps the space's distribution entries
                # itself — each one follows the same rule a single-file delete
                # would — so this one enqueue covers both halves of the work.
                enqueue_knowledge_space_retirement(
                    tenant_id=int(space.tenant_id),
                    space_id=space_id,
                )
            except Exception:
                logger.exception(
                    "knowledge space retirement enqueue failed: tenant_id=%s space_id=%s",
                    space.tenant_id,
                    space_id,
                )
            await self._send_space_event_notification(
                action_code=SPACE_DELETED_MESSAGE,
                receiver_user_ids=original_member_ids,
                space_id=space_id,
                space_name=space.name,
                navigable=False,
            )
            await KnowledgeAuditTelemetryService.audit_delete_knowledge_space(
                self.login_user,
                self.request,
                space,
            )
            KnowledgeAuditTelemetryService.telemetry_delete_knowledge(self.login_user)
            return

        child_resources = await self._list_space_child_resources(space_id)

        # Cleaned vectorData in
        await asyncio.to_thread(KnowledgeService.delete_knowledge_file_in_vector, space)

        # CleanedminioData
        await asyncio.to_thread(
            KnowledgeService.delete_knowledge_file_in_minio,
            space_id,
            int(space.tenant_id),
        )

        await KnowledgeDao.async_delete_knowledge(knowledge_id=space_id)
        await KnowledgeSpacePinService.delete_space_pins(space_id)
        await KnowledgeSpaceContentStat.enqueue_space_delete_stat_async(space_id)
        if not force:
            await self._send_space_event_notification(
                action_code=SPACE_DELETED_MESSAGE,
                receiver_user_ids=original_member_ids,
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

        # F008: Delete all FGA tuples for this space and its child resources
        await self._cleanup_resource_tuples(child_resources + [("knowledge_space", space_id)])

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
        await KnowledgeAuditTelemetryService.audit_delete_knowledge_space(self.login_user, self.request, space)
        KnowledgeAuditTelemetryService.telemetry_delete_knowledge(self.login_user)
        return

    @staticmethod
    def _department_rebind_permission_items(
        plan: "DepartmentSpaceRebindPlan",
        *,
        reverse: bool = False,
    ) -> tuple[list[AuthorizeGrantItem], list[AuthorizeRevokeItem]]:
        grant_department_id = plan.old_department_id if reverse else plan.new_department_id
        revoke_department_id = plan.new_department_id if reverse else plan.old_department_id
        grant_manager_ids = plan.manager_revoke_user_ids if reverse else plan.manager_grant_user_ids
        revoke_manager_ids = plan.manager_grant_user_ids if reverse else plan.manager_revoke_user_ids
        grants = [
            *(
                [
                    AuthorizeGrantItem(
                        subject_type="department",
                        subject_id=grant_department_id,
                        relation="viewer",
                        include_children=True,
                    )
                ]
                if not reverse or plan.revoke_old_department_viewer
                else []
            ),
            *[
                AuthorizeGrantItem(
                    subject_type="user",
                    subject_id=user_id,
                    relation="manager",
                    include_children=False,
                )
                for user_id in grant_manager_ids
            ],
        ]
        revokes = [
            *(
                [
                    AuthorizeRevokeItem(
                        subject_type="department",
                        subject_id=revoke_department_id,
                        relation="viewer",
                        include_children=True,
                    )
                ]
                if reverse or plan.revoke_old_department_viewer
                else []
            ),
            *[
                AuthorizeRevokeItem(
                    subject_type="user",
                    subject_id=user_id,
                    relation="manager",
                    include_children=False,
                )
                for user_id in revoke_manager_ids
            ],
        ]
        return grants, revokes

    async def _write_department_rebind_permissions(
        self,
        plan: "DepartmentSpaceRebindPlan",
        *,
        reverse: bool = False,
    ) -> None:
        grants, revokes = self._department_rebind_permission_items(plan, reverse=reverse)
        await PermissionService.authorize(
            object_type="knowledge_space",
            object_id=str(plan.space_id),
            grants=grants,
            revokes=revokes,
            enforce_fga_success=True,
        )

    async def _prepare_department_rebind_for_update(
        self,
        *,
        space: Knowledge,
        space_id: int,
        department_id: int,
        old_department: Any,
        target_department: Any,
    ) -> "DepartmentSpaceRebindPlan":
        old_admin_rows = await DepartmentService.aget_admins(
            old_department.dept_id,
            self.login_user,
        )
        new_admin_rows = (
            old_admin_rows
            if int(old_department.id) == int(target_department.id)
            else await DepartmentService.aget_admins(
                target_department.dept_id,
                self.login_user,
            )
        )
        has_manual_old_department_viewer = False
        if int(old_department.id) != int(target_department.id):
            has_manual_old_department_viewer = await FineGrainedPermissionService.has_explicit_relation_binding(
                object_type="knowledge_space",
                object_id=space_id,
                subject_type="department",
                subject_id=int(old_department.id),
                relation="viewer",
                include_children=True,
            )
        plan = await self.department_space_binding_repo.prepare_rebind_department(
            space_id=space_id,
            department_id=department_id,
            operator_id=self.login_user.user_id,
            creator_user_id=int(space.user_id),
            old_admin_user_ids={int(row["user_id"]) for row in old_admin_rows},
            new_admin_user_ids={int(row["user_id"]) for row in new_admin_rows},
            revoke_old_department_viewer=not has_manual_old_department_viewer,
        )
        if plan.is_noop:
            return plan
        if self.department_file_view_lifecycle_service is None:
            await self.department_space_binding_repo.rollback_prepared_rebind()
            raise RuntimeError("DepartmentFileViewLifecycleService is not configured")
        try:
            await self.department_file_view_lifecycle_service.prepare_department_rebind(
                tenant_id=int(getattr(space, "tenant_id", None) or self.login_user.tenant_id),
                space_id=space_id,
                old_department_id=plan.old_department_id,
                new_department_id=plan.new_department_id,
                operator_id=int(self.login_user.user_id),
                operator_name=str(self.login_user.user_name or ""),
            )
            protected_manager_ids = {
                user_id
                for user_id in plan.manager_revoke_user_ids
                if await FineGrainedPermissionService.has_explicit_relation_binding(
                    object_type="knowledge_space",
                    object_id=space_id,
                    subject_type="user",
                    subject_id=user_id,
                    relation="manager",
                    include_children=False,
                )
            }
            if protected_manager_ids:
                plan = replace(
                    plan,
                    manager_revoke_user_ids=tuple(
                        user_id for user_id in plan.manager_revoke_user_ids if user_id not in protected_manager_ids
                    ),
                )
            await self._write_department_rebind_permissions(plan)
            return plan
        except Exception:
            await self.department_space_binding_repo.rollback_prepared_rebind()
            try:
                await self._write_department_rebind_permissions(plan, reverse=True)
            except Exception:
                _logger.exception(
                    "Department rebind permission rollback failed: space_id=%s "
                    "old_department_id=%s new_department_id=%s",
                    space_id,
                    plan.old_department_id,
                    plan.new_department_id,
                )
            raise

    async def _rollback_prepared_department_rebind(
        self,
        plan: "DepartmentSpaceRebindPlan",
    ) -> None:
        await self.department_space_binding_repo.rollback_prepared_rebind()
        if plan.is_noop:
            return
        try:
            await self._write_department_rebind_permissions(plan, reverse=True)
        except Exception:
            _logger.exception(
                "Department rebind compensation failed: space_id=%s old_department_id=%s new_department_id=%s",
                plan.space_id,
                plan.old_department_id,
                plan.new_department_id,
            )
            raise

    @serialize_space_name_write(only_when_named=True)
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
        auto_tag_library_ids: list[int] | None = None,
        auto_tag_custom_tags: list[str] | None = None,
        department_id: int | None = None,
        portal_discovery_enabled: bool | None = None,
    ) -> Knowledge:
        """Modify an existing knowledge space."""
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        await _require_not_write_frozen(int(getattr(space, "tenant_id", None) or DEFAULT_TENANT_ID))
        if getattr(space, "is_favorite", False):
            raise FavoriteSpaceProtectedError()

        # 门户发现开关只允许平台系统管理员改；非 admin 只要带该字段就整单拒绝，避免其它字段先写库。
        if portal_discovery_enabled is not None and not self.login_user.is_admin():
            raise UnAuthorizedError(msg="仅系统管理员可以配置门户公开范围")

        rebind_scope = None
        target_department = None
        old_department = None
        clinic_binding = None
        is_clinic_rebind = False
        # 普通编辑保存也补齐当前科室的默认授权, 不要求调用方重复提交组织字段。
        if department_id is None and self.department_space_binding_repo is not None:
            current_bindings = await self.department_space_binding_repo.find_by_space_ids([space_id])
            current_binding = next(iter(current_bindings), None)
            if current_binding is not None:
                current_scope = await KnowledgeSpaceScopeDao.aget_by_space_id(space_id)
                if (
                    current_scope is not None
                    and current_scope.owner_type == KnowledgeSpaceOwnerTypeEnum.USER
                    and KnowledgeSpaceLevelEnum.is_team_level(current_scope.level)
                ):
                    department_id = int(current_binding.department_id)
        if department_id is not None:
            rebind_scope = await KnowledgeSpaceScopeDao.aget_by_space_id(space_id)
            is_department_space = (
                rebind_scope is not None
                and rebind_scope.level == KnowledgeSpaceLevelEnum.DEPARTMENT
                and rebind_scope.owner_type == KnowledgeSpaceOwnerTypeEnum.DEPARTMENT
            )
            is_clinic_scope = (
                rebind_scope is not None
                and rebind_scope.owner_type == KnowledgeSpaceOwnerTypeEnum.USER
                and KnowledgeSpaceLevelEnum.is_team_level(rebind_scope.level)
            )
            clinic_binding = await DepartmentKnowledgeSpaceDao.aget_by_space_id(space_id) if is_clinic_scope else None
            is_clinic_space = is_clinic_scope and clinic_binding is not None
            if not is_department_space and not is_clinic_space:
                raise SpaceInvalidScopeOwnerError(msg="仅部门知识库或科室知识库可以修改所属部门")
            if is_department_space and not self.login_user.is_admin():
                raise UnAuthorizedError(msg="仅系统管理员可以修改部门知识库归属")

            target_department = await DepartmentDao.aget_by_id(department_id)
            if (
                target_department is None
                or getattr(target_department, "status", "active") != "active"
                or int(getattr(target_department, "is_deleted", 0) or 0) == 1
            ):
                raise SpaceInvalidScopeOwnerError(msg="目标部门不存在或已归档")

            if is_department_space:
                old_department_id = int(rebind_scope.owner_id)
                old_department = (
                    target_department
                    if old_department_id == int(department_id)
                    else await DepartmentDao.aget_by_id(old_department_id)
                )
                if old_department is None:
                    raise SpaceInvalidScopeOwnerError(msg="原所属部门不存在或已归档")
                if self.department_space_binding_repo is None:
                    raise RuntimeError("DepartmentSpaceBindingRepository is not configured")
            else:
                # Clinic spaces are team-level spaces with a department binding;
                # the binding department can be changed by admins or department
                # admins within their visible scope.
                is_clinic_rebind = True
                if self.department_space_binding_repo is None:
                    raise RuntimeError("DepartmentSpaceBindingRepository is not configured")
                old_department_id = int(clinic_binding.department_id)
                if int(department_id) != old_department_id and not await self._can_bind_clinic_department(
                    int(department_id)
                ):
                    raise SpaceCreateDepartmentDeniedError(msg=CLINIC_BIND_DENIED_MSG)
                old_department = (
                    target_department
                    if old_department_id == int(department_id)
                    else await DepartmentDao.aget_by_id(old_department_id)
                )
                if old_department is None:
                    raise SpaceInvalidScopeOwnerError(msg="原所属科室不存在或已归档")

        await self._require_permission_id("knowledge_space", space_id, "edit_space")

        discovery_scope = None
        discovery_binding = None
        if portal_discovery_enabled is not None:
            if self.knowledge_space_scope_repo is None:
                raise RuntimeError("KnowledgeSpaceScopeRepository is not configured")
            discovery_scope = await self.knowledge_space_scope_repo.find_by_space_id(space_id)
            discovery_binding = await DepartmentKnowledgeSpaceDao.aget_by_space_id(space_id)
            if self._portal_discovery_kind(discovery_scope, discovery_binding) is None:
                raise SpaceInvalidScopeOwnerError(msg="仅公共知识库、部门知识库或科室知识库可以配置门户公开范围")

        old_auth_type = space.auth_type
        normalized_name = self._normalize_space_name(name) if name is not None else None
        name_changed = normalized_name is not None and normalized_name != space.name

        if name_changed:
            scope = rebind_scope or await KnowledgeSpaceScopeDao.aget_by_space_id(space_id)
            if scope is None:
                raise SpaceInvalidScopeOwnerError(msg="Knowledge space scope does not exist")
            await self._ensure_space_name_unique_in_scope(
                name=normalized_name,
                level=scope.level,
                owner_type=scope.owner_type,
                owner_id=department_id if department_id is not None else int(scope.owner_id),
                exclude_id=space_id,
                tenant_id=int(scope.tenant_id or space.tenant_id or self.login_user.tenant_id),
            )
        if normalized_name is not None:
            space.name = normalized_name
        if description is not None:
            space.description = description
        if icon is not None:
            space.icon = icon
        if auth_type is not None:
            space.auth_type = auth_type
        space.is_released = is_released

        auto_tag_touched = (
            auto_tag_enabled is not None
            or auto_tag_library_id is not None
            or auto_tag_library_ids is not None
            or auto_tag_custom_tags is not None
        )
        if auto_tag_touched:
            desired_enabled = space.auto_tag_enabled if auto_tag_enabled is None else auto_tag_enabled
            desired_library_id = auto_tag_library_id
            desired_library_ids = auto_tag_library_ids
            desired_custom_tags = auto_tag_custom_tags
            if (
                desired_enabled
                and desired_library_id is None
                and desired_library_ids is None
                and desired_custom_tags is None
            ):
                desired_library_ids = await KnowledgeTagLibraryLinkDao.alist_library_ids_by_knowledge(space.id)

            resolved_enabled, resolved_library_id = await self._apply_auto_tag_binding(
                knowledge=space,
                auto_tag_enabled=desired_enabled,
                auto_tag_library_id=desired_library_id,
                auto_tag_library_ids=desired_library_ids,
                auto_tag_custom_tags=desired_custom_tags,
                user_id=self.login_user.user_id,
                tenant_id=self.login_user.tenant_id,
            )
            space.auto_tag_enabled = resolved_enabled

        if is_clinic_rebind:
            from bisheng.knowledge.domain.services.clinic_space_binding_service import update_clinic_space_binding

            old_discovery = bool(discovery_scope.portal_discovery_enabled) if discovery_scope is not None else False
            audit_space = space.model_copy()
            try:
                await update_clinic_space_binding(
                    repository=self.department_space_binding_repo,
                    space=space,
                    old_department_id=int(clinic_binding.department_id),
                    department_id=int(department_id),
                    portal_discovery_enabled=portal_discovery_enabled,
                )
            except Exception as exc:
                if portal_discovery_enabled is not None:
                    await self._write_portal_discovery_audit(
                        space=audit_space,
                        old_value=old_discovery,
                        new_value=bool(portal_discovery_enabled),
                        result="failed",
                        error_type=type(exc).__name__,
                    )
                raise
            if portal_discovery_enabled is not None:
                await self._write_portal_discovery_audit(
                    space=space,
                    old_value=old_discovery,
                    new_value=bool(portal_discovery_enabled),
                    result="success",
                )
            await KnowledgeSpaceContentStat.enqueue_space_rename_stat_async(space_id)
            if name_changed:
                await self._sync_approval_space_names_after_rename(space)
            return space

        prepared_portal_rebind_plan = None
        if portal_discovery_enabled is not None and department_id is not None and not is_clinic_rebind:
            prepared_portal_rebind_plan = await self._prepare_department_rebind_for_update(
                space=space,
                space_id=space_id,
                department_id=department_id,
                old_department=old_department,
                target_department=target_department,
            )

        if portal_discovery_enabled is not None and discovery_scope is not None:
            old_value = bool(discovery_scope.portal_discovery_enabled)
            try:
                if prepared_portal_rebind_plan is not None:
                    updated_scope = await self.knowledge_space_scope_repo.stage_space_and_portal_discovery(
                        space=space,
                        enabled=portal_discovery_enabled,
                    )
                    await self.department_space_binding_repo.commit_prepared_rebind()
                else:
                    updated_scope = await self.knowledge_space_scope_repo.update_space_and_portal_discovery(
                        space=space,
                        enabled=portal_discovery_enabled,
                        department_binding=None,
                    )
            except Exception as exc:
                if prepared_portal_rebind_plan is not None:
                    await self._rollback_prepared_department_rebind(prepared_portal_rebind_plan)
                await self._write_portal_discovery_audit(
                    space=space,
                    old_value=old_value,
                    new_value=bool(portal_discovery_enabled),
                    result="failed",
                    error_type=type(exc).__name__,
                )
                raise
            await self._write_portal_discovery_audit(
                space=space,
                old_value=old_value,
                new_value=bool(updated_scope.portal_discovery_enabled),
                result="success",
            )
        else:
            space = await KnowledgeDao.async_update_space(space)
        if department_id is not None:
            if prepared_portal_rebind_plan is None:
                plan = await self._prepare_department_rebind_for_update(
                    space=space,
                    space_id=space_id,
                    department_id=department_id,
                    old_department=old_department,
                    target_department=target_department,
                )
                try:
                    await self.department_space_binding_repo.commit_prepared_rebind()
                except Exception:
                    await self._rollback_prepared_department_rebind(plan)
                    raise
        if name_changed or department_id is not None:
            await KnowledgeSpaceContentStat.enqueue_space_rename_stat_async(space_id)
        if name_changed:
            await self._sync_approval_space_names_after_rename(space)
        new_auth_type = space.auth_type

        # When switching to PRIVATE, remove all non-creator members
        if old_auth_type != AuthTypeEnum.PRIVATE and new_auth_type == AuthTypeEnum.PRIVATE:
            removed_members = await SpaceChannelMemberDao.async_get_members_by_space(space_id)
            removed_user_ids = [
                member.user_id for member in removed_members if member.user_role != UserRoleEnum.CREATOR
            ]
            child_resources = await self._list_space_child_resources(space_id)
            await self.__class__.clear_space_authorization_for_private(
                space=space,
                child_resources=child_resources,
            )
            await SpaceChannelMemberDao.async_delete_non_creator_members(space_id)
            final_removed_user_ids = []
            for user_id in removed_user_ids:
                if not await self._user_can_read_space(user_id, space_id):
                    final_removed_user_ids.append(user_id)
            await self._send_space_event_notification(
                action_code=SPACE_MADE_PRIVATE_MESSAGE,
                receiver_user_ids=final_removed_user_ids,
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
                )
            await SpaceChannelMemberDao.async_delete_rejected_members(space_id)

        return space

    async def _sync_approval_space_names_after_rename(self, space: Knowledge) -> None:
        try:
            from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService

            await ApprovalCenterService.sync_space_name_to_approvals(
                space_id=int(space.id),
                space_name=str(space.name or ""),
                tenant_id=int(space.tenant_id or self.login_user.tenant_id),
            )
        except Exception:
            _logger.exception(
                "failed to sync approval space names after rename space_id=%s",
                getattr(space, "id", None),
            )

    async def _write_portal_discovery_audit(
        self,
        *,
        space: Knowledge,
        old_value: bool,
        new_value: bool,
        result: str,
        error_type: str | None = None,
    ) -> None:
        request_id = str(
            getattr(getattr(self.request, "headers", None), "get", lambda _key, _default=None: None)("X-Request-ID")
            or ""
        )
        metadata = {
            "old_value": bool(old_value),
            "new_value": bool(new_value),
            "result": result,
            "request_id": request_id,
        }
        if error_type:
            metadata["error_type"] = error_type
        try:
            await AuditLogDao.ainsert_v2(
                tenant_id=int(getattr(space, "tenant_id", None) or self.login_user.tenant_id),
                operator_id=int(self.login_user.user_id),
                operator_tenant_id=int(self.login_user.tenant_id),
                operator_name=str(self.login_user.user_name or ""),
                action="knowledge_space.portal_discovery.update",
                target_type="knowledge_space",
                target_id=str(space.id),
                object_name=str(space.name or ""),
                metadata=metadata,
                ip_address=get_request_ip(self.request),
            )
        except Exception:
            _logger.exception(
                "Portal discovery audit write failed: space_id=%s result=%s request_id=%s",
                space.id,
                result,
                request_id,
            )

    # ──────────────────────────── Listings ────────────────────────────────────

    async def _format_member_spaces(self, members: list[SpaceChannelMember], order_by: str) -> list[KnowledgeRead]:
        if not members:
            return []

        members_map = {int(one.business_id): one for one in members}
        res = await KnowledgeDao.async_get_spaces_by_ids(list(members_map.keys()), order_by)
        spaces = []
        for one in res:
            member_conf = members_map.get(one.id)
            if not member_conf:
                continue
            can_unsubscribe = await self._can_unsubscribe_space(one, member_conf)

            spaces.append(
                KnowledgeSpaceInfoResp(
                    **one.model_dump(),
                    is_pinned=False,
                    user_role=member_conf.user_role,
                    subscription_status=SpaceSubscriptionStatusEnum.SUBSCRIBED,
                    is_followed=True,
                    can_unsubscribe=can_unsubscribe,
                )
            )
        result = await self._decorate_department_metadata(spaces)
        result = await self._attach_space_reorder_flags(result)
        return await KnowledgeSpacePinService.apply_pins(result, self.login_user.user_id)

    async def get_my_created_spaces(self, order_by: str = "update_time") -> list[KnowledgeRead]:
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
        members = await SpaceChannelMemberDao.async_get_user_managed_members(self.login_user.user_id)
        accessible_ids = await PermissionService.list_accessible_ids(
            user_id=self.login_user.user_id,
            relation="can_manage",
            object_type="knowledge_space",
            login_user=self.login_user,
        )
        space_ids = {int(member.business_id) for member in members}
        if accessible_ids is not None:
            space_ids |= {int(space_id) for space_id in accessible_ids if str(space_id).isdigit()}
        return await self._format_accessible_spaces(
            list(space_ids),
            order_by,
            memberships=members,
            required_permission_id="manage_space_relation",
        )

    async def get_my_followed_spaces(self, order_by: str = "update_time") -> list[KnowledgeRead]:
        """
        Return the spaces the current user follows (non-creator).
        Pinned spaces always appear first; within each pinned/non-pinned group
        the caller-specified order_by is applied.
        """
        # Fetch members ordered by is_pinned DESC so we know which are pinned
        members = await SpaceChannelMemberDao.async_get_user_followed_members(self.login_user.user_id)
        accessible_ids = await PermissionService.list_accessible_ids(
            user_id=self.login_user.user_id,
            relation="can_read",
            object_type="knowledge_space",
            login_user=self.login_user,
        )
        space_ids = {int(member.business_id) for member in members}
        if accessible_ids is not None:
            space_ids |= {int(space_id) for space_id in accessible_ids if str(space_id).isdigit()}
        return await self._format_accessible_spaces(
            list(space_ids),
            order_by,
            memberships=members,
            exclude_created=True,
            required_permission_id="view_space",
        )

    async def _list_accessible_spaces(
        self,
        order_by: str = "update_time",
    ) -> list[KnowledgeRead]:
        cached = await SpaceListCache.get(self.login_user.user_id, order_by)
        if cached is not None:
            _logger.info(
                "list_accessible_spaces cache_hit=1 user_id=%s n=%s",
                self.login_user.user_id,
                len(cached),
            )
            return await KnowledgeSpacePinService.apply_pins(cached, self.login_user.user_id)

        _t = time.perf_counter()
        members = await SpaceChannelMemberDao.async_get_user_space_members(self.login_user.user_id)
        space_ids = {int(member.business_id) for member in members if str(member.business_id).isdigit()}
        created_ids, accessible_ids, public_space_ids = await asyncio.gather(
            KnowledgeDao.aget_knowledge_ids_created_by(
                self.login_user.user_id,
                KnowledgeTypeEnum.SPACE,
            ),
            PermissionService.list_accessible_ids(
                user_id=self.login_user.user_id,
                relation="can_read",
                object_type="knowledge_space",
                login_user=self.login_user,
            ),
            KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.PUBLIC),
        )
        space_ids.update(int(space_id) for space_id in created_ids)
        space_ids.update(int(space_id) for space_id in public_space_ids)
        if accessible_ids is None:
            all_space_ids = await KnowledgeDao.aget_knowledge_ids_by_type(KnowledgeTypeEnum.SPACE)
            space_ids.update(all_space_ids)
        else:
            space_ids.update(int(space_id) for space_id in accessible_ids if str(space_id).isdigit())

        collect_ms = (time.perf_counter() - _t) * 1000
        _logger.info(
            "list_accessible_spaces cache_hit=0 user_id=%s collect_ms=%.1f",
            self.login_user.user_id,
            collect_ms,
        )

        formatted = await self._format_accessible_spaces(
            list(space_ids),
            order_by,
            memberships=members,
            required_permission_id="view_space",
            apply_user_pins=False,
        )
        await SpaceListCache.set(self.login_user.user_id, order_by, formatted)
        return await KnowledgeSpacePinService.apply_pins(formatted, self.login_user.user_id)

    async def get_grouped_spaces(
        self,
        order_by: str = "update_time",
    ) -> GroupedKnowledgeSpacesResp:
        await self._ensure_personal_spaces()
        spaces = await self._list_accessible_spaces(order_by)
        grouped = GroupedKnowledgeSpacesResp()
        personal_space_names: set[str] = set()
        for space in spaces:
            if space.space_level == KnowledgeSpaceLevelEnum.PUBLIC:
                grouped.public_spaces.append(space)
            elif space.space_level == KnowledgeSpaceLevelEnum.DEPARTMENT:
                grouped.department_spaces.append(space)
            elif KnowledgeSpaceLevelEnum.is_team_level(space.space_level):
                grouped.team_spaces.append(space)
            else:
                # 个人知识库仅本人可见：全局超管虽能访问全部空间，个人分类下也只显示自己的库
                if int(getattr(space, "user_id", 0) or 0) == int(self.login_user.user_id):
                    normalized_name = self._normalize_space_name(str(getattr(space, "name", "") or ""))
                    if normalized_name in personal_space_names:
                        continue
                    personal_space_names.add(normalized_name)
                    grouped.personal_spaces.append(space)
        grouped.personal_spaces.sort(key=lambda space: not bool(getattr(space, "is_favorite", False)))
        return grouped

    async def get_existing_portal_visible_space_levels(
        self,
    ) -> dict[int, KnowledgeSpaceLevelEnum]:
        """返回与门户侧栏一致的可见空间及层级, 但不补建个人库。

        公共库对所有当前租户用户可见; 部门、团队和科室库沿用门户的
        ``view_space``、管理关系与有效成员关系; 个人库仅返回当前用户已经
        存在的两个固定空间。
        """
        (
            public_ids,
            department_ids,
            team_ids,
            clinic_ids,
            memberships,
            readable_ids,
            manageable_ids,
            creator_ids,
            favorite_space,
            default_space,
        ) = await asyncio.gather(
            KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.PUBLIC),
            KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.DEPARTMENT),
            KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.TEAM),
            KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.TEAM_KS),
            SpaceChannelMemberDao.async_get_user_space_members(self.login_user.user_id),
            PermissionService.list_accessible_ids(
                user_id=self.login_user.user_id,
                relation="can_read",
                object_type="knowledge_space",
                login_user=self.login_user,
            ),
            PermissionService.list_accessible_ids(
                user_id=self.login_user.user_id,
                relation="can_manage",
                object_type="knowledge_space",
                login_user=self.login_user,
            ),
            KnowledgeDao.aget_knowledge_ids_created_by(
                self.login_user.user_id,
                KnowledgeTypeEnum.SPACE,
            ),
            self._find_favorite_space(),
            self._find_personal_default_space(),
        )

        level_by_id: dict[int, KnowledgeSpaceLevelEnum] = {
            int(space_id): KnowledgeSpaceLevelEnum.PUBLIC for space_id in public_ids
        }
        non_public_level_by_id = {
            **{int(space_id): KnowledgeSpaceLevelEnum.DEPARTMENT for space_id in department_ids},
            **{int(space_id): KnowledgeSpaceLevelEnum.TEAM for space_id in team_ids},
            **{int(space_id): KnowledgeSpaceLevelEnum.TEAM_KS for space_id in clinic_ids},
        }
        non_public_candidate_ids = set(non_public_level_by_id)
        member_ids = {int(member.business_id) for member in memberships if str(member.business_id).isdigit()}
        creator_id_set = {int(space_id) for space_id in creator_ids}

        is_global_admin = bool(self.login_user.is_admin())
        if is_global_admin or readable_ids is None:
            visible_non_public_ids = set(non_public_candidate_ids)
        else:
            readable_id_set = {int(space_id) for space_id in readable_ids if str(space_id).isdigit()}
            manageable_id_set = {int(space_id) for space_id in (manageable_ids or []) if str(space_id).isdigit()}
            relation_visible_ids = readable_id_set | manageable_id_set
            visible_non_public_ids = non_public_candidate_ids & (relation_visible_ids | member_ids | creator_id_set)

            # 门户允许有效成员和创建者直接查看; 关系授权若绑定了自定义权限
            # 模型, 则仍需确认模型实际包含 view_space。
            permission_check_ids = visible_non_public_ids - member_ids - creator_id_set
            if permission_check_ids:
                models, bindings = await asyncio.gather(
                    self._get_relation_models_map(),
                    self._get_relation_bindings(),
                )
                custom_model_space_ids = {
                    int(binding["resource_id"])
                    for binding in bindings
                    if (
                        binding.get("resource_type") == "knowledge_space"
                        and str(binding.get("resource_id", "")).isdigit()
                        and (model := models.get(binding.get("model_id"))) is not None
                        and not model.get("is_system")
                    )
                }
                custom_check_ids = permission_check_ids & custom_model_space_ids
                if custom_check_ids:
                    semaphore = asyncio.Semaphore(8)

                    async def _has_view_permission(space_id: int) -> tuple[int, bool]:
                        async with semaphore:
                            permission_ids = await self._get_effective_permission_ids(
                                "knowledge_space",
                                space_id,
                            )
                        return space_id, "view_space" in permission_ids

                    decisions = await asyncio.gather(*[_has_view_permission(space_id) for space_id in custom_check_ids])
                    visible_non_public_ids.difference_update(space_id for space_id, allowed in decisions if not allowed)

        level_by_id.update({space_id: non_public_level_by_id[space_id] for space_id in visible_non_public_ids})

        # 与门户固定个人库定义保持一致, 但刻意不调用 _ensure_personal_spaces。
        for personal_space in (favorite_space, default_space):
            if personal_space is None or getattr(personal_space, "id", None) is None:
                continue
            if int(personal_space.user_id) != int(self.login_user.user_id):
                continue
            level_by_id[int(personal_space.id)] = KnowledgeSpaceLevelEnum.PERSONAL
        return level_by_id

    async def get_spaces_by_level(
        self,
        space_level: KnowledgeSpaceLevelEnum | str,
        order_by: str = "update_time",
    ) -> list[KnowledgeRead]:
        target_level = self._normalize_space_level(space_level)
        if target_level == KnowledgeSpaceLevelEnum.PERSONAL:
            return await self._get_personal_spaces()

        # Select level candidates in MySQL, then intersect them with the
        # user's readable OpenFGA objects.  This keeps visibility enforcement
        # intact without issuing a permission check per candidate space.
        if target_level in {
            KnowledgeSpaceLevelEnum.TEAM,
            KnowledgeSpaceLevelEnum.TEAM_KS,
            KnowledgeSpaceLevelEnum.DEPARTMENT,
        }:
            # TEAM and TEAM_KS (clinic) spaces are displayed together under the
            # "团队/科室知识库" group, so a request for TEAM returns both.
            if target_level == KnowledgeSpaceLevelEnum.TEAM:
                level_query = [KnowledgeSpaceLevelEnum.TEAM, KnowledgeSpaceLevelEnum.TEAM_KS]
            else:
                level_query = [target_level]
            (
                space_ids,
                memberships,
                readable_space_ids,
                manageable_space_ids,
            ) = await asyncio.gather(
                KnowledgeSpaceScopeDao.aget_space_ids_by_levels(level_query),
                SpaceChannelMemberDao.async_get_user_space_members(self.login_user.user_id),
                PermissionService.list_accessible_ids(
                    user_id=self.login_user.user_id,
                    relation="can_read",
                    object_type="knowledge_space",
                    login_user=self.login_user,
                ),
                PermissionService.list_accessible_ids(
                    user_id=self.login_user.user_id,
                    relation="can_manage",
                    object_type="knowledge_space",
                    login_user=self.login_user,
                ),
            )
            if not space_ids:
                return []

            candidate_space_ids = {int(space_id) for space_id in space_ids}
            member_space_ids = {int(member.business_id) for member in memberships if str(member.business_id).isdigit()}
            if readable_space_ids is None:
                # PermissionService returns None only for global administrators,
                # whose complete access is handled by _format_accessible_spaces.
                visible_space_ids = candidate_space_ids
                precomputed_permission_levels: dict[int, str | None] = {}
            else:
                readable_ids = {int(space_id) for space_id in readable_space_ids if str(space_id).isdigit()}
                manageable_ids = {int(space_id) for space_id in (manageable_space_ids or []) if str(space_id).isdigit()}
                readable_ids.update(manageable_ids)
                visible_space_ids = candidate_space_ids & (readable_ids | member_space_ids)
                if not visible_space_ids:
                    return []
                precomputed_permission_levels = dict.fromkeys(visible_space_ids & readable_ids, "can_read")
                precomputed_permission_levels.update(dict.fromkeys(visible_space_ids & manageable_ids, "can_manage"))
            return await self._format_accessible_spaces(
                [int(space_id) for space_id in space_ids if int(space_id) in visible_space_ids],
                order_by,
                memberships=memberships,
                required_permission_id="view_space",
                include_file_count=False,
                precomputed_permission_levels=precomputed_permission_levels,
            )

        spaces = await self._list_accessible_spaces(order_by)
        if target_level == KnowledgeSpaceLevelEnum.TEAM:
            result = [space for space in spaces if KnowledgeSpaceLevelEnum.is_team_level(space.space_level)]
        else:
            result = [space for space in spaces if space.space_level == target_level]

        return result

    async def get_public_spaces(self, order_by: str = "update_time") -> list[dict[str, Any]]:
        """List every public knowledge space with lightweight per-user enrichment.

        Returns persisted space fields plus ``space_level`` and the current
        user's ``user_role``.  File counts, department metadata, and ReBAC
        visibility filtering remain excluded from this endpoint.
        """
        space_ids = await KnowledgeSpaceScopeDao.aget_space_ids_by_level(KnowledgeSpaceLevelEnum.PUBLIC)
        spaces = await KnowledgeDao.async_get_spaces_by_ids(space_ids, order_by)
        if not spaces:
            return []

        memberships = await SpaceChannelMemberDao.async_get_user_space_members(self.login_user.user_id)
        membership_map = {
            int(member.business_id): member for member in memberships if str(member.business_id).isdigit()
        }

        permission_level_space_ids = [
            int(space.id)
            for space in spaces
            if space.user_id != self.login_user.user_id and int(space.id) not in membership_map
        ]
        permission_levels: dict[int, str | None] = {}
        if permission_level_space_ids:
            level_map = await PermissionService.get_permission_levels(
                user_id=self.login_user.user_id,
                object_type="knowledge_space",
                object_ids=permission_level_space_ids,
                login_user=self.login_user,
            )
            permission_levels = {space_id: level_map.get(str(space_id)) for space_id in permission_level_space_ids}

        result: list[dict[str, Any]] = []
        for space in spaces:
            payload: dict[str, Any] = {
                **space.model_dump(),
                "space_level": KnowledgeSpaceLevelEnum.PUBLIC.value,
            }
            user_role = self._resolve_space_list_user_role(
                space,
                membership_map=membership_map,
                permission_levels=permission_levels,
            )
            if user_role is not None:
                payload["user_role"] = user_role.value
            result.append(payload)
        result = await self._attach_space_reorder_flags(result)
        return await KnowledgeSpacePinService.apply_pins(result, self.login_user.user_id)

    async def global_search_files(
        self,
        keyword: str,
        page: int = 1,
        page_size: int = 30,
    ) -> dict:
        """Search files and spaces by name across all spaces the user can access.

        Returns matched spaces plus tree-structured file results grouped by
        space level then space, with resolved folder paths for each file.
        """
        grouped = await self.get_grouped_spaces()
        all_spaces: list[KnowledgeRead] = (
            grouped.public_spaces + grouped.department_spaces + grouped.team_spaces + grouped.personal_spaces
        )
        if not all_spaces:
            return {"total": 0, "page": page, "page_size": page_size, "data": [], "space_total": 0, "spaces": []}

        level_order = {
            KnowledgeSpaceLevelEnum.PUBLIC: 0,
            KnowledgeSpaceLevelEnum.DEPARTMENT: 1,
            KnowledgeSpaceLevelEnum.TEAM: 2,
            KnowledgeSpaceLevelEnum.TEAM_KS: 2,
            KnowledgeSpaceLevelEnum.PERSONAL: 3,
        }
        level_labels = {
            KnowledgeSpaceLevelEnum.PUBLIC: "公共知识库",
            KnowledgeSpaceLevelEnum.DEPARTMENT: "部门知识库",
            KnowledgeSpaceLevelEnum.TEAM: "团队知识库",
            KnowledgeSpaceLevelEnum.TEAM_KS: "科室知识库",
            KnowledgeSpaceLevelEnum.PERSONAL: "个人知识库",
        }

        def _space_level_meta(raw_level: Any) -> tuple[str, str, int]:
            level = raw_level or KnowledgeSpaceLevelEnum.PERSONAL
            if not isinstance(level, KnowledgeSpaceLevelEnum):
                try:
                    level = KnowledgeSpaceLevelEnum(str(level))
                except ValueError:
                    level_str = str(level)
                    return level_str, level_str, 99
            return (
                str(level.value),
                level_labels.get(level, str(level.value)),
                level_order.get(level, 99),
            )

        trimmed_keyword = (keyword or "").strip()
        normalized_keyword = trimmed_keyword.lower()
        matched_spaces: list[dict[str, Any]] = []
        if normalized_keyword:
            for space in all_spaces:
                space_name = str(getattr(space, "name", "") or "")
                if normalized_keyword not in space_name.lower():
                    continue
                level_value, level_label, order = _space_level_meta(getattr(space, "space_level", None))
                matched_spaces.append(
                    {
                        "space_id": int(space.id),
                        "space_name": space_name,
                        "space_level": level_value,
                        "space_level_label": level_label,
                        "space_level_order": order,
                        "is_pinned": bool(getattr(space, "is_pinned", False)),
                        "is_favorite": bool(getattr(space, "is_favorite", False)),
                    }
                )
            matched_spaces.sort(key=lambda item: (item["space_level_order"], not item["is_pinned"], item["space_name"]))

        space_id_list = [int(space.id) for space in all_spaces]
        space_by_id = {int(space.id): space for space in all_spaces}

        files = await KnowledgeFileDao.aget_file_by_space_filters(
            space_id_list,
            file_name=trimmed_keyword if trimmed_keyword else None,
            status=[KnowledgeFileStatus.SUCCESS.value],
            active_inventory_only=True,
        )
        # Only keep actual files (not folders)
        files = [f for f in files if int(f.file_type) != FileType.DIR.value]

        total = len(files)
        start = (page - 1) * page_size
        page_files = files[start : start + page_size]

        # Resolve folder paths in bulk
        folder_ids: set[int] = set()
        for f in page_files:
            for part in (f.file_level_path or "").split("/"):
                if part:
                    folder_ids.add(int(part))

        folder_name_map: dict[int, str] = {}
        if folder_ids:
            folders = await KnowledgeFileDao.aget_file_by_ids(list(folder_ids))
            folder_name_map = {
                int(fd.id): str(fd.file_name or "") for fd in folders if int(fd.file_type) == FileType.DIR.value
            }

        result_items = []
        for f in page_files:
            space = space_by_id.get(int(f.knowledge_id))
            if not space:
                continue
            level_value, level_label, order = _space_level_meta(getattr(space, "space_level", None))
            folder_segments: list[str] = []
            for part in (f.file_level_path or "").split("/"):
                if part:
                    name = folder_name_map.get(int(part))
                    if name:
                        folder_segments.append(name)
            result_items.append(
                {
                    "file_id": f.id,
                    "file_name": f.file_name,
                    "file_type_ext": (f.file_name or "").rsplit(".", 1)[-1].lower()
                    if "." in (f.file_name or "")
                    else "",
                    "space_id": int(f.knowledge_id),
                    "space_name": space.name or "",
                    "space_level": level_value,
                    "space_level_label": level_label,
                    "space_level_order": order,
                    "folder_path": folder_segments,
                }
            )

        result_items.sort(key=lambda x: (x["space_level_order"], x["space_name"], x["folder_path"], x["file_name"]))
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "data": result_items,
            "space_total": len(matched_spaces),
            "spaces": matched_spaces[:100],
        }

    async def get_authorized_space_options(
        self,
        keyword: str = "",
        page: int = 1,
        page_size: int = 20,
        order_by: str = "name",
    ) -> dict:
        """Return spaces the current user can use in workflow selectors."""
        grouped = await self.get_grouped_spaces(order_by=order_by)
        spaces = grouped.public_spaces + grouped.department_spaces + grouped.team_spaces + grouped.personal_spaces
        normalized_keyword = (keyword or "").strip().lower()
        if normalized_keyword:
            spaces = [space for space in spaces if normalized_keyword in (space.name or "").lower()]

        total = len(spaces)
        start = max(page - 1, 0) * page_size
        end = start + page_size
        return {
            "data": spaces[start:end],
            "total": total,
            "page": page,
            "page_size": page_size,
            "has_more": end < total,
        }

    # Sparse spacing between manual sort weights. A drag only rewrites the moved row
    # (midpoint of its new neighbours); the gap is only re-spread when it runs out.
    _SORT_WEIGHT_STEP = 1000

    async def _load_level_spaces_in_display_order(self, level: KnowledgeSpaceLevelEnum) -> list[Knowledge]:
        space_ids = await KnowledgeSpaceScopeDao.aget_space_ids_by_level(level)
        if not space_ids:
            return []
        return await KnowledgeDao.async_get_spaces_by_ids(space_ids, order_by="sort_weight")

    async def _respread_level_sort_weights(self, spaces: list[Knowledge]) -> dict[int, int]:
        """Assign evenly spaced weights following the list's current order.

        Runs on the level's first drag (every weight still NULL) and, rarely, when a
        midpoint gap is exhausted. Returns the weights it wrote.
        """
        weights = {int(space.id): (index + 1) * self._SORT_WEIGHT_STEP for index, space in enumerate(spaces)}
        await KnowledgeDao.async_update_sort_weights(weights)
        for space in spaces:
            space.sort_weight = weights[int(space.id)]
        return weights

    async def _space_reorder_admin_department_ids(self) -> set[int]:
        """部门管理员管辖子树; 系统管理员与运营岗不需要."""
        if is_system_admin(self.login_user) or has_platform_operator_role(self.login_user):
            return set()
        return await self._admin_department_ids()

    async def _attach_space_reorder_flags(self, items: list) -> list:
        """批量写入 can_reorder, 每个 level 只算一次工作集."""
        if not items:
            return items
        await attach_can_reorder_flags(
            self.login_user,
            items,
            admin_department_ids=await self._space_reorder_admin_department_ids(),
        )
        return items

    async def _visible_ids_for_space_reorder(self, level: KnowledgeSpaceLevelEnum) -> set[int] | None:
        """写接口可见集. None 表示不再与可见集求交.

        不用 get_spaces_by_level: 那条路径会拉成员表和列表装饰, 写鉴权只要 ID.
        运营岗 TEAM 工作集为空, 这里直接空集, 避免无意义的可见查询.
        """
        if is_system_admin(self.login_user):
            return None
        if has_platform_operator_role(self.login_user):
            if level in {
                KnowledgeSpaceLevelEnum.PUBLIC,
                KnowledgeSpaceLevelEnum.DEPARTMENT,
            }:
                return None
            return set()
        if level not in {KnowledgeSpaceLevelEnum.TEAM, KnowledgeSpaceLevelEnum.TEAM_KS}:
            return set()
        if not await self._space_reorder_admin_department_ids():
            return set()
        readable = await PermissionService.list_accessible_ids(
            user_id=self.login_user.user_id,
            relation="can_read",
            object_type="knowledge_space",
            login_user=self.login_user,
        )
        if readable is None:
            return None
        manageable = await PermissionService.list_accessible_ids(
            user_id=self.login_user.user_id,
            relation="can_manage",
            object_type="knowledge_space",
            login_user=self.login_user,
        )
        visible = {int(space_id) for space_id in readable if str(space_id).isdigit()}
        visible |= {int(space_id) for space_id in (manageable or []) if str(space_id).isdigit()}
        return visible

    async def reorder_space(
        self,
        space_id: int,
        prev_space_id: int | None = None,
        next_space_id: int | None = None,
    ) -> None:
        """按当前用户工作集移动一条库的 sort_weight.

        传入拖拽后左右邻居 ID (列表首/尾时一侧为空); 只改被拖动这一行.
        工作集外 18040; 邻居不在工作集 18041; 个人库 18041.
        """
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()
        scope = await KnowledgeSpaceScopeDao.aget_by_space_id(space_id)
        level = self._normalize_space_level(scope.level if scope is not None else None)
        if level not in {
            KnowledgeSpaceLevelEnum.PUBLIC,
            KnowledgeSpaceLevelEnum.DEPARTMENT,
            KnowledgeSpaceLevelEnum.TEAM,
            KnowledgeSpaceLevelEnum.TEAM_KS,
        }:
            # Personal spaces are per-user and have no shared order to define.
            raise SpaceInvalidLevelError()

        workset = await resolve_space_reorder_workset_ids(
            self.login_user,
            dragged_level=level,
            visible_space_ids=await self._visible_ids_for_space_reorder(level),
            admin_department_ids=await self._space_reorder_admin_department_ids(),
        )
        assert_space_in_workset(space_id, workset)
        assert_neighbours_in_workset(prev_space_id, next_space_id, workset)

        spaces = await KnowledgeDao.async_get_spaces_by_ids(list(workset), order_by="sort_weight")
        space_by_id = {int(item.id): item for item in spaces}
        if int(space_id) not in space_by_id:
            raise SpaceNotFoundError()

        if any(item.sort_weight is None for item in spaces):
            # First drag in this level: freeze the order currently on screen, then move.
            await self._respread_level_sort_weights(spaces)

        prev_weight = space_by_id[int(prev_space_id)].sort_weight if prev_space_id is not None else None
        next_weight = space_by_id[int(next_space_id)].sort_weight if next_space_id is not None else None

        if prev_weight is None and next_weight is None:
            return  # Only space in the level; nothing to order against.
        if prev_weight is None:
            new_weight = next_weight - self._SORT_WEIGHT_STEP
        elif next_weight is None:
            new_weight = prev_weight + self._SORT_WEIGHT_STEP
        else:
            new_weight = (prev_weight + next_weight) // 2
            if new_weight in (prev_weight, next_weight):
                # Gap exhausted between these two: re-spread the level, then retry the
                # midpoint against the refreshed neighbour weights.
                await self._respread_level_sort_weights(spaces)
                prev_weight = space_by_id[int(prev_space_id)].sort_weight
                next_weight = space_by_id[int(next_space_id)].sort_weight
                new_weight = (prev_weight + next_weight) // 2

        await KnowledgeDao.async_update_sort_weights({int(space_id): new_weight})

    async def _load_sibling_folders_in_display_order(self, folder: KnowledgeFile) -> list[KnowledgeFile]:
        """Folders sharing a directory with ``folder``, in the order the UI shows them.

        The directory is identified by the folder's lineage path: its last segment is the
        parent folder id, and an empty path means the space root. ``page_size=0`` returns
        the whole directory, which the midpoint algorithm needs to spread weights.
        """
        ancestor_ids = [int(part) for part in (folder.file_level_path or "").split("/") if part]
        parent_id = ancestor_ids[-1] if ancestor_ids else None
        return await SpaceFileDao.async_list_children(
            int(folder.knowledge_id),
            parent_id,
            order_field="file_type",
            order_sort="asc",
            page=1,
            page_size=0,
            file_type=FileType.DIR.value,
        )

    async def _respread_directory_sort_weights(self, folders: list[KnowledgeFile]) -> dict[int, int]:
        """Assign evenly spaced weights following the list's current order.

        Runs on the directory's first drag (every weight still NULL) and, rarely, when a
        midpoint gap is exhausted. Returns the weights it wrote.
        """
        weights = {int(item.id): (index + 1) * self._SORT_WEIGHT_STEP for index, item in enumerate(folders)}
        await KnowledgeFileDao.async_update_sort_weights(weights)
        for item in folders:
            item.sort_weight = weights[int(item.id)]
        return weights

    async def reorder_folder(
        self,
        space_id: int,
        folder_id: int,
        prev_folder_id: int | None = None,
        next_folder_id: int | None = None,
    ) -> None:
        """Move a folder between two sibling folders in its directory's admin order.

        Callers pass the ids it is dropped between (either may be None at the list
        edges); the new weight is their midpoint, so only this row is written no matter
        how many folders the directory holds. Only folders take part — files keep a NULL
        weight and their existing ordering.
        """
        folder = await KnowledgeFileDao.query_by_id(folder_id)
        if not folder or int(folder.knowledge_id) != int(space_id) or folder.file_type != FileType.DIR.value:
            raise SpaceFolderNotFoundError()
        await assert_can_reorder_folders(
            self.login_user,
            space_id=space_id,
            parent_folder_id=folder_parent_id(folder.file_level_path),
        )

        folders = await self._load_sibling_folders_in_display_order(folder)
        folder_by_id = {int(item.id): item for item in folders}
        if int(folder_id) not in folder_by_id:
            raise SpaceFolderNotFoundError()
        for neighbour_id in (prev_folder_id, next_folder_id):
            if neighbour_id is not None and int(neighbour_id) not in folder_by_id:
                # A neighbour from another directory (or a stale client view) would place
                # the folder against an order it isn't part of.
                raise SpaceFolderNotFoundError()

        if any(item.sort_weight is None for item in folders):
            # First drag in this directory: freeze the order currently on screen.
            await self._respread_directory_sort_weights(folders)

        prev_weight = folder_by_id[int(prev_folder_id)].sort_weight if prev_folder_id is not None else None
        next_weight = folder_by_id[int(next_folder_id)].sort_weight if next_folder_id is not None else None

        if prev_weight is None and next_weight is None:
            return  # Only folder in the directory; nothing to order against.
        if prev_weight is None:
            new_weight = next_weight - self._SORT_WEIGHT_STEP
        elif next_weight is None:
            new_weight = prev_weight + self._SORT_WEIGHT_STEP
        else:
            new_weight = (prev_weight + next_weight) // 2
            if new_weight in (prev_weight, next_weight):
                # Gap exhausted between these two: re-spread the directory, then retry
                # the midpoint against the refreshed neighbour weights.
                await self._respread_directory_sort_weights(folders)
                prev_weight = folder_by_id[int(prev_folder_id)].sort_weight
                next_weight = folder_by_id[int(next_folder_id)].sort_weight
                new_weight = (prev_weight + next_weight) // 2

        await KnowledgeFileDao.async_update_sort_weights({int(folder_id): new_weight})

    async def pin_space(self, space_id: int, is_pinned: bool = True) -> bool:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()

        scope = await KnowledgeSpaceScopeDao.aget_by_space_id(space_id)
        level = self._normalize_space_level(scope.level if scope is not None else None)
        if level == KnowledgeSpaceLevelEnum.PERSONAL:
            raise SpacePersonalPinForbiddenError()

        if level == KnowledgeSpaceLevelEnum.PUBLIC:
            visible_spaces = await self.get_public_spaces()
        else:
            visible_spaces = await self.get_spaces_by_level(level)
        visible_space_ids = {int(item.get("id") if isinstance(item, dict) else item.id) for item in visible_spaces}
        if space_id not in visible_space_ids:
            raise SpacePermissionDeniedError()

        return await KnowledgeSpacePinService.set_pin(
            user_id=self.login_user.user_id,
            space_id=space_id,
            visible_space_ids=visible_space_ids,
            is_pinned=is_pinned,
        )

    async def get_knowledge_square(self, keyword: str = None, page: int = 1, page_size: int = 20) -> dict:
        from bisheng.user.domain.services.user import UserService

        """
        Return PUBLIC/APPROVAL spaces for the Knowledge Square with pagination, sorted by:
        1. Not-joined first (easier to explore)
        2. Already-joined or pending last
        3. Within each group: sorted by update_time DESC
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
        if self.login_user.is_admin():
            if creator_users_task:
                creator_users, success_file_map = await asyncio.gather(
                    creator_users_task,
                    KnowledgeFileDao.async_count_success_files_batch(space_ids_int),
                )
            else:
                creator_users = []
                success_file_map = await KnowledgeFileDao.async_count_success_files_batch(space_ids_int)
            readable_space_ids = None
        else:
            if creator_users_task:
                (
                    creator_users,
                    success_file_map,
                    readable_space_ids,
                ) = await asyncio.gather(
                    creator_users_task,
                    KnowledgeFileDao.async_count_success_files_batch(space_ids_int),
                    PermissionService.list_accessible_ids(
                        user_id=self.login_user.user_id,
                        relation="can_read",
                        object_type="knowledge_space",
                        login_user=self.login_user,
                    ),
                )
            else:
                success_file_map, readable_space_ids = await asyncio.gather(
                    KnowledgeFileDao.async_count_success_files_batch(space_ids_int),
                    PermissionService.list_accessible_ids(
                        user_id=self.login_user.user_id,
                        relation="can_read",
                        object_type="knowledge_space",
                        login_user=self.login_user,
                    ),
                )
                creator_users = []
        user_map = {u.user_id: u for u in (creator_users or [])}
        resolved_subscription_status = {
            row[0].id: self._resolve_subscription_status_from_fields(row[1], row[2]) for row in rows
        }
        square_members = await SpaceChannelMemberDao.async_get_all_members_for_spaces(
            self.login_user.user_id,
            [str(space_id) for space_id in space_ids_int],
        )
        square_member_map = {
            int(member.business_id): member for member in square_members if str(member.business_id).isdigit()
        }
        readable_space_id_set = set()
        readable_space_with_view_permission = set()
        if readable_space_ids is not None:
            readable_space_id_set = {int(space_id) for space_id in readable_space_ids if str(space_id).isdigit()}
        readable_candidates = [
            space_id
            for space_id in readable_space_id_set
            if resolved_subscription_status.get(space_id) != SpaceSubscriptionStatusEnum.SUBSCRIBED
        ]
        if readable_candidates:
            effective_permission_ids = await asyncio.gather(
                *[self._get_effective_permission_ids("knowledge_space", space_id) for space_id in readable_candidates]
            )
            readable_space_with_view_permission = {
                space_id
                for space_id, permission_ids in zip(readable_candidates, effective_permission_ids)
                if "view_space" in permission_ids
            }

        is_global_admin = False
        is_admin = getattr(self.login_user, "is_admin", None)
        if callable(is_admin):
            is_global_admin = bool(is_admin())

        permission_level_map: dict[int, str | None] = {}
        permission_probe_ids = [
            row[0].id
            for row in rows
            if row[0].user_id != self.login_user.user_id
            and self._resolve_subscription_status_from_fields(row[1], row[2]) != SpaceSubscriptionStatusEnum.SUBSCRIBED
        ]
        if permission_probe_ids and not is_global_admin:
            permission_levels = await asyncio.gather(
                *[
                    PermissionService.get_permission_level(
                        user_id=self.login_user.user_id,
                        object_type="knowledge_space",
                        object_id=str(space_id),
                        login_user=self.login_user,
                    )
                    for space_id in permission_probe_ids
                ]
            )
            permission_level_map = {space_id: level for space_id, level in zip(permission_probe_ids, permission_levels)}

        # 4. Build response items
        result_list: list = []
        for row in rows:
            space = row[0]
            user_subscription_status = row[1]
            user_subscription_update_time = row[2]
            subscriber_count = row[3]

            creator = user_map.get(space.user_id)

            subscription_status = resolved_subscription_status.get(
                space.id
            ) or self._resolve_subscription_status_from_fields(
                user_subscription_status,
                user_subscription_update_time,
            )
            user_role = None
            permission_level = permission_level_map.get(space.id)
            if permission_level:
                user_role = self._permission_level_to_space_user_role(permission_level)
                if user_role is not None:
                    subscription_status = SpaceSubscriptionStatusEnum.SUBSCRIBED
            if space.id in readable_space_with_view_permission:
                subscription_status = SpaceSubscriptionStatusEnum.SUBSCRIBED
            member_info = square_member_map.get(int(space.id))

            result_list.append(
                KnowledgeSpaceInfoResp(
                    **space.model_dump(),
                    **{
                        "space": space,
                        "is_followed": subscription_status == SpaceSubscriptionStatusEnum.SUBSCRIBED,
                        "is_pending": subscription_status == SpaceSubscriptionStatusEnum.PENDING,
                        "subscription_status": subscription_status,
                        "user_name": creator.user_name if creator else str(space.user_id),
                        "avatar": await UserService.get_avatar_share_link(creator.avatar) if creator else None,
                        "file_num": success_file_map.get(space.id, 0),
                        "follower_num": subscriber_count,
                        "user_role": user_role,
                        "can_unsubscribe": await self._can_unsubscribe_space(space, member_info),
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

    # ──────────────────────────── Members ─────────────────────────────────────

    async def get_space_members(
        self, space_id: int, page: int, page_size: int, keyword: str | None = None
    ) -> SpaceMemberPageResponse:
        from bisheng.user.domain.services.user import UserService

        """
        Paginate through the list of space members.
        - Verify if the current user has read permission
        - Support fuzzy search by username
        - Return user information and associated user groups
        - Sorting: Creators and administrators at the top, regular members sorted by user_id
        """
        await self._require_permission_id("knowledge_space", space_id, "manage_space_relation")

        search_user_ids = None
        if keyword:
            matched_users = await UserDao.afilter_users(user_ids=[], keyword=keyword)
            search_user_ids = [u.user_id for u in matched_users]
            if not search_user_ids:
                return SpaceMemberPageResponse(data=[], total=0)

        members = await SpaceChannelMemberDao.find_space_members_paginated(
            space_id=space_id, user_ids=search_user_ids, page=page, page_size=page_size
        )

        total = await SpaceChannelMemberDao.count_space_members_with_keyword(
            space_id=space_id, user_ids=search_user_ids
        )

        if not members:
            return SpaceMemberPageResponse(data=[], total=total)

        member_user_ids = [m.user_id for m in members]
        users = await UserDao.aget_user_by_ids(member_user_ids)
        user_map = {u.user_id: u for u in (users or [])}

        result_list = []
        for member in members:
            user = user_map.get(member.user_id)
            user_name = user.user_name if user else f"User {member.user_id}"

            # Query user groups the user belongs to
            user_groups = await self.login_user.get_user_groups(member.user_id)

            result_list.append(
                SpaceMemberResponse(
                    user_id=member.user_id,
                    user_name=user_name,
                    user_avatar=await UserService.get_avatar_share_link(user.avatar) if user else None,
                    user_role=member.user_role.value,
                    user_groups=user_groups,
                )
            )

        return SpaceMemberPageResponse(data=result_list, total=total)

    async def update_member_role(self, req: UpdateSpaceMemberRoleRequest) -> bool:
        """
        Set member role (admin/regular member).
        Permissions:
        - Creators can set anyone as an admin or member
        - Admins cannot promote others to admin, nor can they modify the roles of other admins or creators
        - Modifying the creator's role is not allowed
        """
        scope = await KnowledgeSpaceScopeDao.aget_by_space_id(req.space_id)
        if scope is not None and scope.level == KnowledgeSpaceLevelEnum.PERSONAL:
            raise PersonalSpaceProtectedError()
        # 1. Verify can_manage permission via ReBAC
        await self._require_permission_id("knowledge_space", req.space_id, "manage_space_relation")

        # Get current user's SCM role for business logic decisions
        current_role = await SpaceChannelMemberDao.async_get_active_member_role(req.space_id, self.login_user.user_id)

        # 2. Query target member
        target_membership = await SpaceChannelMemberDao.async_find_member(space_id=req.space_id, user_id=req.user_id)
        if not target_membership or not target_membership.is_active:
            raise ValueError("The target user is not a member of this space")

        # 3. Modifying the creator's role is not allowed
        if target_membership.user_role == UserRoleEnum.CREATOR:
            raise ValueError("Modifying the creator's role is not allowed")

        # 4. Admin permission limits
        if current_role == UserRoleEnum.ADMIN:
            # Admins cannot set others as admins
            if req.role == UserRoleEnum.ADMIN.value:
                raise ValueError("Admins do not have permission to set others as admins")
            # Admins cannot modify the roles of other admins
            if target_membership.user_role == UserRoleEnum.ADMIN:
                raise ValueError("Admins do not have permission to modify the roles of other admins")

        # 5. Check maximum limit when setting as an admin
        if req.role == UserRoleEnum.ADMIN.value:
            current_admins = await SpaceChannelMemberDao.async_get_members_by_space(
                space_id=req.space_id, user_roles=[UserRoleEnum.ADMIN]
            )
            if len(current_admins) >= 5:
                raise ValueError("Maximum number of administrators reached")

        should_notify_admin_assignment = (
            target_membership.user_role == UserRoleEnum.MEMBER and req.role == UserRoleEnum.ADMIN.value
        )
        should_notify_admin_revoked = (
            target_membership.user_role == UserRoleEnum.ADMIN and req.role == UserRoleEnum.MEMBER.value
        )
        had_manage_access = False
        if should_notify_admin_assignment:
            had_manage_access = await self._user_can_manage_space(
                target_membership.user_id,
                req.space_id,
            )

        # 6. Update role in SpaceChannelMember
        target_membership.user_role = UserRoleEnum(req.role)
        await SpaceChannelMemberDao.update(target_membership)
        await self.__class__.sync_direct_space_user_permissions(
            req.space_id,
            target_membership.user_id,
            target_membership.user_role,
            is_active=True,
        )

        if should_notify_admin_assignment and not had_manage_access:
            await self._send_admin_assignment_notification(
                space_id=req.space_id,
                target_user_id=target_membership.user_id,
            )
        if should_notify_admin_revoked:
            if not await self._user_can_manage_space(target_membership.user_id, req.space_id):
                await self._send_space_event_notification(
                    action_code=SPACE_ADMIN_REVOKED_MESSAGE,
                    receiver_user_ids=[target_membership.user_id],
                    space_id=req.space_id,
                    navigable=True,
                )

        return True

    async def remove_member(self, req: RemoveSpaceMemberRequest) -> bool:
        """
        Remove a member (hard delete).
        Permissions:
        - Creators can remove anyone (except themselves)
        - Admins can remove regular members
        - Admins cannot remove other admins or creators
        """
        scope = await KnowledgeSpaceScopeDao.aget_by_space_id(req.space_id)
        if scope is not None and scope.level == KnowledgeSpaceLevelEnum.PERSONAL:
            raise PersonalSpaceProtectedError()
        # 1. Verify can_manage permission via ReBAC
        await self._require_permission_id("knowledge_space", req.space_id, "manage_space_relation")

        # Get current user's SCM role for business logic decisions
        current_role = await SpaceChannelMemberDao.async_get_active_member_role(req.space_id, self.login_user.user_id)

        # 2. Cannot remove yourself
        if req.user_id == self.login_user.user_id:
            raise ValueError("Cannot remove yourself")

        # 3. Query target member
        target_membership = await SpaceChannelMemberDao.async_find_member(space_id=req.space_id, user_id=req.user_id)
        if not target_membership or not target_membership.is_active:
            raise ValueError("The target user is not a member of this space")

        # 4. Removing the creator is not allowed
        if target_membership.user_role == UserRoleEnum.CREATOR:
            raise ValueError("Removing the creator is not allowed")

        # 5. Admins cannot remove other admins
        if current_role == UserRoleEnum.ADMIN:
            if target_membership.user_role == UserRoleEnum.ADMIN:
                raise ValueError("Admins do not have permission to remove other admins")

        await self._revoke_direct_space_user_permissions(req.space_id, req.user_id)

        # 6. Hard delete: remove from database
        await SpaceChannelMemberDao.delete_space_member(space_id=req.space_id, user_id=req.user_id)
        if not await self._user_can_read_space(req.user_id, req.space_id):
            await self._send_space_event_notification(
                action_code=SPACE_MEMBER_REMOVED_MESSAGE,
                receiver_user_ids=[req.user_id],
                space_id=req.space_id,
                navigable=False,
            )
        return True

    async def _send_admin_assignment_notification(
        self,
        space_id: int,
        target_user_id: int,
    ) -> None:
        """Notify a space member after being promoted from member to admin."""
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()

        user = await UserDao.aget_user(target_user_id)
        target_user_name = user.user_name if user else f"User {target_user_id}"

        content = [
            {
                "type": "user",
                "content": f"@{target_user_name}",
                "metadata": {"user_id": target_user_id},
            },
            {
                "type": "system_text",
                "content": SPACE_ADMIN_ASSIGNMENT_MESSAGE,
            },
            {
                "type": "business_url",
                "content": f"--{space.name}",
                "metadata": {
                    "business_type": "knowledge_space_id",
                    "data": {"knowledge_space_id": str(space.id)},
                },
            },
        ]

        if not self.message_service:
            return

        await self.message_service.send_generic_notify(
            sender=self.login_user.user_id,
            receiver_user_ids=[target_user_id],
            content_item_list=content,
            action_code=SPACE_ADMIN_ASSIGNMENT_MESSAGE,
        )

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

    async def _notify_folder_deleted(self, *, folder_name: str, space_id: int) -> None:
        """Best-effort inbox notify to department admins after a folder delete."""
        if not self.message_service:
            return
        try:
            from bisheng.approval.domain.services.approver_resolver import (
                resolve_folder_delete_notify_recipients,
            )

            receiver_user_ids = await resolve_folder_delete_notify_recipients(self.login_user.user_id)
            if not receiver_user_ids:
                return
            await self.message_service.send_generic_notify(
                sender=self.login_user.user_id,
                receiver_user_ids=receiver_user_ids,
                content_item_list=build_notify_content(
                    action_code=FOLDER_DELETED_MESSAGE,
                    target_name=folder_name,
                    business_type="knowledge_space_id",
                    business_id=space_id,
                    actor_user_id=self.login_user.user_id,
                    actor_user_name=getattr(self.login_user, "user_name", None),
                    navigable=False,
                ),
                action_code=FOLDER_DELETED_MESSAGE,
            )
        except Exception:
            # Notification must not fail the folder delete itself.
            _logger.exception(
                "failed to send folder-deleted notification: space_id=%s folder_name=%s",
                space_id,
                folder_name,
            )

    async def _notify_favorite_source_changed(
        self,
        *,
        source_space_id: int,
        source_file_id: int,
        file_name: str,
        action_code: str,
        before_value: Any,
        after_value: Any,
    ) -> None:
        """在业务变更成功后尽力投递一条收藏字段变化事件。"""
        normalized_before = self._normalize_favorite_change_value(before_value)
        normalized_after = self._normalize_favorite_change_value(after_value)
        if normalized_before == normalized_after:
            return
        try:
            enqueue_favorite_change_events(
                [
                    FavoriteChangeEvent(
                        tenant_id=int(self.login_user.tenant_id),
                        source_space_id=int(source_space_id),
                        source_file_id=int(source_file_id),
                        file_name=file_name or "",
                        action_code=action_code,
                        before_value=normalized_before,
                        after_value=normalized_after,
                        actor_user_id=int(self.login_user.user_id),
                        actor_user_name=getattr(self.login_user, "user_name", None),
                    )
                ]
            )
        except Exception:
            _logger.exception(
                "failed to enqueue favorite change: file_id=%s action_code=%s",
                source_file_id,
                action_code,
            )

    @staticmethod
    def _normalize_favorite_change_value(value: Any) -> Any:
        if isinstance(value, (list, tuple, set)):
            return sorted({str(item).strip() for item in value if str(item).strip()})
        return value

    @staticmethod
    async def _user_can_manage_space(user_id: int, space_id: int) -> bool:
        return await PermissionService.check(
            user_id=user_id,
            relation="can_manage",
            object_type="knowledge_space",
            object_id=str(space_id),
        )

    @staticmethod
    async def _user_can_read_space(user_id: int, space_id: int) -> bool:
        return await PermissionService.check(
            user_id=user_id,
            relation="can_read",
            object_type="knowledge_space",
            object_id=str(space_id),
        )

    async def _enrich_with_version_info(self, items: list[KnowledgeFile]) -> list[KnowledgeFile]:
        """Attach version_no / is_multi_version / has_similar to file items in-place.

        Requires self.version_repo to be set.  Folders are skipped (file_type==0).
        The method mutates each KnowledgeFile object by setting dynamic attributes;
        these are picked up by _handle_file_folder_extra_info when it calls
        model_dump() because it updates the dict with the extra fields.
        Returns the same list for convenience.
        """
        if not self.version_repo:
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

        actionable_similar_file_ids: set[int] | None = None
        similar_candidate_repo = getattr(self, "similar_candidate_repo", None)
        if similar_candidate_repo is not None:
            # A file already in a multi-version chain used to be excluded here, so
            # its badge never appeared even when it had live candidates. Being
            # versioned and having a near-duplicate elsewhere are separate facts;
            # the link path accepts both, so the badge has to show for both.
            similar_source_file_ids = [int(item.id) for item in file_items if item.similar_status == 1]
            actionable_similar_file_ids = await similar_candidate_repo.find_actionable_source_file_ids(
                similar_source_file_ids
            )

        for item in file_items:
            ver = ver_by_file.get(item.id)
            if ver is not None:
                count = doc_version_counts.get(ver.document_id, 1)
                item._version_no = ver.version_no
                item._is_multi_version = count > 1
                item._canonical_document_id = int(ver.document_id)
                item._canonical_version_id = int(ver.id)
            else:
                item._version_no = None
                item._is_multi_version = False
                item._canonical_document_id = None
                item._canonical_version_id = None
            if actionable_similar_file_ids is None:
                item._has_similar = item.similar_status == 1
            else:
                item._has_similar = item.id in actionable_similar_file_ids

        return items

    async def _resolve_shougang_portal_source_folder_paths(self, items: list[dict]) -> dict[int, str]:
        folder_path_map, _ = await self._resolve_shougang_portal_source_paths(items)
        return folder_path_map

    async def _resolve_shougang_portal_source_metadata(
        self, items: list[dict], *, search_context=None
    ) -> dict[int, dict]:
        """Resolve source locations without changing an entry's local placement.

        Published files are usually flattened to the root of the public space
        (the approval publish handler copies them with target_file_level_path=''),
        so their original folder structure is recovered from
        user_metadata.shougang_portal_publish.{source_space_id, source_file_id}.
        Share entries use share_source_file_id because their own knowledge_id and
        file_level_path describe the receiver placement, not the sharing source.
        Files without publish metadata fall back to their own knowledge_id and
        file_level_path. If the physical file path is root but the file is the
        primary version of a logical document, the document's folder path is
        used before falling back to a root source path.

        The result uses separate source_* fields so callers never overwrite the
        receiver entry's knowledge_id/file_level_path.
        """
        resolved_metadata: dict[int, dict] = {}
        unresolved_items: list[dict] = []
        for item in items:
            item_id = int(item.get("id") or 0)
            source_space_id = int(item.get("source_space_id") or 0)
            source_space_name = str(item.get("source_space_name") or "")
            source_path = str(item.get("source_path") or "")
            is_share = str(item.get("entry_type") or "") == KnowledgeFileEntryType.SHARE.value
            has_share_department = not is_share or "source_department_name" in item
            if item_id and source_space_id and source_space_name and source_path and has_share_department:
                source_department_name = str(item.get("source_department_name") or "")
                resolved_metadata[item_id] = {
                    "source_space_id": source_space_id,
                    "source_space_name": source_space_name,
                    "source_department_name": source_department_name,
                    "source_department_short_name": item.get("source_department_short_name"),
                    "source_department_display_name": str(
                        item.get("source_department_display_name") or source_department_name
                    ),
                    "source_folder_path": str(item.get("source_folder_path") or ""),
                    "source_path": source_path,
                }
            else:
                unresolved_items.append(item)

        share_source_file_by_item: dict[int, int] = {}
        publish_source_file_by_item: dict[int, int] = {}
        explicit_source_file_ids: set[int] = set()
        current_source_by_item: dict[int, tuple[int, str, str]] = {}
        for item in unresolved_items:
            item_id = int(item.get("id") or 0)
            knowledge_id = int(item.get("knowledge_id") or item.get("space_id") or 0)
            if item_id and knowledge_id:
                current_source_by_item[item_id] = (
                    knowledge_id,
                    str(item.get("file_level_path") or ""),
                    str(item.get("file_name") or item.get("title") or ""),
                )

            share_source_file_id = (
                item.get("share_source_file_id")
                if str(item.get("entry_type") or "") == KnowledgeFileEntryType.SHARE.value
                else None
            )
            if share_source_file_id:
                share_source_file_by_item[item_id] = int(share_source_file_id)
                explicit_source_file_ids.add(int(share_source_file_id))
                continue

            metadata = item.get("user_metadata") or {}
            publish = metadata.get("shougang_portal_publish") if isinstance(metadata, dict) else None
            source_file_id = publish.get("source_file_id") if isinstance(publish, dict) else None
            if source_file_id:
                publish_source_file_by_item[item_id] = int(source_file_id)
                explicit_source_file_ids.add(int(source_file_id))

        source_files = (
            await search_context.rows("files", explicit_source_file_ids)
            if search_context is not None
            else await KnowledgeFileDao.aget_file_by_ids(list(explicit_source_file_ids))
            if explicit_source_file_ids
            else []
        )
        source_file_map = {int(f.id): f for f in source_files}

        shared_source_by_item: dict[int, tuple[int, str, str]] = {}
        for item_id, source_file_id in share_source_file_by_item.items():
            source_file = source_file_map.get(source_file_id)
            if source_file is None:
                continue
            shared_source_by_item[item_id] = (
                int(source_file.knowledge_id),
                str(source_file.file_level_path or ""),
                str(source_file.file_name or ""),
            )

        published_source_by_item: dict[int, tuple[int, str, str]] = {}
        for item_id, source_file_id in publish_source_file_by_item.items():
            source_file = source_file_map.get(source_file_id)
            if source_file is None:
                continue
            published_source_by_item[item_id] = (
                int(source_file.knowledge_id),
                str(source_file.file_level_path or ""),
                str(source_file.file_name or ""),
            )

        document_source_by_item: dict[int, tuple[int, str, str]] = {}
        document_candidate_ids = [
            item_id for item_id in current_source_by_item if item_id not in share_source_file_by_item
        ]
        if document_candidate_ids and self.version_repo and self.doc_repo:
            versions = (
                await search_context.rows("primary_versions", document_candidate_ids)
                if search_context is not None
                else await self.version_repo.find_primary_versions_by_file_ids(document_candidate_ids)
            )
            version_by_file = {
                int(version.knowledge_file_id): version
                for version in versions
                if getattr(version, "knowledge_file_id", None) is not None
            }
            document_ids = list(
                {
                    int(version.document_id)
                    for version in version_by_file.values()
                    if getattr(version, "document_id", None) is not None
                }
            )
            documents = (
                await search_context.rows("documents", document_ids)
                if search_context is not None
                else await self.doc_repo.find_by_ids(document_ids)
                if document_ids
                else []
            )
            document_map = {
                int(document.id): document for document in documents if getattr(document, "id", None) is not None
            }
            for item_id, (knowledge_id, _file_level_path, file_name) in current_source_by_item.items():
                version = version_by_file.get(item_id)
                document = document_map.get(int(version.document_id)) if version else None
                document_path = str(getattr(document, "file_level_path", "") or "") if document else ""
                if document_path:
                    document_source_by_item[item_id] = (
                        int(getattr(document, "knowledge_id", knowledge_id) or knowledge_id),
                        document_path,
                        file_name,
                    )

        source_record_by_item: dict[int, tuple[int, str, str]] = {}
        all_item_ids = (
            set(current_source_by_item)
            | set(shared_source_by_item)
            | set(published_source_by_item)
            | set(document_source_by_item)
        )
        for item_id in all_item_ids:
            shared_source = shared_source_by_item.get(item_id)
            published_source = published_source_by_item.get(item_id)
            current_source = current_source_by_item.get(item_id)
            document_source = document_source_by_item.get(item_id)
            if shared_source:
                source_record_by_item[item_id] = shared_source
            elif published_source and published_source[1]:
                source_record_by_item[item_id] = published_source
            elif current_source and current_source[1]:
                source_record_by_item[item_id] = current_source
            elif document_source and document_source[1]:
                source_record_by_item[item_id] = document_source
            elif published_source:
                source_record_by_item[item_id] = published_source
            elif current_source:
                source_record_by_item[item_id] = current_source
            elif document_source:
                source_record_by_item[item_id] = document_source

        if not source_record_by_item:
            return resolved_metadata

        folder_ids: set[int] = set()
        source_space_ids: set[int] = set()
        for knowledge_id, file_level_path, _file_name in source_record_by_item.values():
            source_space_ids.add(knowledge_id)
            folder_ids.update(int(part) for part in file_level_path.split("/") if part)

        folder_name_map: dict[int, str] = {}
        if folder_ids:
            folders = (
                await search_context.rows("files", folder_ids)
                if search_context is not None
                else await KnowledgeFileDao.aget_file_by_ids(list(folder_ids))
            )
            folder_name_map = {
                int(f.id): str(f.file_name or "") for f in folders if int(f.file_type) == FileType.DIR.value
            }

        space_name_map: dict[int, str] = {}
        source_department_name_map: dict[int, str] = {}
        source_department_short_name_map: dict[int, str | None] = {}
        source_department_display_name_map: dict[int, str] = {}
        if source_space_ids:
            if shared_source_by_item:
                space_metadata = (
                    await search_context.source_metadata(source_space_ids)
                    if search_context is not None
                    else await KnowledgeDao.async_get_space_source_metadata_by_ids(list(source_space_ids))
                )
                space_name_map = {
                    int(space_id): str(metadata[0] or space_id) for space_id, metadata in space_metadata.items()
                }
                source_department_name_map = {
                    int(space_id): str(metadata[1] or "") for space_id, metadata in space_metadata.items()
                }
                source_department_short_name_map = {
                    int(space_id): metadata[2] for space_id, metadata in space_metadata.items()
                }
                source_department_display_name_map = {
                    int(space_id): str(metadata[3] or metadata[1] or "")
                    for space_id, metadata in space_metadata.items()
                }
            else:
                source_spaces = (
                    await search_context.rows("spaces", source_space_ids)
                    if search_context is not None
                    else await KnowledgeDao.async_get_spaces_by_ids(list(source_space_ids))
                )
                space_name_map = {int(space.id): str(space.name or space.id) for space in source_spaces}

        for item_id, (knowledge_id, file_level_path, file_name) in source_record_by_item.items():
            space_name = space_name_map.get(knowledge_id, str(knowledge_id))
            folder_segments: list[str] = []
            for part in file_level_path.split("/"):
                folder_name = folder_name_map.get(int(part)) if part else None
                if folder_name:
                    folder_segments.append(folder_name)
            source_folder_path = "/".join([space_name, *folder_segments])
            if folder_segments:
                source_tail_segments = [*folder_segments, *([file_name] if file_name else [])]
                source_path = f"{space_name}>{'/'.join(source_tail_segments)}"
            else:
                source_path = space_name
            resolved_metadata[item_id] = {
                "source_space_id": knowledge_id,
                "source_space_name": space_name,
                "source_folder_path": source_folder_path,
                "source_path": source_path,
            }
            if item_id in shared_source_by_item:
                resolved_metadata[item_id]["source_department_name"] = source_department_name_map.get(
                    knowledge_id,
                    "",
                )
                resolved_metadata[item_id]["source_department_short_name"] = source_department_short_name_map.get(
                    knowledge_id
                )
                resolved_metadata[item_id]["source_department_display_name"] = source_department_display_name_map.get(
                    knowledge_id,
                    source_department_name_map.get(knowledge_id, ""),
                )
        return resolved_metadata

    async def _resolve_shougang_portal_source_paths(
        self, items: list[dict], *, search_context=None
    ) -> tuple[dict[int, str], dict[int, str]]:
        """Resolve readable source folder and document paths for portal files."""
        metadata = await self._resolve_shougang_portal_source_metadata(
            items, **({"search_context": search_context} if search_context is not None else {})
        )
        folder_path_map = {item_id: str(item.get("source_folder_path") or "") for item_id, item in metadata.items()}
        source_path_map = {item_id: str(item.get("source_path") or "") for item_id, item in metadata.items()}
        return folder_path_map, source_path_map

    async def _count_folder_file_stats(
        self,
        folder: KnowledgeFile,
        *,
        permission_context: dict | None = None,
    ) -> dict[str, int]:
        from sqlalchemy import or_

        prefix = f"{folder.file_level_path or ''}/{folder.id}"
        stmt = (
            select(KnowledgeFile.status, func.count(KnowledgeFile.id))
            .where(
                KnowledgeFile.knowledge_id == folder.knowledge_id,
                KnowledgeFile.file_type == FileType.FILE.value,
                KnowledgeFileDao.active_inventory_predicate(),
                or_(
                    col(KnowledgeFile.file_level_path) == prefix,
                    col(KnowledgeFile.file_level_path).like(f"{prefix}/%"),
                ),
            )
            .group_by(KnowledgeFile.status)
        )

        in_progress_statuses = {
            KnowledgeFileStatus.PROCESSING.value,
            KnowledgeFileStatus.WAITING.value,
            KnowledgeFileStatus.REBUILDING.value,
        }
        async with get_async_db_session() as session:
            rows = (await session.exec(stmt)).all()

        total = sum(row[1] for row in rows)
        success = sum(row[1] for row in rows if row[0] == KnowledgeFileStatus.SUCCESS.value)
        processing = sum(row[1] for row in rows if row[0] in in_progress_statuses)
        visible_success = await self._count_visible_success_files_under_folder(
            folder,
            prefix,
            permission_context=permission_context,
        )
        return {
            "file_num": total,
            "success_file_num": success,
            "visible_success_file_num": visible_success,
            "processing_file_num": processing,
        }

    async def _load_folder_stat_counts(self, folders: list[KnowledgeFile]) -> dict[int, dict[str, int]]:
        folder_counts: dict[int, dict[str, int]] = {}
        if not folders:
            return folder_counts

        folders_by_space: dict[int, list[KnowledgeFile]] = {}
        for folder in folders:
            folders_by_space.setdefault(int(folder.knowledge_id), []).append(folder)

        async def count_folder(folder: KnowledgeFile, permission_context: dict):
            folder_counts[int(folder.id)] = await self._count_folder_file_stats(
                folder,
                permission_context=permission_context,
            )

        for space_id, space_folders in folders_by_space.items():
            permission_context = await self._build_child_permission_context(space_id)
            await asyncio.gather(*(count_folder(folder, permission_context) for folder in space_folders))

        return folder_counts

    async def _load_folder_direct_counts(self, folders: list[KnowledgeFile]) -> dict[int, dict[str, int | bool]]:
        """Shallow folder stats: DIRECT-child SUCCESS file count + has_children.

        One batched query per space. NO recursion, NO permission (OpenFGA) checks.
        A direct child of a folder has ``file_level_path == f"{folder.file_level_path}/{folder.id}"``.
        ``visible_success_file_num`` here means direct SUCCESS files (not deep, not visibility-filtered);
        precise <=20 enforcement stays in ``resolve_qa_scope_file_ids`` at QA time.
        """

        folder_counts: dict[int, dict[str, int | bool]] = {}
        if not folders:
            return folder_counts

        prefix_to_folder: dict[str, int] = {}
        prefixes_by_space: dict[int, list[str]] = {}
        for folder in folders:
            prefix = f"{folder.file_level_path or ''}/{folder.id}"
            prefix_to_folder[prefix] = int(folder.id)
            prefixes_by_space.setdefault(int(folder.knowledge_id), []).append(prefix)
            folder_counts[int(folder.id)] = {
                "file_num": 0,
                "success_file_num": 0,
                "visible_success_file_num": 0,
                "processing_file_num": 0,
                "has_children": False,
            }

        in_progress_statuses = {
            KnowledgeFileStatus.PROCESSING.value,
            KnowledgeFileStatus.WAITING.value,
            KnowledgeFileStatus.REBUILDING.value,
        }
        for space_id, prefixes in prefixes_by_space.items():
            stmt = (
                select(
                    KnowledgeFile.file_level_path,
                    KnowledgeFile.file_type,
                    KnowledgeFile.status,
                    func.count(KnowledgeFile.id),
                )
                .where(
                    KnowledgeFile.knowledge_id == space_id,
                    col(KnowledgeFile.file_level_path).in_(prefixes),
                    KnowledgeFileDao.active_inventory_predicate(),
                )
                .group_by(
                    KnowledgeFile.file_level_path,
                    KnowledgeFile.file_type,
                    KnowledgeFile.status,
                )
            )
            async with get_async_db_session() as session:
                rows = (await session.exec(stmt)).all()
            for level_path, file_type, status, count in rows:
                folder_id = prefix_to_folder.get(level_path)
                if folder_id is None:
                    continue
                entry = folder_counts[folder_id]
                entry["has_children"] = True
                if file_type == FileType.FILE.value:
                    entry["file_num"] += count
                    if status == KnowledgeFileStatus.SUCCESS.value:
                        entry["success_file_num"] += count
                        entry["visible_success_file_num"] += count
                    elif status in in_progress_statuses:
                        entry["processing_file_num"] += count
        return folder_counts

    @staticmethod
    def _has_folder_stats_filters(
        *,
        file_status: list[int] | None = None,
        keyword: str | None = None,
        tag_ids: list[int] | None = None,
    ) -> bool:
        return bool(file_status or (keyword or "").strip() or tag_ids)

    async def _resolve_folder_stats_tag_file_ids(self, tag_ids: list[int] | None) -> list[int] | None:
        if not tag_ids:
            return None
        resources = await TagDao.aget_resources_by_tags(tag_ids, ResourceTypeEnum.SPACE_FILE)
        file_ids: list[int] = []
        for resource in resources or []:
            try:
                file_ids.append(int(resource.resource_id))
            except (TypeError, ValueError):
                continue
        return list(dict.fromkeys(file_ids))

    async def _resolve_folder_stats_keyword_file_ids(
        self,
        *,
        space: Any,
        keyword: str,
        filter_file_ids: list[int] | None = None,
    ) -> list[int]:
        from bisheng.knowledge.domain.services.shared_space_file_queries import search_shared_space_file_ids

        return await search_shared_space_file_ids(
            spaces=[space],
            keyword=keyword,
            filter_file_ids=filter_file_ids,
        )

    async def _load_filtered_folder_stat_counts(
        self,
        *,
        space: Any,
        folders: list[KnowledgeFile],
        file_status: list[int] | None = None,
        keyword: str | None = None,
        tag_ids: list[int] | None = None,
    ) -> dict[int, dict[str, int]]:
        folder_counts: dict[int, dict[str, int]] = {
            int(folder.id): {
                "file_num": 0,
                "success_file_num": 0,
                "visible_success_file_num": 0,
                "processing_file_num": 0,
            }
            for folder in folders
        }
        if not folders:
            return folder_counts

        normalized_keyword = (keyword or "").strip()
        filter_file_ids = await self._resolve_folder_stats_tag_file_ids(tag_ids)
        if tag_ids and not filter_file_ids:
            return folder_counts

        extra_file_ids: list[int] | None = None
        if normalized_keyword:
            extra_file_ids = await self._resolve_folder_stats_keyword_file_ids(
                space=space,
                keyword=normalized_keyword,
                filter_file_ids=filter_file_ids,
            )

        exclude_file_ids: list[int] | None = None
        if self.version_repo is not None:
            exclude_file_ids = await self.version_repo.find_non_primary_file_ids() or None
        from bisheng.knowledge.domain.services.knowledge_recycle_service import KnowledgeRecycleService

        recycled = await KnowledgeRecycleService.list_recycled_file_ids(int(space.id))
        if recycled:
            exclude_file_ids = list(dict.fromkeys([*(exclude_file_ids or []), *recycled])) or None

        filtered_files = await KnowledgeFileDao.aget_file_by_filters(
            int(space.id),
            file_name=normalized_keyword or None,
            status=file_status,
            file_ids=filter_file_ids,
            extra_file_ids=extra_file_ids,
            file_type=FileType.FILE.value,
            exclude_file_ids=exclude_file_ids,
            browsable_entries_only=True,
        )

        in_progress_statuses = {
            KnowledgeFileStatus.PROCESSING.value,
            KnowledgeFileStatus.WAITING.value,
            KnowledgeFileStatus.REBUILDING.value,
        }
        permission_context = await self._build_child_permission_context(int(space.id))
        success_files = [file for file in filtered_files if file.status == KnowledgeFileStatus.SUCCESS.value]
        visible_success_files = (
            await self._filter_visible_child_items(
                success_files,
                space_id=int(space.id),
                context=permission_context,
            )
            if success_files
            else []
        )
        visible_success_ids = {int(file.id) for file in visible_success_files}

        for folder in folders:
            folder_id = int(folder.id)
            prefix = f"{folder.file_level_path or ''}/{folder.id}"
            descendants = [
                file
                for file in filtered_files
                if file.file_level_path == prefix or str(file.file_level_path or "").startswith(f"{prefix}/")
            ]
            folder_counts[folder_id] = {
                "file_num": len(descendants),
                "success_file_num": sum(1 for file in descendants if file.status == KnowledgeFileStatus.SUCCESS.value),
                "visible_success_file_num": sum(1 for file in descendants if int(file.id) in visible_success_ids),
                "processing_file_num": sum(1 for file in descendants if file.status in in_progress_statuses),
            }
        return folder_counts

    async def count_space_files(self, space_id: int) -> dict[str, int]:
        """Count active documents under a knowledge space.

        Matches folder ``file_num``: every non-deleted file, all statuses, folders excluded.
        """
        await self._require_read_permission(space_id)
        stmt = select(func.count(KnowledgeFile.id)).where(
            KnowledgeFile.knowledge_id == space_id,
            KnowledgeFile.file_type == FileType.FILE.value,
            KnowledgeFileDao.active_inventory_predicate(),
        )
        async with get_async_db_session() as session:
            total = (await session.exec(stmt)).one()
        return {"file_num": int(total or 0)}

    async def count_direct_directory_files(self, space_id: int, parent_id: int | None = None) -> dict[str, int]:
        """当前目录这一层、当前用户可见的文件数. parent_id 为空表示知识库根目录."""
        from bisheng.knowledge.domain.services.direct_visible_file_count import (
            count_visible_direct_files,
        )

        await self._require_read_permission(space_id)
        if parent_id is not None:
            folder = await KnowledgeFileDao.query_by_id(int(parent_id))
            if folder is None or int(folder.knowledge_id) != int(space_id):
                raise SpaceFolderNotFoundError()
            await self._require_resource_permission("can_read", "folder", int(parent_id))
        # 与当前目录列表一致: 旧版本和回收站文件不出现在列表里, 也不能计入右下角数量.
        exclude_file_ids: list[int] | None = None
        if self.version_repo is not None:
            exclude_file_ids = (
                await self.version_repo.find_non_primary_file_ids_by_knowledge_ids([int(space_id)]) or None
            )
        from bisheng.knowledge.domain.services.knowledge_recycle_service import KnowledgeRecycleService

        recycled = await KnowledgeRecycleService.list_recycled_file_ids(int(space_id))
        if recycled:
            exclude_file_ids = list(dict.fromkeys([*(exclude_file_ids or []), *recycled])) or None
        permission_context = await self._build_child_permission_context(space_id)

        async def list_batch(cursor: list | None):
            return await SpaceFileDao.async_list_children(
                int(space_id),
                parent_id,
                order_field="update_time",
                order_sort="asc",
                page=0,
                page_size=100,
                file_type=FileType.FILE.value,
                exclude_file_ids=exclude_file_ids,
                cursor=cursor,
            )

        async def filter_visible(items: list):
            return await self._filter_visible_child_items(
                items,
                space_id=int(space_id),
                context=permission_context,
            )

        total = await count_visible_direct_files(
            list_batch=list_batch,
            filter_visible=filter_visible,
        )
        return {"file_num": int(total or 0)}

    async def get_space_folder_stats(
        self,
        space_id: int,
        folder_ids: list[int],
        *,
        file_status: list[int] | None = None,
        keyword: str | None = None,
        tag_ids: list[int] | None = None,
    ) -> dict:
        unique_folder_ids = self._dedupe_ids([int(folder_id) for folder_id in folder_ids or []])
        if not unique_folder_ids:
            return {"stats": []}

        space = await self._require_read_permission(space_id)
        folders = await KnowledgeFileDao.aget_file_by_ids(unique_folder_ids)
        folder_by_id = {int(folder.id): folder for folder in folders}
        if set(folder_by_id) != set(unique_folder_ids):
            raise SpaceFolderNotFoundError()

        ordered_folders: list[KnowledgeFile] = []
        for folder_id in unique_folder_ids:
            folder = self._ensure_space_folder(folder_by_id.get(folder_id), space_id)
            ordered_folders.append(folder)

        await asyncio.gather(
            *(self._require_resource_permission("can_read", "folder", int(folder.id)) for folder in ordered_folders)
        )

        if self._has_folder_stats_filters(
            file_status=file_status,
            keyword=keyword,
            tag_ids=tag_ids,
        ):
            folder_counts = await self._load_filtered_folder_stat_counts(
                space=space,
                folders=ordered_folders,
                file_status=file_status,
                keyword=keyword,
                tag_ids=tag_ids,
            )
        else:
            folder_counts = await self._load_folder_stat_counts(ordered_folders)
        return {
            "stats": [
                {
                    "folder_id": folder_id,
                    **folder_counts.get(
                        folder_id,
                        {
                            "file_num": 0,
                            "success_file_num": 0,
                            "visible_success_file_num": 0,
                            "processing_file_num": 0,
                        },
                    ),
                }
                for folder_id in unique_folder_ids
            ]
        }

    async def _load_file_tags_batch(self, file_ids: list[int]) -> dict[int, list[dict]]:
        """Load approved file tags and pending review tags for display."""
        if not file_ids:
            return {}

        resource_ids = [str(file_id) for file_id in file_ids]
        tenant_id = int(self.login_user.tenant_id)
        tag_dict = await asyncio.to_thread(
            TagDao.get_tags_by_resource_batch,
            [ResourceTypeEnum.SPACE_FILE],
            resource_ids,
        )
        review_tag_dict = await asyncio.to_thread(
            ReviewTagDao.get_tags_by_resource_batch,
            [ResourceTypeEnum.SPACE_FILE],
            resource_ids,
            tenant_id=tenant_id,
        )

        file_tags: dict[int, list[dict]] = {}
        for file_id in file_ids:
            fid_str = str(file_id)
            items: list[dict] = []
            seen_names: set[str] = set()
            for tag in tag_dict.get(fid_str, []):
                name = (tag.name or "").strip()
                if not name:
                    continue
                seen_names.add(name.lower())
                items.append({"id": tag.id, "name": tag.name, "resource_type": tag.resource_type})
            for review_tag in review_tag_dict.get(fid_str, []):
                if review_tag.review_status != 0:
                    continue
                name = (review_tag.name or "").strip()
                if not name or name.lower() in seen_names:
                    continue
                items.append(
                    {
                        "id": review_tag.id,
                        "name": review_tag.name,
                        "resource_type": review_tag.resource_type,
                        "review_status": review_tag.review_status,
                    }
                )
            if items:
                file_tags[file_id] = items
        return file_tags

    async def _load_document_distribution_info(
        self,
        files: list[KnowledgeFile],
        *,
        search_context=None,
    ) -> dict[int, dict]:
        from bisheng.knowledge.domain.services.knowledge_document_entry_resolver import (
            KnowledgeDocumentEntryResolver,
        )

        file_items = [item for item in files if item.file_type == FileType.FILE.value]
        document_ids = sorted(
            {int(item.reference_document_id) for item in file_items if item.reference_document_id is not None}
        )
        documents = (
            list((await search_context.ensure("documents", document_ids)).values())
            if search_context is not None
            else await self.doc_repo.find_by_ids(document_ids)
            if self.doc_repo is not None and document_ids
            else []
        )
        document_map = {int(document.id): document for document in documents}
        primary_version_ids = sorted(
            {int(document.primary_version_id) for document in documents if document.primary_version_id is not None}
        )
        primary_versions = (
            list((await search_context.ensure("versions", primary_version_ids)).values())
            if search_context is not None
            else (
                await self.version_repo.find_by_ids(primary_version_ids)
                if self.version_repo is not None and primary_version_ids
                else []
            )
        )
        version_map = {int(version.id): version for version in primary_versions}
        primary_file_ids = sorted(
            {int(version.knowledge_file_id) for version in primary_versions if version.knowledge_file_id is not None}
        )
        primary_files = (
            list((await search_context.ensure("files", primary_file_ids)).values())
            if search_context is not None
            else await KnowledgeFileDao.aget_file_by_ids(primary_file_ids)
            if primary_file_ids
            else []
        )
        primary_file_map = {int(file.id): file for file in primary_files}

        distributed_entry_types = {
            KnowledgeFileEntryType.MANAGER.value,
            KnowledgeFileEntryType.PUBLISH.value,
            KnowledgeFileEntryType.SHARE.value,
        }
        original_uploader_ids = sorted(
            {int(item.original_uploader_id) for item in file_items if item.original_uploader_id is not None}
        )
        original_knowledge_ids = sorted(
            {
                int(item.original_knowledge_id)
                for item in file_items
                if item.entry_type in distributed_entry_types and item.original_knowledge_id is not None
            }
        )
        invalid_manager_space_ids = sorted(
            {
                int(document.knowledge_id)
                for item in file_items
                if item.entry_status == KnowledgeFileEntryStatus.INVALID.value
                and item.reference_document_id is not None
                and (document := document_map.get(int(item.reference_document_id))) is not None
                and document.lifecycle_status
                in {
                    KnowledgeDocumentLifecycleStatus.DELETING.value,
                    KnowledgeDocumentLifecycleStatus.INVALID.value,
                }
            }
        )
        distribution_space_ids = sorted(set(original_knowledge_ids) | set(invalid_manager_space_ids))
        original_users, original_spaces = await asyncio.gather(
            UserDao.aget_user_by_ids(original_uploader_ids) if original_uploader_ids else asyncio.sleep(0, result=[]),
            search_context.rows("spaces", distribution_space_ids)
            if search_context is not None
            else KnowledgeDao.async_get_spaces_by_ids(distribution_space_ids)
            if distribution_space_ids
            else asyncio.sleep(0, result=[]),
        )
        original_user_name_map = {int(user.user_id): str(user.user_name or user.user_id) for user in original_users}
        original_space_name_map = {int(space.id): str(space.name or space.id) for space in original_spaces}
        distribution_space_state_map = {int(space.id): getattr(space, "state", None) for space in original_spaces}

        info: dict[int, dict] = {}
        for item in file_items:
            permission_ids = self._entry_permission_ids_by_file.get(int(item.id))
            if permission_ids is None and search_context is not None:
                permission_ids = await search_context.display_permissions(self, item)
            if permission_ids is None:
                permission_ids = await self._get_effective_permission_ids(
                    "knowledge_file",
                    int(item.id),
                    space_id=int(item.knowledge_id),
                )
            entry_type = item.entry_type or "normal"
            capabilities = KnowledgeDocumentEntryResolver._capabilities(
                entry_type,
                set(permission_ids),
                allow_download=(
                    bool(item.allow_download) if entry_type == KnowledgeFileEntryType.SHARE.value else True
                ),
            )
            capability_payload = capabilities.model_dump()
            is_invalid = item.entry_status == KnowledgeFileEntryStatus.INVALID.value
            if is_invalid:
                capability_payload = KnowledgeDocumentEntryCapabilities(
                    can_delete="delete_file" in set(permission_ids)
                ).model_dump()
            document = (
                document_map.get(int(item.reference_document_id)) if item.reference_document_id is not None else None
            )
            primary_version = (
                version_map.get(int(document.primary_version_id))
                if document is not None and document.primary_version_id is not None
                else None
            )
            primary_file = (
                primary_file_map.get(int(primary_version.knowledge_file_id)) if primary_version is not None else None
            )
            canonical_document_id = (
                int(document.id) if document is not None else getattr(item, "_canonical_document_id", None)
            )
            canonical_version_id = (
                int(primary_version.id) if primary_version is not None else getattr(item, "_canonical_version_id", None)
            )
            manager_file_id = int(primary_version.knowledge_file_id) if primary_version is not None else int(item.id)
            if not capability_payload.get("can_edit_content", False):
                manager_file_id = None
            manager_space_id = int(document.knowledge_id) if document is not None else int(item.knowledge_id)
            if is_invalid:
                canonical_version_id = None
                manager_file_id = None
                manager_space_id = None
            if (
                is_invalid
                and document is not None
                and document.lifecycle_status == KnowledgeDocumentLifecycleStatus.ACTIVE.value
                and entry_type == KnowledgeFileEntryType.PUBLISH.value
            ):
                distribution_invalid_reason = "superseded_by_newer_publish"
            elif (
                is_invalid
                and document is not None
                and document.lifecycle_status
                in {
                    KnowledgeDocumentLifecycleStatus.DELETING.value,
                    KnowledgeDocumentLifecycleStatus.INVALID.value,
                }
                and distribution_space_state_map.get(int(document.knowledge_id)) == KnowledgeState.PUBLISHED.value
            ):
                distribution_invalid_reason = "manager_file_deleted"
            elif is_invalid:
                distribution_invalid_reason = "manager_space_deleted"
            else:
                distribution_invalid_reason = None
            is_distribution = item.reference_document_id is not None
            projection_ready = (
                item.projection_status == KnowledgeFileProjectionStatus.READY.value
                and item.applied_content_generation >= item.desired_content_generation
                and item.applied_entry_generation >= item.desired_entry_generation
                if is_distribution
                else True
            )
            item_info = {
                "_tag_source_file_id": (
                    int(primary_version.knowledge_file_id) if primary_version is not None else int(item.id)
                ),
                "entry_type": entry_type,
                "entry_status": (item.entry_status or KnowledgeFileEntryStatus.ACTIVE.value),
                "canonical_document_id": canonical_document_id,
                "canonical_version_id": canonical_version_id,
                "manager_file_id": manager_file_id,
                "manager_space_id": manager_space_id,
                "distribution_invalid_reason": distribution_invalid_reason,
                "desired_content_generation": (int(item.desired_content_generation) if is_distribution else 0),
                "applied_content_generation": (int(item.applied_content_generation) if is_distribution else 0),
                "desired_entry_generation": (int(item.desired_entry_generation) if is_distribution else 0),
                "applied_entry_generation": (int(item.applied_entry_generation) if is_distribution else 0),
                "projection_status": (
                    item.projection_status if is_distribution else KnowledgeFileProjectionStatus.READY.value
                ),
                "projection_ready": projection_ready,
                "capabilities": capability_payload,
            }
            if primary_version is not None:
                item_info["version_no"] = int(primary_version.version_no)
            if primary_file is not None:
                item_info["file_size"] = int(primary_file.file_size or 0)
            original_uploader_id = item.original_uploader_id
            if original_uploader_id is not None:
                item_info.update(
                    {
                        "original_uploader_id": int(original_uploader_id),
                        "original_uploader_name": original_user_name_map.get(int(original_uploader_id)),
                    }
                )
            if entry_type in distributed_entry_types:
                original_knowledge_id = item.original_knowledge_id
                item_info.update(
                    {
                        "original_knowledge_id": original_knowledge_id,
                        "original_knowledge_name": (
                            original_space_name_map.get(int(original_knowledge_id))
                            if original_knowledge_id is not None
                            else None
                        ),
                    }
                )
            info[int(item.id)] = item_info
        return info

    async def _find_pending_publish_approval_file_ids(
        self, res: list[KnowledgeFile], *, search_context=None
    ) -> set[int]:
        """Return ids of files that have at least one active publish approval.

        A publish approval instance keys its business resource as
        ``"{canonical_document_id}:{target_space_id}"``, so files are matched
        through their canonical document id (version row or
        reference_document_id fallback). Any active status (pending /
        exception / execute_failed) locks the file until the flow finishes.
        """
        file_items = [one for one in res if one.file_type != FileType.DIR.value]
        if not file_items:
            return set()

        prefix_to_file_ids: dict[str, set[int]] = {}
        doc_by_file: dict[int, int] = {}
        if self.version_repo:
            primary_versions = (
                await search_context.rows("primary_versions", [int(one.id) for one in file_items])
                if search_context is not None
                else await self.version_repo.find_primary_versions_by_file_ids([int(one.id) for one in file_items])
            )
            doc_by_file = {int(version.knowledge_file_id): int(version.document_id) for version in primary_versions}
        for one in file_items:
            document_id = doc_by_file.get(int(one.id))
            if document_id is None and one.reference_document_id:
                document_id = int(one.reference_document_id)
            if document_id is None:
                continue
            # The trailing colon keeps "12:" from matching document "123".
            prefix_to_file_ids.setdefault(f"{document_id}:", set()).add(int(one.id))
        if not prefix_to_file_ids:
            return set()

        from bisheng.approval.domain.repositories.approval_instance_repository import (
            ApprovalInstanceRepository,
        )
        from bisheng.approval.domain.services.shougang_approval_handler import FILE_PUBLISH_SCENARIO

        matched_resource_ids = await ApprovalInstanceRepository.find_active_resource_ids_by_prefixes(
            tenant_id=int(self.login_user.tenant_id),
            scenario_code=FILE_PUBLISH_SCENARIO,
            resource_id_prefixes=list(prefix_to_file_ids.keys()),
        )
        locked_file_ids: set[int] = set()
        for resource_id in matched_resource_ids:
            for prefix, file_ids in prefix_to_file_ids.items():
                if resource_id.startswith(prefix):
                    locked_file_ids.update(file_ids)
        return locked_file_ids

    async def _handle_file_folder_extra_info(
        self,
        res: list[KnowledgeFile],
        *,
        include_folder_counts: bool = True,
        folder_counts_override: dict[int, dict[str, int]] | None = None,
        enrich_files: bool = True,
        folder_count_mode: str = "deep",
        search_context=None,
        include_management_details: bool = True,
    ) -> list[dict]:
        perf_start = time.perf_counter()
        folder_ids = []
        file_ids = []
        for one in res:
            if one.file_type == FileType.DIR:
                folder_ids.append(one.id)
            else:
                file_ids.append(one.id)

        folder_counts = {}
        folder_counts_ms = 0.0
        if include_folder_counts and folder_ids:
            folder_counts_start = time.perf_counter()
            if folder_counts_override is not None:
                folder_counts = folder_counts_override
            else:
                folders = [f for f in res if f.file_type == FileType.DIR]
                if folder_count_mode == "shallow":
                    folder_counts = await self._load_folder_direct_counts(folders)
                else:
                    folder_counts = await self._load_folder_stat_counts(folders)
            folder_counts_ms = (time.perf_counter() - folder_counts_start) * 1000

        distribution_info = (
            await self._load_document_distribution_info(
                res,
                **({"search_context": search_context} if search_context is not None else {}),
            )
            if enrich_files and file_ids
            else {}
        )
        # 标签属于 canonical current primary；逻辑入口只复用展示，不复制标签关系。
        tag_source_by_file_id = {
            file_id: int(
                distribution_info.get(file_id, {}).get(
                    "_tag_source_file_id",
                    file_id,
                )
            )
            for file_id in file_ids
        }
        tag_source_file_ids = sorted(set(tag_source_by_file_id.values()))
        file_tags_start = time.perf_counter()
        file_tags = (
            await self._load_file_tags_batch(tag_source_file_ids)
            if enrich_files and include_management_details and tag_source_file_ids
            else {}
        )
        file_tags_ms = (time.perf_counter() - file_tags_start) * 1000

        pending_publish_start = time.perf_counter()
        pending_publish_file_ids = (
            await self._find_pending_publish_approval_file_ids(
                res,
                **({"search_context": search_context} if search_context is not None else {}),
            )
            if enrich_files and include_management_details and file_ids
            else set()
        )
        pending_publish_ms = (time.perf_counter() - pending_publish_start) * 1000

        serialize_start = time.perf_counter()
        result = []
        for one in res:
            item = one.model_dump()
            if one.file_type == FileType.DIR:
                if include_folder_counts:
                    counts = folder_counts.get(
                        int(one.id),
                        {
                            "file_num": 0,
                            "success_file_num": 0,
                            "visible_success_file_num": 0,
                            "processing_file_num": 0,
                        },
                    )
                    item.update(counts)
                item["summary"] = ""
            else:
                if enrich_files:
                    item["thumbnails"] = self.get_logo_share_link(one.thumbnails)
                    item["tags"] = file_tags.get(
                        tag_source_by_file_id.get(int(one.id), int(one.id)),
                        [],
                    )
                    item["summary"] = one.abstract or ""
                    # Expose upload-time business domain before file_encoding is generated.
                    item["business_domain_code"] = get_business_domain_code_from_file(one) or None
                    # Version enrichment fields set by _enrich_with_version_info (if version_repo is set).
                    item["version_no"] = getattr(one, "_version_no", None)
                    item["is_multi_version"] = getattr(one, "_is_multi_version", False)
                    item["has_similar"] = getattr(one, "_has_similar", (one.similar_status == 1))
                    # UI lock: file has a running publish approval, only download stays available.
                    item["has_pending_publish_approval"] = int(one.id) in pending_publish_file_ids
                    safe_distribution_info = dict(distribution_info.get(int(one.id), {}))
                    safe_distribution_info.pop(
                        "_tag_source_file_id",
                        None,
                    )
                    item.update(safe_distribution_info)
            result.append(item)

        share_items = [
            item
            for item in result
            if item.get("entry_type") == KnowledgeFileEntryType.SHARE.value and item.get("share_source_file_id")
        ]
        if share_items:
            source_metadata = await self._resolve_shougang_portal_source_metadata(
                share_items, **({"search_context": search_context} if search_context is not None else {})
            )
            for item in share_items:
                item.update(source_metadata.get(int(item.get("id") or 0), {}))

        _logger.info(
            "knowledge_space_children_extra_info_perf items=%s folders=%s files=%s "
            "folder_count_mode=%s enrich_files=%s folder_counts_ms=%.1f "
            "file_tags_ms=%.1f pending_publish_ms=%.1f serialize_ms=%.1f total_ms=%.1f",
            len(res),
            len(folder_ids),
            len(file_ids),
            folder_count_mode,
            enrich_files,
            folder_counts_ms,
            file_tags_ms,
            pending_publish_ms,
            (time.perf_counter() - serialize_start) * 1000,
            (time.perf_counter() - perf_start) * 1000,
        )
        return result

    async def _count_visible_success_files_under_folder(
        self,
        folder: KnowledgeFile,
        prefix: str,
        *,
        permission_context: dict | None = None,
    ) -> int:
        children = await SpaceFileDao.get_children_by_prefix(
            folder.knowledge_id,
            prefix,
            file_status=KnowledgeFileStatus.SUCCESS,
        )
        files = [item for item in children or [] if self._is_qa_scope_file(item, int(folder.knowledge_id))]
        if not files:
            return 0
        visible_files = await self._filter_visible_child_items(
            files,
            space_id=int(folder.knowledge_id),
            context=permission_context,
        )
        return len(visible_files)

    @staticmethod
    def _hide_restricted_status_items(
        items: list[KnowledgeFile],
        *,
        owner_user_id: int | None,
    ) -> list[KnowledgeFile]:
        """Drop files whose status is restricted (parse-failed / timeout / violation)
        unless the current user uploaded them. Folders are never dropped here.
        Callers gate this on the viewer NOT being a space manager."""
        return [
            item
            for item in items
            if item.file_type == FileType.DIR.value
            or item.status not in MEMBER_HIDDEN_FILE_STATUSES
            or item.user_id == owner_user_id
        ]

    async def _filter_visible_child_items(
        self,
        items: list[KnowledgeFile],
        *,
        space_id: int,
        context: dict | None = None,
    ) -> list[KnowledgeFile]:
        _increment_portal_search_perf("visible_check_count", len(items))
        semaphore = asyncio.Semaphore(_CHILD_PERMISSION_CHECK_CONCURRENCY)
        permission_context = context or await self._build_child_permission_context(space_id)

        async def can_view(item: KnowledgeFile) -> bool:
            async with semaphore:
                permission_id = "view_folder" if item.file_type == FileType.DIR.value else "view_file"
                effective_permissions = await self._get_child_item_effective_permission_ids(
                    item,
                    space_id=space_id,
                    context=permission_context,
                )
                if item.file_type != FileType.DIR.value:
                    self._entry_permission_ids_by_file[int(item.id)] = set(effective_permissions)
                    self._portal_file_download_map[int(item.id)] = "download_file" in effective_permissions
                if item.entry_status == KnowledgeFileEntryStatus.INVALID.value:
                    return True
                return permission_id in effective_permissions

        visibility = await asyncio.gather(*(can_view(item) for item in items))
        visible = [item for item, allowed in zip(items, visibility) if allowed]
        if not permission_context.get("can_view_all_statuses", False):
            visible = self._hide_restricted_status_items(
                visible,
                owner_user_id=self.login_user.user_id,
            )
        return visible

    @staticmethod
    def _paginate_items(items: list[KnowledgeFile], page: int, page_size: int) -> list[KnowledgeFile]:
        if not page or not page_size:
            return items
        start = (page - 1) * page_size
        return items[start : start + page_size]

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
    ) -> tuple[list[KnowledgeFile], bool]:
        """F027 cursor-paginated scan: keep fetching batches via keyset, fold
        through ReBAC filtering, stop once we've accumulated ``page_size + 1``
        visible items (the +1 probes ``has_more``) or the DB is exhausted.

        Returns ``(visible_page_items, has_more)`` — the visible items are
        already truncated to ``page_size`` if ``has_more`` is True.
        """
        from bisheng.knowledge.domain.models.knowledge_space_file import (
            build_child_order_cursor_key,
            normalize_child_order_field,
            normalize_child_order_sort,
        )

        visible_page_items: list[KnowledgeFile] = []
        order_field = normalize_child_order_field(order_field)
        order_sort = normalize_child_order_sort(order_sort)
        perf_start = time.perf_counter()
        permission_context_start = time.perf_counter()
        permission_context = await self._build_child_permission_context(space_id)
        permission_context_ms = (time.perf_counter() - permission_context_start) * 1000
        batch_cursor: list | None = list(cursor) if cursor else None
        db_fetch_ms = 0.0
        visibility_filter_ms = 0.0
        batch_count = 0
        db_item_count = 0
        visibility_check_count = 0

        def log_scan_perf(*, has_more: bool) -> None:
            _logger.info(
                "knowledge_space_children_visibility_scan_perf space_id=%s parent_id=%s "
                "page_size=%s batches=%s db_items=%s visibility_checks=%s visible_items=%s "
                "has_more=%s permission_context_ms=%.1f db_fetch_ms=%.1f "
                "visibility_filter_ms=%.1f total_ms=%.1f",
                space_id,
                parent_id,
                page_size,
                batch_count,
                db_item_count,
                visibility_check_count,
                len(visible_page_items),
                has_more,
                permission_context_ms,
                db_fetch_ms,
                visibility_filter_ms,
                (time.perf_counter() - perf_start) * 1000,
            )

        while True:
            db_fetch_start = time.perf_counter()
            batch_items = await SpaceFileDao.async_list_children(
                space_id,
                parent_id,
                file_ids=file_ids,
                order_field=order_field,
                order_sort=order_sort,
                file_status=file_status,
                page=0,  # cursor mode bypasses OFFSET
                page_size=_CHILD_PERMISSION_SCAN_BATCH_SIZE,
                file_type=file_type,
                exclude_file_ids=exclude_file_ids,
                cursor=batch_cursor,
            )
            db_fetch_ms += (time.perf_counter() - db_fetch_start) * 1000
            if not batch_items:
                break
            batch_count += 1
            db_item_count += len(batch_items)

            # Permission-check the fetched batch in chunks, stopping as soon as we
            # have page_size + 1 visible items. Each ReBAC check is an OpenFGA
            # round-trip, so filtering the whole batch (up to
            # _CHILD_PERMISSION_SCAN_BATCH_SIZE) just to return page_size items
            # wastes checks — early-stop bounds them to roughly what the page needs.
            # Chunk size page_size + 1 fills-and-probes a page in a single chunk
            # when items are visible; sparser visibility simply consumes more chunks.
            chunk_size = page_size + 1
            for chunk_start in range(0, len(batch_items), chunk_size):
                chunk = batch_items[chunk_start : chunk_start + chunk_size]
                visibility_check_count += len(chunk)
                visibility_filter_start = time.perf_counter()
                visible_chunk = await self._filter_visible_child_items(
                    chunk,
                    space_id=space_id,
                    context=permission_context,
                )
                visibility_filter_ms += (time.perf_counter() - visibility_filter_start) * 1000
                for item in visible_chunk:
                    visible_page_items.append(item)
                    if len(visible_page_items) > page_size:
                        # Got the +1 probe — done scanning.
                        log_scan_perf(has_more=True)
                        return visible_page_items[:page_size], True

            # Advance batch_cursor to the LAST DB row of this batch (not last
            # visible) so the next batch picks up strictly after; if we used
            # the last visible, items filtered out between them would be
            # re-emitted on the next batch.
            last_db = batch_items[-1]
            batch_cursor = build_child_order_cursor_key(last_db, order_field)

            if len(batch_items) < _CHILD_PERMISSION_SCAN_BATCH_SIZE:
                break

        log_scan_perf(has_more=False)
        return visible_page_items, False

    async def list_space_children(
        self,
        space_id: int,
        parent_id: int | None = None,
        file_ids: list[int] | None = None,
        order_field: str = "file_type",
        order_sort: str = "asc",
        file_status: list[int] = None,
        cursor: str | None = None,
        page_size: int = 20,
        file_type: int | None = None,
        enrich_files: bool = True,
        folder_count_mode: str = "none",
        qa_selection: bool = False,
    ) -> "KnowledgeSpaceChildrenPage":
        """F027 cursor-paginated listing of direct children under a parent folder.

        Response shape: ``{data, page_size, has_more, next_cursor, can_reorder_folders}``.
        Legacy ``total`` / ``page`` fields removed (AC-03);
        clients drive infinite-scroll via ``has_more`` + ``next_cursor``.
        """
        if qa_selection:
            favorites = await self.list_qa_favorite_children(
                space_id=space_id,
                parent_id=parent_id,
                cursor=cursor,
                page_size=page_size,
            )
            if favorites is not None:
                return favorites
        perf_start = time.perf_counter()
        from bisheng.common.cursor import CursorDecodeError, decode_cursor, encode_cursor
        from bisheng.common.errcode.knowledge_space import KnowledgeSpaceInvalidCursorError
        from bisheng.knowledge.domain.models.knowledge_space_file import (
            build_child_order_cursor_key,
            child_order_cursor_key_len,
            normalize_child_order_field,
            normalize_child_order_sort,
        )

        permission_start = time.perf_counter()
        if parent_id:
            await self._require_folder_relation(space_id, parent_id, "can_read")
        else:
            await self._require_read_permission(space_id)
        permission_ms = (time.perf_counter() - permission_start) * 1000

        order_field = normalize_child_order_field(order_field)
        order_sort = normalize_child_order_sort(order_sort)
        context = f"space_children|order={order_field}_{(order_sort or 'asc').lower()}"
        try:
            decoded = decode_cursor(
                cursor,
                expected_key_len=child_order_cursor_key_len(order_field),
                expected_context=context,
            )
        except CursorDecodeError as exc:
            raise KnowledgeSpaceInvalidCursorError(exception=exc)

        # Exclude non-primary version files so only the current primary revision is visible.
        exclude_file_ids: list[int] | None = None
        version_exclusion_start = time.perf_counter()
        if self.version_repo is not None:
            exclude_file_ids = await self.version_repo.find_non_primary_file_ids_by_knowledge_ids([space_id]) or None
        from bisheng.knowledge.domain.services.knowledge_recycle_service import KnowledgeRecycleService

        recycled = await KnowledgeRecycleService.list_recycled_file_ids(space_id)
        if recycled:
            exclude_file_ids = list(dict.fromkeys([*(exclude_file_ids or []), *recycled])) or None
        version_exclusion_ms = (time.perf_counter() - version_exclusion_start) * 1000

        visibility_scan_start = time.perf_counter()
        visible_page_items, has_more = await self._scan_visible_child_items(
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
        )
        visibility_scan_ms = (time.perf_counter() - visibility_scan_start) * 1000

        # Enrich page items with version fields (version_no, is_multi_version, has_similar).
        version_enrichment_start = time.perf_counter()
        if enrich_files:
            await self._enrich_with_version_info(visible_page_items)
        version_enrichment_ms = (time.perf_counter() - version_enrichment_start) * 1000

        extra_info_start = time.perf_counter()
        data = await self._handle_file_folder_extra_info(
            visible_page_items,
            # Deep folder counts fetch all descendant files and evaluate their
            # permissions, which must not delay the paginated file list. The
            # portal loads them after render from POST /folder-stats. Keep the
            # lightweight QA-tree `shallow` mode for its has_children contract.
            include_folder_counts=folder_count_mode == "shallow",
            enrich_files=enrich_files,
            folder_count_mode=folder_count_mode,
        )
        extra_info_ms = (time.perf_counter() - extra_info_start) * 1000

        next_cursor: str | None = None
        if has_more and visible_page_items:
            last = visible_page_items[-1]
            next_cursor = encode_cursor(
                build_child_order_cursor_key(last, order_field),
                context=context,
            )

        folder_count = sum(1 for item in visible_page_items if item.file_type == FileType.DIR.value)
        _logger.info(
            "knowledge_space_children_perf space_id=%s parent_id=%s page_size=%s "
            "returned_items=%s folders=%s has_more=%s enrich_files=%s folder_count_mode=%s "
            "excluded_non_primary=%s permission_ms=%.1f version_exclusion_ms=%.1f "
            "visibility_scan_ms=%.1f version_enrichment_ms=%.1f extra_info_ms=%.1f total_ms=%.1f",
            space_id,
            parent_id,
            page_size,
            len(visible_page_items),
            folder_count,
            has_more,
            enrich_files,
            folder_count_mode,
            len(exclude_file_ids or []),
            permission_ms,
            version_exclusion_ms,
            visibility_scan_ms,
            version_enrichment_ms,
            extra_info_ms,
            (time.perf_counter() - perf_start) * 1000,
        )
        can_reorder = await can_reorder_folders(
            self.login_user,
            space_id=space_id,
            parent_folder_id=parent_id,
        )
        return KnowledgeSpaceChildrenPage(
            data=data,
            page_size=page_size,
            has_more=has_more,
            next_cursor=next_cursor,
            can_reorder_folders=can_reorder,
        )

    async def resolve_qa_scope_file_ids(
        self,
        *,
        folder_refs: list,
        file_refs: list,
        max_files: int | None = None,
    ) -> dict[int, list[int]]:
        """解析工作台问答文件范围。

        max_files 为 None 时不限制文件数；传入正整数时在展开过程中做上限校验。
        """
        resolved: dict[int, list[int]] = {}
        seen: set[tuple[int, int]] = set()

        async def add_file(space_id: int, file_id: int) -> None:
            key = (space_id, file_id)
            if key in seen:
                return
            seen.add(key)
            resolved.setdefault(space_id, []).append(file_id)
            if max_files is not None and len(seen) > max_files:
                raise ValueError(f"一次最多可选择{max_files}个文件进行问答。")

        for ref in file_refs or []:
            space_id = self._scope_ref_int(ref, "knowledge_space_id")
            file_id = self._scope_ref_int(ref, "file_id")
            if space_id <= 0 or file_id <= 0:
                continue
            await self._require_read_permission(space_id)
            file_record = await KnowledgeFileDao.query_by_id(file_id)
            if not self._is_qa_scope_file(file_record, space_id):
                continue
            await self._require_permission_id("knowledge_file", file_id, "view_file", space_id=space_id)
            await add_file(space_id, file_id)

        for ref in folder_refs or []:
            space_id = self._scope_ref_int(ref, "knowledge_space_id")
            folder_id = self._scope_ref_int(ref, "folder_id")
            if space_id <= 0 or folder_id <= 0:
                continue
            await self._require_read_permission(space_id)
            folder = await KnowledgeFileDao.query_by_id(folder_id)
            if not self._is_qa_scope_folder(folder, space_id):
                continue
            await self._require_permission_id("folder", folder_id, "view_folder", space_id=space_id)
            prefix = f"{getattr(folder, 'file_level_path', '') or ''}/{folder.id}"
            children = await SpaceFileDao.get_children_by_prefix(
                space_id,
                prefix,
                file_status=KnowledgeFileStatus.SUCCESS,
            )
            files = [item for item in children or [] if self._is_qa_scope_file(item, space_id)]
            visible_files = await self._filter_visible_child_items(files, space_id=space_id)
            for item in visible_files:
                await add_file(space_id, int(item.id))

        if not seen:
            raise ValueError("请选择可用于问答的文件。")
        return {space_id: ids for space_id, ids in sorted(resolved.items())}

    @staticmethod
    def _scope_ref_int(ref: Any, field_name: str) -> int:
        value = ref.get(field_name) if isinstance(ref, dict) else getattr(ref, field_name, 0)
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _is_qa_scope_file(file_record: Any, space_id: int) -> bool:
        if file_record is None:
            return False
        document_id = getattr(
            file_record,
            "reference_document_id",
            None,
        )
        distribution_active = document_id is None or (
            getattr(file_record, "entry_status", None) == KnowledgeFileEntryStatus.ACTIVE.value
            and getattr(file_record, "entry_type", None)
            in {
                KnowledgeFileEntryType.MANAGER.value,
                KnowledgeFileEntryType.PUBLISH.value,
                KnowledgeFileEntryType.SHARE.value,
            }
        )
        return (
            KnowledgeSpaceService._coerce_int(getattr(file_record, "knowledge_id", 0), 0) == int(space_id)
            and KnowledgeSpaceService._coerce_int(getattr(file_record, "file_type", -1), -1) == FileType.FILE.value
            and KnowledgeSpaceService._coerce_int(getattr(file_record, "status", -1), -1)
            == KnowledgeFileStatus.SUCCESS.value
            and distribution_active
        )

    @staticmethod
    def _is_qa_scope_folder(file_record: Any, space_id: int) -> bool:
        if file_record is None:
            return False
        return (
            KnowledgeSpaceService._coerce_int(getattr(file_record, "knowledge_id", 0), 0) == int(space_id)
            and KnowledgeSpaceService._coerce_int(getattr(file_record, "file_type", -1), -1) == FileType.DIR.value
        )

    @staticmethod
    def _coerce_int(value: Any, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    async def search_space_children(
        self,
        space_id: int,
        parent_id: int | None = None,
        tag_ids: list[int] = None,
        keyword: str = None,
        page: int = 1,
        page_size: int = 20,
        file_status: list[int] = None,
        order_field: str = "file_type",
        order_sort: str = "asc",
    ) -> dict:
        space = await self._require_read_permission(space_id)
        if not parent_id:
            await self._require_permission_id("knowledge_space", space_id, "view_space")

        file_level_path = None
        filter_files = []

        if parent_id:
            parent_folder = await self._require_folder_relation(space_id, parent_id, "can_read")
            await self._require_permission_id("folder", parent_id, "view_folder", space_id=space_id)
            file_level_path = f"{parent_folder.file_level_path}/{parent_folder.id}"
            children_ids = await SpaceFileDao.get_children_by_prefix(space_id, file_level_path)
            if not children_ids:
                return {"total": 0, "page": page, "page_size": page_size, "data": []}
            filter_files = [one.id for one in children_ids]

        if tag_ids:
            resources = await TagDao.aget_resources_by_tags(tag_ids, ResourceTypeEnum.SPACE_FILE)
            if not resources:
                return {"total": 0, "page": page, "page_size": page_size, "data": []}
            if filter_files:
                filter_files = list(set(filter_files) & set([int(one.resource_id) for one in resources]))
            else:
                filter_files = [int(one.resource_id) for one in resources]
            if not filter_files:
                return {"total": 0, "page": page, "page_size": page_size, "data": []}

        extra_file_ids = []
        if keyword:
            extra_file_ids = await self._resolve_folder_stats_keyword_file_ids(
                space=space,
                keyword=keyword,
                filter_file_ids=filter_files,
            )

        # Exclude non-primary version files so only the current primary revision is visible.
        exclude_file_ids: list[int] | None = None
        if self.version_repo is not None:
            exclude_file_ids = await self.version_repo.find_non_primary_file_ids() or None
        from bisheng.knowledge.domain.services.knowledge_recycle_service import KnowledgeRecycleService

        recycled = await KnowledgeRecycleService.list_recycled_file_ids(space_id)
        if recycled:
            exclude_file_ids = list(dict.fromkeys([*(exclude_file_ids or []), *recycled])) or None

        res = await KnowledgeFileDao.aget_file_by_filters(
            space_id,
            file_name=keyword,
            file_ids=filter_files,
            extra_file_ids=extra_file_ids,
            status=file_status,
            file_level_path=file_level_path,
            order_by="file_type",
            order_field=order_field,
            order_sort=order_sort,
            exclude_file_ids=exclude_file_ids,
            browsable_entries_only=True,
        )
        visible_items = await self._filter_visible_child_items(res, space_id=space_id)
        total = len(visible_items)
        page_items = self._paginate_items(visible_items, page, page_size)

        # Enrich page items with version fields (version_no, is_multi_version, has_similar).
        await self._enrich_with_version_info(page_items)

        folder_counts_override = None
        if self._has_folder_stats_filters(
            file_status=file_status,
            keyword=keyword,
            tag_ids=tag_ids,
        ):
            folders = [item for item in page_items if item.file_type == FileType.DIR.value]
            if folders:
                folder_counts_override = await self._load_filtered_folder_stat_counts(
                    space=space,
                    folders=folders,
                    file_status=file_status,
                    keyword=keyword,
                    tag_ids=tag_ids,
                )

        data = await self._handle_file_folder_extra_info(
            page_items,
            folder_counts_override=folder_counts_override,
        )
        return {"total": total, "page": page, "page_size": page_size, "data": data}

    # ──────────────────────────── Folders ─────────────────────────────────────

    async def add_folder(
        self,
        knowledge_id: int,
        folder_name: str,
        parent_id: int | None = None,
    ) -> KnowledgeFile:
        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not knowledge:
            raise SpaceNotFoundError()
        await _require_not_write_frozen(int(getattr(knowledge, "tenant_id", None) or DEFAULT_TENANT_ID))
        if parent_id:
            await self._require_permission_id("folder", parent_id, "create_folder", space_id=knowledge_id)
        else:
            await self._require_permission_id("knowledge_space", knowledge_id, "create_folder")
        level = 0
        file_level_path = ""
        parent_type = "knowledge_space"
        parent_resource_id = knowledge_id

        if parent_id:
            parent_folder = await self._get_folder_for_action(knowledge_id, parent_id)
            level = parent_folder.level + 1
            if level > 10:
                raise SpaceFolderDepthError()
            file_level_path = f"{parent_folder.file_level_path}/{parent_id}"
            parent_type = "folder"
            parent_resource_id = parent_id

        self._check_name_sensitive_words(folder_name)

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
            await self._cleanup_resource_tuples([("folder", added_folder.id)])
            await KnowledgeFileDao.adelete_batch([added_folder.id])
            raise
        await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge_id)
        return added_folder

    async def find_or_create_folder_for_file_sync(
        self,
        knowledge_id: int,
        folder_name: str,
        parent_id: int | None = None,
    ) -> KnowledgeFile:
        file_level_path = ""
        if parent_id is not None:
            parent_folder = await self._get_folder_for_action(knowledge_id, parent_id)
            file_level_path = f"{parent_folder.file_level_path}/{parent_id}"

        existing = await SpaceFileDao.find_folder_by_name(
            knowledge_id,
            folder_name,
            file_level_path,
        )
        if existing is not None:
            return existing
        return await self.add_folder(knowledge_id, folder_name, parent_id)

    async def find_or_create_folder_path_for_file_sync(
        self,
        knowledge_id: int,
        folder_path: str | None,
    ) -> KnowledgeFile | None:
        from bisheng.developer_token.domain.file_sync_folder_path import split_file_sync_folder_path

        segments = split_file_sync_folder_path(folder_path)
        if not segments:
            return None

        parent_id: int | None = None
        current: KnowledgeFile | None = None
        for segment in segments:
            current = await self.find_or_create_folder_for_file_sync(
                knowledge_id,
                segment,
                parent_id,
            )
            parent_id = int(current.id)
        return current

    async def rename_folder(self, folder_id: int, new_name: str) -> KnowledgeFile:
        folder = await KnowledgeFileDao.query_by_id(folder_id)
        if not folder or folder.file_type != 0:
            raise SpaceFolderNotFoundError()
        folder = self._ensure_space_folder(folder, folder.knowledge_id)
        await _require_not_write_frozen(int(getattr(folder, "tenant_id", None) or DEFAULT_TENANT_ID))
        await self._require_permission_id("folder", folder_id, "rename_folder", space_id=folder.knowledge_id)
        self._check_name_sensitive_words(new_name)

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
        descendant_prefix = f"{folder.file_level_path}/{folder.id}"
        descendants = await SpaceFileDao.get_children_by_prefix(
            folder.knowledge_id,
            descendant_prefix,
        )
        await KnowledgeSpaceContentStat.enqueue_file_stat_async(
            [item.id for item in descendants if item.file_type == FileType.FILE.value]
        )
        return updated_folder

    async def delete_folder(self, space_id: int, folder_id: int):
        folder = await self._get_folder_for_action(space_id, folder_id)
        await self._require_permission_id("folder", folder_id, "delete_folder", space_id=space_id)
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space:
            raise SpaceNotFoundError()
        await _require_not_write_frozen(int(getattr(space, "tenant_id", None) or DEFAULT_TENANT_ID))
        self._ensure_space_async_task_tenant_consistency(space, "delete_folder")
        folder_name = str(getattr(folder, "file_name", None) or folder_id)

        prefix = f"{folder.file_level_path}/{folder.id}"
        children = await SpaceFileDao.get_children_by_prefix(folder.knowledge_id, prefix)
        distribution_children, ordinary_children = self._split_distribution_entries(children)
        distribution_ids = {int(item.id) for item in distribution_children}
        folder_ids = [folder_id]
        file_ids = []
        for child in children:
            if child.file_type == FileType.DIR.value:
                await self._require_permission_id("folder", child.id, "delete_folder", space_id=space_id)
                folder_ids.append(child.id)
            else:
                await self._require_permission_id("knowledge_file", child.id, "delete_file", space_id=space_id)
                if int(child.id) not in distribution_ids:
                    file_ids.append(child.id)

        delete_plan = await self._plan_cascade_version_links_on_delete(file_ids)
        favorite_delete_events = await self._prepare_favorite_delete_events(
            delete_plan.expanded_file_ids,
            source_files=[child for child in ordinary_children if child.file_type != FileType.DIR.value],
        )
        await self._apply_cascade_version_delete_plan(delete_plan)
        expanded_file_ids = delete_plan.expanded_file_ids
        await self._cleanup_review_tags_for_deleted_files(expanded_file_ids)

        from bisheng.knowledge.domain.services.knowledge_recycle_service import KnowledgeRecycleService

        recycle = KnowledgeRecycleService(self.login_user)
        await recycle.soft_delete_file_ids(
            space_id=int(space_id),
            root_id=int(folder_id),
            file_ids=expanded_file_ids,
            folder_ids=folder_ids,
            list_entry_ids=[int(folder_id)],
        )

        if distribution_children:
            await self._enqueue_container_distribution_cleanup(
                tenant_id=int(getattr(folder, "tenant_id", None) or DEFAULT_TENANT_ID),
                space_id=int(folder.knowledge_id),
                folder_prefix=prefix,
            )

        await self.update_folder_update_time(folder.file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(folder.knowledge_id)
        self._enqueue_recommendation_deleted_files(expanded_file_ids)
        enqueue_favorite_change_events(favorite_delete_events)
        await self._notify_folder_deleted(folder_name=folder_name, space_id=space_id)

    async def get_folder_file_parent(self, space_id: int, file_id: int) -> list[dict]:
        file_record = await self._require_file_or_folder_relation(space_id, file_id, "can_read")
        await self._require_permission_id(
            "folder" if file_record.file_type == FileType.DIR.value else "knowledge_file",
            file_record.id,
            "view_folder" if file_record.file_type == FileType.DIR.value else "view_file",
            space_id=space_id,
        )
        if file_record.level == 0:
            return []
        file_level_path_list = file_record.file_level_path.split("/")
        file_ids = [int(one) for one in file_level_path_list if one]
        file_list = await KnowledgeFileDao.aget_file_by_ids(file_ids)
        file_list = {file.id: file for file in file_list}
        res = []
        for one in file_ids:
            res.append(
                {
                    "id": one,
                    "file_name": file_list.get(one).file_name if file_list.get(one) else one,
                }
            )
        return res

    @staticmethod
    def _format_datetime(value) -> str:
        if value is None:
            return ""
        if isinstance(value, datetime):
            return value.strftime("%Y-%m-%d %H:%M:%S")
        return str(value)

    @staticmethod
    def _folder_ids_from_level_path(file_level_path: str | None) -> list[int]:
        return [int(part) for part in (file_level_path or "").split("/") if part.isdigit()]

    @classmethod
    def _parent_folder_id_from_level_path(cls, file_level_path: str | None) -> int | None:
        folder_ids = cls._folder_ids_from_level_path(file_level_path)
        return folder_ids[-1] if folder_ids else None

    @classmethod
    def _folder_path_name_from_map(cls, file_level_path: str | None, folder_map: dict[int, KnowledgeFile]) -> str:
        folder_ids = cls._folder_ids_from_level_path(file_level_path)
        if not folder_ids:
            return "根目录"
        names = [
            folder_map[folder_id].file_name if folder_map.get(folder_id) else str(folder_id) for folder_id in folder_ids
        ]
        return "/".join(names) if names else "根目录"

    @classmethod
    def _upload_folder_candidate_path(cls, folder: KnowledgeFile, folder_map: dict[int, KnowledgeFile]) -> str:
        folder_ids = [*cls._folder_ids_from_level_path(folder.file_level_path), int(folder.id)]
        names = [
            folder_map[folder_id].file_name if folder_map.get(folder_id) else str(folder_id) for folder_id in folder_ids
        ]
        return "/".join(names) if names else folder.file_name

    @staticmethod
    def _extract_llm_json_text(raw: str) -> str:
        text = (raw or "").strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        return text

    @staticmethod
    def _resolve_upload_recommend_model_id(workbench_llm) -> int | None:
        if not workbench_llm:
            return None
        candidates = [
            getattr(workbench_llm, "chat_title_llm", None),
            getattr(workbench_llm, "task_model", None),
        ]
        models = getattr(workbench_llm, "models", None) or []
        if models:
            candidates.append(models[0])
        for model in candidates:
            model_id = getattr(model, "id", None)
            if model_id:
                try:
                    return int(model_id)
                except (TypeError, ValueError):
                    return model_id
        return None

    @staticmethod
    def _root_upload_folder_recommendation(
        file: UploadFolderRecommendFileReq,
        reason: str,
    ) -> UploadFolderRecommendationItemResp:
        return UploadFolderRecommendationItemResp(
            client_file_id=file.client_file_id,
            file_name=file.file_name,
            recommended_folder_id=None,
            recommended_folder_name="根目录",
            recommended_folder_path="根目录",
            reason=reason,
        )

    async def _filter_recommendable_upload_folders(
        self,
        space_id: int,
        folders: list[KnowledgeFile],
    ) -> list[KnowledgeFile]:
        recommendable_folders: list[KnowledgeFile] = []
        for folder in folders:
            folder_id = getattr(folder, "id", None)
            if folder_id is None:
                continue
            try:
                await self._require_permission_id("folder", int(folder_id), "view_folder", space_id=space_id)
                await self._require_permission_id(
                    "folder",
                    int(folder_id),
                    _UPLOAD_FILE_TO_FOLDER_PERMISSION_ID,
                    space_id=space_id,
                )
            except SpacePermissionDeniedError:
                continue
            recommendable_folders.append(folder)
        return recommendable_folders

    def _build_upload_folder_recommend_messages(
        self,
        files: list[UploadFolderRecommendFileReq],
        folder_candidates: list[dict],
    ) -> list[dict[str, str]]:
        system_prompt = (
            "你是企业知识空间文件目录推荐助手。"
            "只能从已有目录候选中为每个文件选择最合适的目录；"
            "不能创造新目录；没有合适目录时推荐根目录，folder_id 使用 null；"
            "每个文件都必须返回结果；只输出 JSON。"
        )
        user_prompt = (
            "已有目录候选：\n"
            f"{json.dumps(folder_candidates, ensure_ascii=False)}\n\n"
            "待推荐文件：\n"
            f"{json.dumps([file.model_dump() for file in files], ensure_ascii=False)}\n\n"
            "输出格式：\n"
            '{"items":[{"client_file_id":"local-1","recommended_folder_id":37,"reason":"简短原因"}]}'
        )
        return [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

    async def recommend_upload_folders(
        self,
        space_id: int,
        files: list[UploadFolderRecommendFileReq],
    ) -> UploadFolderRecommendationResp:
        await self._require_permission_id(
            "knowledge_space",
            space_id,
            _UPLOAD_FILE_TO_SPACE_PERMISSION_ID,
        )
        if not files:
            return UploadFolderRecommendationResp(items=[])

        folders = await KnowledgeFileDao.aget_folders_by_space(space_id)
        folders = await self._filter_recommendable_upload_folders(space_id, folders)
        folder_map = {int(folder.id): folder for folder in folders if getattr(folder, "id", None) is not None}
        if not folder_map:
            return UploadFolderRecommendationResp(
                items=[
                    self._root_upload_folder_recommendation(file, "当前知识空间暂无目录，降级到根目录")
                    for file in files
                ]
            )

        folder_candidates = [
            {
                "folder_id": int(folder.id),
                "folder_name": folder.file_name,
                "folder_path": self._upload_folder_candidate_path(folder, folder_map),
            }
            for folder in folders
            if getattr(folder, "id", None) is not None
        ]

        raw_items: dict[str, dict] = {}
        try:
            workbench_llm = await LLMService.get_workbench_llm()
            model_id = self._resolve_upload_recommend_model_id(workbench_llm)
            if not model_id:
                raise RuntimeError("workbench chat model is not configured")
            llm = await LLMService.get_bisheng_llm(
                model_id=model_id,
                app_id=ApplicationTypeEnum.DAILY_CHAT.value,
                app_name="shougang_upload_folder_recommend",
                app_type=ApplicationTypeEnum.DAILY_CHAT,
                user_id=self.login_user.user_id,
            )
            response = await llm.ainvoke(self._build_upload_folder_recommend_messages(files, folder_candidates))
            payload = json.loads(self._extract_llm_json_text(getattr(response, "content", "") or ""))
            raw_items = {
                str(item.get("client_file_id")): item
                for item in payload.get("items", [])
                if isinstance(item, dict) and item.get("client_file_id") is not None
            }
        except Exception as exc:
            logger.warning(
                "upload folder recommendation fallback to root: space_id={} user_id={} error={}",
                space_id,
                self.login_user.user_id,
                exc,
            )
            return UploadFolderRecommendationResp(
                items=[self._root_upload_folder_recommendation(file, "AI 推荐目录失败，降级到根目录") for file in files]
            )

        items: list[UploadFolderRecommendationItemResp] = []
        for file in files:
            raw_item = raw_items.get(file.client_file_id) or {}
            raw_folder_id = raw_item.get("recommended_folder_id")
            try:
                recommended_folder_id = int(raw_folder_id) if raw_folder_id is not None else None
            except (TypeError, ValueError):
                recommended_folder_id = None
            reason = str(raw_item.get("reason") or "").strip()
            if recommended_folder_id is None:
                items.append(self._root_upload_folder_recommendation(file, reason or "未匹配到已有目录，降级到根目录"))
                continue
            folder = folder_map.get(recommended_folder_id)
            if not folder:
                items.append(self._root_upload_folder_recommendation(file, "AI 返回目录不存在，降级到根目录"))
                continue
            items.append(
                UploadFolderRecommendationItemResp(
                    client_file_id=file.client_file_id,
                    file_name=file.file_name,
                    recommended_folder_id=recommended_folder_id,
                    recommended_folder_name=folder.file_name,
                    recommended_folder_path=self._upload_folder_candidate_path(folder, folder_map),
                    reason=reason,
                )
            )
        return UploadFolderRecommendationResp(items=items)

    async def list_my_uploaded_files(
        self,
        page: int = 1,
        page_size: int = 20,
        space_id: int | None = None,
        status: int | None = None,
        keyword: str | None = None,
    ) -> PageData[ShougangPortalUploadedFileResp]:
        files, total = await KnowledgeFileDao.alist_user_uploaded_files(
            user_id=self.login_user.user_id,
            page=page,
            page_size=page_size,
            space_id=space_id,
            status=status,
            keyword=keyword,
        )
        if not files:
            return PageData(data=[], total=total)

        space_ids = sorted({int(file.knowledge_id) for file in files if file.knowledge_id})
        spaces = await KnowledgeDao.async_get_spaces_by_ids(space_ids) if space_ids else []
        space_name_map = {int(space.id): space.name for space in spaces if getattr(space, "id", None) is not None}
        space_business_domain_codes_map = {
            int(space.id): [
                code
                for code in (
                    self._normalize_shougang_portal_business_domain_code(raw_code)
                    for raw_code in (getattr(space, "business_domain_codes", None) or [])
                )
                if code
            ]
            for space in spaces
            if getattr(space, "id", None) is not None
        }
        space_level_map = {}
        for space in spaces:
            if getattr(space, "id", None) is None:
                continue
            space_id = int(space.id)
            space_level = getattr(space, "space_level", None)
            if space_level is None:
                space_level = await self._get_space_level(space_id)
            space_level_map[space_id] = space_level

        folder_ids: set[int] = set()
        for file in files:
            folder_ids.update(self._folder_ids_from_level_path(file.file_level_path))
        folder_records = await KnowledgeFileDao.aget_file_by_ids(list(folder_ids)) if folder_ids else []
        folder_map = {int(folder.id): folder for folder in folder_records if getattr(folder, "id", None) is not None}

        file_ids = [int(file.id) for file in files if getattr(file, "id", None) is not None]
        file_tags = await self._load_file_tags_batch(file_ids) if file_ids else {}

        data = [
            ShougangPortalUploadedFileResp(
                id=int(file.id),
                knowledge_id=int(file.knowledge_id),
                knowledge_name=space_name_map.get(int(file.knowledge_id), ""),
                space_level=space_level_map.get(int(file.knowledge_id)),
                business_domain_codes=space_business_domain_codes_map.get(int(file.knowledge_id), []),
                file_name=file.file_name,
                file_level_path=file.file_level_path or "",
                parent_id=self._parent_folder_id_from_level_path(file.file_level_path),
                folder_path_name=self._folder_path_name_from_map(file.file_level_path, folder_map),
                status=file.status,
                file_encoding=file.file_encoding,
                file_subcategory_code=getattr(file, "file_subcategory_code", None),
                business_domain_code=get_business_domain_code_from_file(file) or None,
                tags=file_tags.get(int(file.id), []),
                abstract=file.abstract or "",
                create_time=self._format_datetime(file.create_time),
                update_time=self._format_datetime(file.update_time),
            )
            for file in files
        ]
        return PageData(data=data, total=total)

    @classmethod
    def _parent_tuple_ref_from_level_path(
        cls,
        file_level_path: str | None,
        space_id: int,
    ) -> tuple[str, int]:
        parent_folder_id = cls._parent_folder_id_from_level_path(file_level_path)
        if parent_folder_id is not None:
            return "folder", parent_folder_id
        return "knowledge_space", space_id

    async def _replace_resource_parent_tuple(
        self,
        *,
        object_type: str,
        object_id: int,
        old_parent_type: str,
        old_parent_id: int,
        new_parent_type: str,
        new_parent_id: int,
    ) -> None:
        if old_parent_type == new_parent_type and old_parent_id == new_parent_id:
            return
        await PermissionService.batch_write_tuples(
            [
                TupleOperation(
                    action="delete",
                    user=f"{old_parent_type}:{old_parent_id}",
                    relation="parent",
                    object=f"{object_type}:{object_id}",
                ),
                TupleOperation(
                    action="write",
                    user=f"{new_parent_type}:{new_parent_id}",
                    relation="parent",
                    object=f"{object_type}:{object_id}",
                ),
            ],
            crash_safe=True,
            raise_on_failure=True,
            stop_on_failure=True,
        )

    async def _sync_document_folder_for_file(self, file_id: int, file_level_path: str, level: int) -> None:
        async with get_async_db_session() as session:
            result = await session.exec(
                select(KnowledgeDocumentVersion.document_id).where(
                    KnowledgeDocumentVersion.knowledge_file_id == file_id,
                )
            )
            document_id = result.first()
            if not document_id:
                return
            await session.exec(
                update(KnowledgeDocument)
                .where(KnowledgeDocument.id == int(document_id))
                .values(file_level_path=file_level_path, level=level)
            )
            await session.commit()

    async def move_file_folder(
        self,
        space_id: int,
        file_id: int,
        target_folder_id: int | None,
    ) -> KnowledgeSpaceFileResponse:
        file_record = await KnowledgeFileDao.query_by_id(file_id)
        file_record = self._ensure_space_file(file_record, space_id)
        await _require_not_write_frozen(int(getattr(file_record, "tenant_id", None) or DEFAULT_TENANT_ID))
        resolved = await self._resolve_document_entry(
            file_record,
            required_capability="can_move",
        )
        if resolved is None:
            await self._require_permission_id(
                "knowledge_file",
                file_id,
                "rename_file",
                space_id=space_id,
            )

        old_file_level_path = file_record.file_level_path or ""
        old_location = (await self._resolve_shougang_portal_source_folder_paths([file_record.model_dump()])).get(
            file_id, "根目录"
        )
        old_parent_type, old_parent_id = self._parent_tuple_ref_from_level_path(old_file_level_path, space_id)
        if target_folder_id is None:
            await self._require_permission_id(
                "knowledge_space",
                space_id,
                _UPLOAD_FILE_TO_SPACE_PERMISSION_ID,
            )
            next_file_level_path = ""
            next_level = 0
            new_parent_type = "knowledge_space"
            new_parent_id = space_id
        else:
            target_folder = await KnowledgeFileDao.query_by_id(target_folder_id)
            target_folder = self._ensure_space_folder(target_folder, space_id)
            await self._require_permission_id(
                "folder",
                target_folder_id,
                _UPLOAD_FILE_TO_FOLDER_PERMISSION_ID,
                space_id=space_id,
            )
            next_file_level_path = f"{target_folder.file_level_path or ''}/{target_folder_id}"
            next_level = (target_folder.level or 0) + 1
            new_parent_type = "folder"
            new_parent_id = target_folder_id

        duplicate_count = await SpaceFileDao.count_file_by_name_in_path(
            space_id,
            file_record.file_name,
            next_file_level_path,
            exclude_id=file_id,
        )
        if duplicate_count > 0:
            raise SpaceFileNameDuplicateError()

        file_record.file_level_path = next_file_level_path
        file_record.level = next_level
        file_record.updater_id = self.login_user.user_id
        file_record.updater_name = self.login_user.user_name
        if resolved is not None:
            file_record.desired_entry_generation += 1
            file_record.projection_status = KnowledgeFileProjectionStatus.PENDING.value
            file_record.projection_next_retry_at = None
        updated_file = await KnowledgeFileDao.async_update(file_record)
        await self._replace_resource_parent_tuple(
            object_type="knowledge_file",
            object_id=file_id,
            old_parent_type=old_parent_type,
            old_parent_id=old_parent_id,
            new_parent_type=new_parent_type,
            new_parent_id=new_parent_id,
        )
        await self._sync_document_folder_for_file(file_id, next_file_level_path, next_level)
        await self.update_folder_update_time(old_file_level_path)
        if next_file_level_path != old_file_level_path:
            await self.update_folder_update_time(next_file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        if resolved is not None:
            await self._enqueue_document_distribution_projection(
                tenant_id=int(file_record.tenant_id),
                entry_ids=[int(file_record.id)],
            )
        if next_file_level_path != old_file_level_path:
            new_location = (await self._resolve_shougang_portal_source_folder_paths([updated_file.model_dump()])).get(
                file_id, "根目录"
            )
            await self._notify_favorite_source_changed(
                source_space_id=space_id,
                source_file_id=file_id,
                file_name=updated_file.file_name,
                action_code=FAVORITE_SOURCE_MOVED,
                before_value=old_location,
                after_value=new_location,
            )
        await KnowledgeSpaceContentStat.enqueue_file_stat_async([file_id])
        self._enqueue_recommendation_file_refresh(file_id)
        return KnowledgeSpaceFileResponse(**updated_file.model_dump())

    async def move_folder(
        self,
        space_id: int,
        folder_id: int,
        target_folder_id: int | None,
    ) -> KnowledgeSpaceFileResponse:
        """Move a folder (and all its descendants) to a new location within the same space."""
        folder = await KnowledgeFileDao.query_by_id(folder_id)
        folder = self._ensure_space_folder(folder, space_id)
        await _require_not_write_frozen(int(getattr(folder, "tenant_id", None) or DEFAULT_TENANT_ID))
        await self._require_permission_id("folder", folder_id, "rename_file", space_id=space_id)

        old_folder_path = folder.file_level_path or ""
        old_level = folder.level or 0
        # The path prefix shared by all descendants of this folder.
        old_prefix = f"{old_folder_path}/{folder_id}" if old_folder_path else f"/{folder_id}"

        old_parent_type, old_parent_id = self._parent_tuple_ref_from_level_path(old_folder_path, space_id)

        if target_folder_id is None:
            await self._require_permission_id(
                "knowledge_space",
                space_id,
                _UPLOAD_FILE_TO_SPACE_PERMISSION_ID,
            )
            new_parent_path = ""
            new_level = 0
            new_parent_type = "knowledge_space"
            new_parent_id_val = space_id
        else:
            if target_folder_id == folder_id:
                raise SpaceFolderCircularMoveError()
            target = await KnowledgeFileDao.query_by_id(target_folder_id)
            target = self._ensure_space_folder(target, space_id)
            await self._require_permission_id(
                "folder",
                target_folder_id,
                _UPLOAD_FILE_TO_FOLDER_PERMISSION_ID,
                space_id=space_id,
            )

            # Reject moves into the folder's own subtree.
            target_path = target.file_level_path or ""
            if target_path == old_prefix or target_path.startswith(f"{old_prefix}/"):
                raise SpaceFolderCircularMoveError()

            new_parent_path = f"{target_path}/{target_folder_id}" if target_path else f"/{target_folder_id}"
            new_level = (target.level or 0) + 1
            new_parent_type = "folder"
            new_parent_id_val = target_folder_id

        # Check for duplicate folder name in destination.
        duplicate_count = await SpaceFileDao.count_folder_by_name(
            space_id, folder.file_name, new_parent_path, exclude_id=folder_id
        )
        if duplicate_count > 0:
            raise SpaceFolderDuplicateError()

        new_prefix = f"{new_parent_path}/{folder_id}" if new_parent_path else f"/{folder_id}"
        level_diff = new_level - old_level

        # Check that moving the subtree won't exceed the 10-level depth limit.
        # Find the deepest level among all descendants and apply the level_diff.
        if level_diff != 0:
            max_descendant_level = await SpaceFileDao.max_level_under_prefix(space_id, old_prefix)
            if max_descendant_level is not None and max_descendant_level + level_diff > 10:
                raise SpaceFolderDepthError()

        # Update folder record and all descendants in a single transaction.
        folder.file_level_path = new_parent_path
        folder.level = new_level
        folder.updater_id = self.login_user.user_id
        folder.updater_name = self.login_user.user_name
        await SpaceFileDao.update_descendants_path(
            space_id=space_id,
            old_prefix=old_prefix,
            new_prefix=new_prefix,
            level_diff=level_diff,
            folder=folder,
        )
        updated_folder = folder

        # Update OpenFGA parent tuple for the folder itself only.
        await self._replace_resource_parent_tuple(
            object_type="folder",
            object_id=folder_id,
            old_parent_type=old_parent_type,
            old_parent_id=old_parent_id,
            new_parent_type=new_parent_type,
            new_parent_id=new_parent_id_val,
        )

        await self.update_folder_update_time(old_folder_path)
        if new_parent_path != old_folder_path:
            await self.update_folder_update_time(new_parent_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        descendants = await SpaceFileDao.get_children_by_prefix(space_id, new_prefix)
        await KnowledgeSpaceContentStat.enqueue_file_stat_async(
            [item.id for item in descendants if item.file_type == FileType.FILE.value]
        )
        self._enqueue_recommendation_resource_refresh("folder", folder_id)
        return KnowledgeSpaceFileResponse(**updated_folder.model_dump())

    # ──────────────────────────── Files ───────────────────────────────────────

    async def import_web_link(
        self,
        knowledge_id: int,
        url: str,
        title: str | None = None,
        parent_id: int | None = None,
        file_category_code: str | None = None,
        overwrite: bool = False,
    ) -> KnowledgeFile:
        from bisheng.knowledge.domain.services.knowledge_pdf_artifact_service import (
            request_pdf_artifact_generation,
        )

        if parent_id:
            await self._require_permission_id(
                "folder",
                parent_id,
                _UPLOAD_FILE_TO_FOLDER_PERMISSION_ID,
                space_id=knowledge_id,
            )
        else:
            await self._require_permission_id(
                "knowledge_space",
                knowledge_id,
                _UPLOAD_FILE_TO_SPACE_PERMISSION_ID,
            )

        db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not db_knowledge:
            raise SpaceFolderNotFoundError()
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

        result = await KnowledgeWebLinkImportService.fetch(url)
        file_name = self._build_web_link_file_name(title or result.title, result.final_url)
        markdown_bytes = result.markdown.encode("utf-8")

        duplicate_files: list[KnowledgeFile] = []
        content_duplicates = KnowledgeFileDao.get_file_by_condition(knowledge_id=knowledge_id, md5_=result.content_hash)
        name_duplicates = KnowledgeFileDao.get_file_by_condition(knowledge_id=knowledge_id, file_name=file_name)
        for duplicate_file in [*(content_duplicates or []), *(name_duplicates or [])]:
            if duplicate_file and all(existing.id != duplicate_file.id for existing in duplicate_files):
                duplicate_files.append(duplicate_file)

        if duplicate_files and not overwrite:
            if content_duplicates:
                raise SpaceFileDuplicateError()
            raise SpaceFileNameDuplicateError()
        overwrite_file = duplicate_files[0] if duplicate_files and overwrite else None
        replaced_total_bytes = int(overwrite_file.file_size or 0) if overwrite_file else 0
        replaced_user_bytes = (
            int(overwrite_file.file_size or 0)
            if overwrite_file and overwrite_file.user_id == self.login_user.user_id
            else 0
        )

        role_user_limit_bytes = await QuotaService.get_knowledge_space_upload_limit_bytes(self.login_user)
        current_user_total = int(await SpaceFileDao.get_user_total_file_size(self.login_user.user_id))
        target_tid = db_knowledge.tenant_id
        tenant_remaining_bytes = await QuotaService.get_tenant_storage_remaining_bytes(target_tid)
        if tenant_remaining_bytes is not None:
            tenant_used_at_start_bytes = await QuotaService.get_tenant_storage_used_bytes(target_tid)
            tenant_cap_bytes = tenant_used_at_start_bytes + tenant_remaining_bytes
            next_tenant_total_bytes = tenant_used_at_start_bytes - replaced_total_bytes + result.content_length
        else:
            tenant_cap_bytes = None
            next_tenant_total_bytes = 0
        if tenant_cap_bytes is not None and next_tenant_total_bytes > tenant_cap_bytes:
            blocker = (
                target_tid,
                "tenant_limit",
                round(next_tenant_total_bytes / (1024**3), 2),
                round(tenant_cap_bytes / (1024**3), 2),
                "",
            )
            raise QuotaService._make_storage_quota_error(blocker, "storage_gb")
        if (
            role_user_limit_bytes is not None
            and current_user_total - replaced_user_bytes + result.content_length > role_user_limit_bytes
        ):
            raise SpaceFileSizeLimitError()

        split_rule_dict = FileProcessBase(knowledge_id=knowledge_id).model_dump()
        split_rule_dict["separator"] = _WEB_LINK_SEPARATORS
        split_rule_dict["separator_rule"] = _WEB_LINK_SEPARATOR_RULES
        split_rule_dict["chunk_overlap"] = 0
        normalized_file_category_code = self.normalize_file_category_code(file_category_code)
        if normalized_file_category_code:
            split_rule_dict[self.file_category_code_key] = normalized_file_category_code

        imported_at = datetime.now().isoformat(timespec="seconds")
        web_link_display_title = self._web_link_display_title(file_name)
        if overwrite_file:
            return await self._overwrite_web_link_file(
                db_file=overwrite_file,
                url=url,
                result=result,
                file_name=file_name,
                markdown_bytes=markdown_bytes,
                split_rule_dict=split_rule_dict,
                imported_at=imported_at,
                level=level,
                file_level_path=file_level_path,
                new_parent_type=parent_type,
                new_parent_id=parent_resource_id,
            )

        from bisheng.knowledge.domain.services.knowledge_file_organization_service import (
            KnowledgeFileOrganizationService,
        )

        organization_id = await KnowledgeFileOrganizationService.uploader_organization(
            self.login_user.user_id, tenant_id=int(db_knowledge.tenant_id)
        )
        db_file = KnowledgeFile(
            knowledge_id=knowledge_id,
            tenant_id=db_knowledge.tenant_id,
            original_uploader_id=self.login_user.user_id,
            original_knowledge_id=knowledge_id,
            belonging_organization_id=organization_id,
            file_name=file_name,
            file_size=result.content_length,
            md5=result.content_hash,
            split_rule=json.dumps(split_rule_dict, ensure_ascii=False),
            user_id=self.login_user.user_id,
            user_name=self.login_user.user_name,
            updater_id=self.login_user.user_id,
            updater_name=self.login_user.user_name,
            level=level,
            file_level_path=file_level_path,
            file_source=FileSource.WEB_LINK.value,
            user_metadata={
                "source_type": "web_link",
                "source_url": url,
                "final_url": result.final_url,
                "web_title": web_link_display_title,
                "imported_at": imported_at,
            },
        )

        created_files: list[KnowledgeFile] = []
        minio_client = get_minio_storage_sync()
        html_snapshot_object_name = ""
        try:
            db_file = KnowledgeFileDao.add_file(db_file)
            created_files.append(db_file)
            db_file.object_name = KnowledgeUtils.get_knowledge_file_object_name(db_file.id, db_file.file_name)
            minio_client.put_object_sync(
                bucket_name=minio_client.bucket,
                object_name=db_file.object_name,
                file=markdown_bytes,
                content_type="text/markdown; charset=utf-8",
            )
            if result.html_snapshot:
                html_snapshot_object_name = f"preview/{db_file.id}.html"
                minio_client.put_object_sync(
                    bucket_name=minio_client.bucket,
                    object_name=html_snapshot_object_name,
                    file=result.html_snapshot.encode("utf-8"),
                    content_type="text/html; charset=utf-8",
                )
                db_file.user_metadata = {
                    **(db_file.user_metadata or {}),
                    "html_snapshot_object_name": html_snapshot_object_name,
                }
            db_file = KnowledgeFileDao.update(db_file)
            await self._create_primary_document_for_file(db_file)
            await self._initialize_child_resource_permissions(
                "knowledge_file",
                db_file.id,
                parent_type,
                parent_resource_id,
            )
            await request_pdf_artifact_generation(db_file)
        except Exception:
            try:
                if getattr(db_file, "object_name", None):
                    minio_client.remove_object_sync(bucket_name=minio_client.bucket, object_name=db_file.object_name)
                if html_snapshot_object_name:
                    minio_client.remove_object_sync(
                        bucket_name=minio_client.bucket,
                        object_name=html_snapshot_object_name,
                    )
                await self._cleanup_created_knowledge_files(created_files)
            except Exception as cleanup_exc:
                logger.warning(f"Failed to cleanup web link import after error: {cleanup_exc}")
            raise

        KnowledgeService.audit_telemetry_service.telemetry_new_knowledge_file(self.login_user)
        preview_cache_key = self.get_preview_cache_key(knowledge_id, result.final_url, md5_value=result.content_hash)
        from bisheng.knowledge.domain.services.knowledge_parse_dispatch_service import (
            KnowledgeParseAttemptKind,
            dispatch_knowledge_parse_task,
        )

        await dispatch_knowledge_parse_task(
            attempt_kind=KnowledgeParseAttemptKind.INITIAL,
            file_id=db_file.id,
            preview_cache_key=preview_cache_key,
            operator_user_id=self.login_user.user_id,
            operator_is_global_super=bool(getattr(self.login_user, "is_global_super", False)),
        )
        await self.update_folder_update_time(file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge_id)
        return db_file

    async def _overwrite_web_link_file(
        self,
        *,
        db_file: KnowledgeFile,
        url: str,
        result: WebLinkImportResult,
        file_name: str,
        markdown_bytes: bytes,
        split_rule_dict: dict,
        imported_at: str,
        level: int,
        file_level_path: str,
        new_parent_type: str,
        new_parent_id: int,
    ) -> KnowledgeFile:
        from bisheng.knowledge.domain.services.knowledge_pdf_artifact_service import (
            request_pdf_artifact_generation,
        )

        old_file_level_path = db_file.file_level_path or ""
        old_parent_type, old_parent_id = self._parent_tuple_ref_from_level_path(
            old_file_level_path,
            db_file.knowledge_id,
        )
        minio_client = get_minio_storage_sync()
        old_object_name = db_file.object_name
        object_name = KnowledgeUtils.get_knowledge_file_object_name(db_file.id, file_name)
        html_snapshot_object_name = f"preview/{db_file.id}.html" if result.html_snapshot else ""

        await request_pdf_artifact_generation(
            db_file,
            source_object_name=object_name,
            source_md5=result.content_hash,
        )
        minio_client.put_object_sync(
            bucket_name=minio_client.bucket,
            object_name=object_name,
            file=markdown_bytes,
            content_type="text/markdown; charset=utf-8",
        )
        if result.html_snapshot:
            minio_client.put_object_sync(
                bucket_name=minio_client.bucket,
                object_name=html_snapshot_object_name,
                file=result.html_snapshot.encode("utf-8"),
                content_type="text/html; charset=utf-8",
            )
        if old_object_name and old_object_name != object_name:
            try:
                minio_client.remove_object_sync(bucket_name=minio_client.bucket, object_name=old_object_name)
            except Exception as exc:
                logger.warning(f"Failed to remove old web link object after overwrite: {exc}")

        db_file.file_name = file_name
        db_file.file_size = result.content_length
        db_file.md5 = result.content_hash
        db_file.object_name = object_name
        db_file.split_rule = json.dumps(split_rule_dict, ensure_ascii=False)
        db_file.updater_id = self.login_user.user_id
        db_file.updater_name = self.login_user.user_name
        db_file.level = level
        db_file.file_level_path = file_level_path
        db_file.file_source = FileSource.WEB_LINK.value
        db_file.status = KnowledgeFileStatus.WAITING.value
        db_file.remark = ""
        db_file.similar_status = 0
        db_file.simhash = None
        db_file.user_metadata = {
            "source_type": "web_link",
            "source_url": url,
            "final_url": result.final_url,
            "web_title": self._web_link_display_title(file_name),
            "imported_at": imported_at,
            **({"html_snapshot_object_name": html_snapshot_object_name} if html_snapshot_object_name else {}),
        }
        db_file = await KnowledgeFileDao.async_update(db_file)

        await self._replace_resource_parent_tuple(
            object_type="knowledge_file",
            object_id=db_file.id,
            old_parent_type=old_parent_type,
            old_parent_id=old_parent_id,
            new_parent_type=new_parent_type,
            new_parent_id=new_parent_id,
        )
        await self._sync_document_folder_for_file(db_file.id, file_level_path, level)
        preview_cache_key = self.get_preview_cache_key(
            db_file.knowledge_id,
            result.final_url,
            md5_value=result.content_hash,
        )
        from bisheng.knowledge.domain.services.knowledge_parse_dispatch_service import (
            KnowledgeParseAttemptKind,
            dispatch_knowledge_parse_task,
        )

        await dispatch_knowledge_parse_task(
            attempt_kind=KnowledgeParseAttemptKind.RETRY,
            file_id=db_file.id,
            preview_cache_key=preview_cache_key,
            operator_user_id=self.login_user.user_id,
            operator_is_global_super=bool(getattr(self.login_user, "is_global_super", False)),
        )
        await KnowledgeSpaceContentStat.enqueue_file_stat_async([db_file.id])
        await self.update_folder_update_time(old_file_level_path)
        if file_level_path != old_file_level_path:
            await self.update_folder_update_time(file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(db_file.knowledge_id)
        return db_file

    @staticmethod
    def _web_link_display_title(file_name: str) -> str:
        if file_name.lower().endswith(".md"):
            return file_name[:-3]
        return file_name

    @staticmethod
    def _normalize_web_link_file_name(name: str) -> str:
        cleaned = (name or "").strip()
        if not cleaned:
            return cleaned
        if cleaned.lower().endswith(".md"):
            return cleaned
        return f"{cleaned}.md"

    @staticmethod
    def _build_web_link_file_name(title: str, url: str) -> str:
        display_title = (title or "").strip() or KnowledgeWebLinkImportService._title_from_url(url)
        display_title = re.sub(r"[\x00-\x1f\\/:*?\"<>|]+", " ", display_title)
        display_title = re.sub(r"\s+", " ", display_title).strip(". ").strip()
        if not display_title:
            display_title = "web-link"
        return f"{display_title[:180]}.md"

    @staticmethod
    def _resolve_upload_file_source(file_name: str, default_source: str) -> str:
        file_ext = (file_name.rsplit(".", 1)[-1] if "." in file_name else "").lower()
        if file_ext in _AUDIO_FILE_EXTENSIONS:
            return FileSource.AUDIO_TRANSCRIPT.value
        if file_ext in _VIDEO_FILE_EXTENSIONS:
            return FileSource.VIDEO_TRANSCRIPT.value
        return default_source

    async def _create_primary_document_for_file(self, db_file: KnowledgeFile) -> None:
        async with get_async_db_session() as v_session:
            v_doc = KnowledgeDocument(
                tenant_id=int(db_file.tenant_id),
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

    async def _cleanup_created_knowledge_files(self, created_files: list[KnowledgeFile]) -> None:
        created_file_ids = [created_file.id for created_file in created_files if getattr(created_file, "id", None)]
        if not created_file_ids:
            return
        expanded_ids = await self._cascade_version_links_on_delete(created_file_ids)
        try:
            await self._cleanup_resource_tuples(
                [("knowledge_file", created_file_id) for created_file_id in expanded_ids]
            )
        finally:
            await self._cleanup_review_tags_for_deleted_files(expanded_ids)
            await KnowledgeFileDao.adelete_batch(expanded_ids)

    async def add_file(
        self,
        knowledge_id: int,
        file_path: list[str],
        parent_id: int | None = None,
        file_category_code: str | None = None,
        file_subcategory_code: str | None = None,
        business_domain_code: str | None = None,
        manual_tag_ids: list[int] | None = None,
        manual_tag_names: list[str] | None = None,
        file_source: FileSource = None,
        skip_approval: bool = False,
        enqueue_processing: bool = True,
        allow_duplicate_name: bool = False,
        allow_duplicate_content: bool = False,
        skip_space_business_domain_check: bool = False,
        award_points: bool = True,
        upload_batch_key: str | None = None,
    ) -> list[KnowledgeSpaceFileResponse]:
        """向知识空间添加文件.

        award_points 为 False 时不挂钩积分, 供接口同步使用; 页面直传保持默认 True.
        """
        from bisheng.knowledge.domain.services.knowledge_pdf_artifact_service import (
            enqueue_current_pdf_artifact,
        )

        if file_source is None:
            file_source = FileSource.SPACE_UPLOAD
        if parent_id:
            await self._require_permission_id(
                "folder",
                parent_id,
                _UPLOAD_FILE_TO_FOLDER_PERMISSION_ID,
                space_id=knowledge_id,
            )
        else:
            await self._require_permission_id(
                "knowledge_space",
                knowledge_id,
                _UPLOAD_FILE_TO_SPACE_PERMISSION_ID,
            )

        db_knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not db_knowledge:
            raise SpaceFolderNotFoundError()
        self._ensure_space_async_task_tenant_consistency(db_knowledge, "upload_file")

        # F4: shared-storage write-freeze guard — prevent new uploads during
        # tenant migration into the shared store (spec 7.4 / risk R17).
        await _require_not_write_frozen(int(getattr(db_knowledge, "tenant_id", None) or DEFAULT_TENANT_ID))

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
        split_rule_dict = file_split_rule.model_dump()
        normalized_file_category_code = self.normalize_file_category_code(file_category_code)
        if normalized_file_category_code:
            split_rule_dict[self.file_category_code_key] = normalized_file_category_code
        normalized_file_subcategory_code = self.normalize_file_category_code(file_subcategory_code)
        normalized_business_domain_code = self.normalize_business_domain_code(business_domain_code)
        if business_domain_code and not normalized_business_domain_code:
            raise SpaceBusinessDomainCodeInvalidError()
        if not skip_space_business_domain_check:
            self._ensure_business_domain_allowed_for_space(db_knowledge, normalized_business_domain_code)
        if normalized_business_domain_code:
            split_rule_dict[self.business_domain_code_key] = normalized_business_domain_code
        process_files = []
        failed_files = []
        preview_cache_keys = []
        created_files = []

        # Check file names against sensitive words before processing any files.
        for fp in file_path:
            clean_fp = fp.split("?", 1)[0].split("#", 1)[0]
            fname = clean_fp.rsplit("/", 1)[-1] if "/" in clean_fp else clean_fp
            self._check_filename_sensitive_words(fname)
            try:
                validate_knowledge_upload_file_extension(fname)
            except UnsupportedUploadFileExtensionError as exc:
                extension = str(exc) or "unknown"
                raise KnowledgeFileNotSupportedError(
                    msg=f"file format is not supported: .{extension}",
                ) from exc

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
                await self._cleanup_review_tags_for_deleted_files(expanded_ids)
                from bisheng.knowledge.domain.services.knowledge_upload_batch_service import (
                    delete_upload_batch_members,
                )

                await delete_upload_batch_members(expanded_ids)
                await KnowledgeFileDao.adelete_batch(expanded_ids)

        try:
            from bisheng.knowledge.domain.services.knowledge_upload_batch_service import (
                attach_upload_batch_file,
                prepare_upload_batch,
            )

            upload_batch_id = await prepare_upload_batch(
                tenant_id=int(getattr(db_knowledge, "tenant_id", None) or 1),
                knowledge_id=knowledge_id,
                user_id=int(self.login_user.user_id),
                upload_batch_key=upload_batch_key,
            )
            for one in file_path:
                db_file = KnowledgeService.process_one_file(
                    self.login_user,
                    knowledge=db_knowledge,
                    file_info=KnowledgeFileOne(file_path=one, excel_rule=ExcelRule()),
                    split_rule=dict(split_rule_dict),
                    file_kwargs={
                        "level": level,
                        "file_level_path": file_level_path,
                        "file_source": file_source.value,
                        "file_subcategory_code": normalized_file_subcategory_code,
                        "file_subcategory_source": "manual" if normalized_file_subcategory_code else None,
                    },
                    allow_duplicate_name=allow_duplicate_name,
                    allow_duplicate_content=allow_duplicate_content,
                )
                if db_file.status != KnowledgeFileStatus.FAILED.value:
                    next_file_source = self._resolve_upload_file_source(db_file.file_name, file_source.value)
                    if db_file.file_source != next_file_source:
                        db_file.file_source = next_file_source
                        db_file = KnowledgeFileDao.update(db_file)
                    if getattr(db_file, "id", None):
                        created_files.append(db_file)
                        # Plan 2 Task 9: also create a logical document + V1 (primary) for the uploaded file.
                        # This is independent of the version-management switch (D3): the rows always
                        # exist so the file list can be document-driven even when the switch is off.
                        async with get_async_db_session() as v_session:
                            v_doc = KnowledgeDocument(
                                tenant_id=int(db_file.tenant_id),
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
                        await attach_upload_batch_file(
                            batch_id=upload_batch_id,
                            file_id=int(db_file.id),
                            tenant_id=int(getattr(db_file, "tenant_id", None) or 1),
                        )
                    # Get a preview cache of this filekey
                    cache_key = self.get_preview_cache_key(knowledge_id, one)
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
            await KnowledgeService.apply_manual_upload_tags(
                login_user=self.login_user,
                knowledge=db_knowledge,
                files=process_files,
                manual_tag_ids=manual_tag_ids,
                manual_tag_names=manual_tag_names,
            )
        except Exception:
            try:
                await cleanup_created_files()
            except Exception as cleanup_exc:
                logger.warning(f"Failed to cleanup files after knowledge space upload error: {cleanup_exc}")
            raise
        if enqueue_processing:
            await self.enqueue_file_title_extraction(
                process_files,
                preview_cache_keys,
                operator_user_id=self.login_user.user_id,
                operator_is_global_super=bool(getattr(self.login_user, "is_global_super", False)),
            )
        if not enqueue_processing:
            for process_file in process_files:
                await enqueue_current_pdf_artifact(
                    tenant_id=int(process_file.tenant_id),
                    knowledge_file_id=int(process_file.id),
                )
        await self.update_folder_update_time(file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge_id)
        # 页面直传记分; 接口同步传 award_points=False, 失败不影响返回.
        if award_points:
            try:
                from bisheng.points.domain.services.points_award_hooks import notify_space_files_ready

                await notify_space_files_ready(
                    tenant_id=int(getattr(db_knowledge, "tenant_id", None) or self.login_user.tenant_id or 1),
                    space_id=int(knowledge_id),
                    files=process_files,
                    uploader_id=int(self.login_user.user_id),
                    publisher_id=int(self.login_user.user_id),
                    is_favorite_space=bool(getattr(db_knowledge, "is_favorite", False)),
                )
            except Exception:
                _logger.exception(
                    "points.award.hooks add_file notify failed knowledge_id=%s",
                    knowledge_id,
                )
        return failed_files + process_files

    @staticmethod
    async def enqueue_file_title_extraction(
        process_files: list[KnowledgeFile],
        preview_cache_keys: list[str],
        *,
        operator_user_id: int | None = None,
        operator_is_global_super: bool | None = None,
    ) -> None:
        """Enqueue one initial lifecycle containing title extraction and parsing."""
        from bisheng.knowledge.domain.services.knowledge_parse_dispatch_service import (
            KnowledgeParseAttemptKind,
            dispatch_knowledge_parse_task,
        )

        if len(process_files) != len(preview_cache_keys):
            raise ValueError("process_files and preview_cache_keys length mismatch")
        for index, knowledge_file in enumerate(process_files):
            await dispatch_knowledge_parse_task(
                attempt_kind=KnowledgeParseAttemptKind.INITIAL,
                file_id=knowledge_file.id,
                preview_cache_key=preview_cache_keys[index],
                operator_user_id=operator_user_id,
                operator_is_global_super=operator_is_global_super,
            )

    @staticmethod
    async def enqueue_file_processing(
        process_files: list[KnowledgeFile],
        preview_cache_keys: list[str],
    ) -> None:
        from bisheng.knowledge.domain.services.knowledge_parse_dispatch_service import (
            KnowledgeParseAttemptKind,
            dispatch_knowledge_parse_task,
        )

        if len(process_files) != len(preview_cache_keys):
            raise ValueError("process_files and preview_cache_keys length mismatch")
        for index, knowledge_file in enumerate(process_files):
            await dispatch_knowledge_parse_task(
                attempt_kind=KnowledgeParseAttemptKind.INITIAL,
                file_id=knowledge_file.id,
                preview_cache_key=preview_cache_keys[index],
            )

    async def cleanup_unqueued_files(self, created_files: list[KnowledgeFile]) -> None:
        """Remove files created by a caller that failed before task enqueue."""
        await self._cleanup_created_knowledge_files(created_files)

    async def rename_file(self, file_id: int, new_name: str) -> KnowledgeFile:
        from bisheng.worker.knowledge.rebuild_knowledge_worker import (
            rebuild_knowledge_file_chunk,
        )

        file_record = await self._get_file_for_action(file_id)
        await _require_not_write_frozen(int(getattr(file_record, "tenant_id", None) or DEFAULT_TENANT_ID))
        resolved = await self._require_document_content_manager(file_record)
        if resolved is None:
            await self._require_permission_id(
                "knowledge_file",
                file_id,
                "rename_file",
                space_id=file_record.knowledge_id,
            )
        space = await KnowledgeDao.aquery_by_id(file_record.knowledge_id)
        if not space:
            raise SpaceNotFoundError()
        self._ensure_space_async_task_tenant_consistency(space, "rename_file")

        if file_record.file_source == FileSource.WEB_LINK.value:
            new_name = self._normalize_web_link_file_name(new_name)

        old_name = file_record.file_name
        old_suffix = file_record.file_name.rsplit(".", 1)[-1] if "." in file_record.file_name else ""
        new_suffix = new_name.rsplit(".", 1)[-1] if "." in new_name else ""
        if old_suffix != new_suffix:
            raise SpaceFileExtensionError()
        self._check_filename_sensitive_words(new_name)

        if (
            resolved is None
            and await SpaceFileDao.count_file_by_name(
                file_record.knowledge_id,
                new_name,
                exclude_id=file_id,
            )
            > 0
        ):
            raise SpaceFileNameDuplicateError()

        file_record.file_name = new_name
        file_record.alias_name = None
        file_record.updater_id = self.login_user.user_id
        file_record.updater_name = self.login_user.user_name
        if file_record.file_source == FileSource.WEB_LINK.value:
            metadata = dict(file_record.user_metadata or {})
            metadata["web_title"] = self._web_link_display_title(new_name)
            file_record.user_metadata = metadata
        if resolved is None:
            updated_file = await KnowledgeFileDao.async_update(file_record)
        else:
            if self.document_distribution_service is None:
                raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")
            try:
                updated_file = await self.document_distribution_service.rename_manager_document(
                    tenant_id=int(file_record.tenant_id),
                    document_id=int(file_record.reference_document_id),
                    manager_file_id=int(file_record.id),
                    new_name=new_name,
                    updater_id=int(self.login_user.user_id),
                    updater_name=self.login_user.user_name,
                    user_metadata=file_record.user_metadata,
                    clear_alias=True,
                )
            except Exception as exc:
                if "name conflict" in str(exc):
                    raise SpaceFileNameDuplicateError() from exc
                raise KnowledgeDocumentStateConflictError() from exc
            await self._enqueue_document_distribution_projection(
                tenant_id=int(file_record.tenant_id),
                entry_ids=None,
            )
        await KnowledgeSpaceContentStat.enqueue_file_stat_async([file_id])

        if resolved is None and updated_file.status == KnowledgeFileStatus.SUCCESS.value:
            rebuild_knowledge_file_chunk.delay(file_id=file_id)
        await self.update_folder_update_time(file_record.file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(file_record.knowledge_id)
        if (old_name or "") != (updated_file.file_name or ""):
            await self._notify_favorite_source_changed(
                source_space_id=int(updated_file.knowledge_id),
                source_file_id=file_id,
                file_name=updated_file.file_name,
                action_code=FAVORITE_SOURCE_RENAMED,
                before_value=old_name or "",
                after_value=updated_file.file_name or "",
            )
        return updated_file

    async def _ensure_alias_rename_permission(self, file_record: KnowledgeFile, file_id: int):
        """Ensure the caller may rename the file for alias accept/reject."""
        resolved = await self._require_document_content_manager(file_record)
        if resolved is None:
            await self._require_permission_id(
                "knowledge_file",
                file_id,
                "rename_file",
                space_id=file_record.knowledge_id,
            )
        return resolved

    def _normalize_alias_target_name(self, file_record: KnowledgeFile, alias_name: str) -> str:
        if file_record.file_source == FileSource.WEB_LINK.value:
            return self._normalize_web_link_file_name(alias_name)
        return alias_name

    async def _apply_accept_alias_rename(
        self,
        file_record: KnowledgeFile,
        alias_name: str,
        *,
        resolved,
        file_id: int,
    ) -> KnowledgeFile:
        from bisheng.worker.knowledge.rebuild_knowledge_worker import (
            rebuild_knowledge_file_chunk,
        )

        old_name = file_record.file_name
        file_record.file_name = alias_name
        file_record.alias_name = None
        file_record.updater_id = self.login_user.user_id
        file_record.updater_name = self.login_user.user_name
        if resolved is None:
            updated_file = await KnowledgeFileDao.async_update(file_record)
        else:
            if self.document_distribution_service is None:
                raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")
            try:
                updated_file = await self.document_distribution_service.rename_manager_document(
                    tenant_id=int(file_record.tenant_id),
                    document_id=int(file_record.reference_document_id),
                    manager_file_id=int(file_record.id),
                    new_name=alias_name,
                    updater_id=int(self.login_user.user_id),
                    updater_name=self.login_user.user_name,
                    user_metadata=file_record.user_metadata,
                    clear_alias=True,
                )
            except Exception as exc:
                if "name conflict" in str(exc):
                    raise SpaceFileNameDuplicateError() from exc
                raise KnowledgeDocumentStateConflictError() from exc
            await self._enqueue_document_distribution_projection(
                tenant_id=int(file_record.tenant_id),
                entry_ids=None,
            )

        await KnowledgeSpaceContentStat.enqueue_file_stat_async([file_id])
        if resolved is None and updated_file.status == KnowledgeFileStatus.SUCCESS.value:
            rebuild_knowledge_file_chunk.delay(file_id=file_id)
        await self.update_folder_update_time(file_record.file_level_path)

        if (old_name or "") != (updated_file.file_name or ""):
            await self._notify_favorite_source_changed(
                source_space_id=int(updated_file.knowledge_id),
                source_file_id=file_id,
                file_name=updated_file.file_name,
                action_code=FAVORITE_SOURCE_RENAMED,
                before_value=old_name or "",
                after_value=updated_file.file_name or "",
            )
        return updated_file

    async def _apply_reject_alias_rename(
        self,
        file_record: KnowledgeFile,
        *,
        resolved,
    ) -> KnowledgeFile:
        alias_name = file_record.alias_name
        if not alias_name:
            return file_record

        file_record.remark = f"拒绝新文件名：{alias_name}"
        file_record.alias_name = None
        file_record.updater_id = self.login_user.user_id
        file_record.updater_name = self.login_user.user_name
        updated_file = await KnowledgeFileDao.async_update(file_record)
        if resolved is not None:
            await self._mark_document_content_changed(updated_file)
        return updated_file

    async def accept_alias_rename(self, space_id: int, file_id: int) -> KnowledgeFile:
        """Accept the AI-generated alias: promote it to file_name and clear alias_name."""
        file_record = await self._get_file_for_action(file_id, space_id=space_id)
        resolved = await self._ensure_alias_rename_permission(file_record, file_id)

        alias_name = file_record.alias_name
        if not alias_name:
            return file_record

        space = await KnowledgeDao.aquery_by_id(file_record.knowledge_id)
        if not space:
            raise SpaceNotFoundError()
        self._ensure_space_async_task_tenant_consistency(space, "accept_alias_rename")

        alias_name = self._normalize_alias_target_name(file_record, alias_name)

        self._check_filename_sensitive_words(alias_name)
        if (
            resolved is None
            and await SpaceFileDao.count_file_by_name(
                file_record.knowledge_id,
                alias_name,
                exclude_id=file_id,
            )
            > 0
        ):
            raise SpaceFileNameDuplicateError()

        updated_file = await self._apply_accept_alias_rename(
            file_record,
            alias_name,
            resolved=resolved,
            file_id=file_id,
        )
        await KnowledgeDao.async_update_knowledge_update_time_by_id(file_record.knowledge_id)
        return updated_file

    async def reject_alias_rename(self, space_id: int, file_id: int) -> KnowledgeFile:
        """Reject the AI-generated alias: record it in remark and clear alias_name."""
        file_record = await self._get_file_for_action(file_id, space_id=space_id)
        resolved = await self._ensure_alias_rename_permission(file_record, file_id)

        alias_name = file_record.alias_name
        if not alias_name:
            return file_record

        updated_file = await self._apply_reject_alias_rename(file_record, resolved=resolved)
        return updated_file

    async def batch_accept_alias_rename(
        self,
        space_id: int,
        file_ids: list[int],
    ) -> BatchAliasActionResult:
        """Accept AI-generated aliases for multiple files with partial-success semantics."""
        unique_file_ids = self._dedupe_ids(file_ids)
        if not unique_file_ids:
            return BatchAliasActionResult()

        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space:
            raise SpaceNotFoundError()
        await self._require_read_permission(space_id)
        self._ensure_space_async_task_tenant_consistency(space, "batch_accept_alias_rename")

        file_records = await KnowledgeFileDao.aget_file_by_ids(unique_file_ids)
        file_by_id = {int(file_record.id): file_record for file_record in file_records}

        succeeded_ids: list[int] = []
        skipped_ids: list[int] = []
        failed: list[BatchAliasFailure] = []
        pending_names: set[str] = set()
        folder_paths: set[str] = set()

        for file_id in unique_file_ids:
            file_record = file_by_id.get(file_id)
            if not file_record or file_record.knowledge_id != space_id or file_record.file_type == FileType.DIR.value:
                skipped_ids.append(file_id)
                continue
            if not file_record.alias_name:
                skipped_ids.append(file_id)
                continue

            try:
                resolved = await self._ensure_alias_rename_permission(file_record, file_id)
                alias_name = self._normalize_alias_target_name(file_record, file_record.alias_name)
                self._check_filename_sensitive_words(alias_name)

                if (
                    resolved is None
                    and await SpaceFileDao.count_file_by_name(
                        file_record.knowledge_id,
                        alias_name,
                        exclude_id=file_id,
                    )
                    > 0
                ):
                    raise SpaceFileNameDuplicateError()

                if alias_name in pending_names:
                    raise SpaceFileNameDuplicateError()

                await self._apply_accept_alias_rename(
                    file_record,
                    alias_name,
                    resolved=resolved,
                    file_id=file_id,
                )
                pending_names.add(alias_name)
                succeeded_ids.append(file_id)
                if file_record.file_level_path:
                    folder_paths.add(file_record.file_level_path)
            except SpacePermissionDeniedError as exc:
                failed.append(
                    BatchAliasFailure(
                        file_id=file_id,
                        reason_code="permission_denied",
                        message=exc.Msg,
                    )
                )
            except SpaceFileNameDuplicateError as exc:
                failed.append(
                    BatchAliasFailure(
                        file_id=file_id,
                        reason_code="duplicate_name",
                        message=exc.Msg,
                    )
                )
            except SpaceFileNameSensitiveWordError as exc:
                failed.append(
                    BatchAliasFailure(
                        file_id=file_id,
                        reason_code="sensitive_word",
                        message=exc.Msg,
                    )
                )
            except KnowledgeDocumentStateConflictError as exc:
                failed.append(
                    BatchAliasFailure(
                        file_id=file_id,
                        reason_code="document_state_conflict",
                        message=getattr(exc, "msg", None) or exc.Msg,
                    )
                )
            except Exception as exc:
                failed.append(
                    BatchAliasFailure(
                        file_id=file_id,
                        reason_code="internal_error",
                        message=str(exc),
                    )
                )

        if succeeded_ids:
            await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
            for folder_path in folder_paths:
                await self.update_folder_update_time(folder_path)

        return BatchAliasActionResult(
            succeeded_ids=succeeded_ids,
            skipped_ids=skipped_ids,
            failed=failed,
        )

    async def batch_reject_alias_rename(
        self,
        space_id: int,
        file_ids: list[int],
    ) -> BatchAliasActionResult:
        """Reject AI-generated aliases for multiple files with partial-success semantics."""
        unique_file_ids = self._dedupe_ids(file_ids)
        if not unique_file_ids:
            return BatchAliasActionResult()

        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space:
            raise SpaceNotFoundError()
        await self._require_read_permission(space_id)
        self._ensure_space_async_task_tenant_consistency(space, "batch_reject_alias_rename")

        file_records = await KnowledgeFileDao.aget_file_by_ids(unique_file_ids)
        file_by_id = {int(file_record.id): file_record for file_record in file_records}

        succeeded_ids: list[int] = []
        skipped_ids: list[int] = []
        failed: list[BatchAliasFailure] = []

        for file_id in unique_file_ids:
            file_record = file_by_id.get(file_id)
            if not file_record or file_record.knowledge_id != space_id or file_record.file_type == FileType.DIR.value:
                skipped_ids.append(file_id)
                continue
            if not file_record.alias_name:
                skipped_ids.append(file_id)
                continue

            try:
                resolved = await self._ensure_alias_rename_permission(file_record, file_id)
                await self._apply_reject_alias_rename(file_record, resolved=resolved)
                succeeded_ids.append(file_id)
            except SpacePermissionDeniedError as exc:
                failed.append(
                    BatchAliasFailure(
                        file_id=file_id,
                        reason_code="permission_denied",
                        message=exc.Msg,
                    )
                )
            except Exception as exc:
                failed.append(
                    BatchAliasFailure(
                        file_id=file_id,
                        reason_code="internal_error",
                        message=str(exc),
                    )
                )

        return BatchAliasActionResult(
            succeeded_ids=succeeded_ids,
            skipped_ids=skipped_ids,
            failed=failed,
        )

    async def update_file_encoding(
        self,
        file_id: int,
        encoding: str,
        file_subcategory_code: str | None = None,
    ) -> KnowledgeFile:
        """Update a file's file_encoding and optional second-level category (shougang feature).

        Also syncs ``split_rule.file_category_code`` / ``business_domain_code`` from the
        encoding segments so list APIs and reparses keep the edited selection.
        """
        file_record = await self._get_file_for_action(file_id)
        await _require_not_write_frozen(int(getattr(file_record, "tenant_id", None) or DEFAULT_TENANT_ID))
        resolved = await self._require_file_metadata_edit_permission(file_record)

        cleaned = encoding.strip()
        if not cleaned:
            raise ValueError("encoding cannot be empty after strip")
        old_encoding = file_record.file_encoding
        old_business_domain_code = self._extract_business_domain_code_from_encoding(old_encoding or "")
        new_business_domain_code = self._extract_business_domain_code_from_encoding(cleaned)
        business_domain_changed = old_business_domain_code != new_business_domain_code
        if business_domain_changed:
            db_knowledge = await KnowledgeDao.aquery_by_id(file_record.knowledge_id)
            self._ensure_business_domain_allowed_for_space(
                db_knowledge,
                new_business_domain_code,
            )
        old_subcategory_code = self.normalize_file_category_code(
            getattr(file_record, "file_subcategory_code", None),
        )
        old_subcategory_source = getattr(file_record, "file_subcategory_source", None)
        old_split_rule = file_record.split_rule
        encoding_changed = (old_encoding or "") != cleaned
        if encoding_changed:
            cleaned = await self._ensure_unique_file_encoding(cleaned, file_id)

        file_record.file_encoding = cleaned
        # Keep split_rule classification in lockstep with file_encoding. List APIs and
        # FileEncodingTransformer prefer split_rule over the encoding segments; leaving
        # the old upload-time selection would make edits appear to stick in the encoding
        # column while business-domain/category columns (and later reparses) revert.
        file_record.split_rule = self._sync_split_rule_classification_from_encoding(
            file_record.split_rule,
            cleaned,
        )
        normalized_file_subcategory_code = self.normalize_file_category_code(file_subcategory_code)
        subcategory_changed = (
            file_subcategory_code is not None and old_subcategory_code != normalized_file_subcategory_code
        )
        if file_subcategory_code is not None:
            file_record.file_subcategory_code = normalized_file_subcategory_code
            file_record.file_subcategory_source = "manual" if normalized_file_subcategory_code else None
        file_record.updater_id = self.login_user.user_id
        file_record.updater_name = self.login_user.user_name
        distribution_metadata_changed = bool(
            encoding_changed
            or subcategory_changed
            or old_split_rule != file_record.split_rule
            or old_subcategory_source != file_record.file_subcategory_source
        )
        if resolved is not None and distribution_metadata_changed:
            if self.document_distribution_service is None:
                raise KnowledgeDocumentStateConflictError(msg="文档分发生命周期服务不可用")
            try:
                metadata_result = await self.document_distribution_service.update_manager_metadata(
                    tenant_id=int(file_record.tenant_id),
                    document_id=int(file_record.reference_document_id),
                    manager_file_id=int(file_record.id),
                    split_rule=file_record.split_rule,
                    file_encoding=file_record.file_encoding,
                    file_subcategory_code=file_record.file_subcategory_code,
                    file_subcategory_source=file_record.file_subcategory_source,
                    updater_id=int(self.login_user.user_id),
                    updater_name=self.login_user.user_name,
                )
                updated_file = metadata_result.manager_file
            except Exception as exc:
                raise KnowledgeDocumentStateConflictError() from exc
        else:
            updated_file = await KnowledgeFileDao.async_update(file_record)
        if business_domain_changed:
            await self._notify_favorite_source_changed(
                source_space_id=int(updated_file.knowledge_id),
                source_file_id=file_id,
                file_name=updated_file.file_name,
                action_code=FAVORITE_SOURCE_BUSINESS_DOMAIN_UPDATED,
                before_value=BUSINESS_DOMAIN_OPTIONS.get(
                    old_business_domain_code,
                    old_business_domain_code or "",
                ),
                after_value=BUSINESS_DOMAIN_OPTIONS.get(
                    new_business_domain_code,
                    new_business_domain_code or "",
                ),
            )
        if subcategory_changed:
            _, subcategory_labels = FileClassificationLabelService.get_label_lookup_for_tenant(
                int(self.login_user.tenant_id)
            )
            await self._notify_favorite_source_changed(
                source_space_id=int(updated_file.knowledge_id),
                source_file_id=file_id,
                file_name=updated_file.file_name,
                action_code=FAVORITE_SOURCE_SUBCATEGORY_UPDATED,
                before_value=subcategory_labels.get(
                    old_subcategory_code,
                    old_subcategory_code or "",
                ),
                after_value=subcategory_labels.get(
                    normalized_file_subcategory_code,
                    normalized_file_subcategory_code or "",
                ),
            )
        if distribution_metadata_changed:
            affected_file_ids = (
                list(metadata_result.active_entry_ids)
                if resolved is not None and distribution_metadata_changed
                else [file_id]
            )
            await KnowledgeSpaceContentStat.enqueue_file_stat_async(affected_file_ids)
        if encoding_changed or subcategory_changed:
            if len(affected_file_ids) > 1:
                self._enqueue_recommendation_files_refresh(affected_file_ids)
            else:
                self._enqueue_recommendation_file_refresh(file_id)
            if resolved is not None and distribution_metadata_changed:
                await self._enqueue_document_distribution_projection(
                    tenant_id=int(updated_file.tenant_id),
                    entry_ids=affected_file_ids,
                )
            pending_candidate_ids = await self._refresh_similarity_candidates_after_encoding_change(affected_file_ids)
            if file_id in pending_candidate_ids and getattr(updated_file, "similar_status", None) != 2:
                # 同步内存对象状态，便于批量接口直接透出存在潜在关联候选的文件
                updated_file.similar_status = 1
        return updated_file

    async def _plan_cascade_version_links_on_delete(
        self,
        file_ids: list[int],
    ) -> FavoriteDeletePlan:
        """只读计算版本级联影响集，供删除前冻结收藏接收人。"""
        if not self.version_repo or not self.doc_repo or not file_ids:
            return FavoriteDeletePlan(
                expanded_file_ids=self._dedupe_ids(file_ids),
                version_ids=[],
                document_ids=[],
            )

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
            if self.document_distribution_service is not None:
                entries = (
                    await self.document_distribution_service.file_repository.find_distribution_entries_by_document_id(
                        doc_id
                    )
                )
                if any(entry.entry_type == KnowledgeFileEntryType.MANAGER.value for entry in entries):
                    # 容器级联不得通过隐藏的物理历史版本绕过管理入口生命周期。
                    expanded.difference_update(int(version.knowledge_file_id) for version in pending_versions)
                    continue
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

        return FavoriteDeletePlan(
            expanded_file_ids=sorted(expanded),
            version_ids=self._dedupe_ids(versions_to_delete),
            document_ids=self._dedupe_ids(documents_to_delete),
        )

    async def _apply_cascade_version_delete_plan(
        self,
        plan: FavoriteDeletePlan,
    ) -> None:
        if not self.version_repo or not self.doc_repo:
            return
        for vid in plan.version_ids:
            await self.version_repo.delete(vid)
        for did in plan.document_ids:
            # Clear the pointer before deleting the anchor — defensive against
            # any future FK constraint that might be added to primary_version_id.
            await self.doc_repo.update_primary_version_id(did, None)
            await self.doc_repo.delete(did)

    async def _cascade_version_links_on_delete(self, file_ids: list[int]) -> list[int]:
        """兼容旧调用：计算并立即执行版本级联清理。"""
        plan = await self._plan_cascade_version_links_on_delete(file_ids)
        await self._apply_cascade_version_delete_plan(plan)
        return plan.expanded_file_ids

    async def _prepare_favorite_delete_events(
        self,
        file_ids: list[int],
        *,
        source_files: list[KnowledgeFile] | None = None,
    ) -> list[FavoriteChangeEvent]:
        """在任何删除 mutation 前生成权限安全的接收人快照。"""
        normalized_ids = self._dedupe_ids(file_ids)
        if not normalized_ids:
            return []
        known_files = {int(file.id): file for file in source_files or [] if getattr(file, "id", None) is not None}
        missing_ids = [file_id for file_id in normalized_ids if file_id not in known_files]
        if missing_ids:
            loaded_files = await KnowledgeFileDao.aget_file_by_ids(missing_ids)
            known_files.update({int(file.id): file for file in loaded_files if getattr(file, "id", None) is not None})
        source_files = [known_files[file_id] for file_id in normalized_ids if file_id in known_files]
        if not source_files:
            return []

        try:
            from bisheng.knowledge.domain.repositories.implementations.knowledge_file_repository_impl import (
                KnowledgeFileRepositoryImpl,
            )

            async with get_async_db_session() as session:
                file_repository = KnowledgeFileRepositoryImpl(session)
                public_space_cache: dict[int, bool] = {}

                async def can_view_file(user_id: int, source_file: KnowledgeFile) -> bool:
                    return await can_user_view_favorite_source(
                        user_id=int(user_id),
                        tenant_id=int(self.login_user.tenant_id),
                        source_file=source_file,
                        department_access_service=getattr(
                            self,
                            "department_file_view_access_service",
                            None,
                        ),
                        public_space_cache=public_space_cache,
                    )

                snapshots_by_file = await collect_favorite_recipient_snapshots(
                    file_repository=file_repository,
                    source_files=source_files,
                    actor_user_id=int(self.login_user.user_id),
                    can_view_file=can_view_file,
                )
        except Exception:
            _logger.exception(
                "failed to snapshot favorite delete recipients: file_ids=%s",
                normalized_ids,
            )
            return []

        events: list[FavoriteChangeEvent] = []
        for source_file in source_files:
            snapshots: list[FavoriteRecipientSnapshot] = snapshots_by_file.get(
                int(source_file.id),
                [],
            )
            if not snapshots:
                continue
            events.append(
                FavoriteChangeEvent(
                    tenant_id=int(self.login_user.tenant_id),
                    source_space_id=int(source_file.knowledge_id),
                    source_file_id=int(source_file.id),
                    file_name=source_file.file_name or "",
                    action_code=FAVORITE_SOURCE_DELETED,
                    before_value=source_file.file_name or "",
                    after_value=None,
                    actor_user_id=int(self.login_user.user_id),
                    actor_user_name=getattr(self.login_user, "user_name", None),
                    recipient_snapshots=snapshots,
                )
            )
        return events

    async def _cleanup_review_tags_for_deleted_files(self, file_ids: list[int]) -> None:
        deduped_ids = self._dedupe_ids(file_ids)
        if not deduped_ids:
            return
        await ReviewTagDao.acleanup_for_deleted_space_files(deduped_ids)

    async def _delete_similarity_candidate_cache_by_file_ids(self, file_ids: list[int]) -> None:
        deduped_ids = sorted({int(file_id) for file_id in file_ids if file_id is not None})
        if not deduped_ids:
            return
        try:
            from bisheng.knowledge.domain.repositories.implementations.knowledge_file_similarity_candidate_repository_impl import (
                KnowledgeFileSimilarityCandidateRepositoryImpl,
            )

            async with get_async_db_session() as session:
                repo = KnowledgeFileSimilarityCandidateRepositoryImpl(session)
                await repo.delete_by_file_ids(deduped_ids)
        except Exception as exc:
            logger.warning(
                "similarity candidate cache cleanup failed file_ids={}: {}",
                deduped_ids,
                exc,
            )

    async def _refresh_similarity_candidates_after_encoding_change(
        self,
        file_ids: list[int],
    ) -> set[int]:
        """修改分类或业务域后，清理过期相似候选并重新计算关联提示状态（不自动建立版本关联）。"""
        deduped_ids = sorted({int(file_id) for file_id in file_ids if file_id is not None})
        if not deduped_ids:
            return set()
        pending_candidate_ids: set[int] = set()
        try:
            from bisheng.knowledge.domain.models.knowledge_file_similarity_candidate import (
                KnowledgeFileSimilarityCandidate,
            )
            from bisheng.knowledge.domain.repositories.implementations.knowledge_document_repository_impl import (
                KnowledgeDocumentRepositoryImpl,
            )
            from bisheng.knowledge.domain.repositories.implementations.knowledge_document_version_repository_impl import (
                KnowledgeDocumentVersionRepositoryImpl,
            )
            from bisheng.knowledge.domain.repositories.implementations.knowledge_file_repository_impl import (
                KnowledgeFileRepositoryImpl,
            )
            from bisheng.knowledge.domain.repositories.implementations.knowledge_file_similarity_candidate_repository_impl import (
                KnowledgeFileSimilarityCandidateRepositoryImpl,
            )
            from bisheng.knowledge.domain.services.knowledge_version_service import (
                KnowledgeVersionService,
            )

            async with get_async_db_session() as session:
                file_repo = KnowledgeFileRepositoryImpl(session)
                candidate_repo = KnowledgeFileSimilarityCandidateRepositoryImpl(session)
                impacted_stmt = select(KnowledgeFileSimilarityCandidate.source_file_id).where(
                    col(KnowledgeFileSimilarityCandidate.candidate_file_id).in_(deduped_ids)
                )
                impacted_source_ids = [int(sid) for sid in (await session.exec(impacted_stmt)).all() if sid is not None]
                refresh_ids = sorted(set(deduped_ids) | set(impacted_source_ids))
                await candidate_repo.delete_by_file_ids(deduped_ids)
                version_service = KnowledgeVersionService(
                    request=None,
                    login_user=None,
                    doc_repo=KnowledgeDocumentRepositoryImpl(session),
                    version_repo=KnowledgeDocumentVersionRepositoryImpl(session),
                    knowledge_file_repo=file_repo,
                    similar_candidate_repo=candidate_repo,
                )
                for fid in refresh_ids:
                    candidate_count = await version_service.refresh_similar_candidates_for_file(fid)
                    if candidate_count > 0:
                        pending_candidate_ids.add(fid)
        except Exception as exc:
            logger.warning(
                "similarity candidate refresh after encoding change failed file_ids={}: {}",
                deduped_ids,
                exc,
            )
        return pending_candidate_ids

    async def _delete_file_rows_with_department_grants(
        self,
        *,
        space_id: int,
        tenant_id: int,
        file_ids: list[int],
    ) -> None:
        normalized_ids = self._dedupe_ids(file_ids)
        if not normalized_ids:
            return
        lifecycle_service = self.department_file_view_lifecycle_service
        if lifecycle_service is None:
            # 兼容仅用于旧单元测试/脚本的无 DI 构造路径；生产 API 依赖会始终注入
            # 生命周期服务。该回退路径不改变历史调用行为。
            await KnowledgeFileDao.adelete_batch(normalized_ids)
            return
        try:
            await lifecycle_service.prepare_file_delete(
                tenant_id=int(tenant_id),
                space_id=int(space_id),
                file_ids=normalized_ids,
                operator_id=int(self.login_user.user_id),
                operator_name=str(self.login_user.user_name or ""),
            )
            await lifecycle_service.session.commit()
        except Exception:
            await lifecycle_service.session.rollback()
            raise

    async def delete_file(
        self,
        file_id: int,
        *,
        skip_space_permission: bool = False,
        require_statuses: set[int] | None = None,
    ):
        file_record = await self._get_file_for_action(file_id)
        if getattr(file_record, "deleted_at", None) is not None:
            raise SpaceFileNotFoundError()
        if require_statuses is not None and int(file_record.status or -1) not in require_statuses:
            raise AbnormalFileStateConflictError()
        await _require_not_write_frozen(int(getattr(file_record, "tenant_id", None) or DEFAULT_TENANT_ID))
        if not skip_space_permission:
            await self._require_permission_id(
                "knowledge_file", file_id, "delete_file", space_id=file_record.knowledge_id
            )
        space = await KnowledgeDao.aquery_by_id(file_record.knowledge_id)
        if not space:
            raise SpaceNotFoundError()
        self._ensure_space_async_task_tenant_consistency(space, "delete_file")
        if await self._handle_distribution_file_delete(file_record):
            await self.update_folder_update_time(file_record.file_level_path)
            await KnowledgeDao.async_update_knowledge_update_time_by_id(file_record.knowledge_id)
            from bisheng.knowledge.domain.services.knowledge_file_correction_service import (
                cancel_pending_file_corrections,
            )

            await cancel_pending_file_corrections([int(file_id)])
            return

        delete_plan = await self._plan_cascade_version_links_on_delete([file_id])
        favorite_delete_events = await self._prepare_favorite_delete_events(
            delete_plan.expanded_file_ids,
            source_files=[file_record],
        )
        await self._apply_cascade_version_delete_plan(delete_plan)
        expanded_ids = delete_plan.expanded_file_ids

        from bisheng.knowledge.domain.services.knowledge_recycle_service import KnowledgeRecycleService

        recycle = KnowledgeRecycleService(self.login_user)
        await recycle.soft_delete_file_ids(
            space_id=int(file_record.knowledge_id),
            root_id=int(file_id),
            file_ids=expanded_ids,
            list_entry_ids=[int(file_id)],
        )
        await self._cleanup_review_tags_for_deleted_files(expanded_ids)
        await self.update_folder_update_time(file_record.file_level_path)
        await KnowledgeDao.async_update_knowledge_update_time_by_id(file_record.knowledge_id)
        self._enqueue_recommendation_deleted_files(expanded_ids)
        enqueue_favorite_change_events(favorite_delete_events)
        from bisheng.knowledge.domain.services.knowledge_file_correction_service import (
            cancel_pending_file_corrections,
        )

        await cancel_pending_file_corrections([int(item) for item in expanded_ids])

    async def get_file_preview(self, file_id: int) -> dict:
        file_record = await self._get_file_for_action(file_id)
        preview_allowed, preview_can_download = await self._resolve_file_preview_access(
            file_id,
            file_record,
        )
        resolved = None
        if preview_allowed:
            resolved = await self._resolve_document_entry(file_record, required_capability=None)
            if resolved is not None and not bool(getattr(resolved.capabilities, "can_preview", False)):
                resolved = None
        else:
            resolved = await self._resolve_document_entry(
                file_record,
                required_capability="can_preview",
            )

        if resolved is None:
            if not preview_allowed:
                await self._require_file_relation(file_id, "can_read")
                await self._require_permission_id(
                    "knowledge_file",
                    file_id,
                    "view_file",
                    space_id=file_record.knowledge_id,
                )
                effective_permissions = await self._get_effective_permission_ids(
                    "knowledge_file",
                    file_id,
                    space_id=file_record.knowledge_id,
                )
                preview_can_download = "download_file" in effective_permissions
            content_file = file_record
        elif int(resolved.content_file_id) == int(file_record.id):
            content_file = file_record
        else:
            content_file = await KnowledgeFileDao.query_by_id(int(resolved.content_file_id))
            if content_file is None:
                raise SpaceFileNotFoundError()

        asyncio.create_task(self._log_file_preview_success(file_record))  # noqa: RUF006
        if not self._is_portal_bff_proxy_request():
            asyncio.create_task(self._log_portal_document_read_success(file_record))  # noqa: RUF006

        detail = KnowledgeService.get_file_share_detail(content_file)
        if resolved is None:
            detail["can_download"] = preview_can_download
        else:
            detail.update(
                {
                    "entry_file_id": int(resolved.entry_file_id),
                    "entry_type": resolved.entry_type,
                    "canonical_document_id": (resolved.canonical_document_id),
                    "canonical_version_id": (resolved.canonical_version_id),
                    "manager_file_id": (
                        int(resolved.manager_file_id) if resolved.capabilities.can_edit_content else None
                    ),
                    "manager_space_id": int(resolved.manager_space_id),
                    "projection_status": resolved.projection_status,
                    "projection_ready": resolved.projection_ready,
                    "capabilities": (resolved.capabilities.model_dump()),
                    "can_download": (resolved.capabilities.can_download),
                }
            )
        return detail

    def _is_portal_bff_proxy_request(self) -> bool:
        return is_portal_bff_proxy_source(self.request.headers.get(PORTAL_BFF_TELEMETRY_SOURCE_HEADER))

    async def _log_portal_document_read_success(self, file_record: KnowledgeFile) -> None:
        try:
            PortalTelemetryEventService.log_event_sync(
                user_id=self.login_user.user_id,
                event_type=BaseTelemetryTypeEnum.PORTAL_DOCUMENT_READ,
                event_data=PortalDocumentReadEventData(
                    source_app="bisheng_my_knowledge",
                    scene="document_preview",
                    entry_point="my_knowledge_preview",
                    resource_type="document",
                    space_id=file_record.knowledge_id,
                    file_id=file_record.id,
                    status="success",
                ),
            )
        except (RuntimeError, ValueError, TypeError):
            logger.exception("Failed to log portal document read telemetry.")

    async def _log_portal_document_download_success(self, file_record: KnowledgeFile) -> None:
        try:
            PortalTelemetryEventService.log_event_sync(
                user_id=self.login_user.user_id,
                event_type=BaseTelemetryTypeEnum.PORTAL_DOCUMENT_DOWNLOAD,
                event_data=PortalDocumentDownloadEventData(
                    source_app="bisheng_my_knowledge",
                    scene="document_download",
                    entry_point="my_knowledge_download",
                    resource_type="document",
                    space_id=file_record.knowledge_id,
                    file_id=file_record.id,
                    status="success",
                ),
            )
        except (RuntimeError, ValueError, TypeError):
            logger.exception("Failed to log portal document download telemetry.")

    async def _log_file_preview_success(self, file_record: KnowledgeFile) -> None:
        try:
            from bisheng.telemetry.domain.mid_table.knowledge_space_content import KnowledgeSpaceContentStat

            space = await KnowledgeDao.aquery_by_id(file_record.knowledge_id)
            if (
                not space
                or space.type != KnowledgeTypeEnum.SPACE.value
                or file_record.status != KnowledgeFileStatus.SUCCESS.value
            ):
                return
            await KnowledgeSpaceContentStat.log_preview_success(
                file_record=file_record,
                space=space,
                viewer_user_id=self.login_user.user_id,
                viewer_user_name=self.login_user.user_name,
            )
        except Exception:
            logger.exception("Failed to log knowledge space file preview telemetry.")

    async def get_file_download(self, file_id: int, *, space_id: int | None = None) -> dict:
        from bisheng.knowledge.domain.services.knowledge_space_daily_download import (
            enforce_knowledge_space_daily_download,
            record_knowledge_space_daily_download,
        )

        file_record = await self._get_file_for_action(file_id, space_id=space_id)
        resolved = await self._resolve_document_entry(
            file_record,
            required_capability="can_download",
        )
        if resolved is None:
            await self._require_permission_id(
                "knowledge_file",
                file_id,
                "download_file",
                space_id=file_record.knowledge_id,
            )
            content_file = file_record
        else:
            if resolved.entry_type in {
                KnowledgeFileEntryType.PUBLISH.value,
                KnowledgeFileEntryType.SHARE.value,
            }:
                raise KnowledgeDocumentDownloadDeniedError(msg="分发入口只能通过水印 PDF 下载")
            content_file = (
                file_record
                if int(resolved.content_file_id) == int(file_record.id)
                else await KnowledgeFileDao.query_by_id(int(resolved.content_file_id))
            )
            if content_file is None:
                raise SpaceFileNotFoundError()

        await enforce_knowledge_space_daily_download(self.login_user)

        original_url, preview_url = KnowledgeService.get_file_share_url(file=content_file)
        if original_url or preview_url:
            await record_knowledge_space_daily_download(self.login_user)
            asyncio.create_task(self._log_portal_document_download_success(file_record))  # noqa: RUF006

        return {
            "original_url": original_url,
            "preview_url": preview_url,
        }

    async def require_shougang_portal_file_download_permission(self, *, space_id: int, file_id: int) -> None:
        file_record = await self._get_file_for_action(file_id, space_id=space_id)
        resolved = await self._resolve_document_entry(
            file_record,
            required_capability="can_download",
        )
        if resolved is None:
            await self._require_permission_id(
                "knowledge_file",
                file_id,
                "download_file",
                space_id=file_record.knowledge_id,
            )

    # ──────────────────────────── Tags ───────────────────────────────────
    async def get_space_tags(self, space_id: int) -> list[dict[str, Any]]:
        """Return approved tags from bound libraries for the knowledge space."""
        await self._require_read_permission(space_id)

        merged: list[Tag] = []
        library_ids = await KnowledgeTagLibraryLinkDao.alist_library_ids_by_knowledge(space_id)
        if library_ids:
            tag_map = await TagDao.aget_tags_by_business_ids(
                TagBusinessTypeEnum.TAG_LIBRARY,
                [str(library_id) for library_id in library_ids],
            )
            for library_id in library_ids:
                library_tags = await TagLibraryTagService._repair_legacy_library_resource_types(
                    tag_map.get(str(library_id), []),
                )
                merged.extend(library_tags)
            merged = TagLibraryTagService.dedupe_library_tags_by_name(merged)

        library_name_by_id: dict[int, str] = {}
        for library_id in library_ids:
            library = await KnowledgeSpaceTagLibraryDao.aget(library_id)
            if library and library.name:
                library_name_by_id[int(library_id)] = library.name

        bound_library_ids = {int(library_id) for library_id in library_ids}
        result: list[dict[str, Any]] = []
        for tag in merged:
            payload = await self._build_tag_lookup_resp(
                space_id,
                tag,
                library_name_by_id=library_name_by_id,
                bound_library_ids=bound_library_ids,
            )
            if payload:
                result.append(payload)
        return result

    async def recommend_file_tags(
        self,
        space_id: int,
        file_id: int,
        exclude_names: list[str] | None = None,
        refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """Return cached recommendations. Only refresh=true re-runs the model."""
        await self._require_read_permission(space_id)
        file_record = await KnowledgeFileDao.query_by_id(file_id)
        if not file_record or int(file_record.knowledge_id) != int(space_id):
            raise KnowledgeFileNotExistError()
        knowledge = await KnowledgeDao.aquery_by_id(space_id)
        if not knowledge:
            raise NotFoundError()

        from bisheng.knowledge.domain.services.knowledge_space_auto_tag_service import (
            KnowledgeSpaceAutoTagService,
        )

        if not refresh:
            cached = KnowledgeSpaceAutoTagService.read_recommended_tag_names(file_record)
            return await self._map_recommended_tag_names(space_id, cached or [])

        excluded = [name.strip() for name in (exclude_names or []) if str(name).strip()]
        applied = await asyncio.to_thread(
            KnowledgeSpaceAutoTagService._list_file_applied_tag_names,
            file_id,
        )
        excluded_set = {name for name in [*excluded, *applied] if name}
        names = await asyncio.to_thread(
            KnowledgeSpaceAutoTagService.recommend_bound_library_tags_sync,
            knowledge,
            file_record,
            exclude_names=list(excluded_set),
        )
        await asyncio.to_thread(
            KnowledgeSpaceAutoTagService.persist_recommended_tag_names,
            file_record,
            names,
        )
        return await self._map_recommended_tag_names(space_id, names)

    async def _map_recommended_tag_names(self, space_id: int, names: list[str]) -> list[dict[str, Any]]:
        if not names:
            return []
        space_tags = await self.get_space_tags(space_id)
        by_name: dict[str, dict[str, Any]] = {}
        by_lower: dict[str, dict[str, Any]] = {}
        for item in space_tags:
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            by_name.setdefault(name, item)
            by_lower.setdefault(name.lower(), item)
        result: list[dict[str, Any]] = []
        seen: set[str] = set()
        for name in names:
            payload = by_name.get(name) or by_lower.get(name.lower())
            if not payload:
                continue
            key = str(payload.get("name") or name).strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            result.append(payload)
        return result

    async def _resolve_primary_library_for_space(self, space_id: int) -> int:
        library_id = TagLibraryTagService._first_library_id_for_space(space_id)
        if library_id is None:
            raise KnowledgeSpaceTagLibraryNotBoundError()
        return int(library_id)

    async def _find_pending_review_tag_in_bound_libraries(
        self,
        space_id: int,
        tag_name: str,
    ) -> ReviewTag | None:
        normalized = (tag_name or "").strip()
        if not normalized:
            return None
        library_ids = await KnowledgeTagLibraryLinkDao.alist_library_ids_by_knowledge(space_id)
        for library_id in library_ids:
            pending_tags = await ReviewTagDao.get_tags_by_business(
                TagBusinessTypeEnum.TAG_LIBRARY,
                str(library_id),
                name=normalized,
            )
            for review_tag in pending_tags:
                if (
                    (review_tag.name or "").strip() == normalized
                    and review_tag.review_status == 0
                    and not review_tag.is_deleted
                ):
                    return review_tag
        return None

    async def _find_tenant_library_tag_by_name(self, tag_name: str) -> Tag | None:
        return await TagLibraryTagService.find_library_tag_by_name(
            tenant_id=int(self.login_user.tenant_id),
            tag_name=tag_name,
        )

    async def _find_bound_library_tag_by_name(self, space_id: int, tag_name: str) -> Tag | None:
        normalized = (tag_name or "").strip()
        if not normalized:
            return None
        library_ids = await KnowledgeTagLibraryLinkDao.alist_library_ids_by_knowledge(space_id)
        for library_id in library_ids:
            library_tags = await TagLibraryTagService.list_tags(int(library_id))
            for library_tag in library_tags:
                if (library_tag.name or "").strip() == normalized:
                    return library_tag
        return None

    async def _find_tenant_pending_review_tag_by_name(
        self,
        tag_name: str,
        *,
        space_id: int | None = None,
    ) -> ReviewTag | None:
        """Match workstation pending-review list: tenant-wide by name, prefer current space."""
        normalized = (tag_name or "").strip()
        if not normalized:
            return None
        tenant_id = int(self.login_user.tenant_id)
        library_name_subq = select(Tag.name).where(
            Tag.business_type == TagBusinessTypeEnum.TAG_LIBRARY.value,
            Tag.tenant_id == tenant_id,
        )
        base_where = [
            ReviewTag.tenant_id == tenant_id,
            ReviewTag.name == normalized,
            ReviewTag.is_deleted == False,
            ReviewTag.review_status == 0,
            ReviewTag.name.not_in(library_name_subq),
        ]
        async with get_async_db_session() as session:
            if space_id is not None:
                library_ids = await KnowledgeTagLibraryLinkDao.alist_library_ids_by_knowledge(space_id)
                for library_id in library_ids:
                    bound_pending = (
                        await session.exec(
                            select(ReviewTag)
                            .where(
                                *base_where,
                                ReviewTag.business_type == TagBusinessTypeEnum.TAG_LIBRARY.value,
                                ReviewTag.business_id == str(library_id),
                            )
                            .limit(1)
                        )
                    ).first()
                    if bound_pending:
                        return bound_pending
                legacy_space_pending = (
                    await session.exec(
                        select(ReviewTag)
                        .where(
                            *base_where,
                            ReviewTag.business_type == TagBusinessTypeEnum.KNOWLEDGE_SPACE.value,
                            ReviewTag.business_id == str(space_id),
                        )
                        .limit(1)
                    )
                ).first()
                if legacy_space_pending:
                    return legacy_space_pending
            return (await session.exec(select(ReviewTag).where(*base_where).limit(1))).first()

    async def _find_space_tag_by_name(self, space_id: int, tag_name: str) -> Tag | ReviewTag | None:
        normalized = (tag_name or "").strip()
        if not normalized:
            return None

        bound_library_tag = await self._find_bound_library_tag_by_name(space_id, normalized)
        if bound_library_tag:
            return bound_library_tag

        tenant_library_tag = await self._find_tenant_library_tag_by_name(normalized)
        if tenant_library_tag:
            return tenant_library_tag

        # Legacy approved tags scoped to the knowledge space.
        existing_tags = await TagDao.get_tags_by_business(
            TagBusinessTypeEnum.KNOWLEDGE_SPACE,
            str(space_id),
            name=normalized,
        )
        for tag in existing_tags:
            if (tag.name or "").strip() == normalized:
                return tag

        pending_in_libraries = await self._find_pending_review_tag_in_bound_libraries(space_id, normalized)
        if pending_in_libraries:
            return pending_in_libraries

        # Legacy pending tags scoped to the knowledge space.
        existing_review_tags = await ReviewTagDao.get_tags_by_business(
            TagBusinessTypeEnum.KNOWLEDGE_SPACE,
            str(space_id),
            name=normalized,
        )
        for review_tag in existing_review_tags:
            if (review_tag.name or "").strip() == normalized and review_tag.review_status == 0:
                return review_tag

        tenant_pending = await self._find_tenant_pending_review_tag_by_name(normalized, space_id=space_id)
        if tenant_pending:
            return tenant_pending

        return None

    async def _build_tag_lookup_resp(
        self,
        space_id: int,
        tag: Tag | ReviewTag | None,
        *,
        library_name_by_id: dict[int, str] | None = None,
        bound_library_ids: set[int] | None = None,
    ) -> dict[str, Any] | None:
        if tag is None:
            return None

        bound_ids = (
            bound_library_ids
            if bound_library_ids is not None
            else set(await KnowledgeSpaceTagLibraryService.resolve_bound_library_ids(space_id))
        )

        business_type = getattr(tag, "business_type", None)
        if hasattr(business_type, "value"):
            business_type = business_type.value
        business_id = getattr(tag, "business_id", None)

        tag_library_id: int | None = None
        if business_type == TagBusinessTypeEnum.TAG_LIBRARY.value and business_id:
            try:
                tag_library_id = int(business_id)
            except (TypeError, ValueError):
                tag_library_id = None

        tag_library_name: str | None = None
        if tag_library_id is not None:
            if library_name_by_id is not None:
                tag_library_name = library_name_by_id.get(tag_library_id)
            else:
                library = await KnowledgeSpaceTagLibraryDao.aget(tag_library_id)
                tag_library_name = library.name if library else None

        is_bound_to_space: bool | None = None
        if tag_library_id is not None:
            is_bound_to_space = tag_library_id in bound_ids
        elif business_type == TagBusinessTypeEnum.KNOWLEDGE_SPACE.value:
            is_bound_to_space = str(business_id) == str(space_id) if business_id else True

        review_status = getattr(tag, "review_status", None)
        if review_status is None:
            review_status = 1

        resource_type = getattr(tag, "resource_type", None)
        if hasattr(resource_type, "value"):
            resource_type = resource_type.value

        return {
            "id": tag.id,
            "name": tag.name,
            "resource_type": resource_type,
            "business_type": business_type,
            "review_status": review_status,
            "tag_library_id": tag_library_id,
            "tag_library_name": tag_library_name,
            "is_bound_to_space": is_bound_to_space,
        }

    async def lookup_space_tag(self, space_id: int, tag_name: str) -> dict[str, Any] | None:
        """Resolve an existing tag by name without creating a new review tag."""
        await self._require_read_permission(space_id)
        tag = await self._find_space_tag_by_name(space_id, tag_name)
        return await self._build_tag_lookup_resp(space_id, tag)

    async def add_space_tag(self, space_id: int, tag_name: str) -> Tag | ReviewTag:
        """新增空间标签：一律写入待审 ReviewTag。"""
        await self._require_permission_id("knowledge_space", space_id, "edit_space")

        normalized = (tag_name or "").strip()
        if not normalized:
            raise ValueError("tag_name is required")

        existing = await self._find_space_tag_by_name(space_id, normalized)
        if existing:
            if getattr(existing, "business_type", None) == TagBusinessTypeEnum.TAG_LIBRARY.value:
                await self._require_review_tag_feature_enabled()
            return existing

        await self._require_review_tag_feature_enabled()
        library_id = TagLibraryTagService._first_library_id_for_space(space_id)
        if library_id is None:
            business_type = TagBusinessTypeEnum.KNOWLEDGE_SPACE
            business_id = str(space_id)
        else:
            business_type = TagBusinessTypeEnum.TAG_LIBRARY
            business_id = str(library_id)

        new_tag = ReviewTag(
            name=normalized,
            user_id=self.login_user.user_id,
            tenant_id=int(self.login_user.tenant_id),
            business_type=business_type,
            business_id=business_id,
            resource_type=TagResourceTypeEnum.MANUAL_TAG,
            is_deleted=False,
            review_status=0,
            create_time=datetime.now(),
            update_time=datetime.now(),
        )
        created = await ReviewTagDao.ainsert_review_tag(new_tag)
        return created

    async def _partition_file_tag_ids_for_update(
        self, tag_ids: list[int], review_tag_ids: list[int]
    ) -> tuple[list[int], list[int]]:
        """Split ids into approved Tag ids and pending ReviewTag ids.

        Tag.id and ReviewTag.id come from independent sequences, so the same
        numeric id can exist in both tables. We therefore trust the client's
        declared bucket whenever the id actually exists in the table for that
        bucket, and only reroute an id when it is missing from its declared
        table but present in the other one.
        """
        normalized_tags = list(dict.fromkeys(tag_ids or []))
        normalized_review = list(dict.fromkeys(review_tag_ids or []))
        if not normalized_tags and not normalized_review:
            return normalized_tags, normalized_review

        all_ids = list(dict.fromkeys(normalized_tags + normalized_review))
        async with get_async_db_session() as session:
            tag_rows = (await session.exec(select(Tag.id).where(Tag.id.in_(all_ids)))).all()
            review_rows = (await session.exec(select(ReviewTag.id).where(ReviewTag.id.in_(all_ids)))).all()
        tag_id_set = {int(row) for row in tag_rows}
        review_id_set = {int(row) for row in review_rows}

        resolved_tags: list[int] = []
        resolved_review: list[int] = []

        for tag_id in normalized_tags:
            # Keep as approved when it is a real Tag; only reroute when it is
            # not a Tag but is a genuine ReviewTag.
            if tag_id in tag_id_set or tag_id not in review_id_set:
                resolved_tags.append(tag_id)
            else:
                resolved_review.append(tag_id)

        for review_id in normalized_review:
            # Keep as pending when it is a real ReviewTag; only reroute when it
            # is not a ReviewTag but is a genuine Tag.
            if review_id in review_id_set or review_id not in tag_id_set:
                resolved_review.append(review_id)
            else:
                resolved_tags.append(review_id)

        return list(dict.fromkeys(resolved_tags)), list(dict.fromkeys(resolved_review))

    async def _promote_review_tags_existing_in_libraries(
        self, tag_ids: list[int], review_tag_ids: list[int]
    ) -> tuple[list[int], list[int]]:
        """Drop review queue entries when the tag name already exists in any tag library."""
        if not review_tag_ids:
            return tag_ids, review_tag_ids

        tenant_id = int(self.login_user.tenant_id)
        async with get_async_db_session() as session:
            review_rows = (await session.exec(select(ReviewTag).where(ReviewTag.id.in_(review_tag_ids)))).all()

        promoted_tag_ids = list(dict.fromkeys(tag_ids or []))
        remaining_review_ids: list[int] = []
        fetched_ids: set[int] = set()
        for review_tag in review_rows:
            fetched_ids.add(int(review_tag.id))
            library_tag = await TagLibraryTagService.find_library_tag_by_name(
                tenant_id=tenant_id,
                tag_name=review_tag.name or "",
            )
            if library_tag and library_tag.id is not None:
                library_tag_id = int(library_tag.id)
                if library_tag_id not in promoted_tag_ids:
                    promoted_tag_ids.append(library_tag_id)
                continue
            remaining_review_ids.append(int(review_tag.id))

        for review_tag_id in review_tag_ids:
            if int(review_tag_id) not in fetched_ids:
                remaining_review_ids.append(int(review_tag_id))

        return promoted_tag_ids, list(dict.fromkeys(remaining_review_ids))

    async def delete_space_tag(self, space_id: int, tag_id: int):
        await self._require_permission_id("knowledge_space", space_id, "edit_space")
        return await TagDao.delete_business_tag(
            tag_id,
            business_id=str(space_id),
            business_type=TagBusinessTypeEnum.KNOWLEDGE_SPACE,
        )

    async def update_file_tags(self, space_id: int, file_id: int, tag_ids: list[int], review_tag_ids: list[int]):
        """2：支持对单文件的标签管理: Overwrite tags for a single file."""
        file_record = await self._get_file_for_action(file_id, space_id=space_id)
        await _require_not_write_frozen(int(getattr(file_record, "tenant_id", None) or DEFAULT_TENANT_ID))
        before_tags = [
            str(item.get("name") or "") for item in (await self._load_file_tags_batch([file_id])).get(file_id, [])
        ]
        resolved = await self._require_file_metadata_edit_permission(file_record)

        resource_id = str(file_id)
        resource_type = ResourceTypeEnum.SPACE_FILE
        normalized_tag_ids, normalized_review_tag_ids = await self._partition_file_tag_ids_for_update(
            tag_ids, review_tag_ids
        )
        normalized_tag_ids, normalized_review_tag_ids = await self._promote_review_tags_existing_in_libraries(
            normalized_tag_ids, normalized_review_tag_ids
        )
        tenant_id = int(self.login_user.tenant_id)
        await TagDao.aupdate_resource_tags(normalized_tag_ids, resource_id, resource_type, self.login_user.user_id)
        if normalized_review_tag_ids:
            await self._require_review_tag_feature_enabled()
        await ReviewTagDao.aupdate_resource_tags(
            normalized_review_tag_ids,
            resource_id,
            resource_type,
            self.login_user.user_id,
            tenant_id=tenant_id,
        )
        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        after_tags = [
            str(item.get("name") or "") for item in (await self._load_file_tags_batch([file_id])).get(file_id, [])
        ]
        await self._notify_favorite_source_changed(
            source_space_id=space_id,
            source_file_id=file_id,
            file_name=file_record.file_name,
            action_code=FAVORITE_SOURCE_TAGS_UPDATED,
            before_value=before_tags,
            after_value=after_tags,
        )
        if resolved is not None:
            await self._mark_document_content_changed(file_record)
        await KnowledgeSpaceContentStat.enqueue_file_stat_async([file_id])

    async def batch_add_file_tags(
        self, space_id: int, file_ids: list[int], tag_ids: list[int], review_tag_ids: list[int]
    ):
        """1：支持对文件批量添加标签: Batch add tags to files."""
        await self._require_read_permission(space_id)
        if not file_ids or (not tag_ids and not review_tag_ids):
            return

        files = await self._get_space_files_or_raise(space_id, file_ids)
        before_tags_by_file = await self._load_file_tags_batch([int(file_record.id) for file_record in files])

        resource_type = ResourceTypeEnum.SPACE_FILE
        tenant_id = int(self.login_user.tenant_id)
        normalized_tag_ids, normalized_review_tag_ids = await self._partition_file_tag_ids_for_update(
            tag_ids, review_tag_ids
        )
        normalized_tag_ids, normalized_review_tag_ids = await self._promote_review_tags_existing_in_libraries(
            normalized_tag_ids, normalized_review_tag_ids
        )
        if normalized_review_tag_ids:
            await self._require_review_tag_feature_enabled()

        resolved_by_file_id = {}
        for file_record in files:
            resolved = await self._require_file_metadata_edit_permission(file_record)
            resolved_by_file_id[int(file_record.id)] = resolved

        for file_record in files:
            if normalized_tag_ids:
                await TagDao.add_tags(normalized_tag_ids, str(file_record.id), resource_type, self.login_user.user_id)
            if normalized_review_tag_ids:
                await ReviewTagDao.add_tags(
                    normalized_review_tag_ids,
                    str(file_record.id),
                    resource_type,
                    self.login_user.user_id,
                    tenant_id=tenant_id,
                )

        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        after_tags_by_file = await self._load_file_tags_batch([int(file_record.id) for file_record in files])
        for notified_file in files:
            notified_file_id = int(notified_file.id)
            await self._notify_favorite_source_changed(
                source_space_id=space_id,
                source_file_id=notified_file_id,
                file_name=notified_file.file_name,
                action_code=FAVORITE_SOURCE_TAGS_UPDATED,
                before_value=[str(item.get("name") or "") for item in before_tags_by_file.get(notified_file_id, [])],
                after_value=[str(item.get("name") or "") for item in after_tags_by_file.get(notified_file_id, [])],
            )
            if resolved_by_file_id[notified_file_id] is not None:
                await self._mark_document_content_changed(notified_file)
        await KnowledgeSpaceContentStat.enqueue_file_stat_async([int(file_record.id) for file_record in files])

    async def batch_overwrite_file_tags(
        self, space_id: int, file_ids: list[int], tag_ids: list[int], review_tag_ids: list[int]
    ):
        """批量编辑标签(覆盖模式): Replace each file's tag set with the given ids.

        Mirrors batch_add_file_tags but calls the *update* (full-replace) DAO
        methods instead of the increment-only ``add_tags`` ones, so each file's
        tag set becomes exactly ``tag_ids``/``review_tag_ids`` — dropping tags
        not in the new set. ``TagDao.aupdate_resource_tags`` /
        ``ReviewTagDao.aupdate_resource_tags`` already delete orphaned review
        tags left with no remaining source file, so no extra cleanup is needed
        here.
        """
        await self._require_read_permission(space_id)
        if not file_ids:
            return

        files = await self._get_space_files_or_raise(space_id, file_ids)
        before_tags_by_file = await self._load_file_tags_batch([int(file_record.id) for file_record in files])

        resource_type = ResourceTypeEnum.SPACE_FILE
        tenant_id = int(self.login_user.tenant_id)
        normalized_tag_ids, normalized_review_tag_ids = await self._partition_file_tag_ids_for_update(
            tag_ids, review_tag_ids
        )
        normalized_tag_ids, normalized_review_tag_ids = await self._promote_review_tags_existing_in_libraries(
            normalized_tag_ids, normalized_review_tag_ids
        )
        if normalized_review_tag_ids:
            await self._require_review_tag_feature_enabled()

        resolved_by_file_id = {}
        for file_record in files:
            resolved = await self._require_file_metadata_edit_permission(file_record)
            resolved_by_file_id[int(file_record.id)] = resolved

        for file_record in files:
            resource_id = str(file_record.id)
            await TagDao.aupdate_resource_tags(normalized_tag_ids, resource_id, resource_type, self.login_user.user_id)
            await ReviewTagDao.aupdate_resource_tags(
                normalized_review_tag_ids,
                resource_id,
                resource_type,
                self.login_user.user_id,
                tenant_id=tenant_id,
            )

        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        after_tags_by_file = await self._load_file_tags_batch([int(file_record.id) for file_record in files])
        for notified_file in files:
            notified_file_id = int(notified_file.id)
            await self._notify_favorite_source_changed(
                source_space_id=space_id,
                source_file_id=notified_file_id,
                file_name=notified_file.file_name,
                action_code=FAVORITE_SOURCE_TAGS_UPDATED,
                before_value=[str(item.get("name") or "") for item in before_tags_by_file.get(notified_file_id, [])],
                after_value=[str(item.get("name") or "") for item in after_tags_by_file.get(notified_file_id, [])],
            )
            if resolved_by_file_id[notified_file_id] is not None:
                await self._mark_document_content_changed(notified_file)
        await KnowledgeSpaceContentStat.enqueue_file_stat_async([int(file_record.id) for file_record in files])

    async def batch_update_file_encoding_fields(
        self,
        space_id: int,
        file_ids: list[int],
        *,
        file_category_code: str | None = None,
        file_subcategory_code: str | None = None,
        business_domain_code: str | None = None,
    ) -> dict[str, list]:
        """批量修改文件分类/业务域: batch-update the encoding segments shared by
        the "modify classification" and "modify business domain" batch actions.

        ``file_encoding`` has no standalone business-domain/category columns —
        category and business domain are the 2nd/3rd segments of the composed
        ``{prefix}-{category}-{domain}-{yyyymm}{seq}`` string. Each file keeps
        its own prefix/year-month/seq segment; only the segment(s) the caller
        passes get replaced, then the whole thing is routed through the
        existing single-file ``update_file_encoding`` so permission checks,
        business-domain whitelist validation, split_rule sync, document-
        distribution metadata sync, favorite notifications and recommendation-
        refresh enqueueing all stay identical to editing one file at a time.

        Files whose current ``file_encoding`` can't be parsed (e.g. not yet
        classified at upload time) are skipped rather than failing the whole
        batch; they come back in ``skipped`` with a reason.
        """
        await self._require_read_permission(space_id)
        result: dict[str, list] = {
            "updated_file_ids": [],
            "skipped": [],
            "similar_candidate_file_ids": [],
        }
        if not file_ids:
            return result
        if file_category_code is None and file_subcategory_code is None and business_domain_code is None:
            return result

        files = await self._get_space_files_or_raise(space_id, file_ids)

        normalized_category = (
            self.normalize_file_category_code(file_category_code) if file_category_code is not None else None
        )
        normalized_domain = (
            self._normalize_shougang_portal_business_domain_code(business_domain_code)
            if business_domain_code is not None
            else None
        )
        if business_domain_code is not None:
            db_knowledge = await KnowledgeDao.aquery_by_id(space_id)
            self._ensure_business_domain_allowed_for_space(db_knowledge, normalized_domain)

        for file_record in files:
            parsed = self._parse_shougang_file_encoding_parts(file_record.file_encoding or "")
            if parsed is None:
                result["skipped"].append(
                    {"file_id": int(file_record.id), "reason": "file_encoding_unparseable_or_missing"}
                )
                continue
            prefix, current_category, current_domain, year_month, seq = parsed
            new_category = normalized_category if file_category_code is not None else current_category
            new_domain = normalized_domain if business_domain_code is not None else current_domain
            new_encoding = self._compose_shougang_file_encoding(prefix, new_category, new_domain, year_month, seq)
            updated_file = await self.update_file_encoding(int(file_record.id), new_encoding, file_subcategory_code)
            result["updated_file_ids"].append(int(file_record.id))
            if getattr(updated_file, "similar_status", None) == 1:
                result["similar_candidate_file_ids"].append(int(file_record.id))

        return result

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
        file_category_code = self.normalize_file_category_code(req_data.get("file_category_code"))
        file_subcategory_code = self.normalize_file_category_code(req_data.get("file_subcategory_code"))
        raw_business_domain_code = req_data.get("business_domain_code")
        business_domain_code = self.normalize_business_domain_code(raw_business_domain_code)
        if raw_business_domain_code and not business_domain_code:
            raise SpaceBusinessDomainCodeInvalidError()
        self._ensure_business_domain_allowed_for_space(space, business_domain_code)
        if file_category_code:
            for retry_file in db_file_retry:
                retry_file["split_rule"] = self.with_file_category_code_in_split_rule(
                    retry_file.get("split_rule"),
                    file_category_code,
                )
        if business_domain_code:
            for retry_file in db_file_retry:
                retry_file["split_rule"] = self.with_business_domain_code_in_split_rule(
                    retry_file.get("split_rule"),
                    business_domain_code,
                )
        if file_subcategory_code:
            for retry_file in db_file_retry:
                retry_file["file_subcategory_code"] = file_subcategory_code

        id2input = {file.get("id"): file for file in db_file_retry}
        file_ids = list(id2input.keys())
        db_files = await KnowledgeFileDao.aget_file_by_ids(file_ids)
        if not db_files:
            return []
        # Violation content cannot recover by re-parsing; exclude it from the processing set.
        db_files = [db_file for db_file in db_files if db_file.status != KnowledgeFileStatus.VIOLATION.value]
        if not db_files:
            return []

        for db_file in db_files:
            if db_file.knowledge_id != space_id:
                raise SpaceFileNotFoundError()
            resolved = await self._require_document_content_manager(db_file)
            if resolved is None:
                await self._require_resource_permission(
                    "can_edit",
                    "knowledge_file",
                    db_file.id,
                )

        tmp, file_level_path = await self.process_retry_files(db_files, id2input, self.login_user)
        await KnowledgeService.apply_manual_upload_tags(
            login_user=self.login_user,
            knowledge=space,
            files=tmp,
            manual_tag_ids=req_data.get("manual_tag_ids"),
            manual_tag_names=req_data.get("manual_tag_names"),
        )
        if tmp:
            await KnowledgeSpaceContentStat.enqueue_file_stat_async([one.id for one in tmp])

        for folder_path in file_level_path:
            await self.update_folder_update_time(folder_path)

        await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        return []

    async def batch_retry_failed_files(self, space_id: int, file_ids: list[int]):
        from bisheng.knowledge.domain.services.knowledge_parse_dispatch_service import (
            KnowledgeParseAttemptKind,
            dispatch_knowledge_parse_task,
        )
        from bisheng.knowledge.domain.services.knowledge_pdf_artifact_service import (
            request_pdf_artifact_generation,
        )

        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space:
            raise SpaceNotFoundError()
        await self._require_read_permission(space_id)
        self._ensure_space_async_task_tenant_consistency(space, "batch_retry_failed_files")

        retry_files = await KnowledgeFileDao.aget_file_by_ids(file_ids)
        all_file_ids = []
        retry_file_map: dict[int, KnowledgeFile] = {}
        all_file_level_path = set()
        # Violation content cannot recover by re-parsing; exclude it from batch retry.
        retryable_status = {
            KnowledgeFileStatus.FAILED.value,
            KnowledgeFileStatus.TIMEOUT.value,
        }
        for file in retry_files:
            if file.knowledge_id != space_id:
                continue
            if file.file_type == FileType.FILE.value and file.status in retryable_status:
                resolved = await self._require_document_content_manager(file)
                if resolved is None:
                    await self._require_resource_permission(
                        "can_edit",
                        "knowledge_file",
                        file.id,
                    )
                all_file_ids.append(file.id)
                retry_file_map[file.id] = file
                all_file_level_path.add(file.file_level_path)
            elif file.file_type == FileType.DIR.value:
                await self._require_resource_permission("can_edit", "folder", file.id)
                all_failed_files = await SpaceFileDao.get_children_by_prefix(
                    knowledge_id=space_id, prefix=file.file_level_path + f"/{file.id}"
                )
                for item in all_failed_files:
                    if item.status in retryable_status and item.file_type == FileType.FILE.value:
                        resolved = await self._require_document_content_manager(item)
                        if resolved is None:
                            await self._require_resource_permission(
                                "can_edit",
                                "knowledge_file",
                                item.id,
                            )
                        all_file_ids.append(item.id)
                        retry_file_map[item.id] = item
                        all_file_level_path.add(file.file_level_path)
        if all_file_ids:
            all_file_ids = list(dict.fromkeys(all_file_ids))
            await KnowledgeFileDao.aupdate_file_status(
                all_file_ids, KnowledgeFileStatus.WAITING, "batch_retry_failed_files"
            )
            for file_id in all_file_ids:
                await request_pdf_artifact_generation(retry_file_map[file_id])
            for file_id in all_file_ids:
                await dispatch_knowledge_parse_task(
                    attempt_kind=KnowledgeParseAttemptKind.RETRY,
                    file_id=file_id,
                    operator_user_id=self.login_user.user_id,
                    operator_is_global_super=bool(getattr(self.login_user, "is_global_super", False)),
                )
            await KnowledgeSpaceContentStat.enqueue_file_stat_async(all_file_ids)
            await KnowledgeDao.async_update_knowledge_update_time_by_id(space_id)
        for one in all_file_level_path:
            if one:
                await self.update_folder_update_time(one)
        return True

    # ──────────────────────────── Batch Ops ───────────────────────────────────

    @staticmethod
    def _folder_descendant_prefix(folder_path: str, folder_id: int) -> str:
        return f"{folder_path}/{folder_id}" if folder_path else f"/{folder_id}"

    @staticmethod
    def _is_path_under_folder_prefix(file_level_path: str, prefix: str) -> bool:
        normalized_path = file_level_path or ""
        return normalized_path == prefix or normalized_path.startswith(f"{prefix}/")

    async def _resolve_top_level_move_folders(
        self,
        space_id: int,
        folder_ids: list[int],
    ) -> tuple[list[int], dict[int, KnowledgeFile]]:
        folder_records: dict[int, KnowledgeFile] = {}
        for folder_id in folder_ids:
            folder = await KnowledgeFileDao.query_by_id(folder_id)
            folder_records[folder_id] = self._ensure_space_folder(folder, space_id)

        top_level_folder_ids: list[int] = []
        for folder_id, folder in folder_records.items():
            ancestor_ids = [int(part) for part in (folder.file_level_path or "").split("/") if part]
            if any(ancestor_id in folder_records for ancestor_id in ancestor_ids):
                continue
            top_level_folder_ids.append(folder_id)
        return top_level_folder_ids, folder_records

    async def batch_move(
        self,
        space_id: int,
        file_ids: list[int],
        folder_ids: list[int],
        target_folder_id: int | None,
    ) -> None:
        unique_folder_ids = self._dedupe_ids(folder_ids or [])
        unique_file_ids = self._dedupe_ids(file_ids or [])
        if not unique_folder_ids and not unique_file_ids:
            return

        top_level_folder_ids, folder_records = await self._resolve_top_level_move_folders(
            space_id,
            unique_folder_ids,
        )
        folder_prefixes = [
            self._folder_descendant_prefix(folder_records[folder_id].file_level_path or "", folder_id)
            for folder_id in top_level_folder_ids
        ]

        move_file_ids: list[int] = []
        for file_id in unique_file_ids:
            file_record = await KnowledgeFileDao.query_by_id(file_id)
            file_record = self._ensure_space_file(file_record, space_id)
            file_path = file_record.file_level_path or ""
            if any(self._is_path_under_folder_prefix(file_path, prefix) for prefix in folder_prefixes):
                continue
            move_file_ids.append(file_id)

        for folder_id in top_level_folder_ids:
            await self.move_folder(space_id, folder_id, target_folder_id)

        for file_id in move_file_ids:
            await self.move_file_folder(space_id, file_id, target_folder_id)

    async def batch_delete(self, knowledge_id: int, file_ids: list[int], folder_ids: list[int]):
        knowledge = await KnowledgeDao.aquery_by_id(knowledge_id)
        if not knowledge:
            raise SpaceNotFoundError()
        await _require_not_write_frozen(int(getattr(knowledge, "tenant_id", None) or DEFAULT_TENANT_ID))

        await self._require_read_permission(knowledge_id)
        self._ensure_space_async_task_tenant_consistency(knowledge, "batch_delete")

        from bisheng.knowledge.domain.services.knowledge_recycle_service import KnowledgeRecycleService

        recycle = KnowledgeRecycleService(self.login_user)

        unique_file_ids = self._dedupe_ids(file_ids)
        unique_folder_ids = self._dedupe_ids(folder_ids)
        distribution_files: list[KnowledgeFile] = []
        ordinary_files: list[KnowledgeFile] = []
        for file_id in unique_file_ids:
            file_record = await self._get_file_for_action(
                file_id,
                space_id=knowledge_id,
            )
            await self._require_permission_id(
                "knowledge_file",
                file_id,
                "delete_file",
                space_id=knowledge_id,
            )
            if await self._preflight_distribution_file_delete(file_record):
                distribution_files.append(file_record)
            else:
                ordinary_files.append(file_record)

        # Finish every permission and distribution policy check before the first
        # folder or file lifecycle mutation.
        for folder_id in unique_folder_ids:
            await self._preflight_folder_delete(
                space_id=knowledge_id,
                folder_id=folder_id,
            )

        folder_records: list[KnowledgeFile] = []
        descendant_folder_ids: list[int] = []
        descendant_file_ids: list[int] = []
        descendant_files: list[KnowledgeFile] = []
        distribution_folder_prefixes: list[str] = []
        for folder_id in unique_folder_ids:
            folder = await self._get_folder_for_action(knowledge_id, folder_id)
            folder_records.append(folder)
            prefix = f"{folder.file_level_path}/{folder.id}"
            children = await SpaceFileDao.get_children_by_prefix(
                knowledge_id,
                prefix,
            )
            # Distribution entries nested inside a deleted folder must not reach
            # the recycle bin — see _split_distribution_entries. They go to the
            # async sweep instead, which applies the same rule a single-file
            # delete would.
            nested_distribution, nested_ordinary = self._split_distribution_entries(children)
            if nested_distribution:
                distribution_folder_prefixes.append(prefix)
            descendant_folder_ids.extend(
                int(child.id) for child in nested_ordinary if child.file_type == FileType.DIR.value
            )
            descendant_file_ids.extend(
                int(child.id) for child in nested_ordinary if child.file_type != FileType.DIR.value
            )
            descendant_files.extend(child for child in nested_ordinary if child.file_type != FileType.DIR.value)

        direct_file_ids = [int(file.id) for file in ordinary_files]
        planned_file_ids = self._dedupe_ids([*direct_file_ids, *descendant_file_ids])
        delete_plan = await self._plan_cascade_version_links_on_delete(planned_file_ids)
        snapshot_file_ids = self._dedupe_ids(
            [
                *delete_plan.expanded_file_ids,
                *(int(file.id) for file in distribution_files),
            ]
        )
        favorite_delete_events = await self._prepare_favorite_delete_events(
            snapshot_file_ids,
            source_files=[
                *ordinary_files,
                *descendant_files,
                *distribution_files,
            ],
        )

        await self._apply_cascade_version_delete_plan(delete_plan)
        distribution_files.sort(key=lambda item: item.entry_type == KnowledgeFileEntryType.MANAGER.value)
        for file_record in distribution_files:
            await self._handle_distribution_file_delete(file_record)

        all_folder_ids = self._dedupe_ids([*unique_folder_ids, *descendant_folder_ids])
        if delete_plan.expanded_file_ids or all_folder_ids:
            await recycle.soft_delete_file_ids(
                space_id=int(knowledge_id),
                root_id=int(unique_folder_ids[0] if unique_folder_ids else direct_file_ids[0]),
                file_ids=delete_plan.expanded_file_ids,
                folder_ids=all_folder_ids,
                list_entry_ids=[*unique_folder_ids, *direct_file_ids],
            )
            await self._cleanup_review_tags_for_deleted_files(delete_plan.expanded_file_ids)
            self._enqueue_recommendation_deleted_files(delete_plan.expanded_file_ids)

        # Prune channel ➜ knowledge-folder sync bindings for the top-level
        # folders deleted in this batch so the Celery sync worker stops
        # referencing a tombstone. Per-folder cascades are pruned by
        # delete_folder() above.
        if unique_folder_ids:
            from bisheng.channel.domain.models.channel_knowledge_sync import (
                ChannelKnowledgeSyncDao,
            )

            try:
                await ChannelKnowledgeSyncDao.adelete_by_folder_ids(unique_folder_ids)
            except Exception as e:
                _logger.warning(
                    "Failed to cleanup channel knowledge sync bindings for folders %s: %s",
                    unique_folder_ids,
                    e,
                )

        for prefix in distribution_folder_prefixes:
            await self._enqueue_container_distribution_cleanup(
                tenant_id=int(getattr(knowledge, "tenant_id", None) or DEFAULT_TENANT_ID),
                space_id=int(knowledge_id),
                folder_prefix=prefix,
            )

        if unique_file_ids or unique_folder_ids:
            await KnowledgeDao.async_update_knowledge_update_time_by_id(knowledge.id)
        for folder in folder_records:
            await self.update_folder_update_time(folder.file_level_path)
            await self._notify_folder_deleted(
                folder_name=str(folder.file_name or folder.id),
                space_id=knowledge_id,
            )
        enqueue_favorite_change_events(favorite_delete_events)

    async def batch_download(self, space_id: int, file_ids: list[int], folder_ids: list[int]) -> str:
        """Folder and multi-file ZIP download is disabled product-wide.

        Kept as an endpoint stub so existing clients receive a clear business error
        instead of a silent UI-only hide.
        """
        raise FolderOrBatchDownloadNotAllowedError()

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
            if existing.status == MembershipStatusEnum.PENDING and target_status == MembershipStatusEnum.PENDING:
                return {
                    "status": "pending",
                    "space_id": space_id,
                }

        if not existing or existing.status == MembershipStatusEnum.REJECTED:
            count = await SpaceChannelMemberDao.async_count_user_space_subscriptions(self.login_user.user_id)
            if count >= _MAX_SUBSCRIBE_PER_USER:
                raise SpaceSubscribeLimitError()

        previous_status = existing.status if existing else None
        if existing:
            existing.status = target_status
            existing = await SpaceChannelMemberDao.update(existing)
            member = existing
        else:
            member = SpaceChannelMember(
                business_id=str(space_id),
                business_type=BusinessTypeEnum.SPACE,
                user_id=self.login_user.user_id,
                user_role=UserRoleEnum.MEMBER,
                status=target_status,
            )
            await SpaceChannelMemberDao.async_insert_member(member)

        if space.auth_type == AuthTypeEnum.APPROVAL:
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
            if gate_result.decision == "pass":
                member.status = MembershipStatusEnum.ACTIVE
                if existing:
                    member = await SpaceChannelMemberDao.update(member)
                else:
                    member = await SpaceChannelMemberDao.update(member)
                await self.__class__.sync_direct_space_user_permissions(
                    space_id,
                    member.user_id,
                    member.user_role,
                    is_active=True,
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
        elif previous_status != MembershipStatusEnum.PENDING:
            await self._send_subscription_notification(space)

        if member.status == MembershipStatusEnum.ACTIVE:
            await self.__class__.sync_direct_space_user_permissions(
                space_id,
                member.user_id,
                member.user_role,
                is_active=True,
            )

        return {
            "status": "subscribed" if member.status == MembershipStatusEnum.ACTIVE else "pending",
            "space_id": space_id,
        }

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
        )

    async def unsubscribe_space(self, space_id: int) -> bool:
        space = await KnowledgeDao.aquery_by_id(space_id)
        if not space or space.type != KnowledgeTypeEnum.SPACE.value:
            raise SpaceNotFoundError()

        current_membership = await SpaceChannelMemberDao.async_find_member(space_id, self.login_user.user_id)
        if not await self._can_unsubscribe_space(space, current_membership):
            raise SpacePermissionDeniedError()

        await self._revoke_direct_space_user_permissions(space_id, self.login_user.user_id)
        deleted = await SpaceChannelMemberDao.delete_space_member(space_id, self.login_user.user_id)
        return deleted
