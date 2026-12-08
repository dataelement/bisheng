from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from bisheng.channel.domain.models.channel import ChannelFilterRules, ChannelVisibilityEnum
from bisheng.permission.domain.schemas import GrantSubjectInput


class ChannelInitialPermissionGrant(BaseModel):
    model_key: str = Field(..., min_length=1, max_length=64)
    subject: GrantSubjectInput


class ChannelInitialPermissionsRequest(BaseModel):
    expected_catalog_release_id: int = Field(..., gt=0)
    grants: list[ChannelInitialPermissionGrant] = Field(default_factory=list, max_length=50)


class ChannelInitialPermissionApplyResult(BaseModel):
    status: Literal["succeeded", "failed"]
    resource_version: int | None = None
    assignee_ids: list[str] = Field(default_factory=list)
    error_code: int | None = None
    message: str | None = None


class SubscriptionStatusEnum(StrEnum):
    """Subscription Status Enum"""

    SUBSCRIBED = "subscribed"
    PENDING = "pending"
    REJECTED = "rejected"
    NOT_SUBSCRIBED = "not_subscribed"


class SubscribeChannelRequest(BaseModel):
    """Subscribe Channel Request"""

    channel_id: str = Field(..., description="Channel ID")


class KnowledgeSyncReferenceState(BaseModel):
    slot_key: str
    target_type: str
    target_id: str
    state: str
    is_valid: bool


class KnowledgeSyncSpaceItem(BaseModel):
    """One knowledge-space / folder binding inside the sync config."""

    knowledge_space_id: str = Field(..., description="Knowledge Space ID")
    knowledge_space_name: str | None = Field(None, description="Knowledge Space display name")
    folder_id: str | None = Field(None, description="Target folder ID; NULL = space root")
    folder_path: str | None = Field(None, description="Full folder display path, parent/child/target")
    reference_states: list[KnowledgeSyncReferenceState] | None = Field(
        None, description="Read-only reference state; None means no inspection was performed"
    )


class KnowledgeSyncMainConfig(BaseModel):
    enabled: bool = Field(default=False, description="Whether main-channel sync is enabled")
    spaces: list[KnowledgeSyncSpaceItem] = Field(default_factory=list, description="Bound knowledge spaces")


class KnowledgeSyncSubConfig(BaseModel):
    sub_channel_name: str = Field(..., description="Sub-channel name (matches ChannelFilterRules.name)")
    enabled: bool = Field(default=False, description="Whether sync is enabled for this sub-channel")
    spaces: list[KnowledgeSyncSpaceItem] = Field(default_factory=list, description="Bound knowledge spaces")


class KnowledgeSyncConfig(BaseModel):
    """Bundled channel ➜ knowledge-space sync config, saved atomically with the channel."""

    main: KnowledgeSyncMainConfig = Field(default_factory=KnowledgeSyncMainConfig)
    subs: list[KnowledgeSyncSubConfig] = Field(default_factory=list)


class CreateChannelRequest(BaseModel):
    name: str = Field(..., description="Channel Name")
    source_list: list[str] = Field(default_factory=list, description="Data Source List")
    visibility: ChannelVisibilityEnum = Field(..., description="Channel Visibility")
    description: str | None = Field(None, description="Channel Description/Brief")
    filter_rules: list[ChannelFilterRules] | None = Field(default_factory=list, description="Filter Conditions")
    is_released: bool = Field(default=False, description="Whether the channel is released")
    knowledge_sync: KnowledgeSyncConfig | None = Field(None, description="Knowledge space sync configuration")
    creation_request_id: str | None = Field(default=None, min_length=1, max_length=64)
    initial_permissions: ChannelInitialPermissionsRequest | None = None

    @model_validator(mode="after")
    def require_request_id_for_initial_permissions(self):
        if self.initial_permissions is not None and self.creation_request_id is None:
            raise ValueError("initial_permissions requires creation_request_id")
        return self


class CreateChannelResponse(BaseModel):
    id: str
    name: str
    source_list: list[str] = Field(default_factory=list)
    visibility: ChannelVisibilityEnum
    description: str | None = None
    filter_rules: list[dict] = Field(default_factory=list)
    user_id: int
    is_released: bool = False
    tenant_id: int | None = None
    create_time: datetime | None = None
    update_time: datetime | None = None
    initial_permission_result: ChannelInitialPermissionApplyResult | None = None


