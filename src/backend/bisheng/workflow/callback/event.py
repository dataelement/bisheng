from typing import Any

from pydantic import BaseModel, Field

from bisheng.citation.domain.schemas.citation_schema import CitationRegistryItemSchema


# Node start event data
class NodeStartData(BaseModel):
    unique_id: str = Field(..., description="Unique execution id")
    node_id: str = Field(..., description="Node unique id")
    name: str = Field(..., description="Node name")


class NodeEndData(NodeStartData):
    reason: str | None = Field(None, description="Reason for node exec error")
    log_data: Any = Field(None, description="Log data on node exec success")
    input_data: Any = Field(None, description="Input variable data for node exec")


class UserInputData(BaseModel):
    node_id: str = Field(..., description="Node unique id")
    name: str = Field(..., description="Node name")
    input_schema: Any = Field(..., description="Input schema")


class GuideWordData(BaseModel):
    unique_id: str | None = Field(..., description="Unique execution id")
    node_id: str = Field(..., description="Node unique id")
    name: str = Field(..., description="Node name")
    guide_word: str = Field(..., description="Guide word")


class GuideQuestionData(BaseModel):
    unique_id: str | None = Field(..., description="Unique execution id")
    node_id: str = Field(..., description="Node unique id")
    name: str = Field(..., description="Node name")
    guide_question: list[str] = Field(..., description="Guide question")


class OutputMsgData(BaseModel):
    runtime_warnings: list[str] = Field(default_factory=list, exclude=True)
    unique_id: str = Field(..., description="Unique execution id")
    node_id: str = Field(..., description="Node unique id")
    name: str = Field(..., description="Node name")
    msg: str = Field(default="", description="Output msg")
    files: list[dict] = Field(default_factory=list, description="Output files", exclude=True)
    output_key: str = Field(default="", description="Whether the message is stream")
    source_documents: Any | None = Field(default=None, description="Source documents")
    citation_registry_items: list[CitationRegistryItemSchema] = Field(
        default_factory=list,
        description="Citation registry items for persistence",
    )


class OutputMsgInputData(OutputMsgData):
    key: str = Field("", description="variable key")
    unique_id: str | None = Field("", description="Unique execution id")
    input_msg: str = Field("", description="default input msg")


class OutputMsgChooseData(OutputMsgData):
    key: str = Field("", description="variable key")
    unique_id: str | None = Field("", description="Unique execution id")
    options: Any = Field(None, description="default msg")


class StreamMsgData(BaseModel):
    unique_id: str = Field(..., description="Unique execution id")
    node_id: str = Field(..., description="Node unique id")
    name: str = Field(..., description="Node name")
    msg: str | None = Field("", description="Stream msg")
    reasoning_content: str | None = Field(None, description="Reasoning content")
    output_key: str = Field(..., description="Whether the message is stream")


class StreamMsgOverData(StreamMsgData):
    runtime_warnings: list[str] = Field(default_factory=list, exclude=True)
    files: list[dict] = Field(default_factory=list, exclude=True)
    source_documents: list[Any] | None = Field(default=[], description="Source documents")
    citation_registry_items: list[CitationRegistryItemSchema] = Field(
        default_factory=list,
        description="Citation registry items for persistence",
    )
