"""Assistant-owned bindings and durable conversation file pointers."""

from datetime import datetime
from uuid import uuid4

from sqlalchemy import BigInteger, Column, UniqueConstraint
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import LargeText


class RuntimeRow(SQLModelSerializable):
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(nullable=False, index=True)
    create_time: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    update_time: datetime = Field(default_factory=datetime.utcnow, nullable=False)


class AssistantSkillBinding(RuntimeRow, table=True):
    __tablename__ = "assistant_skill_binding"
    __table_args__ = (UniqueConstraint("tenant_id", "assistant_id", "skill_id", name="uq_asst_skill"),)

    assistant_id: str = Field(max_length=64, index=True)
    skill_id: int = Field(nullable=False)
    kind: str = Field(max_length=16)
    owner_user_id: int | None = None
    selected_by: int
    name_snapshot: str = Field(max_length=255)


class AssistantWorkspace(RuntimeRow, table=True):
    __tablename__ = "assistant_workspace"
    __table_args__ = (UniqueConstraint("tenant_id", "scope_key", name="uq_asst_scope"),)

    scope_key: str = Field(max_length=64)
    mode: str = Field(max_length=16)
    state: str = Field(default="open", max_length=16, index=True)
    owner_type: str = Field(max_length=16)
    owner_id: str = Field(max_length=64)
    chat_id: str | None = Field(default=None, max_length=255, index=True)
    node_id: str | None = Field(default=None, max_length=128)
    subject_type: str = Field(max_length=16)
    subject_id: int | None = None
    external_subject_key: str = Field(default="", max_length=64)
    debug_owner_id: int | None = None
    active_run_id: str | None = Field(default=None, max_length=32)
    lease_epoch: int = 0
    lease_until: datetime | None = Field(default=None, index=True)
    last_seen_at: datetime = Field(default_factory=datetime.utcnow, nullable=False)
    closed_at: datetime | None = None
    cleanup_pending: bool = Field(default=False, index=True)
    cleanup_error: str | None = Field(default=None, sa_column=Column(LargeText, nullable=True))
    last_cleanup_at: datetime | None = Field(default=None, index=True)


class AssistantWorkspaceFile(RuntimeRow, table=True):
    __tablename__ = "assistant_workspace_file"
    __table_args__ = (UniqueConstraint("tenant_id", "workspace_id", "path_key", name="uq_asst_file"),)

    workspace_id: str = Field(max_length=32, index=True)
    batch_key: str = Field(default="default", max_length=128)
    path_key: str = Field(max_length=64)
    relative_path: str = Field(sa_column=Column(LargeText, nullable=False))
    role: str = Field(max_length=16)
    filename: str = Field(max_length=255)
    object_key: str = Field(sa_column=Column(LargeText, nullable=False))
    content_hash: str = Field(max_length=64)
    size: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))
    state: str = Field(default="ready", max_length=16)
    last_run_id: str = Field(max_length=32)
    warning: str | None = Field(default=None, max_length=64)
