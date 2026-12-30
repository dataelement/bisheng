"""Personal MCP state is never part of a tool's editable or exportable JSON."""

from datetime import datetime

from sqlalchemy import Column, DateTime, UniqueConstraint, text
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType, LargeText
from bisheng.utils import generate_uuid


class McpOAuthVersion(SQLModelSerializable, table=True):
    __tablename__ = "t_mcp_oauth_version"

    id: str = Field(default_factory=generate_uuid, primary_key=True, max_length=36)
    tenant_id: int = Field(index=True)
    owner_id: int = Field(index=True)
    tool_type_id: int | None = Field(default=None, index=True)
    status: str = Field(default="draft", max_length=20)
    revision: int = Field(default=0)
    name: str = Field(max_length=125)
    url: str = Field(max_length=255)
    details: dict = Field(default_factory=dict, sa_column=Column(JsonType, nullable=False))
    client_cipher: str | None = Field(default=None, sa_column=Column(LargeText))
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


class McpOAuthConnection(SQLModelSerializable, table=True):
    __tablename__ = "t_mcp_oauth_connection"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", "version_id", name="uq_mcp_person_version"),)

    id: str = Field(default_factory=generate_uuid, primary_key=True, max_length=36)
    tenant_id: int = Field(index=True)
    user_id: int = Field(index=True)
    version_id: str = Field(max_length=36)
    generation: int = Field(default=0)
    revision: int = Field(default=0)
    authorization_id: str | None = Field(default=None, max_length=128)
    grant_cipher: str | None = Field(default=None, sa_column=Column(LargeText))
    refresh_owner: str | None = Field(default=None, max_length=36)
    refresh_until: int = Field(default=0)
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


class McpOAuthTransaction(SQLModelSerializable, table=True):
    __tablename__ = "t_mcp_oauth_transaction"

    state_digest: str = Field(primary_key=True, max_length=64)
    tenant_id: int = Field(index=True)
    user_id: int = Field(index=True)
    version_id: str = Field(index=True, max_length=36)
    operation_id: str = Field(index=True, max_length=128)
    expires_at: int = Field(index=True)
    request_cipher: str | None = Field(default=None, sa_column=Column(LargeText))
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )
