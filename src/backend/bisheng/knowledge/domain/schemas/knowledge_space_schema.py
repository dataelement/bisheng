from datetime import date
from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_serializer,
    model_validator,
)

from bisheng.common.models.space_channel_member import UserRoleEnum
from bisheng.common.schemas.api import PageInfiniteCursorData
from bisheng.knowledge.domain import knowledge_fulltext_constants
from bisheng.knowledge.domain.constants import normalize_business_domain_code, normalize_file_category_code
from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum, KnowledgeBase
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileRead
from bisheng.knowledge.domain.models.knowledge_space_scope import (
    KnowledgeSpaceLevelEnum,
    KnowledgeSpaceOwnerTypeEnum,
)
from bisheng.knowledge.domain.schemas.knowledge_document_distribution_schema import (
    KnowledgeDocumentEntryCapabilities,
)
from bisheng.knowledge.domain.schemas.knowledge_fulltext_search_schema import (
    KnowledgeFulltextCondition,
)
from bisheng.knowledge.domain.schemas.portal_hot_search_schema import PortalHotSearchItem


class SpaceSubscriptionStatusEnum(str, Enum):
    SUBSCRIBED = "subscribed"
    PENDING = "pending"
    REJECTED = "rejected"
    NOT_SUBSCRIBED = "not_subscribed"


class KnowledgeSpaceCreateReq(BaseModel):
    name: str = Field(..., max_length=200, description="Knowledge Space Name")
    description: str | None = Field(None, description="Knowledge Space Description")
    icon: str | None = Field(None, description="Icon Object Name")
    auth_type: AuthTypeEnum = Field(AuthTypeEnum.PUBLIC, description="Authentication Type")
    is_released: bool = Field(default=False, description="Knowledge Space Status")
    space_level: KnowledgeSpaceLevelEnum = Field(
        default=KnowledgeSpaceLevelEnum.PERSONAL,
        description="Knowledge space level: public/department/team/personal",
    )
    department_id: int | None = Field(None, description="Department id for department spaces")
    user_group_id: int | None = Field(None, description="User group id for team spaces")
    is_clinic: bool = Field(
        default=False,
        description=(
            "When true, a department-bound space is created as a team-level space "
            "(displayed under team/clinic spaces) and a department_knowledge_space "
            "binding is written. Only used when creating from the clinic context."
        ),
    )
    auto_tag_enabled: bool = Field(default=False, description="Whether uploaded files participate in auto tagging")
    auto_tag_library_id: int | None = Field(
        default=None, description="Bound knowledge-space tag library ID (legacy single binding)"
    )
    auto_tag_library_ids: list[int] | None = Field(
        default=None,
        description="Bound knowledge-space tag library IDs (supports multiple libraries)",
    )
    auto_tag_custom_tags: list[str] | None = Field(
        default=None,
        description=(
            "Custom auto-tag list for this space; mutually exclusive with "
            "auto_tag_library_id. When provided, a private tag library is "
            "upserted server-side."
        ),
    )


class KnowledgeSpaceInfoResp(KnowledgeBase):
    id: int = Field(..., description="Knowledge Space ID")
    business_domain_codes: list[str] = Field(
        default_factory=list,
        description="Portal business-domain codes bound to this knowledge space",
    )
    is_pinned: bool = Field(default=False, description="Knowledge Space pinned by current user or not")
    user_name: str = Field(default="", description="Knowledge Space creator name")
    avatar: str | None = Field(default=None, description="Knowledge Space creator avatar")
    follower_num: int = Field(1, description="Follower Number")
    file_num: int = Field(1, description="Total File Number")
    is_followed: bool = Field(default=False, description="Knowledge Space followed by current user or not")
    is_pending: bool = Field(default=False, description="Knowledge Space pending or not")
    subscription_status: SpaceSubscriptionStatusEnum = Field(
        default=SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED,
        description="Current user subscription status",
    )
    can_unsubscribe: bool = Field(default=False, description="Whether current user can unsubscribe from this space")
    can_reorder: bool = Field(
        default=False,
        description="Whether the current user can drag this knowledge space in its sidebar group",
    )
    user_role: UserRoleEnum | None = Field(default=None, description="Knowledge Space user role")
    space_kind: Literal["normal", "department"] = Field(default="normal", description="Knowledge space kind")
    is_clinic: bool = Field(
        default=False,
        description="True when the space is a clinic space (team-level space bound to a department)",
    )
    department_id: int | None = Field(default=None, description="Bound department id for department spaces")
    department_name: str | None = Field(default=None, description="Bound department name for department spaces")
    department_short_name: str | None = Field(default=None, description="Bound department short name")
    department_display_name: str | None = Field(default=None, description="Bound department portal display name")
    approval_enabled: bool | None = Field(default=None, description="Whether department-space uploads require approval")
    sensitive_check_enabled: bool | None = Field(
        default=None,
        description="Whether department-space uploads require content safety check",
    )
    space_level: KnowledgeSpaceLevelEnum = Field(
        default=KnowledgeSpaceLevelEnum.PERSONAL,
        description="Knowledge space level",
    )
    owner_type: KnowledgeSpaceOwnerTypeEnum | None = Field(default=None, description="Scope owner type")
    owner_id: int | None = Field(default=None, description="Scope owner id")
    owner_name: str | None = Field(default=None, description="Scope owner display name")
    owner_display_name: str | None = Field(default=None, description="Scope owner portal display name")
    portal_discovery_enabled: bool | None = Field(
        default=None,
        description="Whether this configurable space participates in portal discovery",
    )
    auto_tag_library_ids: list[int] | None = Field(
        default=None,
        description="Bound knowledge-space tag library IDs (supports multiple libraries)",
    )
    auto_tag_mode: Literal["library", "custom"] = Field(
        default="library",
        description="Discriminator: 'library' for an admin-managed tag library, 'custom' for a private library backed by user-entered tags.",
    )
    auto_tag_custom_tags: list[str] | None = Field(
        default=None,
        description="Populated only when auto_tag_mode == 'custom'; mirrors the private library's tag list.",
    )

    @field_validator("business_domain_codes", mode="before")
    @classmethod
    def normalize_business_domain_codes(cls, value: Any):
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).strip().upper() for item in value if str(item).strip()]
        return value


