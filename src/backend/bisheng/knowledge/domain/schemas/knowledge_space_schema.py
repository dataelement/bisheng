from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from bisheng.common.models.space_channel_member import UserRoleEnum
from bisheng.knowledge.domain.models.knowledge import AuthTypeEnum, KnowledgeBase
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileRead
from bisheng.knowledge.domain.schemas.processing_settings import ProcessingDefaults, ProcessingOverrides
from bisheng.knowledge.domain.schemas.upload_preview import UploadContext
from bisheng.permission.domain.schemas import GrantSubjectInput

#: WeKnora's default separator order. The schema only needs a default value; the
#: authoritative copy (and its bounds) lives in ``provider_provisioning``, which
#: is what actually provisions the space. The full-width marks are the data.
DEFAULT_SEPARATORS: tuple[str, ...] = ("\n\n", "\n", "。", "！", "？", ";", "；")  # noqa: RUF001


class InitialPermissionGrant(BaseModel):
    model_key: str = Field(..., min_length=1, max_length=64)
    subject: GrantSubjectInput


class InitialPermissionsRequest(BaseModel):
    expected_catalog_release_id: int = Field(..., gt=0)
    grants: list[InitialPermissionGrant] = Field(default_factory=list, max_length=50)


class InitialPermissionApplyResult(BaseModel):
    status: Literal["succeeded", "failed"]
    resource_version: int | None = None
    assignee_ids: list[str] = Field(default_factory=list)
    error_code: int | None = None
    message: str | None = None


class SpaceSubscriptionStatusEnum(StrEnum):
    SUBSCRIBED = "subscribed"
    PENDING = "pending"
    REJECTED = "rejected"
    NOT_SUBSCRIBED = "not_subscribed"


class KnowledgeSpaceExitStatus(BaseModel):
    can_exit: bool
    reason: Literal["creator", "organization_grant", "no_personal_grant"] | None = None


class KnowledgeSpaceListItemResp(KnowledgeBase):
    """Lightweight knowledge-space list item without detail-only counters or metadata."""

    id: int = Field(..., description="Knowledge Space ID")
    user_name: str = Field(default="", description="Knowledge Space creator name")
    has_abnormal_files: bool = Field(default=False, description="Whether this space contains abnormal FILE rows")
    actions: list[str] | None = Field(
        default=None,
        description="Effective F048 actions the current identity holds on this space",
    )
    is_pinned: bool = Field(default=False, description="Knowledge Space pinned by current user or not")
    is_followed: bool = Field(default=False, description="Knowledge Space followed by current user or not")
    subscription_status: SpaceSubscriptionStatusEnum = Field(
        default=SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED,
        description="Current user subscription status",
    )
    user_role: UserRoleEnum | None = Field(default=None, description="Knowledge Space user role")


class KnowledgeSpaceAdminListItemResp(KnowledgeSpaceListItemResp):
    space_kind: Literal["normal", "department"] = Field(default="normal", description="Knowledge space kind")


class ProviderSettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(gt=0)
    request_key: str = Field(min_length=1, max_length=64)
    patch: dict[Literal["summary_model_id", "vision_model_id", "tag_model_id", "wiki_model_id"], str | None]


_ProviderModelId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
_ExtractName = Annotated[str, Field(min_length=1, max_length=128)]


class ExtractNodeInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: _ExtractName


class ExtractRelationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    node1: _ExtractName
    type: _ExtractName
    node2: _ExtractName


class ExtractConfigInput(BaseModel):
    """Creator-supplied entity extraction; WeKnora receives enabled=True with this payload."""

    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1, max_length=10_000)
    tags: list[_ExtractName] = Field(min_length=1, max_length=50)
    nodes: list[ExtractNodeInput] = Field(min_length=1, max_length=100)
    relations: list[ExtractRelationInput] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def check_graph(self):
        names = [node.name for node in self.nodes]
        if len(set(names)) != len(names):
            raise ValueError("extract node names must be unique")
        known = set(names)
        if not all(rel.node1 in known and rel.node2 in known for rel in self.relations):
            raise ValueError("extract relations must reference declared nodes")
        return self

    def as_weknora(self) -> dict:
        return {
            "enabled": True,
            "text": self.text,
            "tags": list(self.tags),
            "nodes": [{"name": node.name} for node in self.nodes],
            "relations": [{"node1": rel.node1, "type": rel.type, "node2": rel.node2} for rel in self.relations],
        }


