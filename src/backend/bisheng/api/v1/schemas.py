from copy import deepcopy
from datetime import datetime
from enum import Enum
from typing import Any, Generic, Literal, TypeVar, Union

from langchain_classic.docstore.document import Document
from orjson import orjson
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema
from bisheng.database.models.assistant import AssistantBase
from bisheng.database.models.flow import FlowCreate, FlowRead, FlowType
from bisheng.database.models.message import ChatMessageRead
from bisheng.database.models.tag import Tag
from bisheng.knowledge.domain.models.knowledge import KnowledgeRead
from bisheng.knowledge.domain.schemas.knowledge_rag_schema import Metadata
from bisheng.tool.domain.models.gpts_tools import GptsToolsRead


class CaptchaInput(BaseModel):
    captcha_key: str
    captcha: str


class ChunkInput(BaseModel):
    knowledge_id: int
    documents: list[Document] = Field(..., min_length=1)

    @field_validator("documents")
    @classmethod
    def first_document_names_the_file(cls, documents: list[Document]) -> list[Document]:
        # documents[0].metadata.source becomes the stored file name.
        source = (documents[0].metadata or {}).get("source")
        if not isinstance(source, str) or not source.strip():
            raise ValueError("documents[0].metadata.source is required and must be a non-empty file name")
        return documents


class BuildStatus(Enum):
    """Status of the build."""

    SUCCESS = "success"
    FAILURE = "failure"
    STARTED = "started"
    IN_PROGRESS = "in_progress"


class GraphData(BaseModel):
    """Data inside the exported flow."""

    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]


class ExportedFlow(BaseModel):
    """Exported flow from bisheng."""

    description: str
    name: str
    id: str
    data: GraphData


class InputRequest(BaseModel):
    input: str = Field(description="question or command asked LLM to do")


class TweaksRequest(BaseModel):
    tweaks: dict[str, dict[str, str]] | None = Field(default_factory=dict, description="List of dictionaries")


class UpdateTemplateRequest(BaseModel):
    template: dict


# Create generic variables
DataT = TypeVar("DataT")


class UnifiedResponseModel(BaseModel, Generic[DataT]):
    """Unified Response Model"""

    status_code: int
    status_message: str
    data: DataT = None


def resp_200(data: Union[list, dict, str, Any] = None, message: str = "SUCCESS") -> UnifiedResponseModel:
    """Success code"""
    return UnifiedResponseModel(status_code=200, status_message=message, data=data)
    # return data


def resp_500(
    code: int = 500, data: Union[list, dict, str, Any] = None, message: str = "BAD REQUEST"
) -> UnifiedResponseModel:
    """Wrong logical response"""
    return UnifiedResponseModel(status_code=code, status_message=message, data=data)


class ProcessResponse(BaseModel):
    """Process response schema."""

    result: Any = None
    # task: Optional[TaskResponse] = None
    session_id: str | None = None
    backend: str | None = None


class ChatInput(BaseModel):
    message_id: int
    comment: str = None
    liked: int = 0


class AddChatMessages(BaseModel):
    """Add a pair of chat messages."""

    flow_id: str  # Skills or assistantsID
    chat_id: str  # SessionsID
    human_message: str = None  # User Questions
    answer_message: str = None  # Execution Status


class ChatList(BaseModel):
    """Chat message list."""

    name: str = None
    flow_name: str = None
    flow_description: str = None
    flow_id: str = None
    chat_id: str = None
    create_time: datetime = None
    update_time: datetime = None
    flow_type: int = None
    latest_message: ChatMessageRead | None = None
    logo: str | None = None


class ChatListGroup(BaseModel):
    """Chat list grouped by time dimension."""

    group_name: str = Field(description='Group display name, e.g. "今天", "昨天", "2025"')
    group_key: str = Field(description='Group identifier, e.g. "today", "yesterday", "year_2025"')
    sessions: list[ChatList] = Field(default_factory=list, description="List of chat sessions in this group")


class FlowGptsOnlineList(BaseModel):
    id: str = Field("Uniqueness quantificationID")
    name: str = None
    desc: str = None
    logo: str = None
    create_time: datetime = None
    update_time: datetime = None
    flow_type: str = None  # flow: Skill assistant: gptsassistant
    count: int = 0


