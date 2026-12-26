"""Private, rebuildable text projection. Session keys mark an indexed session."""

from datetime import datetime

from sqlalchemy import Index
from sqlmodel import Column, Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import LargeText


class ConversationText(SQLModelSerializable, table=True):
    __tablename__ = "conversation_text"
    __table_args__ = (Index("ix_conversation_text_order", "tenant_id", "user_id", "chat_id", "created", "sequence"),)
    tenant_id: int = Field(primary_key=True)
    user_id: int = Field(primary_key=True)
    chat_id: str = Field(primary_key=True, max_length=255)
    source_id: str = Field(primary_key=True, max_length=48)
    created: datetime
    sequence: int
    body: str = Field(sa_column=Column(LargeText, nullable=False))
