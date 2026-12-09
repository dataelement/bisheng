"""``dev_credential_subject`` — the subject behind a cloud workbench's local-development
credential (v3.1.0 F006, cloud workbench plan v1.4 §4.5).

One row per (tenant, employee, Desktop session, project slug): who asked, from which
Desktop login, for which project, and what that project's manifest declared. The
credential rows in ``api_credential`` point here through ``subject_id`` exactly as a
hosted application's point at ``hosted_app_subject``.

Unlike ``hosted_app_subject`` this table **does** carry ``tenant_id``: the subject is an
employee's declaration, not a platform object with its own row, so isolation has to be
stored here (the tenant filter applies). The resolver reads it with the filter bypassed
and compares the row's tenant against the credential's.

``declaration`` is the resolved form the capability bus can use without re-resolving
names: ``{"models": [name, ...], "knowledge": [{"label", "knowledge_id", "knowledge_name"}]}``.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Index, Integer, String, text
from sqlmodel import Field, select
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType


class DevCredentialSubject(SQLModelSerializable, table=True):
    __tablename__ = "dev_credential_subject"
    __table_args__ = (
        Index("idx_dev_credential_subject_key", "tenant_id", "user_id", "dsh_session_id", "slug", unique=True),
    )

    id: int | None = Field(
        default=None,
        sa_column=Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True),
    )
    tenant_id: int = Field(sa_column=Column(Integer, nullable=False, comment="Tenant the employee asked in"))
    user_id: int = Field(sa_column=Column(BigInteger, nullable=False, comment="The employee (natural person)"))
    dsh_session_id: str = Field(
        sa_column=Column(String(36), nullable=False, comment="Desktop session the credential is bound to")
    )
    session_reference: dict | None = Field(default=None, sa_column=Column(JsonType, nullable=True))
    slug: str = Field(sa_column=Column(String(64), nullable=False, comment="Project slug from bisheng-app.yaml"))
    declaration: dict = Field(
        default_factory=dict,
        sa_column=Column(JsonType, nullable=False, comment="Resolved capability declaration"),
    )
    create_time: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    )
    update_time: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT),
    )

    @property
    def capability_ref(self) -> str:
        """What the capability bus and the model face use in place of an ``app.id``."""
        return dev_capability_ref(self.id)


DEV_CAPABILITY_REF_PREFIX = "dev:"


def dev_capability_ref(subject_id) -> str:
    return f"{DEV_CAPABILITY_REF_PREFIX}{int(subject_id)}"


def dev_subject_id_of(ref) -> int | None:
    """The subject id a ``dev:{id}`` capability ref names, or ``None`` for anything else."""
    if not isinstance(ref, str) or not ref.startswith(DEV_CAPABILITY_REF_PREFIX):
        return None
    try:
        return int(ref[len(DEV_CAPABILITY_REF_PREFIX) :])
    except ValueError:
        return None


class DevCredentialSubjectDao:
    """Single-row reads and the upsert the issuing service needs. Sessions are the caller's job."""

    @classmethod
    async def aget(cls, session: AsyncSession, subject_id: int) -> DevCredentialSubject | None:
        result = await session.exec(select(DevCredentialSubject).where(DevCredentialSubject.id == subject_id))
        return result.first()

    @classmethod
    async def aget_by_key(
        cls, session: AsyncSession, *, tenant_id: int, user_id: int, dsh_session_id: str, slug: str
    ) -> DevCredentialSubject | None:
        result = await session.exec(
            select(DevCredentialSubject).where(
                DevCredentialSubject.tenant_id == tenant_id,
                DevCredentialSubject.user_id == user_id,
                DevCredentialSubject.dsh_session_id == dsh_session_id,
                DevCredentialSubject.slug == slug,
            )
        )
        return result.first()

    @classmethod
    async def aupsert(
        cls,
        session: AsyncSession,
        *,
        tenant_id: int,
        user_id: int,
        dsh_session_id: str,
        slug: str,
        declaration: dict,
        session_reference: dict | None = None,
    ) -> DevCredentialSubject:
        row = await cls.aget_by_key(
            session, tenant_id=tenant_id, user_id=user_id, dsh_session_id=dsh_session_id, slug=slug
        )
        if row is None:
            row = DevCredentialSubject(
                tenant_id=tenant_id, user_id=user_id, dsh_session_id=dsh_session_id, slug=slug, declaration=declaration
            )
        else:
            row.declaration = declaration
        row.session_reference = session_reference
        session.add(row)
        await session.flush()
        return row
