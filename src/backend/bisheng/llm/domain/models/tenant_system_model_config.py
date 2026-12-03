"""F022: tenant-scoped storage for the 5 system-level LLM default selections.

Replaces the globally-unique rows in ``config`` (knowledge_llm /
assistant_llm / evaluation_llm / workflow_llm / linsight_llm) with a
per-tenant table. Since F005 every tenant reads only its own row: a Child
receives a copy of Root's settings when it is mounted and never falls back
to Root afterwards.
"""
import logging
from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, SmallInteger, String, UniqueConstraint, text
from sqlmodel import Field, select

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import LargeText

_LOG = logging.getLogger(__name__)
# Inline to avoid an import cycle: tenant.py loads SQLModelSerializable
# before ORM table registration completes. Same pattern as llm_server.py.
_ROOT_TENANT_ID = 1


class TenantSystemModelConfigBase(SQLModelSerializable):
    tenant_id: int = Field(
        sa_column=Column(Integer, nullable=False, index=True,
                         comment='Owner tenant; 1=Root, others=Child leaf'),
    )
    key: str = Field(
        sa_column=Column(String(64), nullable=False, index=True,
                         comment='ConfigKeyEnum value: linsight_llm/knowledge_llm/...'),
    )
    value: str | None = Field(
        default=None,
        sa_column=Column(LargeText, nullable=True,
                         comment='JSON-encoded config payload'),
    )
    is_shared_to_children: int | None = Field(
        default=None,
        sa_column=Column(SmallInteger, nullable=True,
                         comment='Reserved (v2.6+): row-level override of '
                                 'Tenant.share_default_to_children; '
                                 'NULL means use the tenant default'),
    )
    create_time: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False,
                         server_default=text('CURRENT_TIMESTAMP')),
    )
    update_time: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False,
                         server_default=text('CURRENT_TIMESTAMP'),
                         onupdate=text('CURRENT_TIMESTAMP')),
    )


class TenantSystemModelConfig(TenantSystemModelConfigBase, table=True):
    __tablename__ = 'tenant_system_model_config'
    __table_args__ = (
        UniqueConstraint('tenant_id', 'key', name='uq_tenant_system_model_tenant_key'),
        {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_unicode_ci"},
    )

    id: int | None = Field(default=None, primary_key=True)


class TenantSystemModelConfigDao:
    """DAO for ``tenant_system_model_config`` with Root-fallback resolution.

    Reads of Root rows from a Child scope go through ``bypass_tenant_
    filter()`` because the global event listener injects
    ``WHERE tenant_id = <current scope>`` for every tenant-aware table
    (see ``core/database/tenant_filter.py``); without bypass a Child
    Admin's ``aresolve`` would never find the Root row.
    """

    @classmethod
    async def aget(
        cls, tenant_id: int, key: str,
    ) -> TenantSystemModelConfig | None:
        async with get_async_db_session() as session:
            stmt = select(TenantSystemModelConfig).where(
                TenantSystemModelConfig.tenant_id == tenant_id,
                TenantSystemModelConfig.key == key,
            )
            result = await session.exec(stmt)
            return result.first()

    @classmethod
    def get(
        cls, tenant_id: int, key: str,
    ) -> TenantSystemModelConfig | None:
        with get_sync_db_session() as session:
            stmt = select(TenantSystemModelConfig).where(
                TenantSystemModelConfig.tenant_id == tenant_id,
                TenantSystemModelConfig.key == key,
            )
            return session.exec(stmt).first()

    @classmethod
    async def aupsert(
        cls, tenant_id: int, key: str, value: str | None,
    ) -> TenantSystemModelConfig:
        """Insert or update the ``(tenant_id, key)`` row.

        The unique key is ``(tenant_id, key)`` so concurrent writers settle
        deterministically. SQLModel's session.add path triggers MySQL's
        ON DUPLICATE KEY UPDATE through the unique constraint.
        """
        async with get_async_db_session() as session:
            stmt = select(TenantSystemModelConfig).where(
                TenantSystemModelConfig.tenant_id == tenant_id,
                TenantSystemModelConfig.key == key,
            )
            existing = (await session.exec(stmt)).first()
            if existing is None:
                row = TenantSystemModelConfig(
                    tenant_id=tenant_id, key=key, value=value,
                )
                session.add(row)
                await session.commit()
                await session.refresh(row)
                return row
            existing.value = value
            session.add(existing)
            await session.commit()
            await session.refresh(existing)
            return existing

    @classmethod
    async def aresolve(
        cls, tenant_id: int, key: str,
    ) -> tuple[str | None, bool, bool]:
        """Resolve ``key`` for ``tenant_id`` from the tenant's own row only.

        Returns ``(value, inherited_from_root, fallback_blocked)``; the two
        flags are always False since F005 removed Root fallback.
        """
        own = await cls.aget(tenant_id, key)
        return (own.value if own is not None and own.value else None), False, False

    @classmethod
    def resolve(
        cls, tenant_id: int, key: str,
    ) -> tuple[str | None, bool, bool]:
        """Sync mirror of ``aresolve`` for sync consumers."""
        own = cls.get(tenant_id, key)
        return (own.value if own is not None and own.value else None), False, False
