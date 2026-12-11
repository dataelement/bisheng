"""Tenant-scoped controls for personal Open API tokens."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Integer, String, text
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT

DEFAULT_PAT_TTL_DAYS = 365

# Vocabulary lives in bisheng.permission.domain.services.data_scope (F066);
# the literals are repeated here only as column defaults.
DEFAULT_PAT_DATA_SCOPE = "all_visible"


class OpenApiTenantSetting(SQLModelSerializable, table=True):
    __tablename__ = "open_api_tenant_setting"

    tenant_id: int = Field(sa_column=Column(Integer, primary_key=True, autoincrement=False))
    pat_enabled: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=text("0")),
    )
    pat_write_enabled: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default=text("0")),
    )
    pat_ttl_days: int = Field(
        default=DEFAULT_PAT_TTL_DAYS,
        sa_column=Column(Integer, nullable=False, server_default=text(str(DEFAULT_PAT_TTL_DAYS))),
    )
    pat_data_scope: str = Field(
        default=DEFAULT_PAT_DATA_SCOPE,
        sa_column=Column(String(32), nullable=False, server_default=text("'all_visible'")),
    )
    # 279.5.2: whether the MCP slot may carry ``knowledge:write``. Default off:
    # a leaked token must not be able to change a knowledge base until the
    # tenant admin opts in.
    pat_write_enabled: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=text("0")),
    )
    update_time: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT),
    )
