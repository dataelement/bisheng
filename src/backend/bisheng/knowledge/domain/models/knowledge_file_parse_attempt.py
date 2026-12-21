from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, String
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable


class KnowledgeFileParseAttempt(SQLModelSerializable, table=True):
    __tablename__ = "knowledge_file_parse_attempt"
    __table_args__ = (
        Index("ix_kfpa_dispatch", "file_id", "dispatch_key"),
        Index("ix_kfpa_engine_history", "tenant_id", "engine", "result", "finished_at"),
        Index("ix_kfpa_queue_history", "tenant_id", "queue_name", "result", "finished_at"),
    )

    file_id: int = Field(sa_column=Column(BigInteger, primary_key=True, autoincrement=False))
    attempt_no: int = Field(sa_column=Column(Integer, primary_key=True, autoincrement=False))
    tenant_id: int | None = Field(default=None, sa_column=Column(BigInteger, nullable=False))
    dispatch_key: str = Field(default="", sa_column=Column(String(128), nullable=False))
    content_hash: str | None = Field(default=None, sa_column=Column(String(128)))
    page_count: int | None = None
    engine: str = Field(sa_column=Column(String(32), nullable=False))
    queue: str = Field(sa_column=Column("queue_name", String(128), nullable=False))
    enqueued_at: datetime = Field(sa_column=Column(DateTime, nullable=False))
    started_at: datetime | None = None
    finished_at: datetime | None = None
    queue_observed: bool = True
    result: str | None = Field(default=None, sa_column=Column(String(16)))
    estimate_min_seconds: int | None = None
    estimate_median_seconds: int | None = None
    estimate_max_seconds: int | None = None
    runtime_min_seconds: int | None = None
    runtime_max_seconds: int | None = None