class ShougangPortalSpaceInfoReq(BaseModel):
    space_ids: list[int] = Field(..., min_length=1, max_length=200, description="Knowledge Space IDs")


class ShougangPortalSpaceInfoError(BaseModel):
    code: int = Field(..., description="Error code")
    message: str = Field(..., description="Error message")


class ShougangPortalSpaceInfoItemResp(BaseModel):
    id: int = Field(..., description="Knowledge Space ID")
    data: dict = Field(default_factory=dict, description="Knowledge Space info; empty when failed")
    error: ShougangPortalSpaceInfoError | None = Field(default=None, description="Error info when failed")


class ShougangPortalSpaceInfoResp(BaseModel):
    spaces: list[ShougangPortalSpaceInfoItemResp] = Field(
        default_factory=list,
        description="Knowledge Space info items",
    )


class KnowledgeSpaceCreateOptionDepartment(BaseModel):
    id: int
    name: str
    short_name: str | None = None
    display_name: str
    path_name: str | None = None
    display_path_name: str | None = None


class KnowledgeSpaceCreateOptionUserGroup(BaseModel):
    id: int
    group_name: str


class KnowledgeSpaceCreateOptionsResp(BaseModel):
    can_create_public: bool = False
    can_create_department: bool = False
    can_create_team: bool = False
    can_create_personal: bool = True
    departments: list[KnowledgeSpaceCreateOptionDepartment] = Field(default_factory=list)
    user_groups: list[KnowledgeSpaceCreateOptionUserGroup] = Field(default_factory=list)
    default_space_level: KnowledgeSpaceLevelEnum = KnowledgeSpaceLevelEnum.PERSONAL


class KnowledgeSpaceCreateOptionDepartmentsResp(BaseModel):
    data: list[dict] = Field(default_factory=list)
    total: int = 0


class KnowledgeSpaceCreateOptionUserGroupsResp(BaseModel):
    data: list[KnowledgeSpaceCreateOptionUserGroup] = Field(default_factory=list)
    total: int = 0


class GroupedKnowledgeSpacesResp(BaseModel):
    public_spaces: list[KnowledgeSpaceInfoResp] = Field(default_factory=list)
    department_spaces: list[KnowledgeSpaceInfoResp] = Field(default_factory=list)
    team_spaces: list[KnowledgeSpaceInfoResp] = Field(default_factory=list)
    personal_spaces: list[KnowledgeSpaceInfoResp] = Field(default_factory=list)


class ShougangPortalSpaceLevelItem(BaseModel):
    value: KnowledgeSpaceLevelEnum
    label: str


class ShougangPortalSpaceLevelsResp(BaseModel):
    levels: list[ShougangPortalSpaceLevelItem] = Field(default_factory=list)


class ShougangPortalPersonalSpaceItemResp(BaseModel):
    id: int = Field(..., description="Knowledge Space ID")
    name: str = Field(..., description="Knowledge Space name")
    description: str = Field(default="", description="Knowledge Space description")
    file_count: int = Field(default=0, description="Successful file count")
    updated_at: str = Field(default="", description="Last update time")
    is_favorite: bool = Field(default=False, description="是否为『我的收藏』固定库")


class ShougangPortalPersonalSpacesResp(BaseModel):
    data: list[ShougangPortalPersonalSpaceItemResp] = Field(default_factory=list)
    total: int = 0


class ShougangPortalFavoriteCreateReq(BaseModel):
    source_space_id: int = Field(..., gt=0)
    source_file_id: int = Field(..., gt=0)


class ShougangPortalFavoriteCreateResp(BaseModel):
    favorite_file_id: int
    space_id: int
    source_space_id: int
    source_file_id: int
    title: str = ""


class ShougangPortalFavoriteRemoveReq(BaseModel):
    source_space_id: int = Field(..., gt=0)
    source_file_id: int = Field(..., gt=0)


class ShougangPortalFavoriteRemoveResp(BaseModel):
    removed: bool = False


class ShougangPortalFavoriteStatusItem(BaseModel):
    space_id: int = Field(..., gt=0)
    file_id: int = Field(..., gt=0)


class ShougangPortalFavoriteStatusReq(BaseModel):
    items: list[ShougangPortalFavoriteStatusItem] = Field(default_factory=list)


class ShougangPortalFavoriteStatusResultItem(BaseModel):
    space_id: int
    file_id: int
    favorited: bool = False


class ShougangPortalFavoriteStatusResp(BaseModel):
    data: list[ShougangPortalFavoriteStatusResultItem] = Field(default_factory=list)


class ShougangPortalFavoriteFileItem(BaseModel):
    favorite_file_id: int
    source_space_id: int
    source_file_id: int
    title: str = ""
    file_name: str = ""
    status: Literal["valid", "invalid"] = "valid"
    invalid_reason: Literal["source_deleted"] | None = None
    updated_at: str = ""


class ShougangPortalFavoriteFilesResp(BaseModel):
    data: list[ShougangPortalFavoriteFileItem] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


class ShougangPortalFavoriteSpaceResp(BaseModel):
    space_id: int
    name: str = "我的收藏"


class ShougangPortalShareType(str, Enum):
    LINK = "link"
    INVITE_CODE = "invite_code"


class ShougangPortalShareVisibility(str, Enum):
    DEPARTMENT = "department"
    PUBLIC = "public"


class ShougangPortalSharePermissions(BaseModel):
    view: bool = Field(default=True)
    download: bool = Field(default=False)
    upload: bool = Field(default=False)


class ShougangPortalShareLinkCreateReq(BaseModel):
    space_id: int = Field(..., gt=0, description="Source knowledge space ID")
    file_id: int = Field(..., gt=0, description="Source file ID")
    share_type: ShougangPortalShareType = Field(default=ShougangPortalShareType.LINK)
    visibility: ShougangPortalShareVisibility = Field(default=ShougangPortalShareVisibility.DEPARTMENT)
    allow_download: bool = Field(default=False)
    password: str = Field(default="", max_length=128)
    expire_seconds: int = Field(default=0, ge=0, le=31_536_000)


class ShougangPortalShareLinkCreateResp(BaseModel):
    share_token: str
    link: str
    invite_code: str = ""
    expire_seconds: int = 0