class ChatMessage(BaseModel):
    """Chat message schema."""

    is_bot: bool = False
    message: Union[str, None, dict, list] = ""
    type: str = "human"
    category: str = "processing"  # system processing answer tool
    intermediate_steps: str | None = None
    files: list | None = []
    user_id: int | None = None
    message_id: int | str | None = None
    source: int | None = 0
    sender: str | None = None
    receiver: dict | None = None
    liked: int = 0
    extra: str | dict | None = "{}"
    flow_id: str | None = None
    chat_id: str | None = None


class ChatResponse(ChatMessage):
    """Chat response schema."""

    intermediate_steps: str | None = ""
    is_bot: bool | int = True
    category: str = "processing"
    citations: list[CitationRegistryItemSchema] | None = None
    citation_registry_items: list[CitationRegistryItemSchema] | None = None

    @field_validator("type")
    @classmethod
    def validate_message_type(cls, v):
        """
        end_cover: End & Overwrite Previousmessage
        """
        if v not in ["start", "stream", "end", "error", "info", "file", "begin", "close", "end_cover", "over"]:
            raise ValueError("type must be start, stream, end, error, info, or file")
        return v


class FileResponse(ChatMessage):
    """File response schema."""

    data: Any = None
    data_type: str
    type: str = "file"
    is_bot: bool = True

    @field_validator("data_type")
    @classmethod
    def validate_data_type(cls, v):
        if v not in ["image", "csv"]:
            raise ValueError("data_type must be image or csv")
        return v


class FlowListCreate(BaseModel):
    flows: list[FlowCreate]


class FlowListRead(BaseModel):
    flows: list[FlowRead]


class InitResponse(BaseModel):
    flowId: str


class BuiltResponse(BaseModel):
    built: bool


class UploadFileResponse(BaseModel):
    """Upload file response schema."""

    flowId: str | None = None
    file_path: str
    relative_path: str | None = None  # minioRelative path, i.e.object_name
    preview_upload_ref: str | None = None
    file_name: str | None = None
    repeat: bool = False  # Duplicate in Knowledge Base
    repeat_file_name: str | None = None  # Returns the file name of a duplicate file if it is a duplicate
    repeat_update_time: datetime | None = None  # Returns the update time of a duplicate file if it is a duplicate
    # Poster frame for a video upload, so the chat bubble that shows the
    # attachment has a thumbnail instead of a bare extension card.
    cover_filepath: str | None = None


class StreamData(BaseModel):
    event: str
    data: dict | str

    def __str__(self) -> str:
        if isinstance(self.data, dict):
            return f"event: {self.event}\ndata: {orjson.dumps(self.data).decode()}\n\n"
        return f"event: {self.event}\ndata: {self.data}\n\n"


class CreateComponentReq(BaseModel):
    name: str = Field(max_length=50, description="Component Name")
    data: Any = Field(default="", description="Component Data")
    description: str | None = Field(default="", description="DESCRIPTION")


class CustomComponentCode(BaseModel):
    code: str
    field: str | None = None
    frontend_node: dict | None = None


class AssistantCreateReq(BaseModel):
    name: str = Field(max_length=50, description="The assistant name.")
    # Optional: an empty prompt is written later in the config page, without auto-generation
    prompt: str = Field("", max_length=1000, description="Helper Prompt")
    logo: str = Field(description="logoRelative address of the file")


