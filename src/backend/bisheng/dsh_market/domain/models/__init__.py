"""Portable, tenant-owned marketplace records; artifact bytes live in object storage."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Boolean, CheckConstraint, Column, Integer, String, UniqueConstraint, false, text
from sqlmodel import Field, SQLModel

from bisheng.core.database.dialect_helpers import JsonType


def now():
    return datetime.now(UTC).replace(tzinfo=None)


class MarketPlugin(SQLModel, table=True):
    __tablename__ = "dsh_market_plugin"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_dsh_market_plugin_tenant_name"),)
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(index=True)
    name: str = Field(max_length=214)
    display_name: str = Field(max_length=128)
    description: str = Field(max_length=2000)
    current_version_id: str | None = Field(default=None, max_length=32)
    deleted: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default=false()))
    disabled: bool = False
    revision: int = 1
    updated_at: datetime = Field(default_factory=now)
    # v3.1.0 F005: who imported it (NULL = administrator import, managed by administrators
    # only) and the approval state of an employee import (plan §4.6 item 5).
    publisher_user_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    review_state: str = Field(
        default="approved",
        sa_column=Column(String(16), nullable=False, server_default=text("'approved'")),
    )
    review_instance_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    # v3.1.0 F008: why an employee import was rejected (shown to the importer).
    review_reason: str | None = Field(default=None, sa_column=Column(String(512), nullable=True))


class MarketVersion(SQLModel, table=True):
    __tablename__ = "dsh_market_version"
    __table_args__ = (UniqueConstraint("tenant_id", "plugin_id", "version", name="uq_dsh_market_version_identity"),)
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(index=True)
    plugin_id: str = Field(index=True, max_length=32)
    version: str = Field(max_length=64)
    digest: str = Field(max_length=64)
    size: int
    manifest: dict = Field(sa_column=Column(JsonType, nullable=False))
    # Preserve the existing column while tracking publication history for installed clients.
    published_once: bool = Field(default=False, sa_column=Column("reviewed", Boolean, nullable=False, default=False))
    created_at: datetime = Field(default_factory=now)


class MarketImport(SQLModel, table=True):
    __tablename__ = "dsh_market_import"
    __table_args__ = (UniqueConstraint("tenant_id", "digest", name="uq_dsh_market_import_digest"),)
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(index=True)
    actor_id: int
    digest: str = Field(max_length=64)
    status: str = Field(default="validating", max_length=16)
    error: str = Field(default="", max_length=512)
    version_id: str | None = Field(default=None, max_length=32)
    created_at: datetime = Field(default_factory=now)


class MarketAudit(SQLModel, table=True):
    __tablename__ = "dsh_market_audit"
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(index=True)
    actor_id: int
    plugin_id: str = Field(index=True, max_length=32)
    version_id: str | None = Field(default=None, max_length=32)
    action: str = Field(max_length=32)
    revision: int
    before: dict = Field(default_factory=dict, sa_column=Column(JsonType, nullable=False))
    after: dict = Field(default_factory=dict, sa_column=Column(JsonType, nullable=False))
    result: str = Field(default="succeeded", max_length=16)
    created_at: datetime = Field(default_factory=now)


class MarketDevice(SQLModel, table=True):
    __tablename__ = "dsh_market_device"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", "device_id", name="uq_dsh_market_device_identity"),)
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(index=True)
    user_id: int
    device_id: str = Field(max_length=64)
    plugins: list = Field(sa_column=Column(JsonType, nullable=False))
    synced_at: datetime = Field(default_factory=now)


class MarketInstallPolicy(SQLModel, table=True):
    __tablename__ = "dsh_market_install_policy"
    tenant_id: int = Field(primary_key=True)
    allow_third_party_plugins: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default=false())
    )
    allow_third_party_workbenches: bool = Field(
        default=False, sa_column=Column(Boolean, nullable=False, server_default=false())
    )


class MarketWorkbench(SQLModel, table=True):
    __tablename__ = "dsh_market_workbench"
    __table_args__ = (
        UniqueConstraint("tenant_id", "identity_key", name="uq_dsh_workbench_identity"),
        UniqueConstraint("tenant_id", "package_name", name="uq_dsh_workbench_package"),
        CheckConstraint("star_count >= 0", name="ck_dsh_workbench_star_count"),
        CheckConstraint("download_count >= 0", name="ck_dsh_workbench_download_count"),
    )
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(index=True)
    identity_key: str = Field(max_length=160)
    identity_kind: str = Field(max_length=16)
    workbench_key: str | None = Field(default=None, max_length=140)
    legacy_id: str | None = Field(default=None, max_length=128)
    package_name: str = Field(max_length=214)
    display_name: str = Field(max_length=128)
    description: str = Field(max_length=2000)
    current_version_id: str | None = Field(default=None, max_length=32)
    revision: int = 1
    updated_at: datetime = Field(default_factory=now)
    # v3.1.0 F005 (plan §4.3): ``import`` (uploaded package) or ``cloud`` (published
    # cloud workbench bound to the hosted app ``app_id``); who published / imported it;
    # disabled hides it from employees and stops the cloud service; the approval state
    # of an employee import.
    source: str = Field(default="import", sa_column=Column(String(16), nullable=False, server_default=text("'import'")))
    app_id: str | None = Field(default=None, sa_column=Column(String(36), nullable=True))
    publisher_user_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    disabled: bool = Field(default=False, sa_column=Column(Boolean, nullable=False, server_default=false()))
    review_state: str = Field(
        default="approved",
        sa_column=Column(String(16), nullable=False, server_default=text("'approved'")),
    )
    review_instance_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    # v3.1.0 F008: why an employee import was rejected (shown to the importer).
    review_reason: str | None = Field(default=None, sa_column=Column(String(512), nullable=True))
    star_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))
    download_count: int = Field(default=0, sa_column=Column(Integer, nullable=False, server_default=text("0")))


class MarketWorkbenchStar(SQLModel, table=True):
    __tablename__ = "dsh_market_workbench_star"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "workbench_id",
            "user_id",
            name="uq_dsh_market_workbench_star_actor",
        ),
    )

    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(index=True)
    workbench_id: str = Field(index=True, max_length=32)
    user_id: int = Field(index=True)
    created_at: datetime = Field(default_factory=now)


class MarketWorkbenchVersion(SQLModel, table=True):
    __tablename__ = "dsh_market_workbench_version"
    __table_args__ = (UniqueConstraint("tenant_id", "workbench_id", "version", name="uq_dsh_workbench_version"),)
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(index=True)
    workbench_id: str = Field(index=True, max_length=32)
    version: str = Field(max_length=64)
    digest: str = Field(max_length=64)
    size: int
    manifest: dict = Field(sa_column=Column(JsonType, nullable=False))
    created_at: datetime = Field(default_factory=now)


class MarketWorkbenchImport(SQLModel, table=True):
    __tablename__ = "dsh_market_workbench_import"
    __table_args__ = (UniqueConstraint("tenant_id", "digest", name="uq_dsh_workbench_import_digest"),)
    id: str = Field(default_factory=lambda: uuid4().hex, primary_key=True, max_length=32)
    tenant_id: int = Field(index=True)
    actor_id: int
    digest: str = Field(max_length=64)
    display_name: str | None = Field(default=None, max_length=128)
    status: str = Field(default="validating", max_length=16)
    error_code: str = Field(default="", max_length=32)
    error: str = Field(default="", max_length=512)
    version_id: str | None = Field(default=None, max_length=32)
    created_at: datetime = Field(default_factory=now)
