from datetime import datetime

from sqlalchemy import Column, DateTime, Index, text
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import JsonType


class PrivacyRedactionAudit(SQLModelSerializable, table=True):
    __tablename__ = "privacy_redaction_audit"
    __table_args__ = (
        Index("ix_privacy_audit_tenant_time", "tenant_id", "create_time"),
        Index("ix_privacy_audit_chat", "tenant_id", "chat_id", "question_id"),
    )

    request_id: str = Field(primary_key=True, max_length=32)
    tenant_id: int
    model_id: int
    user_id: int | None = None
    app_id: str | None = Field(default=None, max_length=128)
    scene: str | None = Field(default=None, max_length=64)
    chat_id: str | None = Field(default=None, max_length=128)
    question_id: int | None = None
    question_hits: int = 0
    sent: bool
    hits: list[dict] = Field(sa_column=Column(JsonType, nullable=False))
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
