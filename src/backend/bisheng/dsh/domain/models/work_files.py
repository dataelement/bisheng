"""A logical Work file survives local updates. Each object key is immutable."""

from sqlalchemy import BigInteger, Column, Index, String, UniqueConstraint
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable


class Owned(SQLModelSerializable):
    tenant_id: int
    user_id: int


class WorkFile(Owned, table=True):
    __tablename__ = "dsh_work_file"
    __table_args__ = (
        Index("ix_wf_expiry", "tenant_id", "state", "expires_at"),
        Index("ix_wf_owner", "tenant_id", "user_id", "state", "file_id"),
        UniqueConstraint("tenant_id", "user_id", "active_source", name="uq_wf_source"),
    )
    file_id: str = Field(primary_key=True, max_length=32)
    active_source: str | None = Field(default=None, max_length=64)
    desktop_id: str = Field(max_length=128)
    session_id: str = Field(max_length=100)
    source_id: str = Field(max_length=100)
    current_version: str | None = Field(default=None, max_length=32)
    state: str = Field(default="pending", max_length=16)
    expires_at: int = Field(default=0, sa_column=Column(BigInteger, nullable=False))


class WorkVersion(Owned, table=True):
    __tablename__ = "dsh_work_version"
    __table_args__ = (
        Index("ix_wv_retry", "tenant_id", "state", "delete_after", "created_at"),
        Index("ix_wv_gc", "tenant_id", "state", "created_at"),
        Index("ix_wv_file", "tenant_id", "user_id", "file_id"),
    )
    version_id: str = Field(primary_key=True, max_length=32)
    file_id: str = Field(max_length=32)
    source_version: str = Field(max_length=100)
    filename: str = Field(max_length=255)
    size: int = Field(sa_column=Column(BigInteger, nullable=False))
    sha256: str = Field(max_length=64)
    created_at: int = Field(sa_column=Column(BigInteger, nullable=False))
    committed_at: int | None = Field(default=None, sa_column=Column(BigInteger))
    state: str = Field(default="reserved", max_length=16)

    delete_after: int = Field(default=0, sa_column=Column(BigInteger, nullable=False, server_default="0"))
    delete_attempts: int = Field(default=0, nullable=False, sa_column_kwargs={"server_default": "0"})

    @property
    def object_key(self):
        # Preserve existing Office keys without interpolating arbitrary filename text.
        _, dot, suffix = self.filename.rpartition(".")
        if not dot or not suffix.isascii() or not suffix.isalnum() or len(suffix) > 16:
            suffix = "bin"
        return f"work-files/{self.tenant_id}/{self.user_id}/{self.file_id}/{self.version_id}.{suffix.lower()}"


class WorkTask(Owned, table=True):
    __tablename__ = "dsh_work_task"
    __table_args__ = (
        Index("ix_wt_owner", "tenant_id", "user_id", "file_id", "state"),
        Index("ix_wt_version", "tenant_id", "version_id", "state"),
        Index("ix_wt_due", "tenant_id", "state", "deadline"),
    )
    task_id: str = Field(primary_key=True, max_length=64)
    action: str = Field(max_length=12)
    fingerprint: str = Field(max_length=64)
    state: str = Field(max_length=18)
    deadline: int = Field(sa_column=Column(BigInteger, nullable=False))
    file_id: str | None = Field(default=None, max_length=32)
    version_id: str | None = Field(default=None, max_length=32)
    expected_version: str | None = Field(default=None, max_length=32)
    grant_hash: str | None = Field(default=None, max_length=64)
    upload_hash: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=64)
    result: str | None = Field(default=None, sa_column=Column(String(1024)))