class ShougangPortalShareLinkMetaResp(BaseModel):
    share_token: str
    file_name: str = ""
    share_type: ShougangPortalShareType = ShougangPortalShareType.LINK
    visibility: ShougangPortalShareVisibility = ShougangPortalShareVisibility.DEPARTMENT
    permissions: ShougangPortalSharePermissions = Field(default_factory=ShougangPortalSharePermissions)
    requires_password: bool = False
    requires_invite_code: bool = False
    expired: bool = False


class ShougangPortalShareLinkVerifyReq(BaseModel):
    password: str = Field(default="", max_length=128)
    invite_code: str = Field(default="", max_length=32)
    issue_download_grant: bool = Field(default=False, description="Issue an internal user-bound download grant")


class ShougangPortalShareLinkAccessResp(BaseModel):
    share_token: str
    space_id: int
    file_id: int
    entry_file_id: int | None = None
    canonical_document_id: int | None = None
    canonical_version_id: int | None = None
    desired_content_generation: int = 0
    applied_content_generation: int = 0
    desired_entry_generation: int = 0
    applied_entry_generation: int = 0
    allow_download: bool = False
    download_grant: str = Field(default="", description="Internal opaque download grant")
    download_grant_expires_at: int | None = Field(default=None, description="Internal grant expiry as Unix timestamp")


class ShougangPortalTagSearchReq(BaseModel):
    discovery_scope: Literal[
        "legacy",
        "public",
        "public_and_department",
        "portal_public",
        "portal_configured",
        "portal_enabled",
    ] = "legacy"
    space_ids: list[int] = Field(default_factory=list, max_length=200, description="Candidate knowledge space IDs")
    space_level: KnowledgeSpaceLevelEnum | None = Field(default=None, description="Knowledge space level filter")
    business_domain_code: str | None = Field(
        default=None, max_length=16, description="Business domain code from file_encoding segment 3"
    )

    @field_validator("business_domain_code", mode="before")
    @classmethod
    def normalize_business_domain_code_field(cls, value: Any):
        if value in (None, ""):
            return None
        normalized = normalize_business_domain_code(value)
        if not normalized:
            raise ValueError("business_domain_code is invalid")
        return normalized


class ShougangPortalTagSearchResp(BaseModel):
    tags: list[str] = Field(default_factory=list)


class ShougangPortalDomainFileCountItem(BaseModel):
    code: str = Field(..., max_length=16, description="Business-domain code")
    space_ids: list[int] = Field(
        default_factory=list, max_length=200, description="Visible candidate knowledge space IDs"
    )

    @field_validator("code", mode="before")
    @classmethod
    def normalize_code(cls, value: Any):
        normalized = normalize_business_domain_code(value)
        if not normalized:
            raise ValueError("business domain code is invalid")
        return normalized


class ShougangPortalDomainFileCountReq(BaseModel):
    domains: list[ShougangPortalDomainFileCountItem] = Field(default_factory=list, max_length=200)
    discovery_scope: Literal[
        "legacy",
        "public",
        "public_and_department",
        "portal_public",
        "portal_configured",
        "portal_enabled",
    ] = "legacy"


class ShougangPortalDomainFileCountResp(BaseModel):
    counts: dict[str, int] = Field(default_factory=dict)


class ShougangPortalCategoryFileCountItem(BaseModel):
    code: str = Field(..., max_length=16, description="Primary document-type / file-category code")
    space_ids: list[int] = Field(
        default_factory=list, max_length=200, description="Visible candidate knowledge space IDs"
    )

    @field_validator("code", mode="before")
    @classmethod
    def normalize_code(cls, value: Any):
        normalized = normalize_file_category_code(value)
        if not normalized:
            raise ValueError("file category code is invalid")
        return normalized


class ShougangPortalCategoryFileCountReq(BaseModel):
    categories: list[ShougangPortalCategoryFileCountItem] = Field(default_factory=list, max_length=200)
    discovery_scope: Literal[
        "legacy",
        "public",
        "public_and_department",
        "portal_public",
        "portal_configured",
        "portal_enabled",
    ] = "legacy"


class ShougangPortalCategoryFileCountResp(BaseModel):
    counts: dict[str, int] = Field(default_factory=dict)


class ShougangPortalSpaceBusinessDomainCodesItem(BaseModel):
    space_id: int = Field(..., gt=0)
    business_domain_codes: list[str] = Field(default_factory=list, max_length=200)


class ShougangPortalSpaceBusinessDomainCodesSyncReq(BaseModel):
    bindings: list[ShougangPortalSpaceBusinessDomainCodesItem] = Field(default_factory=list, max_length=500)


class ShougangPortalSpaceBusinessDomainCodesSyncResp(BaseModel):
    updated: int = 0


class ShougangPortalDomainBindableSpaceResp(BaseModel):
    id: int
    name: str
    description: str = ""
    space_level: KnowledgeSpaceLevelEnum
    business_domain_codes: list[str] = Field(default_factory=list)
    file_num: int = 0

    @field_validator("business_domain_codes", mode="before")
    @classmethod
    def normalize_business_domain_codes(cls, value: Any):
        if value is None:
            return []
        if isinstance(value, list):
            return [str(item).strip().upper() for item in value if str(item).strip()]
        return value


class ShougangPortalDomainBindableSpacesResp(BaseModel):
    spaces: list[ShougangPortalDomainBindableSpaceResp] = Field(default_factory=list)