class AssistantUpdateReq(BaseModel):
    id: str = Field(description="assistantID")
    skill_ids: list[int] | None = Field(default=None, description="Configured skills: omitted retains, empty clears")
    name: str | None = Field("", description="The assistant name. Leave empty to not update")
    desc: str | None = Field("", description="Assistant description Leave empty to not update")
    logo: str | None = Field("", description="logoRelative address of the file, empty to not update")
    prompt: str | None = Field("", description="Visible to Userprompt, Leave empty to not update")
    guide_word: str | None = Field("", description="Ice Breaker  Leave empty to not update")
    guide_question: list | None = Field([], description="Guided Question List, Leave empty to not update")
    model_name: str | None = Field("", description="Selected model name, Leave empty to not update")
    temperature: float | None = Field(None, description="Model Temperature, Do not pass or do not update")
    max_token: int | None = Field(32000, description="MaxtokenQuantity Do not pass or do not update")

    tool_list: list[int] | None = Field(
        default=None,
        description="Tools for assistantsIDVertical,An empty list empties the bound tool forNonethen do not update",
    )
    flow_list: list[str] | None = Field(
        default=None,
        description="Assistant's SkillsIDVertical,An empty list clears the bound skills forNonethen do not update",
    )
    knowledge_list: list[int] | None = Field(
        default=None, description="The knowledge base uponIDlist, forNonethen do not update"
    )
    knowledge_auth: bool | None = Field(
        default=None,
        description="F041: 用户知识库权限校验 — ON filters knowledge-space retrieval by the runtime "
        "user's view_file, OFF by the config author's; None = do not update",
    )
    data_source_config: dict | None = Field(
        default=None, description="F017: selected data source; omitted = do not update, null or {} = remove"
    )
    memory_enabled: bool | None = Field(
        default=None, description="F132: long-term memory switch of this assistant; None = do not update"
    )

    @field_validator("model_name", mode="before")
    @classmethod
    def convert_model_name(cls, v):
        return str(v)


class AssistantSimpleInfo(BaseModel):
    id: str
    name: str
    desc: str
    logo: str
    user_id: int
    user_name: str
    status: int
    flow_type: int | None = None
    write: bool | None = Field(default=False)
    group_ids: list[int] | None = None
    tags: list[Tag] | None = None
    create_time: datetime
    update_time: datetime


class AssistantReferenceView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    slot_key: str
    target_type: Literal["model", "knowledge_space", "knowledge_file"]
    target_id: str
    state: Literal["valid", "deleting", "invalid_deleted", "invalid_legacy", "invalid_scope", "invalid_missing"]
    is_valid: bool


class AssistantInfo(AssistantBase):
    skill_bindings: list[dict] = Field(default_factory=list, description="Server-owned skill selection summaries")
    source_invalid_reason: str | None = Field(
        default=None, description="Invalid saved configuration requiring explicit repair"
    )
    tool_list: list[GptsToolsRead] = Field(default_factory=list, description="Tools for assistantsIDVertical")
    flow_list: list[FlowRead] = Field(default_factory=list, description="Skills for assistantsIDVertical")
    knowledge_list: list[KnowledgeRead] = Field(default_factory=list, description="The knowledge base uponIDVertical")
    knowledge_ids: list[int] = Field(
        default_factory=list, description="Original configured knowledge IDs, including invalid selections"
    )
    reference_states: list[AssistantReferenceView] | None = Field(
        default=None, description="Inspected reference facts; null when a write response has not read them"
    )
    can_share: bool = Field(
        default=False,
        description="Current user may create an app share link",
    )


class FlowVersionCreate(BaseModel):
    name: str | None = Field(default=None, description="Version Name")
    description: str | None = Field(default=None, description="Version description")
    data: dict | None = Field(default=None, description="Skill Version Node Data Data")
    original_version_id: int | None = Field(default=None, description="Version Source VersionID")
    flow_type: int | None = Field(default=FlowType.WORKFLOW.value, description="Type of version")  # 10:new Version


class FlowCompareReq(BaseModel):
    inputs: Any = Field(default=None, description="Inputs Required for Skill Run")
    question_list: list[str] = Field(default_factory=list, description="TestcaseVertical")
    version_list: list[int] = Field(default_factory=list, description="Compare VersionsIDVertical")
    node_id: str = Field(default=None, description="The nodes that need to be compared are uniqueID")
    thread_num: int | None = Field(default=1, description="Compare Threads")


class DeleteToolTypeReq(BaseModel):
    tool_type_id: int = Field(description="Tool category to deleteID")


class GroupAndRoles(BaseModel):
    group_id: int
    role_ids: list[int]


class CreateUserReq(BaseModel):
    user_name: str = Field(max_length=128, description="Nickname; new values use the identity policy")
    external_id: str | None = Field(default=None, max_length=255, description="Login account; immutable after creation")
    password: str = Field(description="Passwords")
    group_roles: list[GroupAndRoles] = Field(
        default_factory=list,
        description="Optional user groups and roles; roles default to normal user when empty",
    )


