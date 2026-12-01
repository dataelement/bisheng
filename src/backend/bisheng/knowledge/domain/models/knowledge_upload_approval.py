"""Staged viewer upload batches awaiting approval (F027).

Nothing in this table is a knowledge file: the bytes of a batch live in
``approval-staging/{tenant_id}/{id}/…`` objects and ``knowledgefile`` stays
untouched until the approval executes. The row is at once the batch ledger,
the staging anchor (``id`` prefixes every staged object key) and the
idempotency anchor (``batch_key`` per applicant).

``status`` moves draft → pending | exception → executing → executed | failed,
with rejected / withdrawn / cancelled / discarded as terminal side exits.
Execution records per-file progress in ``file_manifest`` so a retry only
replays items whose ``state`` is not ``done``.
"""

from datetime import UTC, datetime

from sqlalchemy import BigInteger, Column, Index, Integer, String, UniqueConstraint
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import JsonType, LargeText

# BIGINT on MySQL/DM8, INTEGER on SQLite. SQLite only treats a column declared
# exactly "INTEGER PRIMARY KEY" as a rowid alias; a plain BIGINT PK rejects the
# NULL id the ORM sends and every repository test insert fails with
# "NOT NULL constraint failed". Variant keeps production BIGINT.
_UPLOAD_APPROVAL_ID = BigInteger().with_variant(Integer, "sqlite")


def upload_approval_now() -> datetime:
    """Persist naive UTC, matching the existing knowledge ledgers."""
    return datetime.now(UTC).replace(tzinfo=None)


class UploadApprovalStatus:
    """Lifecycle values stored in ``status`` (VARCHAR(24))."""

    # Staged locally, not submitted: no approval instance exists yet.
    DRAFT = "draft"
    PENDING = "pending"
    # Approval centre could resolve no route/approver; files stay staged.
    EXCEPTION = "exception"
    EXECUTING = "executing"
    EXECUTED = "executed"
    FAILED = "failed"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    CANCELLED = "cancelled"
    # Submit failed before an instance existed; staging was deleted.
    DISCARDED = "discarded"


#: Statuses that still hold staged bytes and count against the in-flight cap.
OPEN_STATUSES = (
    UploadApprovalStatus.DRAFT,
    UploadApprovalStatus.PENDING,
    UploadApprovalStatus.EXCEPTION,
    UploadApprovalStatus.EXECUTING,
    UploadApprovalStatus.FAILED,
)

#: Statuses that must be cleaned up when their approval reaches a terminal state.
ACTIVE_STATUSES = (
    UploadApprovalStatus.PENDING,
    UploadApprovalStatus.EXCEPTION,
    UploadApprovalStatus.EXECUTING,
    UploadApprovalStatus.FAILED,
)


class UploadApprovalItemState:
    """Per-file progress recorded inside ``file_manifest``."""

    # Declared by the client; no byte received yet.
    DECLARED = "declared"
    # Bytes are in object storage and match the declared size/sha256.
    STAGED = "staged"
    # Materialised as a knowledge file (or registered as a duplicate).
    DONE = "done"


class KnowledgeUploadApproval(SQLModelSerializable, table=True):
    __tablename__ = "knowledge_upload_approval"
    __table_args__ = (
        UniqueConstraint("tenant_id", "applicant_user_id", "batch_key", name="uk_kup_batch_key"),
        UniqueConstraint("instance_id", name="uk_kup_instance"),
        Index("ix_kup_space_status", "tenant_id", "space_id", "status"),
        Index("ix_kup_status_time", "tenant_id", "status", "create_time"),
        Index("ix_kup_applicant_status", "tenant_id", "applicant_user_id", "status"),
    )

    # Also the staged-object key prefix, so it must exist before any byte lands.
    id: int | None = Field(default=None, sa_column=Column(_UPLOAD_APPROVAL_ID, primary_key=True, autoincrement=True))
    tenant_id: int = Field(sa_column=Column(Integer, nullable=False))
    space_id: int = Field(sa_column=Column(Integer, nullable=False))
    # NULL means the space root; never infer it from the space id.
    parent_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    applicant_user_id: int = Field(sa_column=Column(Integer, nullable=False))
    applicant_user_name: str = Field(sa_column=Column(String(128), nullable=False))
    # Client-generated per selection; a retry of the same selection reuses it.
    batch_key: str = Field(sa_column=Column(String(64), nullable=False))
    # NULL until submit reaches the approval gate.
    instance_id: int | None = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    status: str = Field(
        default=UploadApprovalStatus.DRAFT,
        sa_column=Column(String(24), nullable=False, server_default=UploadApprovalStatus.DRAFT),
    )
    file_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default="0"))
    total_bytes: int = Field(default=0, sa_column=Column(BigInteger, nullable=False, server_default="0"))
    # [{index,name,size,sha256,relative_path,staged_object,state,file_id}]
    file_manifest: list = Field(default_factory=list, sa_column=Column(JsonType, nullable=False))
    error_summary: str | None = Field(default=None, sa_column=Column(LargeText, nullable=True))
    create_time: datetime = Field(default_factory=upload_approval_now)
    update_time: datetime = Field(default_factory=upload_approval_now)