class ShougangPortalFileBrowseReq(BaseModel):
    filter_tag: str | None = Field(default=None, description="Additional tag intersected before deduplication")
    discovery_scope: Literal[
        "legacy",
        "public",
        "public_and_department",
        "portal_public",
        "portal_configured",
        "portal_enabled",
    ] = Field(
        default="legacy",
        description="Server-derived portal discovery scope",
    )
    tag: str | None = Field(default=None, description="Space tag name")
    space_ids: list[int] = Field(default_factory=list, description="Candidate knowledge space IDs")
    space_level: KnowledgeSpaceLevelEnum | None = Field(default=None, description="Knowledge space level filter")
    file_ext: str | None = Field(default=None, description="File extension filter")
    document_type: str | None = Field(default=None, description="Document type code from file_encoding segment 2")
    file_subcategory_code: str | None = Field(
        default=None, max_length=16, description="Second-level file category code for portal filtering"
    )
    business_domain_code: str | None = Field(
        default=None, max_length=16, description="Business domain code from file_encoding segment 3"
    )
    recommendation: str | None = Field(default=None, max_length=64, description="Recommendation mode")
    response_scene: Literal["list", "home"] = "list"
    public_only: bool = Field(
        default=False,
        description="Restrict browsing to server-resolved public knowledge spaces",
    )
    sort: str = Field(default="updated_at_desc", description="Sort mode: updated_at / updated_at_desc / updated_at_asc")
    cursor: str | None = Field(default=None, description="Cursor returned by the previous request")
    limit: int = Field(default=20, ge=1, le=100)

    @field_validator("business_domain_code", mode="before")
    @classmethod
    def normalize_business_domain_code_field(cls, value: Any):
        if value in (None, ""):
            return None
        normalized = normalize_business_domain_code(value)
        if not normalized:
            raise ValueError("business_domain_code is invalid")
        return normalized

    @field_validator("file_subcategory_code", mode="before")
    @classmethod
    def normalize_file_subcategory_code_field(cls, value: Any):
        if value is None:
            return None
        normalized = str(value).strip().upper()
        return normalized or None


class ShougangPortalFileSearchReq(ShougangPortalFileBrowseReq):
    retrieval_profile: Literal["legacy", "portal_global_shared"] = "legacy"
    q: str | None = Field(default=None, description="Search keyword")
    sort: str = Field(
        default="relevance", description="Sort mode: relevance / updated_at / updated_at_desc / updated_at_asc"
    )
    rerank_model_id: str | None = Field(
        default=None, description="Optional rerank model ID for this portal search request"
    )

    @model_validator(mode="after")
    def validate_retrieval_profile(self):
        if self.retrieval_profile == "portal_global_shared" and (
            not (self.q or "").strip()
            or self.recommendation
            or self.discovery_scope not in {"portal_public", "portal_configured", "portal_enabled"}
        ):
            raise ValueError("shared global search requires a portal keyword scope without recommendation")
        return self


