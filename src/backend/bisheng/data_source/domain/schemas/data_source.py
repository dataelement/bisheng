from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from bisheng.data_source.domain.schemas.rule import RuleBody

DbType = Literal["mysql", "postgresql", "oracle", "gaussdb", "dm"]

TABLE_TEXT_MAX = 2000
COLUMN_TEXT_MAX = 1000


class ConnectionForm(BaseModel):
    db_type: DbType
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(ge=1, le=65535)
    database_name: str = Field(min_length=1, max_length=255)
    schema_name: str = Field(default="", max_length=255)
    username: str = Field(min_length=1, max_length=255)
    # None keeps the stored password (AC-06).
    password: str | None = Field(default=None, repr=False)

    @field_validator("host", "database_name", "schema_name", "username")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()


class ConnectionTest(ConnectionForm):
    # The saved data source whose password to use when none is entered.
    data_source_id: str | None = None


class DataSourceForm(ConnectionForm):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)
    timeout_seconds: int = Field(default=30, ge=1, le=300)
    max_rows: int = Field(default=1000, ge=1, le=10000)


class StatusForm(BaseModel):
    enabled: bool


class ColumnForm(BaseModel):
    name: str
    label: str = Field(default="", max_length=255)
    description: str = Field(default="", max_length=COLUMN_TEXT_MAX)


class TableForm(BaseModel):
    is_open: bool | None = None
    label: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=TABLE_TEXT_MAX)
    columns: list[ColumnForm] | None = None


class OpenTablesForm(BaseModel):
    table_ids: list[str]


class RuleForm(BaseModel):
    id: str | None = None
    name: str = Field(default="", max_length=255)
    body: RuleBody


class RulesForm(BaseModel):
    """All rules of a table in order: the first match wins."""

    rules: list[RuleForm] = Field(max_length=200)


class PreviewForm(BaseModel):
    user_id: int
    table_id: str


class LogFilter(BaseModel):
    """What to keep of the query log. Everything left out keeps everything."""

    status: Literal["success", "rejected", "failed"] | None = None
    asker_type: Literal["user", "service_account", "guest"] | None = None
    asker_id: int | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
