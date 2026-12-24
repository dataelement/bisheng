"""Platform tables of F017: the connection, its tables, their rules, usages and the query log."""

from datetime import datetime
from uuid import uuid4

from sqlalchemy import Column, DateTime, Index, Integer, String, Text, UniqueConstraint, text
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType


def _id() -> str:
    return uuid4().hex


def _tenant():
    return Column(Integer, nullable=False, server_default=text("1"), index=True, comment="Tenant ID")


def _created():
    return Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))


def _updated():
    return Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)


class DataSource(SQLModelSerializable, table=True):
    __tablename__ = "data_source"

    id: str = Field(default_factory=_id, sa_column=Column(String(32), primary_key=True))
    tenant_id: int | None = Field(default=None, sa_column=_tenant())
    name: str = Field(sa_column=Column(String(255), nullable=False))
    description: str = Field(default="", sa_column=Column(Text, nullable=True))
    db_type: str = Field(sa_column=Column(String(32), nullable=False))
    host: str = Field(sa_column=Column(String(255), nullable=False))
    port: int = Field(sa_column=Column(Integer, nullable=False))
    database_name: str = Field(sa_column=Column(String(255), nullable=False, comment="Schema for DM8"))
    schema_name: str = Field(default="", sa_column=Column(String(255), nullable=True, comment="Resolved on sync"))
    username: str = Field(sa_column=Column(String(255), nullable=False))
    password_encrypted: str = Field(exclude=True, repr=False, sa_column=Column(Text, nullable=False))
    enabled: int = Field(default=1, sa_column=Column(Integer, nullable=False, server_default=text("1")))
    timeout_seconds: int = Field(default=30, sa_column=Column(Integer, nullable=False, server_default=text("30")))
    max_rows: int = Field(default=1000, sa_column=Column(Integer, nullable=False, server_default=text("1000")))
    user_id: int = Field(sa_column=Column(Integer, nullable=False, index=True, comment="Creator"))
    create_time: datetime | None = Field(default=None, sa_column=_created())
    update_time: datetime | None = Field(default=None, sa_column=_updated())


class DataSourceTable(SQLModelSerializable, table=True):
    __tablename__ = "data_source_table"
    __table_args__ = (UniqueConstraint("data_source_id", "name", name="uk_data_source_table_name"),)

    id: str = Field(default_factory=_id, sa_column=Column(String(32), primary_key=True))
    tenant_id: int | None = Field(default=None, sa_column=_tenant())
    data_source_id: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    name: str = Field(sa_column=Column(String(255), nullable=False, comment="Name as the database stores it"))
    label: str = Field(default="", sa_column=Column(String(255), nullable=True))
    description: str = Field(default="", sa_column=Column(Text, nullable=True))
    # 0 never opened, 1 open, 2 closed again. Only the first opening adds the creator's rule (AC-21).
    is_open: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
    # [{name, type, kind, label, description, missing, is_new}]
    columns: list[dict] = Field(default_factory=list, sa_column=Column("column_list", JsonType, nullable=True))
    missing: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
    create_time: datetime | None = Field(default=None, sa_column=_created())
    update_time: datetime | None = Field(default=None, sa_column=_updated())


class DataSourceRule(SQLModelSerializable, table=True):
    __tablename__ = "data_source_rule"

    id: str = Field(default_factory=_id, sa_column=Column(String(32), primary_key=True))
    tenant_id: int | None = Field(default=None, sa_column=_tenant())
    data_source_id: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    table_id: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    name: str = Field(default="", sa_column=Column(String(255), nullable=True))
    sort_order: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
    # A RuleBody (domain/schemas/rule.py)
    body: dict = Field(default_factory=dict, sa_column=Column("rule_body", JsonType, nullable=False))
    create_time: datetime | None = Field(default=None, sa_column=_created())
    update_time: datetime | None = Field(default=None, sa_column=_updated())


class DataSourceUsage(SQLModelSerializable, table=True):
    """Which applications refer to a data source. Written with the application."""

    __tablename__ = "data_source_usage"
    __table_args__ = (UniqueConstraint("data_source_id", "app_type", "app_id", name="uk_data_source_usage"),)

    id: str = Field(default_factory=_id, sa_column=Column(String(32), primary_key=True))
    tenant_id: int | None = Field(default=None, sa_column=_tenant())
    data_source_id: str = Field(sa_column=Column(String(32), nullable=False, index=True))
    app_type: str = Field(sa_column=Column(String(32), nullable=False))
    app_id: str = Field(sa_column=Column(String(64), nullable=False, index=True))


class DataSourceQueryLog(SQLModelSerializable, table=True):
    """One row per query, refused ones included. Results are never stored."""

    __tablename__ = "data_source_query_log"
    __table_args__ = (Index("ix_data_source_query_log_source_time", "data_source_id", "create_time"),)

    id: str = Field(default_factory=_id, sa_column=Column(String(32), primary_key=True))
    tenant_id: int | None = Field(default=None, sa_column=_tenant())
    data_source_id: str = Field(sa_column=Column(String(32), nullable=False))
    asker_type: str = Field(sa_column=Column(String(32), nullable=False, comment="user/service_account/guest"))
    asker_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    effective_user_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    app_type: str = Field(default="", sa_column=Column(String(32), nullable=True))
    app_id: str = Field(default="", sa_column=Column(String(64), nullable=True))
    app_name: str = Field(default="", sa_column=Column(String(255), nullable=True))
    sql_text: str = Field(default="", sa_column=Column(Text, nullable=True, comment="As the model submitted it"))
    rule_ids: list[str] = Field(default_factory=list, sa_column=Column(JsonType, nullable=True))
    row_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
    duration_ms: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
    status: str = Field(sa_column=Column(String(32), nullable=False, comment="success/rejected/failed"))
    reason: str = Field(default="", sa_column=Column(String(255), nullable=True))
    create_time: datetime | None = Field(default=None, sa_column=_created())