class ShougangPortalAdvancedFileSearchReq(ShougangPortalFileBrowseReq):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    conditions: list[KnowledgeFulltextCondition] | None = Field(
        default=None,
        max_length=knowledge_fulltext_constants.KNOWLEDGE_FULLTEXT_SEARCH_MAX_CONDITIONS,
    )
    all_keywords: str | None = Field(default=None, max_length=200)
    exact_phrase: str | None = Field(default=None, max_length=200)
    any_keywords: str | None = Field(default=None, max_length=200)
    exclude_keywords: str | None = Field(default=None, max_length=200)
    search_field: Literal["all", "file_name", "summary", "tags", "content"] = "all"
    original_uploader_id: int | None = Field(default=None, gt=0)
    original_knowledge_id: int | None = Field(default=None, gt=0)
    preview_count_min: int | None = Field(default=None, ge=0)
    preview_count_max: int | None = Field(default=None, ge=0)
    download_count_min: int | None = Field(default=None, ge=0)
    download_count_max: int | None = Field(default=None, ge=0)
    updated_from: date | None = None
    updated_to: date | None = None
    sort: Literal[
        "relevance",
        "updated_at",
        "updated_at_desc",
        "updated_at_asc",
        "preview_count_desc",
        "preview_count_asc",
        "download_count_desc",
        "download_count_asc",
    ] = Field(
        default="relevance",
        description="Advanced fulltext sort mode",
    )

    @model_validator(mode="after")
    def validate_advanced_ranges(self):
        if any(space_id <= 0 for space_id in self.space_ids):
            raise ValueError("space_ids must contain positive integers")
        if self.updated_from is not None and self.updated_to is not None and self.updated_from > self.updated_to:
            raise ValueError("updated_from must not be later than updated_to")
        for name, lower, upper in (
            ("preview_count", self.preview_count_min, self.preview_count_max),
            ("download_count", self.download_count_min, self.download_count_max),
        ):
            if lower is not None and upper is not None and lower > upper:
                raise ValueError(f"{name}_min must not be greater than {name}_max")
        if self.conditions is not None:
            legacy_fields = {
                "space_level",
                "business_domain_code",
                "document_type",
                "file_subcategory_code",
                "file_ext",
                "tag",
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
            if self.model_fields_set.intersection(legacy_fields):
                raise ValueError("conditions and legacy advanced-search fields are mutually exclusive")
            if self.conditions:
                self.conditions[0].relation = None
                for condition in self.conditions[1:]:
                    if condition.relation is None:
                        raise ValueError("conditions after the first require relation")
        return self


class ShougangPortalFileCountReq(ShougangPortalAdvancedFileSearchReq):
    """Independent exact-count request for portal file-list variants."""

    query_type: Literal["browse", "keyword", "advanced", "recommendation"] = "browse"
    retrieval_profile: Literal["legacy", "portal_global_shared"] = "legacy"
    q: str | None = Field(default=None, max_length=500)
    filter_tag: str | None = Field(default=None, description="Optional second tag intersection filter")

    @model_validator(mode="after")
    def validate_count_mode(self):
        self.cursor = None
        if self.retrieval_profile == "portal_global_shared" and (
            self.query_type != "keyword"
            or self.recommendation
            or self.discovery_scope not in {"portal_public", "portal_configured", "portal_enabled"}
        ):
            raise ValueError("shared global count requires a portal keyword scope without recommendation")
        if self.query_type == "keyword" and not (self.q or "").strip():
            raise ValueError("keyword count requires q")
        if self.query_type == "recommendation" and not (self.recommendation or "").strip():
            raise ValueError("recommendation count requires recommendation")
        return self


class ShougangPortalFileCountResp(BaseModel):
    total: int = Field(default=0, ge=0)
    discovery_snapshot: str = ""


class ShougangPortalAdvancedUploaderSearchReq(BaseModel):
    discovery_scope: Literal[
        "legacy",
        "public",
        "public_and_department",
        "portal_public",
        "portal_configured",
        "portal_enabled",
    ] = "legacy"
    space_ids: list[int] = Field(default_factory=list)
    space_level: KnowledgeSpaceLevelEnum | None = None
    public_only: bool = False
    q: str = Field(min_length=1, max_length=64)
    limit: int = Field(default=20, ge=1, le=20)

    @field_validator("q")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("q must not be empty")
        return normalized

    @field_validator("space_ids")
    @classmethod
    def validate_space_ids(cls, values: list[int]) -> list[int]:
        if any(value <= 0 for value in values):
            raise ValueError("space_ids must contain positive integers")
        return list(dict.fromkeys(values))


class ShougangPortalAdvancedUploaderItemResp(BaseModel):
    user_id: int
    user_name: str


class ShougangPortalAdvancedUploaderSearchResp(BaseModel):
    data: list[ShougangPortalAdvancedUploaderItemResp] = Field(default_factory=list)


class ShougangPortalFileTagResp(BaseModel):
    tag_name: str = ""
    resource_type: str = ""


class ShougangPortalFileItemResp(BaseModel):
    id: int
    space_id: int
    title: str
    summary: str = ""
    source: str = ""
    updated_at: str = ""
    tag_infos: list[ShougangPortalFileTagResp] = Field(default_factory=list)
    file_ext: str = ""
    file_size: str = ""
    file_encoding: str = ""
    file_subcategory_code: str = ""
    folder_path: str = Field(
        default="",
        description="Readable source folder path '<source space>/<folder>/<folder>'. "
        "Empty when the file has no resolvable source (e.g. uploaded "
        "directly to the public space without publish metadata).",
    )
    source_path: str = Field(
        default="",
        description="Readable document source path '<source space>><folder>/<file>'; "
        "root-level source files use only '<source space>'.",
    )
    can_download: bool = Field(
        default=False,
        description="Whether the current user may download this file. Derived from the "
        "same per-space effective 'download_file' permission the download endpoint "
        "enforces, so the portal can hide the download entry for view-only users.",
    )
    content_access: Literal[
        "allowed",
        "approval_required",
        "unavailable",
        "check_required",
    ] = "allowed"
    access_source: str | None = None
    is_department_file: bool = False
    space_level: KnowledgeSpaceLevelEnum | None = None
    is_clinic: bool = False
    entry_type: Literal["normal", "manager", "publish", "share"] = "normal"
    entry_status: str = "active"
    distribution_invalid_reason: str | None = None
    canonical_document_id: int | None = None
    canonical_version_id: int | None = None
    manager_file_id: int | None = None
    manager_space_id: int | None = None
    desired_content_generation: int = 0
    applied_content_generation: int = 0
    desired_entry_generation: int = 0
    applied_entry_generation: int = 0
    projection_status: str = "ready"
    projection_ready: bool = True
    capabilities: KnowledgeDocumentEntryCapabilities = Field(default_factory=KnowledgeDocumentEntryCapabilities)

    @model_serializer(mode="wrap")
    def serialize_with_content_access_allowlist(self, handler):
        data = handler(self)
        if self.content_access == "allowed":
            return data
        safe_fields = {
            "canonical_document_id",
            "id",
            "space_id",
            "title",
            "summary",
            "source",
            "updated_at",
            "tag_infos",
            "file_ext",
            "file_subcategory_code",
            "folder_path",
            "can_download",
            "content_access",
            "access_source",
            "is_department_file",
            "space_level",
            "is_clinic",
        }
        return {key: value for key, value in data.items() if key in safe_fields}


class ShougangPortalFileSearchResp(BaseModel):
    data: list[ShougangPortalFileItemResp] = Field(default_factory=list)
    total: int | None = None
    has_more: bool = False
    next_cursor: str | None = None
    discovery_snapshot: str = ""


class ShougangPortalFileDetailResp(BaseModel):
    data: ShougangPortalFileItemResp | None = None


class ShougangPortalRelatedFilesResp(BaseModel):
    data: list[ShougangPortalFileItemResp] = Field(default_factory=list)
    total: int = 0


class ShougangPortalQaCategoryFilesReq(BaseModel):
    space_ids: list[int] = Field(default_factory=list)
    discovery_scope: Literal["legacy", "public"] = "legacy"
    document_type: str | None = Field(default=None, max_length=100)
    file_subcategory_code: str | None = Field(default=None, max_length=100)
    stats_only: bool = False
    cursor: str | None = Field(default=None, pattern=r"^[0-9]{1,20}$")
    page_size: int = Field(default=20, ge=1, le=100)


class ShougangPortalQaCategoryFileRefsReq(BaseModel):
    space_ids: list[Annotated[int, Field(gt=0)]] = Field(default_factory=list)
    discovery_scope: Literal["legacy", "public"] = "legacy"
    document_type: str = Field(min_length=1, max_length=100)
    file_subcategory_code: str | None = Field(default=None, max_length=100)
    cursor: str | None = Field(default=None, pattern=r"^[0-9]{1,20}$")
    page_size: int = Field(default=100, ge=1, le=100)

    @field_validator("document_type")
    @classmethod
    def nonempty_document_type(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("document_type must not be blank")
        return value.strip().upper()


class ShougangPortalQaCategoryFileRef(BaseModel):
    space_id: int = Field(gt=0)
    file_id: int = Field(gt=0)


class ShougangPortalQaCategoryFileRefsResp(BaseModel):
    data: list[ShougangPortalQaCategoryFileRef]
    has_more: bool
    next_cursor: str | None


class ShougangPortalQaFileSearchReq(BaseModel):
    q: str = Field(..., min_length=1, description="File name keyword")
    discovery_scope: Literal[
        "legacy",
        "public",
        "public_and_department",
    ] = "legacy"
    space_ids: list[int] = Field(default_factory=list, max_length=200, description="Candidate knowledge space IDs")
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)


class ShougangPortalQaFileSearchResp(BaseModel):
    data: list[ShougangPortalFileItemResp] = Field(default_factory=list)
    total: int = 0
    page: int = 1
    page_size: int = 20


class ShougangPortalHomeSectionReq(BaseModel):
    tag: str
    recommendation: str | None = Field(default=None, max_length=64, description="Recommendation mode")
    page_size: int = Field(default=0, ge=1, le=100)


class ShougangPortalHomeReq(BaseModel):
    discovery_scope: Literal[
        "legacy",
        "public",
        "public_and_department",
        "portal_public",
        "portal_configured",
        "portal_enabled",
    ] = "legacy"
    space_ids: list[int] = Field(default_factory=list, max_length=200, description="Candidate knowledge space IDs")
    space_level: KnowledgeSpaceLevelEnum | None = Field(default=None, description="Knowledge space level filter")
    sections: list[ShougangPortalHomeSectionReq] = Field(default_factory=list, max_length=20)
    hot_tags_limit: int = Field(default=8, ge=0, le=100)


class ShougangPortalHomeResp(BaseModel):
    sections: dict[str, list[ShougangPortalFileItemResp]] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    hot_searches: list[PortalHotSearchItem] = Field(default_factory=list)


class ShougangPortalTelemetryEventReq(BaseModel):
    event_type: Literal[
        "portal_favorite",
        "portal_qa",
        "portal_document_read",
        "portal_document_download",
        "portal_search",
    ]
    source_app: str = Field(..., min_length=1, max_length=64)
    scene: str = Field(..., min_length=1, max_length=128)
    entry_point: str = Field(..., min_length=1, max_length=128)
    resource_type: str = Field(default="document", max_length=64)
    status: Literal["success", "failed"] = "success"
    space_id: int | str | None = None
    file_id: int | str | None = None
    target_space_id: int | str | None = None
    source_space_id: int | str | None = None
    source_file_id: int | str | None = None
    conversation_id: str | None = Field(default=None, max_length=128)
    question_id: str | None = Field(default=None, max_length=128)
    query: str | None = Field(default=None, min_length=1, max_length=500)
    normalized_query: str | None = Field(default=None, min_length=1, max_length=500)
    recommendation_scene: Literal["personalized_v1", "latest_selected"] | None = None

    @model_validator(mode="after")
    def validate_recommendation_telemetry(self):
        if self.status == "failed" and self.event_type != "portal_qa":
            raise ValueError("failed status is only valid for portal_qa")
        if self.event_type == "portal_search":
            if not self.query:
                raise ValueError("query is required for portal_search")
            if self.entry_point not in {"search_page", "home_hot_keyword"}:
                raise ValueError("portal_search entry_point is invalid")
            query = " ".join(self.query.strip().split())
            if not query:
                raise ValueError("query is required for portal_search")
            self.query = query
            self.normalized_query = query.casefold()
        elif self.event_type == "portal_document_read":
            valid_entries = {
                "home_recommendation",
                "recommendation_list",
                "search",
                "knowledge_space",
                "direct",
                "favorite",
                "other",
            }
            if self.entry_point not in valid_entries:
                raise ValueError("portal_document_read entry_point is invalid")
        return self


class ShougangPortalHomeStatsResp(BaseModel):
    read_count: int = 0
    favorite_count: int = 0
    qa_count: int = 0
    total_files: int = 0


class KnowledgeSpaceUpdateReq(BaseModel):
    name: str | None = Field(None, max_length=200, description="Knowledge Space Name")
    description: str | None = Field(None, description="Knowledge Space Description")
    icon: str | None = Field(None, description="Icon Object Name")
    auth_type: AuthTypeEnum | None = Field(None, description="Authentication Type")
    is_released: bool = Field(default=False, description="Knowledge Space Status")
    auto_tag_enabled: bool | None = Field(
        default=None, description="Whether uploaded files participate in auto tagging"
    )
    auto_tag_library_id: int | None = Field(
        default=None, description="Bound knowledge-space tag library ID (legacy single binding)"
    )
    auto_tag_library_ids: list[int] | None = Field(
        default=None,
        description="Bound knowledge-space tag library IDs (supports multiple libraries)",
    )
    auto_tag_custom_tags: list[str] | None = Field(
        default=None,
        description=(
            "Custom auto-tag list for this space; mutually exclusive with "
            "auto_tag_library_id. When provided, a private tag library is "
            "upserted server-side."
        ),
    )
    department_id: int | None = Field(
        default=None,
        gt=0,
        description="New owning department for a department knowledge space",
    )
    portal_discovery_enabled: bool | None = Field(
        default=None,
        description="Whether this space participates in portal knowledge discovery",
    )


class DepartmentKnowledgeSpaceBatchItem(BaseModel):
    department_id: int = Field(..., description="Department.id")
    name: str | None = Field(None, max_length=200, description="Optional custom space name")
    description: str | None = Field(None, description="Optional custom space description")
    icon: str | None = Field(None, description="Optional icon object name")
    auth_type: AuthTypeEnum | None = Field(None, description="Optional auth type override")
    is_released: bool | None = Field(None, description="Optional release override")


class DepartmentKnowledgeSpaceBatchCreateReq(BaseModel):
    items: list[DepartmentKnowledgeSpaceBatchItem] = Field(
        default_factory=list,
        description="Department knowledge space batch create items",
    )


class DepartmentBindingReq(BaseModel):
    space_id: int = Field(..., description="Team-level knowledge space id to bind")
    department_id: int = Field(..., description="Department id to bind the space to")


class DepartmentBindingUpdateReq(BaseModel):
    department_id: int = Field(
        ...,
        gt=0,
        description="New department id to rebind the space to",
    )


class FolderCreateReq(BaseModel):
    name: str = Field(..., description="Folder Name")
    parent_id: int | None = Field(None, description="Parent Folder ID")


class FolderRenameReq(BaseModel):
    name: str = Field(..., description="New Folder Name")


class MoveFolderReq(BaseModel):
    target_folder_id: int | None = Field(default=None, description="Target folder ID; null means root")


class FileCreateReq(BaseModel):
    file_path: list[str] = Field(..., description="File Path")
    parent_id: int | None = Field(None, description="Parent Folder ID")
    file_category_code: str | None = Field(None, max_length=16, description="Selected business file category code")
    file_subcategory_code: str | None = Field(
        None, max_length=16, description="Selected second-level file category code"
    )
    business_domain_code: str | None = Field(None, max_length=16, description="Selected business domain code")
    manual_tag_ids: list[int] = Field(default_factory=list, description="Selected existing tag IDs")
    manual_tag_names: list[str] = Field(default_factory=list, description="Selected tag names")
    upload_batch_key: str | None = Field(
        default=None,
        description="UUID shared by one upload confirmation. Blank means one key for this request.",
    )

    @field_validator("business_domain_code", mode="before")
    @classmethod
    def normalize_business_domain_code_field(cls, value: Any):
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        normalized = normalize_business_domain_code(value)
        if not normalized:
            raise ValueError("business_domain_code is invalid")
        return normalized

    @field_validator("file_subcategory_code", mode="before")
    @classmethod
    def normalize_file_subcategory_code_field(cls, value: Any):
        if value is None:
            return None
        normalized = str(value).strip().upper()
        return normalized or None

    @field_validator("manual_tag_ids", mode="before")
    @classmethod
    def normalize_manual_tag_ids(cls, value: Any):
        if value is None:
            return []
        return value

    @field_validator("manual_tag_names", mode="before")
    @classmethod
    def normalize_manual_tag_names(cls, value: Any):
        if value is None:
            return []
        return value

    @field_validator("upload_batch_key", mode="before")
    @classmethod
    def normalize_upload_batch_key_field(cls, value: Any):
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("upload_batch_key is invalid")
        text = value.strip()
        if not text:
            return None
        from uuid import UUID

        if len(text) != 36:
            raise ValueError("upload_batch_key is invalid")
        try:
            parsed = UUID(text)
        except ValueError as exc:
            raise ValueError("upload_batch_key is invalid") from exc
        if str(parsed) != text.lower():
            raise ValueError("upload_batch_key is invalid")
        return str(parsed)


class WebLinkCreateReq(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048, description="Web page URL")
    title: str | None = Field(None, max_length=200, description="Optional display title")
    parent_id: int | None = Field(None, description="Parent Folder ID")
    file_category_code: str | None = Field(None, max_length=16, description="Selected business file category code")
    overwrite: bool = Field(False, description="Overwrite an existing web link file with the same name or content")


class UploadFolderRecommendFileReq(BaseModel):
    client_file_id: str = Field(..., min_length=1, max_length=128, description="Frontend local file ID")
    file_name: str = Field(..., min_length=1, max_length=255, description="Upload file name")


class UploadFolderRecommendationReq(BaseModel):
    files: list[UploadFolderRecommendFileReq] = Field(
        default_factory=list,
        max_length=100,
        description="Files that need upload folder recommendations",
    )


class UploadFolderRecommendationItemResp(BaseModel):
    client_file_id: str
    file_name: str
    recommended_folder_id: int | None = None
    recommended_folder_name: str = "根目录"
    recommended_folder_path: str = "根目录"
    reason: str = ""


class UploadFolderRecommendationResp(BaseModel):
    items: list[UploadFolderRecommendationItemResp] = Field(default_factory=list)


class MoveFileFolderReq(BaseModel):
    target_folder_id: int | None = Field(default=None, description="Target folder ID; null means root")


class ShougangPortalUploadedFileResp(BaseModel):
    id: int
    knowledge_id: int
    knowledge_name: str = ""
    space_level: KnowledgeSpaceLevelEnum | None = None
    business_domain_codes: list[str] = Field(default_factory=list)
    file_name: str
    file_level_path: str = ""
    parent_id: int | None = None
    folder_path_name: str = "根目录"
    status: int | None = None
    file_encoding: str | None = None
    file_subcategory_code: str | None = Field(
        default=None,
        max_length=16,
        description="Second-level file category code persisted on the knowledge file",
    )
    business_domain_code: str | None = Field(
        default=None,
        max_length=16,
        description=("Selected business domain code for this file (from split_rule, else parsed from file_encoding)"),
    )
    tags: list[dict] = Field(default_factory=list)
    abstract: str = ""
    create_time: str = ""
    update_time: str = ""


class FileRenameReq(BaseModel):
    name: str = Field(..., description="New File Name")


class FileTagRecommendReq(BaseModel):
    exclude_names: list[str] = Field(
        default_factory=list,
        description="When refresh=true, skip these names in model generation",
    )
    refresh: bool = Field(
        default=False,
        description="Re-run the model instead of returning parse-time cached recommendations",
    )


class FileEncodingUpdateReq(BaseModel):
    encoding: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="New file encoding (free text, 1-64 chars)",
    )
    file_subcategory_code: str | None = Field(
        default=None,
        max_length=16,
        description="Selected second-level file category code. Does not participate in file_encoding.",
    )