class OpenAIChatCompletionReq(BaseModel):
    messages: list[dict] = Field(
        ..., description="Chat message list, only supporteduser、assistant。systemUse data from within the database"
    )
    model: str = Field(..., description="The only assistantID")
    n: int = Field(
        default=1,
        description="Number of answers returned, The assistant side defaults to1, multiple answers are not supported at this time",
    )
    stream: bool = Field(default=False, description="Whether to turn on streaming replies")
    temperature: float = Field(
        default=0.0, description="Model Temperature, Incoming0or don't post means don't overwrite"
    )
    tools: list[dict] = Field(
        default_factory=list,
        description="Tools List, The assistant is temporarily unsupported, use the configuration of the assistant",
    )


class OpenAIChoice(BaseModel):
    index: int = Field(..., description="Index of options")
    message: dict = Field(default=None, description="The corresponding message content matches the format of the input")
    finish_reason: str = Field(default="stop", description="End Reason, Assistants onlystop")
    delta: dict = Field(default=None, description="counterpart&apos;sopenaiStreaming Return Message Content")


class OpenAIChatCompletionResp(BaseModel):
    id: str = Field(..., description="The only one requestedID")
    object: str = Field(default="chat.completion", description="Type of posts to return.")
    created: int = Field(default=..., description="Returned creation timestamp")
    model: str = Field(..., description="returned model, corresponding to the assistant'sid")
    choices: list[OpenAIChoice] = Field(..., description="Back to answers list")
    usage: dict = Field(default=None, description="Various of concerntokenQuantity, Assistant This value is empty")
    system_fingerprint: str | None = Field(default=None, description="System Fingerprint")


class Icon(BaseModel):
    enabled: bool
    image: str | None = None
    relative_path: str | None = None


class WSModel(BaseModel):
    realtime: bool = False
    key: str | None = None
    id: str
    name: str | None = None
    displayName: str | None = None
    provider_id: str | None = None
    provider_name: str | None = None
    # Optional one-line intro shown under the model name in the workspace
    # model picker; hidden when empty. Length capped to keep the dropdown tidy.
    description: str | None = Field(default=None, max_length=50)
    visual: bool | None = False


class WSPrompt(BaseModel):
    enabled: bool
    prompt: str | None = None


# v2.5 Agent Mode: Available Tool Group (shape mirrors LinSight linsight_config.tools).
# The daily-chat input bar resolves individual tools from `children[]`; the parent
# row only stores display metadata and per-group `default_checked`.
class ToolConfig(BaseModel):
    """Available tool group item for the daily-chat Agent input bar."""

    id: int = Field(description="GptsToolsType.id (parent type id)")
    name: str = Field(description="Display name shown in the UI")
    is_preset: int | None = Field(default=None, description="0=custom, 1=builtin, 2=mcp")
    description: str | None = Field(default=None)
    default_checked: bool = Field(default=False, description="Initial checked state for new sessions")
    # F005: hidden from every end-user picker and added to every workbench send
    # (for users with visibility permission). Mutually exclusive with ``default_checked``.
    auto_enabled: bool = Field(default=False, description="Auto-enabled: hidden from users, always on")
    children: list[dict] = Field(default_factory=list, description="Selected leaf tools: [{id, name, tool_key, desc}]")

    @model_validator(mode="after")
    def _auto_enabled_excludes_default_checked(self) -> "ToolConfig":
        if self.auto_enabled and self.default_checked:
            self.default_checked = False
        return self


# v2.5 Agent Mode: Configured Organizational Knowledge Base Items
class OrgKbConfig(BaseModel):
    """Configured organization knowledge base. Every one starts selected in a new session (F005)."""

    id: int = Field(description="Knowledge.id")
    name: str = Field(description="Knowledge-base display name")
    type: int | None = Field(default=None, description="Knowledge type: 0=doc, 1=qa")
    show_in_composer: bool = Field(
        default=True,
        description="Show a tag for it in the composer; hidden ones are still selected and sent",
    )
    sort_order: int = Field(default=0, description="Display order (ascending)")


# linsight Configuration
class LinsightConfig(BaseModel):
    """
    Ideas Management Configuration
    """

    model_config = ConfigDict(validate_by_alias=True, validate_by_name=True)

    linsight_entry: bool = Field(default=True, description="Whether to open the Ideas entrance")
    input_placeholder: str = Field(..., description="Input Box Prompt")
    tools: list[dict] | None = Field(default=None, description="List of optional tools for Ideas")
    tab_display_name: str | None = Field(default="Linsight", description="Tab Display Name")


