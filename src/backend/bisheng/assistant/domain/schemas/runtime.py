"""Server-built execution facts; request bodies never supply a RunContext."""

from dataclasses import dataclass
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from bisheng.chat_session.domain.session_subject import SessionSubject
from bisheng.linsight.application.assistant_skill_contracts import SkillBindingSummary as SkillBindingSummary

SourceChannel = Literal[
    "assistant_chat",
    "assistant_public_chat",
    "workflow_chat",
    "workflow_openapi",
    "assistant_debug",
    "workflow_debug",
    "workflow_evaluation",
    "assistant_evaluation",
    "assistant_openai",
    "assistant_openapi_ws",
]
FileRole = Literal["input", "parsed", "skill", "tool_result", "history", "output", "temp"]


@dataclass(frozen=True, slots=True)
class RunContext:
    source_channel: SourceChannel
    execution_tenant_id: int
    source_tenant_id: int
    subject: SessionSubject
    app_id: str
    chat_id: str | None = None
    node_id: str | None = None
    context_id: str | None = None
    require_existing_context: bool = False
    debug_owner_id: int | None = None
    external_subject_key: str = ""

    def __post_init__(self) -> None:
        if self.source_channel not in get_args(SourceChannel):
            raise ValueError("Unknown execution source")
        if any(type(value) is not int or value <= 0 for value in (self.execution_tenant_id, self.source_tenant_id)):
            raise ValueError("A trusted tenant is required")
        if self.subject.tenant_id != self.execution_tenant_id:
            raise ValueError("Session subject and execution tenant disagree")
        if self.source_channel.startswith("workflow_") and not self.node_id:
            raise ValueError("Workflow assistant scope requires a node")
        if self.source_channel.endswith("_debug") and (not self.context_id or not self.debug_owner_id):
            raise ValueError("Debug scope requires its window and owner")

    @property
    def mode(self) -> str:
        if self.source_channel.endswith("_debug"):
            return "debug"
        if self.source_channel in {
            "assistant_evaluation",
            "workflow_evaluation",
            "assistant_openai",
            "assistant_openapi_ws",
        }:
            return "ephemeral"
        return "persistent"


@dataclass(frozen=True, slots=True)
class WorkspaceRun:
    workspace_id: str
    run_id: str
    epoch: int
    tenant_id: int
    batch_key: str = "default"


@dataclass(frozen=True, slots=True)
class WorkspaceFileWrite:
    relative_path: str
    object_key: str
    content_hash: str
    size: int
    role: FileRole = "output"
    warning: str | None = None


class AssistantFile(BaseModel):
    file_name: str
    file_url: str
    file_id: str
    content_hash: str
    size: int
    warning: str | None = None


class ContextCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assistant_id: str | None = Field(default=None, max_length=64)
    workflow_id: str | None = Field(default=None, max_length=64)
    node_id: str | None = Field(default=None, max_length=128)
    chat_id: str | None = Field(default=None, max_length=255)
    debug: bool = False


class ContextReceipt(BaseModel):
    context_id: str
    expires_at: str
    upload_receipt: str | None = None