class BatchDeleteReq(BaseModel):
    file_ids: list[int] = Field(default_factory=list, description="List of file IDs to delete")
    folder_ids: list[int] = Field(default_factory=list, description="List of folder IDs to delete")


class BatchDownloadReq(BaseModel):
    file_ids: list[int] = Field(default_factory=list, description="List of file IDs to download")
    folder_ids: list[int] = Field(default_factory=list, description="List of folder IDs to download")


class BatchMoveReq(BaseModel):
    file_ids: list[int] = Field(default_factory=list, description="List of file IDs to move")
    folder_ids: list[int] = Field(default_factory=list, description="List of folder IDs to move")
    target_folder_id: int | None = Field(default=None, description="Target folder ID; null means space root")


class BatchAliasFailure(BaseModel):
    file_id: int = Field(..., description="File ID that failed")
    reason_code: str = Field(..., description="Machine-readable failure reason")
    message: str = Field(..., description="Human-readable failure message")


class BatchAliasActionReq(BaseModel):
    file_ids: list[int] = Field(..., min_length=1, description="File IDs to accept or reject alias")


class BatchAliasActionResult(BaseModel):
    succeeded_ids: list[int] = Field(default_factory=list, description="File IDs processed successfully")
    skipped_ids: list[int] = Field(default_factory=list, description="File IDs skipped (no alias, folder, etc.)")
    failed: list[BatchAliasFailure] = Field(default_factory=list, description="Per-file failures")