class WelcomeExample(BaseModel):
    """One example on the chat landing page; clicking it fills the composer."""

    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=50)
    prompt: str = Field(min_length=1, max_length=5000)
    deepResearch: bool = Field(default=False, description="Switch to deep research when picked")
    icon: str | None = Field(default=None, max_length=32, description="Glyph name; empty = chosen by the client")


class WelcomeExamplesConfig(BaseModel):
    enabled: bool = True
    items: list[WelcomeExample] | None = Field(
        default=None, max_length=20, description="None = the client's built-in, localized examples"
    )


# Daily Chat Configuration
class WorkstationConfig(BaseModel):
    model_config = ConfigDict(validate_by_alias=True, validate_by_name=True, validate_assignment=True)

    tabDisplayName: str | None = Field(default="", alias="tabDisplayName", description="Tab Display Name")
    # F028: no longer read; kept so saved workbench settings still load.
    maxTokens: int | None = Field(default=15000, description="Deprecated, unused (F028)")
    sidebarIcon: Icon | None = None
    assistantIcon: Icon | None = None
    welcomeMessage: str | None = Field(default="")
    functionDescription: str | None = Field(default="")
    inputPlaceholder: str | None = ""
    models: Union[list[WSModel], str] | None = None
    # --- Legacy: kept for backward compatibility during rollout ---
    webSearch: WSPrompt | None = None  # DEPRECATED, superseded by `tools`
    knowledgeBase: WSPrompt | None = None
    fileUpload: WSPrompt | None = None
    # F035 (v2.6): gate for the client 添加技能 (Add Skill) entry. Defaults to
    # off — the entry only shows in the input when admin enables it.
    skillEntry: WSPrompt | None = None
    # F004 决策 15: the administrator's persona and business requirements, layered
    # first in the system prompt of both daily chat and deep research. Replaces the
    # legacy ``systemPrompt`` key, which is ignored and dropped on the next save.
    customSystemPrompt: str | None = None
    # --- v2.5 Agent-mode additions ---
    tools: list[ToolConfig] | None = Field(
        default=None,
        description="Available tools for the chat input bar (max 20 enforced by UI)",
    )
    orgKbs: list[OrgKbConfig] | None = Field(
        default=None,
        description="Configured organization knowledge bases surfaced in the PlusMenu",
    )
    applicationCenterWelcomeMessage: str | None = Field(
        default="",
        max_length=1000,
        description="App Center Welcome Message",
    )
    applicationCenterDescription: str | None = Field(
        default="",
        max_length=1000,
        description="App Center Description",
    )
    recommendedApps: list[str] | None = Field(
        default=None, description="Ordered list of recommended app IDs configured by admin"
    )
    welcomeExamples: WelcomeExamplesConfig | None = Field(
        default=None, description="Examples on the chat landing page; None = shown with the built-in list"
    )
    # Client workbench sidebar entry names. Empty means the client falls back to
    # its localized default ("首页" / "应用"). The app-center name lives here
    # because the 应用 tab shares this daily config record.
    homeMenuDisplayName: str | None = Field(
        default="",
        max_length=20,
        description="Home entry name in the client workbench sidebar; empty = client i18n default",
    )
    appCenterMenuDisplayName: str | None = Field(
        default="",
        max_length=20,
        description="App-center entry name in the client workbench sidebar; empty = client i18n default",
    )


class SubscriptionConfig(BaseModel):
    system_prompt: str | None = Field(default="", description="System Prompt")
    user_prompt: str | None = Field(default="", description="User Prompt")
    max_chunk_size: int | None = Field(default=15000, description="Max chunk size for file chunks")
    feedback_tips: str | None = Field(default="", description="Feedback Tips")
    # Custom display name for the AI assistant on the subscription/channel chat
    # surface. Empty means the client falls back to its localized default ("AI 助手").
    assistant_name: str | None = Field(
        default="", description="AI assistant display name on the subscription surface; empty = client i18n default"
    )
    # Subscription entry name in the client workbench sidebar; empty = client i18n default ("订阅").
    menu_display_name: str | None = Field(
        default="",
        max_length=20,
        description="Subscription entry name in the client workbench sidebar; empty = client i18n default",
    )


