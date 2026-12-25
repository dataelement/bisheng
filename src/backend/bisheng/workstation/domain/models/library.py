"""Personal library projection. No object paths, file bodies or signed URLs."""

from datetime import datetime
from time import time
from uuid import uuid4

from sqlalchemy import BigInteger, Column, DateTime, Index, UniqueConstraint
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable


class LibraryChatItem(SQLModelSerializable, table=True):
    __tablename__ = "library_chat_item"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "identity_key", name="uq_lib_identity"),
        Index("ix_lib_personal", "tenant_id", "user_id", "availability", "modified_at_ms", "item_id"),
        Index("ix_lib_source", "tenant_id", "source_kind", "source_id"),
        Index("ix_lib_usage", "tenant_id", "user_id", "storage_key"),
        Index("ix_lib_chat", "tenant_id", "chat_id"),
    )

    item_id: str = Field(primary_key=True, max_length=32)
    tenant_id: int
    user_id: int
    identity_key: str = Field(max_length=64)
    storage_key: str | None = Field(default=None, max_length=64)
    source_kind: str = Field(max_length=12)
    source_id: str = Field(max_length=64)
    chat_id: str = Field(max_length=255)
    source_file_id: str = Field(max_length=128)
    name: str = Field(max_length=1024)
    size: int = Field(sa_column=Column(BigInteger, nullable=False))
    modified_at_ms: int = Field(sa_column=Column(BigInteger, nullable=False))
    modified_estimated: bool = False
    revision: str = Field(max_length=32)
    availability: str = Field(default="ready", max_length=16)


class LibraryHidden(SQLModelSerializable, table=True):
    __tablename__ = "library_hidden"

    tenant_id: int = Field(primary_key=True)
    user_id: int = Field(primary_key=True)
    identity_key: str = Field(primary_key=True, max_length=64)
    # Preserve a minimal retry receipt even after the projection is purged.
    receipt_key: str | None = Field(default=None, max_length=64, index=True)
    hidden_at: int = Field(sa_column=Column(BigInteger, nullable=False))


class LibrarySync(SQLModelSerializable, table=True):
    """One resumable keyset scan per tenant and source. Subsequent passes repair missed events."""

    __tablename__ = "library_sync"

    tenant_id: int = Field(primary_key=True)
    source_kind: str = Field(primary_key=True, max_length=12)
    cursor_at: datetime | None = Field(default=None, sa_column=Column(DateTime))
    cursor_id: str = Field(default="", max_length=64)
    upper_at: datetime | None = Field(default=None, sa_column=Column(DateTime))
    upper_id: str = Field(default="", max_length=64)
    scanned: int = 0
    initial_done: bool = False
    next_at: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))


class LibraryPending(SQLModelSerializable, table=True):
    """Transactional delivery notifications. Duplicate signals reconcile the same source."""

    __tablename__ = "library_pending"
    __table_args__ = (
        Index("ix_lib_due", "tenant_id", "next_at", "id"),
        Index("ix_lib_owner", "tenant_id", "user_id", "source_kind", "source_id"),
    )

    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int
    user_id: int
    source_kind: str = Field(max_length=12)
    source_id: str = Field(max_length=255)
    # Preserve the original enqueue time across retries. next_at is the next eligible run.
    created_at: int = Field(default_factory=lambda: int(time()), sa_column=Column(BigInteger, nullable=False))
    attempts: int = 0
    failure: str = Field(default="", max_length=32)
    next_at: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))