class UpdateChannelRequest(BaseModel):
    name: str | None = Field(None, description="Channel Name")
    description: str | None = Field(None, description="Channel Description/Brief")
    source_list: list[str] | None = Field(default=None, description="Data Source List")
    visibility: ChannelVisibilityEnum | None = Field(None, description="Channel Visibility")
    filter_rules: list[ChannelFilterRules] | None = Field(default=None, description="Filter Conditions")
    is_released: bool | None = Field(None, description="Whether the channel is released")
    knowledge_sync: KnowledgeSyncConfig | None = Field(
        None, description="Knowledge space sync configuration; None = leave untouched"
    )


class AddInformationSourceRequest(BaseModel):
    url: str = Field(..., description="URL of the information source to add")


class CrawlWebsiteRequest(BaseModel):
    url: str = Field(..., description="URL of the website to crawl")


class QueryTypeEnum(StrEnum):
    """Get My Channels Query Type Enum"""

    CREATED = "created"
    FOLLOWED = "followed"


class SortByEnum(StrEnum):
    """Get My Channels Sort By Enum"""

    LATEST_UPDATE = "latest_update"
    LATEST_ADDED = "latest_added"
    CHANNEL_NAME = "channel_name"


class MyChannelQueryRequest(BaseModel):
    """Get My Channels Query Request"""

    query_type: QueryTypeEnum = Field(..., description="Get My Channels query type: created / followed")
    sort_by: SortByEnum = Field(
        default=SortByEnum.LATEST_UPDATE,
        description="Get My Channels sort by: latest_update / latest_added / channel_name",
    )


class SetPinRequest(BaseModel):
    """Set Channel Pin Request"""

    channel_id: str = Field(..., description="Channel ID")
    is_pinned: bool = Field(..., description="Whether to pin the channel")


class ChannelSourcePreviewResponse(BaseModel):
    id: str
    source_name: str
    source_icon: str | None = None


class ChannelItemResponse(BaseModel):
    """Channel List Item Response"""

    id: str = Field(..., description="Channel ID")
    name: str = Field(..., description="Channel Name")
    description: str | None = Field(None, description="Channel Description/Brief")
    creator_name: str | None = Field(None, description="Channel Creator Name")
    creator_avatar: str | None = Field(None, description="Current avatar URL of the channel creator")
    source_list: list[str] = Field(default_factory=list, description="Data Source List")
    source_previews: list[ChannelSourcePreviewResponse] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Display metadata for the first three distinct sources of a followed channel",
    )
    visibility: ChannelVisibilityEnum = Field(..., description="Channel Visibility")
    is_released: bool = Field(default=False, description="Whether the channel is released")
    latest_article_update_time: datetime | None = Field(None, description="Channel Latest Article Update Time")
    create_time: datetime | None = Field(None, description="Channel Creation Time")
    user_role: str = Field(..., description="User Role in Channel: creator / admin / member")
    relation: str | None = Field(None, description="Channel relation: owner / manager / editor / viewer")
    actions: list[str] = Field(
        default_factory=list,
        description=(
            "Always empty on the list endpoint. Effective F048 channel actions "
            "(edit / manage_permission / delete) are resolved lazily from the "
            "channel-detail endpoint when a channel is opened."
        ),
    )
    is_pinned: bool = Field(default=False, description="Whether the channel is pinned by the user")
    subscribed_at: datetime | None = Field(
        None, description="The time when the user subscribed to the channel, null if not subscribed"
    )


class ChannelInfoSourceResponse(BaseModel):
    """Channel Info Source Item Response"""

    id: str = Field(..., description="Channel Information Source ID")
    source_name: str = Field(..., description="Information Source Name")
    source_icon: str | None = Field(None, description="Information Source Icon URL")
    source_type: str = Field(..., description="Information Source Type")
    description: str | None = Field(None, description="Information Source Description")