class KnowledgeSpaceConfig(BaseModel):
    system_prompt: str | None = Field(default="", description="System Prompt")
    user_prompt: str | None = Field(default="", description="User Prompt")
    max_chunk_size: int | None = Field(default=15000, description="Max chunk size for file chunks")
    auto_tag_visible: bool | None = Field(
        default=False,
        description="Whether the knowledge-space auto-tag UI is visible to users in this tenant",
    )
    # Custom display name for the AI assistant on the knowledge-space chat surface.
    # Empty means the client falls back to its localized default ("AI 助手").
    assistant_name: str | None = Field(
        default="", description="AI assistant display name on the knowledge-space surface; empty = client i18n default"
    )
    # Knowledge-space entry name in the client workbench sidebar; empty = client i18n default ("知识空间").
    menu_display_name: str | None = Field(
        default="",
        max_length=20,
        description="Knowledge-space entry name in the client workbench sidebar; empty = client i18n default",
    )


class ExcelRule(BaseModel):
    _processing_explicit_input: dict = PrivateAttr(default_factory=dict)

    @model_validator(mode="wrap")
    @classmethod
    def capture_processing_input(cls, value, handler):
        raw = (
            {key: deepcopy(item) for key, item in value.items() if key in cls.model_fields and item is not None}
            if isinstance(value, dict)
            else None
        )
        result = handler(deepcopy(value) if isinstance(value, dict) else value)
        if raw is not None:
            result._processing_explicit_input = raw
        return result

    slice_length: int | None = Field(default=10, description="Data Line")
    header_start_row: int | None = Field(default=1, description="Table header start")
    header_end_row: int | None = Field(default=1, description="End of header")
    append_header: int | None = Field(default=1, description="Whether to add a header")


# File Split Request Base Parameters
class FileProcessBase(BaseModel):
    _processing_explicit_input: dict = PrivateAttr(default_factory=dict)

    @model_validator(mode="wrap")
    @classmethod
    def capture_processing_input(cls, value, handler):
        # This wrap runs before the legacy before-validator fills defaults.
        # Only rule fields are retained; paths/callbacks/credentials are not.
        rule_fields = {
            "split_mode",
            "separator",
            "separator_rule",
            "chunk_size",
            "chunk_overlap",
            "hierarchy_level",
            "append_title",
            "max_chunk_size",
            "retain_images",
            "force_ocr",
            "enable_formula",
            "filter_page_header_footer",
            "excel_rule",
        }
        raw = (
            {key: deepcopy(item) for key, item in value.items() if key in rule_fields and item is not None}
            if isinstance(value, dict)
            else None
        )
        result = handler(deepcopy(value) if isinstance(value, dict) else value)
        if raw is not None:
            result._processing_explicit_input = raw
        return result

    knowledge_id: int = Field(..., description="The knowledge base uponID")
    split_mode: Literal["auto", "custom", "hierarchical"] = Field(
        default="auto", description="Document split mode: auto/custom/hierarchical"
    )
    separator: list[str] | None = Field(
        default=None, description="Split text rule, If not passed on, it is the default"
    )
    separator_rule: list[str] | None = Field(
        default=None, description="Segmentation before or after the segmentation rule;before/after"
    )
    chunk_size: int | None = Field(default=1000, description="Split text length, default if not passed")
    chunk_overlap: int | None = Field(default=100, description="Split text overlap length, default if not passed")
    hierarchy_level: int | None = Field(default=3, ge=1, le=6, description="Max hierarchy level to retain")
    append_title: bool | None = Field(default=False, description="Whether to prepend title path to chunk text")
    max_chunk_size: int | None = Field(default=1000, ge=1, description="Max chunk size for hierarchical mode")
    retain_images: int | None = Field(default=1, description="Keep document image")
    force_ocr: int | None = Field(default=0, description="EnableOCR")
    enable_formula: int | None = Field(default=1, description="latexFormula Recognition")
    filter_page_header_footer: int | None = Field(default=0, description="Filter Header Footer")
    excel_rule: ExcelRule | None = Field(default=None, description="excel rule")
    cache: bool | None = Field(
        default=True, description="Whether to fetch data from the cache when previewing the document"
    )

    @model_validator(mode="before")
    @classmethod
    def check_separator_rule(cls, values: Any):
        if values.get("split_mode") is None:
            values["split_mode"] = "auto"
        if not values.get("separator", None):
            values["separator"] = ["\n\n", "\n", "。", "\\."]
        if not values.get("separator_rule", None):
            values["separator_rule"] = ["after" for _ in values["separator"]]
        if values.get("chunk_size", None) is None:
            values["chunk_size"] = 1000
        if values.get("chunk_overlap") is None:
            values["chunk_overlap"] = 100
        if values.get("hierarchy_level") is None:
            values["hierarchy_level"] = 3
        if values.get("append_title") is None:
            values["append_title"] = False
        if values.get("max_chunk_size") is None:
            values["max_chunk_size"] = 1000
        if values.get("filter_page_header_footer") is None:
            values["filter_page_header_footer"] = 0
        if values.get("force_ocr") is None:
            values["force_ocr"] = 1
        if values.get("enable_formula") is None:
            values["enable_formula"] = 1
        if values.get("retain_images") is None:
            values["retain_images"] = 1
        if values.get("excel_rule") is None:
            values["excel_rule"] = ExcelRule()
        if values.get("knowledge_id") is None:
            raise ValueError("knowledge_id is required")

        return values