class ProviderSelection(BaseModel):
    """What the creator picks for a WeKnora space; WeKnora proves it before creation."""

    model_config = ConfigDict(extra="forbid", strict=True)
    summary_model_id: _ProviderModelId
    embedding_model_id: _ProviderModelId
    vision_model_id: _ProviderModelId
    chunk_size: int = Field(gt=0, le=100_000)
    overlap: int = Field(ge=0)
    extract_template_kb_id: _ProviderModelId | None = None
    extract_config: ExtractConfigInput | None = None
    # Splitter behaviour beyond size/overlap. These were consumed downstream
    # (`provider_provision_runtime._preset` reads them via getattr) and sent by
    # the creation form, but were absent here — under `extra="forbid"` the whole
    # request was rejected with 422, which the client rendered as "the model or
    # preset was not verified". Optional with WeKnora's own defaults so the
    # department batch caller, which omits them, keeps working.
    #
    # Only the *shape* is pinned here. The bounds (strategy vocabulary, separator
    # count and byte length, parent/child relationship) live in
    # `provider_provisioning.chunking_fields`, which is the single authority the
    # provisioning path already enforces; repeating those numbers here would be a
    # second source of truth that drifts silently.
    chunk_strategy: str = ""
    separators: list[str] = Field(default_factory=lambda: list(DEFAULT_SEPARATORS))
    parent_child: bool = False
    parent_chunk_size: int = 4096
    child_chunk_size: int = 384

    @model_validator(mode="after")
    def check_uses(self):
        if self.overlap >= self.chunk_size:
            raise ValueError("overlap must be smaller than chunk_size")
        if len({self.summary_model_id, self.embedding_model_id, self.vision_model_id}) != 3:
            raise ValueError("summary, embedding and vision models must differ")
        if (self.extract_template_kb_id is None) == (self.extract_config is None):
            raise ValueError("provide exactly one of extract_template_kb_id or extract_config")
        return self