class ChannelDetailResponse(BaseModel):
    """Channel Detail Response"""

    id: str = Field(..., description="Channel ID")
    name: str = Field(..., description="Channel Name")
    description: str | None = Field(None, description="Channel Description/Brief")
    source_infos: list[ChannelInfoSourceResponse] = Field(default_factory=list, description="Data Source List")
    visibility: ChannelVisibilityEnum = Field(..., description="Channel Visibility")
    filter_rules: list[ChannelFilterRules] | None = Field(default_factory=list, description="Filter Conditions")
    is_released: bool = Field(default=False, description="Whether the channel is released")
    latest_article_update_time: datetime | None = Field(None, description="Channel Latest Article Update Time")
    create_time: datetime | None = Field(None, description="Channel Creation Time")
    creator_name: str = Field(..., description="Channel Creator Name")
    creator_avatar: str | None = Field(None, description="Current avatar URL of the channel creator")
    subscriber_count: int = Field(default=0, description="Number of subscribers")
    article_count: int = Field(default=0, description="Total number of articles in the main channel")
    # F040: per-sub-channel unread counts moved to GET /channel/manager/{id}/unread-counts
    # (lazy, in-channel only) — the dominant per-user ES cost no longer rides on detail.
    subscription_status: SubscriptionStatusEnum = Field(..., description="Current user subscription status")
    relation: str | None = Field(None, description="Current user channel relation: owner / manager / editor / viewer")
    actions: list[str] = Field(default_factory=list, description="Effective F048 channel actions")
    knowledge_sync: KnowledgeSyncConfig | None = Field(
        None,
        description="Knowledge space sync configuration; only populated for creators",
    )


class ChannelMemberResponse(BaseModel):
    """Channel Member Response"""

    user_id: int = Field(..., description="User ID")
    user_name: str = Field(..., description="User Name")
    user_avatar: str | None = Field(None, description="User Avatar URL")
    user_role: str = Field(..., description="User Role in Channel: creator / admin / member")
    relation: str | None = Field(None, description="Channel relation: owner / manager / editor / viewer")
    user_groups: list[dict] = Field(
        default_factory=list,
        description="User Groups the member belongs to, each group is represented as a dict with group details",
    )


class ChannelMemberPageResponse(BaseModel):
    """Channel Member Page Response"""

    data: list[ChannelMemberResponse] = Field(
        default_factory=list, description="List of channel members in the current page"
    )
    total: int = Field(..., description="Total number of channel members")


class UpdateMemberRoleRequest(BaseModel):
    """Update Channel Member Role Request"""

    channel_id: str = Field(..., description="Channel ID")
    user_id: int = Field(..., description="Target User ID")
    role: Literal["admin", "member"] = Field(..., description="New Role to Assign: admin / member")


class RemoveMemberRequest(BaseModel):
    """Remove Channel Member Request"""

    channel_id: str = Field(..., description="Channel ID")
    user_id: int = Field(..., description="Target User ID to Remove")


class ChannelSquareItemResponse(BaseModel):
    """Channel Square List Item Response"""

    id: str = Field(..., description="Channel ID")
    name: str = Field(..., description="Channel Name")
    description: str | None = Field(None, description="Channel Description/Brief")
    visibility: ChannelVisibilityEnum = Field(..., description="Channel Visibility")
    latest_article_update_time: datetime | None = Field(None, description="Latest Article Update Time")
    create_time: datetime | None = Field(None, description="Channel Creation Time")
    update_time: datetime | None = Field(None, description="Channel Update Time")
    subscription_status: SubscriptionStatusEnum = Field(..., description="Current user subscription status")
    subscriber_count: int = Field(default=0, description="Number of subscribers")
    article_count: int = Field(default=0, description="Number of articles matching the main channel filters")
    source_infos: list[ChannelInfoSourceResponse] = Field(
        default_factory=list, description="Top 5 data sources for the channel"
    )


class AddArticlesToKnowledgeSpaceRequest(BaseModel):
    """Add Channel Articles to Knowledge Space Request"""

    knowledge_id: int = Field(..., description="Knowledge Space ID")
    article_ids: list[str] = Field(..., min_length=1, description="Article ID list to add")
    parent_id: int | None = Field(None, description="Parent folder ID in the knowledge space")
    # Internal flag used by the Celery sync worker: when True, articles missing
    # from ES are skipped instead of aborting, and duplicate file names in the
    # target space are treated as success (the article is already there).
    # User-facing endpoints leave this False so the UI can surface real errors.
    skip_missing_and_duplicates: bool = Field(
        default=False,
        description="Internal: skip missing articles and duplicate files instead of raising",
    )


class ChannelSquarePageResponse(BaseModel):
    """Channel Square Page Response"""

    data: list[ChannelSquareItemResponse] = Field(default_factory=list, description="List of channel square items")
    total: int = Field(..., description="Total number of matching channels")