# File chunked data format
class FileChunk(BaseModel):
    text: str = Field(..., description="Text block Content")
    parse_type: str | None = Field(default=None, description="File parsing type to which the text belongs")
    metadata: Metadata = Field(..., description="Text block metadata")


# Preview File Chunked Content Request Parameters
class PreviewFileChunk(FileProcessBase):
    file_path: str = Field(..., description="FilePath")
    cache: bool = Field(default=True, description="Whether to fetch from cache")
    excel_rule: ExcelRule | None = Field(default=None, description="excel rule")


class UpdatePreviewFileChunk(BaseModel):
    knowledge_id: int = Field(..., description="The knowledge base uponID")
    file_path: str = Field(..., description="FilePath")
    text: str = Field(..., description="Text block Content")
    chunk_index: int = Field(..., description="Text block index, Insidemetadatamile")
    bbox: str | None = Field(default="", description="Text blocksbboxMessage")


class KnowledgeFileOne(BaseModel):
    file_path: str = Field(..., description="FilePath")
    preview_upload_ref: str | None = None
    preview_file_id: int | None = Field(default=None, gt=0)
    preview_source: Literal["original", "converted"] = "original"
    excel_rule: ExcelRule | None = Field(default=None, description="Excel rules")


# Knowledge Base File Processing
class KnowledgeFileProcess(FileProcessBase):
    file_list: list[KnowledgeFileOne] = Field(..., description="List of files")
    callback_url: str | None = Field(default=None, description="Asynchronous Task Callback Address")
    extra: str | None = Field(default=None, description="Additional Information")


# Knowledge Base Re-Segment Adjustment
class KnowledgeFileReProcess(FileProcessBase):
    confirmation_id: str | None = None
    plan_digest: str | None = None
    idempotency_key: str | None = None
    kb_file_id: int = Field(..., description="Knowledge Base FilesID")
    file_path: str = Field(default="", description="FilePath")
    excel_rule: ExcelRule | None = Field(default=None, description="Excel rules")
    callback_url: str | None = Field(default=None, description="Asynchronous Task Callback Address")
    extra: dict | None = Field(default=None, description="Additional Information")


class FrequentlyUsedChat(BaseModel):
    user_link_type: str = Field(..., description="User-associatedtype")
    type_detail: str = Field(..., description="User-associatedtype_id")


class UsedAppPin(BaseModel):
    """Schema for pinning/unpinning used apps"""

    flow_id: str = Field(..., description="Application ID to pin/unpin")


class UpdateKnowledgeReq(BaseModel):
    """Update Knowledge Base Model Request"""

    confirmation_id: str | None = None
    plan_digest: str | None = None
    idempotency_key: str | None = None

    model_id: int = Field(..., description="embeddingModelsID")
    model_type: str | None = Field(
        default=None, description="Model type, when not passed on, it will be based onmodel_idAuto Query"
    )
    knowledge_id: int | None = Field(
        default=None, description="The knowledge base uponID, if empty, update all private repositories"
    )
    knowledge_name: str | None = Field(default=None, description="Library Name")
    description: str | None = Field(default=None, description="KB Description")