class ChatReq(BaseModel):
    model_config = ConfigDict(validate_by_alias=True, validate_by_name=True)

    query: str = Field(..., description="User Query")
    model_id: int = Field(..., alias="modelId", description="Selected LLM model ID")


class ChatFolderReq(ChatReq):
    folder_id: int = Field(default=0, description="Folder ID")
    chat_id: str = Field(..., description="Chat ID")
    tags: list[dict] | None = Field(None, description="List of Tag info for filtering")


class SubscribeSpaceResp(BaseModel):
    status: str = Field(..., description="Subscription status: 'subscribed' or 'pending'")
    space_id: int = Field(..., description="Knowledge Space ID")


class SpaceListReq(BaseModel):
    parent_id: int | None = Field(None, description="Parent Folder ID; omit for root level")
    page: int = Field(1, ge=1, description="Page number (1-indexed)")
    page_size: int = Field(20, ge=1, le=200, description="Items per page")


class SpaceMemberResponse(BaseModel):
    """Space Member Response"""

    user_id: int = Field(..., description="User ID")
    user_name: str = Field(..., description="User Name")
    user_avatar: str | None = Field(None, description="User Avatar URL")
    user_role: str = Field(..., description="User Role in Space: creator / admin / member")
    user_groups: list[dict] = Field(
        default_factory=list,
        description="User Groups the member belongs to, each group is represented as a dict with group details",
    )