class CreationSettingsPreviewReq(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    provider_key: Literal["weknora"]
    provider_selection: ProviderSelection


class KnowledgeSpaceCreateReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_key: Literal["native", "weknora"] = "native"
    preset_summary: dict | None = None
    provider_selection: ProviderSelection | None = None
    name: str = Field(..., max_length=200, description="Knowledge Space Name")
    description: str | None = Field(None, description="Knowledge Space Description")
    icon: str | None = Field(None, description="Icon Object Name")
    auth_type: AuthTypeEnum = Field(AuthTypeEnum.PUBLIC, description="Authentication Type")
    is_released: bool = Field(default=False, description="Knowledge Space Status")
    auto_tag_enabled: bool = Field(default=False, description="Whether uploaded files participate in auto tagging")
    auto_tag_library_id: int | None = Field(default=None, description="Bound knowledge-space tag library ID")
    auto_tag_custom_tags: list[str] | None = Field(
        default=None,
        description=(
            "Custom auto-tag list for this space; mutually exclusive with "
            "auto_tag_library_id. When provided, a private tag library is "
            "upserted server-side."
        ),
    )
    creation_request_id: str | None = Field(default=None, min_length=1, max_length=64)
    initial_permissions: InitialPermissionsRequest | None = None
    embedding_model_id: int | None = Field(default=None, gt=0, strict=True)
    processing_defaults: ProcessingDefaults | None = None

    @model_validator(mode="after")
    def require_request_id_for_initial_permissions(self):
        if self.initial_permissions is not None and self.creation_request_id is None:
            raise ValueError("initial_permissions requires creation_request_id")
        return self


class KnowledgeSpaceCreateResp(KnowledgeBase):
    id: int
    initial_permission_result: InitialPermissionApplyResult | None = None


class KnowledgeSpaceInfoResp(KnowledgeBase):
    id: int = Field(..., description="Knowledge Space ID")
    is_pinned: bool = Field(default=False, description="Knowledge Space pinned by current user or not")
    user_name: str = Field(default="", description="Knowledge Space creator name")
    actions: list[str] | None = Field(
        default=None,
        description=(
            "On /info, an entry access hint only: ['visible'] for content access, "
            "[] for preview-only access. Full actions come from the resource my-permissions endpoint. "
            "Other space listings may leave this field unset."
        ),
    )
    avatar: str | None = Field(default=None, description="Knowledge Space creator avatar")
    follower_num: int = Field(1, description="Follower Number")
    file_num: int = Field(1, description="Total File Number")
    is_followed: bool = Field(default=False, description="Knowledge Space followed by current user or not")
    is_pending: bool = Field(default=False, description="Knowledge Space pending or not")
    subscription_status: SpaceSubscriptionStatusEnum = Field(
        default=SpaceSubscriptionStatusEnum.NOT_SUBSCRIBED,
        description="Current user subscription status",
    )
    user_role: UserRoleEnum | None = Field(default=None, description="Knowledge Space user role")
    space_kind: Literal["normal", "department"] = Field(default="normal", description="Knowledge space kind")
    department_id: int | None = Field(default=None, description="Bound department id for department spaces")
    department_name: str | None = Field(default=None, description="Bound department name for department spaces")
    approval_enabled: bool | None = Field(default=None, description="Whether department-space uploads require approval")
    sensitive_check_enabled: bool | None = Field(
        default=None,
        description="Whether department-space uploads require content safety check",
    )
    is_hidden: bool | None = Field(
        default=None,
        description="Whether the department space is hidden from the management list (data preserved)",
    )
    auto_tag_mode: Literal["library", "custom"] = Field(
        default="library",
        description="Discriminator: 'library' for an admin-managed tag library, 'custom' for a private library backed by user-entered tags.",
    )
    auto_tag_custom_tags: list[str] | None = Field(
        default=None,
        description="Populated only when auto_tag_mode == 'custom'; mirrors the private library's tag list.",
    )


class KnowledgeSpaceUpdateReq(BaseModel):
    name: str | None = Field(None, max_length=200, description="Knowledge Space Name")
    description: str | None = Field(None, description="Knowledge Space Description")
    icon: str | None = Field(None, description="Icon Object Name")
    auth_type: AuthTypeEnum | None = Field(None, description="Authentication Type")
    is_released: bool | None = Field(default=None, description="Omit to preserve the existing release state")
    auto_tag_enabled: bool | None = Field(
        default=None, description="Whether uploaded files participate in auto tagging"
    )
    auto_tag_library_id: int | None = Field(default=None, description="Bound knowledge-space tag library ID")
    auto_tag_custom_tags: list[str] | None = Field(
        default=None,
        description=(
            "Custom auto-tag list for this space; mutually exclusive with "
            "auto_tag_library_id. When provided, a private tag library is "
            "upserted server-side."
        ),
    )


class DepartmentKnowledgeSpaceBatchItem(BaseModel):
    department_id: int = Field(..., description="Department.id")
    name: str | None = Field(None, max_length=200, description="Optional custom space name")
    description: str | None = Field(None, description="Optional custom space description")
    icon: str | None = Field(None, description="Optional icon object name")
    auth_type: AuthTypeEnum | None = Field(None, description="Optional auth type override")
    is_released: bool | None = Field(None, description="Optional release override")


class DepartmentProviderPreviewReq(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    department_id: int = Field(gt=0, le=2**63 - 1)
    provider_selection: ProviderSelection


class DepartmentProviderBatchStatusReq(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    request_key: str = Field(min_length=1, max_length=120)
    department_ids: list[Annotated[int, Field(gt=0, le=2**63 - 1)]] = Field(min_length=1, max_length=200)


class DepartmentKnowledgeSpaceBatchCreateReq(BaseModel):
    provider_key: Literal["native", "weknora"] = "native"
    request_key: str | None = Field(default=None, min_length=1, max_length=120)
    preset_summary: dict | None = None
    provider_selection: ProviderSelection | None = None
    items: list[DepartmentKnowledgeSpaceBatchItem] = Field(
        default_factory=list,
        description="Department knowledge space batch create items",
    )


class DepartmentKnowledgeSpaceVisibilityReq(BaseModel):
    department_ids: list[int] = Field(
        default_factory=list,
        description="Department ids whose knowledge space visibility is toggled",
    )
    is_hidden: bool = Field(
        ...,
        description="True hides the department spaces from the management list; False restores them",
    )


class FolderCreateReq(BaseModel):
    name: str = Field(..., description="Folder Name")
    parent_id: int | None = Field(None, description="Parent Folder ID")


class FolderRenameReq(BaseModel):
    name: str = Field(..., description="New Folder Name")


class FileCreateReq(BaseModel):
    upload_context: UploadContext | None = None
    file_path: list[str] = Field(..., description="File Path")
    parent_id: int | None = Field(None, description="Parent Folder ID")
    overrides: ProcessingOverrides | None = None

    @field_validator("overrides", mode="before")
    @classmethod
    def require_integer_override_flags(cls, value):
        # Literal[0, 1] also accepts Python booleans/floats by equality.
        # This new public wire accepts integer flags, as the rule UI emits.
        if isinstance(value, dict):
            for group, names in (
                ("document", ("retain_images", "force_ocr", "enable_formula", "filter_page_header_footer")),
                ("table", ("append_header",)),
            ):
                rules = value.get(group)
                if isinstance(rules, dict):
                    for name in names:
                        flag = rules.get(name)
                        if flag is not None and type(flag) is not int:
                            raise ValueError("processing override flags must be integer 0 or 1")
        return value


class WebLinkCreateReq(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048, description="Web link URL")
    title: str | None = Field(None, max_length=200, description="Optional display title")
    parent_id: int | None = Field(None, description="Parent Folder ID")
    overwrite: bool = Field(default=False, description="Overwrite existing duplicate web link")


class FileRenameReq(BaseModel):
    name: str = Field(..., description="New File Name")


class FolderUploadItem(BaseModel):
    """F034 §5.5 folder upload: one already-uploaded file body + its relative path."""

    file_path: str = Field(..., description="MinIO path returned by the upload endpoint")
    relative_path: str = Field(..., description="Path relative to the drop point, e.g. 'Top/Sub/a.pdf'")
    # Client-reported size, used only for the batch-level capacity pre-check
    # (all-or-nothing UX). The authoritative per-file quota check still runs
    # during registration (add_file).
    size: int = Field(0, ge=0, description="File size in bytes")


class FolderUploadReq(BaseModel):
    upload_context: UploadContext | None = None
    overrides: ProcessingOverrides | None = None
    parent_id: int | None = Field(None, description="Target folder id; None = space root")
    items: list[FolderUploadItem] = Field(..., min_length=1, description="Files with relative paths")


class MoveItem(BaseModel):
    id: int = Field(..., description="File or folder id")
    type: str = Field(..., description="'file' or 'folder'")


class FileMoveReq(BaseModel):
    """F034 move request. target_space_id == path space_id ⇒ same-space move."""

    items: list[MoveItem] = Field(..., description="Files/folders to move")
    target_space_id: int = Field(..., description="Destination space id")
    target_folder_id: int | None = Field(None, description="Destination folder id; None = space root")
    skip_invalid: bool = Field(False, description="Move the valid items and report the rest instead of rejecting all")


class FileEncodingUpdateReq(BaseModel):
    encoding: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description="New file encoding (free text, 1-64 chars)",
    )


class BatchDeleteReq(BaseModel):
    file_ids: list[int] = Field(default_factory=list, description="List of file IDs to delete")
    folder_ids: list[int] = Field(default_factory=list, description="List of folder IDs to delete")


class BatchDownloadReq(BaseModel):
    file_ids: list[int] = Field(default_factory=list, description="List of file IDs to download")
    folder_ids: list[int] = Field(default_factory=list, description="List of folder IDs to download")


class ChatReq(BaseModel):
    model_config = ConfigDict(validate_by_alias=True, validate_by_name=True)

    query: str = Field(..., description="User Query")
    model_id: int = Field(..., alias="modelId", description="Selected LLM model ID")


class ChatFolderReq(ChatReq):
    folder_id: int = Field(default=0, description="Folder ID")
    chat_id: str = Field(..., description="Chat ID")
    tags: list[dict] | None = Field(None, description="List of Tag info for filtering")


class KnowledgeChatSessionResponse(BaseModel):
    """Public knowledge-chat session shape; excludes the internal entry override."""

    model_config = ConfigDict(from_attributes=True)

    chat_id: str
    name: str | None = None
    flow_id: str
    flow_type: int
    flow_name: str
    flow_description: str | None = None
    flow_logo: str | None = None
    user_id: int
    tenant_id: int | None = None
    api_subject_type: str | None = None
    api_subject_id: int | None = None
    external_user_id: str | None = None
    group_ids: list[int] | None = None
    is_delete: bool | None = None
    like: int | None = None
    dislike: int | None = None
    copied: int | None = None
    sensitive_status: int
    create_time: datetime | None = None
    update_time: datetime | None = None


class SubscribeSpaceResp(BaseModel):
    status: str = Field(..., description="Subscription status: 'subscribed' or 'pending'")
    space_id: int = Field(..., description="Knowledge Space ID")


class SpaceListReq(BaseModel):
    parent_id: int | None = Field(None, description="Parent Folder ID; omit for root level")
    page: int = Field(1, ge=1, description="Page number (1-indexed)")
    page_size: int = Field(20, ge=1, le=200, description="Items per page")


class KnowledgeSpaceFileResponse(KnowledgeFileRead):
    """Knowledge Space File Response"""

    old_file_level_path: str | None = Field(None, description="Old File Level Path")
    approval_request_id: int | None = Field(None, description="Approval request id for pending uploads")
    approval_status: str | None = Field(None, description="Approval status for pending uploads")
    approval_reason: str | None = Field(None, description="Approval or safety reject reason")
    is_pending_approval: bool = Field(default=False, description="Whether the file is still pending approval")
    # Version management fields (populated by list_space_children when version feature is enabled)
    version_no: int | None = Field(default=None, description="Primary version number for multi-version docs")
    is_multi_version: bool = Field(default=False, description="Whether this file's logical document has >1 version")
    has_similar: bool = Field(
        default=False,
        description="Whether this file has unresolved similar candidates (similar_status == 1)",
    )
