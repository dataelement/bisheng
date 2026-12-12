"""Durable state for space recycle entries and index visibility."""

from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, Text, UniqueConstraint
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import JsonType


class RecycleState:
    DELETING = "deleting"
    TRASHED = "trashed"
    RESTORING = "restoring"
    RESTORED = "restored"
    PURGING = "purging"
    PURGE_FAILED = "purge_failed"
    PURGED = "purged"
    DELETE_FAILED = "delete_failed"
    SPACE_PURGING = "space_purging"

    HIDDEN = (TRASHED, RESTORING, PURGING, PURGE_FAILED)
    ACTIVE = (DELETING, *HIDDEN)


class KnowledgeSpaceRecycleEntry(SQLModelSerializable, table=True):
    __tablename__ = "knowledge_space_recycle_entry"
    __table_args__ = (
        Index("idx_ks_recycle_space", "tenant_id", "space_id", "trashed_at", "id"),
        Index("idx_ks_recycle_expire", "tenant_id", "state", "expire_at", "id"),
        UniqueConstraint("tenant_id", "operation_key", name="uq_ks_recycle_operation"),
    )

    id: int | None = Field(
        default=None,
        sa_column=Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    )
    tenant_id: int
    space_id: int
    resource_id: int
    file_type: int
    file_name: str = Field(max_length=512)
    file_size: int = Field(default=0, sa_type=BigInteger)
    original_parent_id: int | None = None
    original_path: str | None = Field(default=None, sa_type=Text)
    deleter_id: int
    deleter_name: str = Field(default="", max_length=255)
    operation_key: str = Field(max_length=96)
    state: str = Field(max_length=24)
    created_at: datetime = Field(sa_column=Column(DateTime, nullable=False))
    trashed_at: datetime | None = None
    expire_at: datetime | None = None
    operation_at: datetime | None = None
    operation_source: str = Field(default="GUI", max_length=12)
    requested_by: int | None = None
    requested_by_name: str | None = Field(default=None, max_length=255)
    audit_identity: dict | None = Field(default=None, sa_column=Column(JsonType))
    restore_request_id: int | None = None
    next_attempt_at: datetime | None = None
    error_message: str | None = Field(default=None, max_length=512)


class KnowledgeSpaceRecycleMember(SQLModelSerializable, table=True):
    __tablename__ = "knowledge_space_recycle_member"
    __table_args__ = (
        Index("idx_ks_recycle_member_entry", "tenant_id", "entry_id"),
        Index("idx_ks_recycle_member_space", "tenant_id", "space_id", "resource_id"),
    )

    tenant_id: int = Field(sa_column=Column(Integer, primary_key=True, autoincrement=False))
    resource_id: int = Field(sa_column=Column(Integer, primary_key=True, autoincrement=False))
    space_id: int
    entry_id: int = Field(sa_type=BigInteger)
    file_type: int


class KnowledgeSpaceRecycleIndexState(SQLModelSerializable, table=True):
    __tablename__ = "knowledge_space_recycle_index_state"
    __table_args__ = (Index("idx_ks_recycle_index_space", "tenant_id", "space_id", "resource_id"),)

    tenant_id: int = Field(sa_column=Column(Integer, primary_key=True, autoincrement=False))
    resource_id: int = Field(sa_column=Column(Integer, primary_key=True, autoincrement=False))
    space_id: int
    version: int = Field(default=0, sa_type=BigInteger)
    applied_version: int = Field(default=0, sa_type=BigInteger)
    desired_hidden: bool = False
    inflight_version: int | None = Field(default=None, sa_type=BigInteger)
    inflight_since: datetime | None = None
    inflight_hidden: bool | None = None
    inflight_count: int | None = None