class SpaceMemberPageResponse(BaseModel):
    """Space Member Page Response"""

    data: list[SpaceMemberResponse] = Field(
        default_factory=list, description="List of space members in the current page"
    )
    total: int = Field(..., description="Total number of space members")


class UpdateSpaceMemberRoleRequest(BaseModel):
    """Update Space Member Role Request"""

    space_id: int = Field(default=0, description="Space ID")
    user_id: int = Field(..., description="Target User ID")
    role: Literal["admin", "member"] = Field(..., description="New Role to Assign: admin / member")


class RemoveSpaceMemberRequest(BaseModel):
    """Remove Space Member Request"""

    space_id: int = Field(default=0, description="Space ID")
    user_id: int = Field(..., description="Target User ID to Remove")


class KnowledgeSpaceFolderStatsReq(BaseModel):
    """Batch folder statistics request."""

    folder_ids: list[int] = Field(
        ...,
        min_length=1,
        max_length=200,
        description="Folder IDs to load statistics for",
    )
    file_status: list[int] | None = Field(
        default=None,
        description="Optional file status filter applied to folder statistics",
    )
    keyword: str | None = Field(
        default=None,
        description="Optional keyword filter applied to folder statistics",
    )
    tag_ids: list[int] | None = Field(
        default=None,
        description="Optional tag ID filter applied to folder statistics",
    )


class KnowledgeSpaceFilePermissionsReq(BaseModel):
    """Batch action-permission lookup for files already loaded in a public space."""

    file_ids: list[int] = Field(
        ...,
        min_length=1,
        max_length=100,
        description="File IDs from the currently loaded portal file list",
    )

    @field_validator("file_ids")
    @classmethod
    def validate_file_ids(cls, file_ids: list[int]) -> list[int]:
        if any(file_id <= 0 for file_id in file_ids):
            raise ValueError("file_ids must contain positive integers")
        if len(set(file_ids)) != len(file_ids):
            raise ValueError("file_ids must not contain duplicates")
        return file_ids


class KnowledgeSpaceFolderStatsItemResp(BaseModel):
    """Folder statistics item."""

    folder_id: int = Field(..., description="Folder ID")
    file_num: int = Field(0, description="Total file count under the folder")
    success_file_num: int = Field(0, description="Successful file count under the folder")
    visible_success_file_num: int = Field(
        0,
        description="Visible successful file count under the folder",
    )
    processing_file_num: int = Field(
        0,
        description="Processing/waiting/rebuilding file count under the folder",
    )


class KnowledgeSpaceFolderStatsResp(BaseModel):
    """Batch folder statistics response."""

    stats: list[KnowledgeSpaceFolderStatsItemResp] = Field(
        default_factory=list,
        description="Folder statistics items in request order",
    )


class KnowledgeSpaceFileTagItem(BaseModel):
    """File tag shown on the knowledge-space children list."""

    id: int
    name: str
    resource_type: str | None = None
    review_status: int | None = None


class KnowledgeSpaceFileResponse(KnowledgeFileRead):
    """Knowledge Space File Response"""

    summary: str = Field(default="", description="Read-only summary mapped from file abstract")
    tags: list[KnowledgeSpaceFileTagItem] = Field(
        default_factory=list,
        description="Approved file tags plus pending review tags for list display",
    )
    old_file_level_path: str | None = Field(None, description="Old File Level Path")
    approval_request_id: int | None = Field(None, description="Approval request id for pending uploads")
    approval_status: str | None = Field(None, description="Approval status for pending uploads")
    approval_reason: str | None = Field(None, description="Approval or safety reject reason")
    is_pending_approval: bool = Field(default=False, description="Whether the file is still pending approval")
    has_pending_publish_approval: bool = Field(
        default=False,
        description="Whether the file has an active publish approval; UI locks every action except download",
    )
    # Version management fields (populated by list_space_children when version feature is enabled)
    version_no: int | None = Field(default=None, description="Primary version number for multi-version docs")
    is_multi_version: bool = Field(default=False, description="Whether this file's logical document has >1 version")
    has_similar: bool = Field(
        default=False,
        description="Whether this file has unresolved similar candidates (similar_status == 1)",
    )
    canonical_document_id: int | None = None
    canonical_version_id: int | None = None
    manager_file_id: int | None = None
    manager_space_id: int | None = None
    distribution_invalid_reason: str | None = None
    projection_ready: bool = True
    capabilities: KnowledgeDocumentEntryCapabilities = Field(default_factory=KnowledgeDocumentEntryCapabilities)


class KnowledgeSpaceChildrenPage(PageInfiniteCursorData[KnowledgeSpaceFileResponse]):
    """知识空间当前目录的分页列表, 附带本目录能否拖拽文件夹."""

    can_reorder_folders: bool = Field(
        default=False,
        description="Whether the current user can reorder folders under this parent directory",
    )


class KnowledgeSpaceTagLookupResp(BaseModel):
    """Lookup result for an existing tag by name within a knowledge space."""

    id: int = Field(..., description="Tag or review-tag ID")
    name: str = Field(..., description="Tag name")
    resource_type: str | None = Field(default=None, description="Tag resource type")
    business_type: str | None = Field(default=None, description="Tag business scope")
    review_status: int | None = Field(
        default=None,
        description="Review status; 0 means pending review, 1 means approved",
    )
    tag_library_id: int | None = Field(default=None, description="Owning tag library ID when applicable")
    tag_library_name: str | None = Field(default=None, description="Owning tag library name when applicable")
    is_bound_to_space: bool | None = Field(
        default=None,
        description="Whether the tag library is bound to the current knowledge space",
    )
