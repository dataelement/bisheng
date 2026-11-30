from typing import Any, Literal

from pydantic import BaseModel

from bisheng.common.constants.enums.telemetry import ApplicationTypeEnum, BaseTelemetryTypeEnum, StatusEnum


class BaseEventData(BaseModel):
    """All event-specific data models should inherit from this base class for type constraints."""

    @property
    def event_name(self) -> BaseTelemetryTypeEnum:
        return self._event_name


class UserLoginEventData(BaseEventData):
    """Data model for user login events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.USER_LOGIN

    method: str


class NewMessageSessionEventData(BaseEventData):
    """Data model for new message session events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.NEW_MESSAGE_SESSION

    session_id: str
    # Apply type
    app_type: ApplicationTypeEnum
    # Application name
    app_name: str
    # Applicationsid
    app_id: str
    # Conversation Source                PlatformsAPI
    source: Literal["platform", "api"]


class ToolInvocationEventData(BaseEventData):
    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.TOOL_INVOKE

    app_id: str
    app_name: str
    app_type: ApplicationTypeEnum
    tool_id: int
    tool_name: str
    tool_type: int  # What type of tools, such as:API、MCPPreset.
    status: StatusEnum


class DeleteMessageSessionEventData(BaseEventData):
    """Data model for delete message session events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.DELETE_MESSAGE_SESSION

    session_id: str


class NewApplicationEventData(BaseEventData):
    """Data model for new application events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.NEW_APPLICATION

    app_id: str
    app_name: str
    app_type: ApplicationTypeEnum


class NewKnowledgeBaseEventData(BaseEventData):
    """Data model for new knowledge base events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.NEW_KNOWLEDGE_BASE

    kb_id: int
    kb_name: str
    kb_type: int


class FileParseEventData(BaseEventData):
    """Data model for file parse events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.FILE_PARSE

    parse_type: str
    status: Literal["success", "failed", "parse_failed"]
    app_type: ApplicationTypeEnum


class MessageFeedbackEventData(BaseEventData):
    """Data model for message feedback events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.MESSAGE_FEEDBACK

    message_id: int
    operation_type: Literal["like", "dislike", "copy"]

    app_id: str
    app_name: str
    app_type: ApplicationTypeEnum


class ModelInvokeEventData(BaseEventData):
    """Data model for model invoke events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.MODEL_INVOKE

    model_id: int
    model_name: str
    model_type: str
    model_server_id: int
    model_server_name: str

    app_id: str
    app_name: str
    app_type: ApplicationTypeEnum

    start_time: int
    end_time: int
    first_token_cost_time: int  # ms

    status: StatusEnum
    is_stream: bool
    input_token: int  # MasukkantokenQuantity
    output_token: int  # OutputtokenQuantity
    cache_token: int  # CeacletokenQuantity
    total_token: int  # TotaltokenQuantity


class ApplicationAliveEventData(BaseEventData):
    """Data model for websocket alive events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.APPLICATION_ALIVE

    app_id: str
    app_name: str
    app_type: ApplicationTypeEnum

    chat_id: str | None

    start_time: int
    end_time: int


class ApplicationProcessEventData(BaseEventData):
    """Data model for application invoke events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.APPLICATION_PROCESS

    app_id: str
    app_name: str
    app_type: ApplicationTypeEnum

    chat_id: str | None

    start_time: int
    end_time: int
    process_time: int


class PortalEventData(BaseEventData):
    source_app: str
    scene: str
    entry_point: str
    resource_type: str = "document"
    status: Literal["success"] = "success"
    space_id: int | str | None = None
    file_id: int | str | None = None
    target_space_id: int | str | None = None
    source_space_id: int | str | None = None
    source_file_id: int | str | None = None
    conversation_id: str | None = None
    content_stat_schema_version: int | None = None
    content_stat_local_date: str | None = None
    content_stat_daily_id: str | None = None
    content_stat_snapshot: dict[str, Any] | None = None


class PortalFavoriteEventData(PortalEventData):
    """Data model for Shougang portal favorite success events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.PORTAL_FAVORITE


class PortalQaEventData(PortalEventData):
    """One portal QA attempt. Missing status on old events means success."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.PORTAL_QA
    question_id: str | None = None
    status: Literal["success", "failed"] = "success"


class PortalQaCitationEventData(PortalEventData):
    """A knowledge file marked in a portal QA or writing answer. Does not count as a question."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.PORTAL_QA_CITATION


class PortalDocumentReadEventData(PortalEventData):
    """Data model for Shougang portal document preview/read success events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.PORTAL_DOCUMENT_READ

    recommendation_scene: Literal["personalized_v1", "latest_selected"] | None = None


class PortalDocumentDownloadEventData(PortalEventData):
    """Data model for Shougang portal document download events."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.PORTAL_DOCUMENT_DOWNLOAD


class PortalSearchEventData(PortalEventData):
    """Explicit user search; identity, tenant and timestamp live on the base event."""

    _event_name: BaseTelemetryTypeEnum = BaseTelemetryTypeEnum.PORTAL_SEARCH

    query: str
    normalized_query: str
