"""Durable control-plane records. All are isolated in control tenant 1."""

from sqlalchemy import BigInteger, Column, Index, UniqueConstraint
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import JsonType, LargeText


class ControlRecord(SQLModelSerializable):
    tenant_id: int = Field(default=1, index=True)


class IntegrationStream(ControlRecord, table=True):
    __tablename__ = "kl_v1_stream"
    connection_key: str = Field(primary_key=True, max_length=64)
    allocated: int = Field(default=0, sa_type=BigInteger)
    received: int = Field(default=0, sa_type=BigInteger)
    highest_received: int = Field(default=0, sa_type=BigInteger)
    peer_received: int = Field(default=0, sa_type=BigInteger)
    peer_checkpoint_at: int = Field(default=0, sa_type=BigInteger)
    checkpoint_sent_at: int = Field(default=0, sa_type=BigInteger)
    reclaim_at: int = Field(default=0, sa_type=BigInteger)
    reclaim_cursor: str = Field(default="0-0", max_length=64)
    replay_at: int = Field(default=0, sa_type=BigInteger)
    replay_cursor: int = Field(default=0, sa_type=BigInteger)
    conflicted: bool = False
    bootstrap_digest: str | None = Field(default=None, max_length=64)


class IntegrationInbox(ControlRecord, table=True):
    __tablename__ = "kl_v1_inbox"
    __table_args__ = (Index("ix_kl_v1_in_due", "connection_key", "status", "retry_at"),)
    id: str = Field(primary_key=True, max_length=64)
    connection_key: str = Field(index=True, max_length=64)
    sequence_key: str | None = Field(default=None, unique=True, max_length=64)
    sequence: int | None = Field(default=None, sa_type=BigInteger)
    event_id: str | None = Field(default=None, max_length=36)
    external_tenant_id: str | None = Field(default=None, max_length=128)
    event_type: str | None = Field(default=None, max_length=64)
    object_id: str | None = Field(default=None, index=True, max_length=64)
    # Raw UTF-8 is stored once. Invalid bytes/oversize payloads retain a bounded
    # base64 sample and the digest of ALL bytes, never an unbounded SQL value.
    raw: str = Field(sa_column=Column(LargeText, nullable=False))
    digest: str = Field(max_length=64)
    stream_id: str = Field(max_length=64)
    status: str = Field(default="INGESTED", max_length=24)
    code: str = Field(default="OK", max_length=64)
    attempts: int = 0
    retry_at: int = Field(default=0, sa_type=BigInteger)
    lease_until: int = Field(default=0, sa_type=BigInteger)
    fence: int = 0
    result_revision: int = Field(default=0, sa_type=BigInteger)
    result_signature: str | None = Field(default=None, max_length=64)
    plan: dict | None = Field(default=None, sa_column=Column(JsonType))


class IntegrationOutbox(ControlRecord, table=True):
    __tablename__ = "kl_v1_outbox"
    __table_args__ = (
        UniqueConstraint("connection_key", "sequence", name="uq_kl_v1_out_seq"),
        Index("ix_kl_v1_out_due", "connection_key", "status", "retry_at"),
    )
    event_id: str = Field(primary_key=True, max_length=36)
    connection_key: str = Field(max_length=64)
    sequence: int = Field(sa_type=BigInteger)
    raw: str = Field(sa_column=Column(LargeText, nullable=False))
    status: str = Field(default="QUEUED", max_length=16)
    attempts: int = 0
    retry_at: int = Field(default=0, sa_type=BigInteger)
    published_at: int = Field(default=0, sa_type=BigInteger)
    stream_id: str | None = Field(default=None, max_length=64)
    code: str = Field(default="OK", max_length=64)


class IntegrationObject(ControlRecord, table=True):
    __tablename__ = "kl_v1_object"
    id: str = Field(primary_key=True, max_length=64)
    connection_key: str = Field(index=True, max_length=64)
    external_tenant_id: str = Field(max_length=128)
    domain: str = Field(max_length=16)
    event_type: str = Field(max_length=64)
    revision: int = Field(sa_type=BigInteger)
    sequence: int = Field(sa_type=BigInteger)
    payload: dict = Field(sa_column=Column(JsonType, nullable=False))
    digest: str = Field(max_length=64)
    status: str = Field(default="PENDING", max_length=24)
    code: str = Field(default="OK", max_length=64)
    effective_revision: int = Field(default=0, sa_type=BigInteger)
    effective_status: str = Field(default="SUSPENDED", max_length=16)
    owned_assignee_id: str | None = Field(default=None, max_length=64)
    mapped_tenant_id: str | None = Field(default=None, max_length=128)
    mapped_user_id: str | None = Field(default=None, max_length=128)
    previous_payload: dict | None = Field(default=None, sa_column=Column(JsonType))


class IntegrationSnapshot(ControlRecord, table=True):
    __tablename__ = "kl_v1_snapshot"
    id: str = Field(primary_key=True, max_length=64)
    connection_key: str = Field(index=True, max_length=64)
    external_tenant_id: str = Field(max_length=128)
    snapshot_id: str = Field(max_length=36)
    domain: str = Field(max_length=16)
    baseline: int = Field(sa_type=BigInteger)
    started_sequence: int = Field(sa_type=BigInteger)
    status: str = Field(default="STAGING", max_length=16)
    # Pages live separately, avoiding repeatedly rewriting a large CLOB on DM8.


class IntegrationSnapshotPage(ControlRecord, table=True):
    __tablename__ = "kl_v1_snapshot_page"
    __table_args__ = (UniqueConstraint("snapshot_key", "number", name="uq_kl_v1_snap_page"),)
    id: str = Field(primary_key=True, max_length=64)
    snapshot_key: str = Field(index=True, max_length=64)
    number: int
    records: list = Field(sa_column=Column(JsonType, nullable=False))
    digest: str = Field(max_length=64)


class IntegrationCall(ControlRecord, table=True):
    __tablename__ = "kl_v1_call"
    id: str = Field(primary_key=True, max_length=64)
    connection_key: str = Field(index=True, max_length=64)
    external_tenant_id: str = Field(max_length=128)
    call_id: str = Field(max_length=128)
    digest: str = Field(max_length=64)
    intent: dict = Field(sa_column=Column(JsonType, nullable=False))
    session_id: str | None = Field(default=None, max_length=64)
    created_at: int = Field(sa_type=BigInteger)
    result: dict | None = Field(default=None, sa_column=Column(JsonType))


class IntegrationPeerResult(ControlRecord, table=True):
    __tablename__ = "kl_v1_peer_result"
    event_id: str = Field(primary_key=True, max_length=36)
    connection_key: str = Field(index=True, max_length=64)
    revision: int = Field(sa_type=BigInteger)
    digest: str = Field(max_length=64)
    payload: dict = Field(sa_column=Column(JsonType, nullable=False))
