from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, text
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import JsonType


class Navigation(SQLModelSerializable, table=True):
    __tablename__ = "tenant_navigation"

    tenant_id: int = Field(sa_column=Column(Integer, primary_key=True, autoincrement=False))
    revision: int = 0
    published_revision: int = 0
    draft: list[dict] | None = Field(default=None, sa_column=Column(JsonType()))
    published: list[dict] | None = Field(default=None, sa_column=Column(JsonType()))
    update_time: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP")
        ),
    )
