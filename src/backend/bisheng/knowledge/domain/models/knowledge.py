from collections.abc import Sequence
from datetime import datetime
from enum import Enum
from typing import Any, Optional, Union

from pydantic import BaseModel, field_validator
from sqlalchemy import Boolean, Index, Integer, String, exists
from sqlmodel import Column, DateTime, Field, case, delete, func, or_, select, text, update
from sqlmodel.sql.expression import Select, SelectOfScalar, col

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import (
    UPDATE_TIME_SERVER_DEFAULT,
    JsonType,
    StrJoinKey,
    name_sort_clauses,
)
from bisheng.core.database.manager import get_database_connection
from bisheng.knowledge.domain.models.knowledge_file import (
    ABNORMAL_FILE_STATUSES,
    FileType,
    KnowledgeFile,
    KnowledgeFileDao,
)


class KnowledgeTypeEnum(Enum):
    QA = 1  # QAThe knowledge base upon
    NORMAL = 0  # Docly Knowledge Base
    # Deprecated: the workbench personal knowledge base was retired; kept only
    # so historical rows with type=2 continue to decode. New code must not
    # create PRIVATE knowledge bases and existing list endpoints stop serving
    # them (see /api/v1/knowledge).
    PRIVATE = 2  # Workbench Personal Knowledge Base (deprecated)
    SPACE = 3  # Knowledge Space


class AuthTypeEnum(str, Enum):
    PUBLIC = "public"
    PRIVATE = "private"
    APPROVAL = "approval"


class KnowledgeState(Enum):
    UNPUBLISHED = 0
    PUBLISHED = 1  # Document Knowledge Base Success Status
    COPYING = 2
    REBUILDING = 3  # Status in Document Knowledge Base Reconstruction
    FAILED = 4  # Status of Documentation Knowledge Base Reconstruction Failure


class MetadataFieldType(str, Enum):
    """Metadata field type"""

    STRING = "string"
    NUMBER = "number"
    TIME = "time"

    # Case-insensitive enumeration matching
    @classmethod
    def _missing_(cls, value: Any) -> Optional["MetadataFieldType"]:
        if isinstance(value, str):
            for member in cls:
                if member.value.lower() == value.lower():
                    return member
        return None


class KnowledgeBase(SQLModelSerializable):
    user_id: int | None = Field(default=None, index=True)
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text("1"), index=True, comment="Tenant ID"),
    )
    name: str = Field(index=True, min_length=1, max_length=200, description="Knowledge Base Name")
    type: int = Field(
        index=False,
        default=KnowledgeTypeEnum.NORMAL.value,
        description="Knowledge Base Type, value from KnowledgeTypeEnum",
    )
    description: str | None = Field(default=None, index=True)
    model: str | None = Field(default=None, index=False)
    collection_name: str | None = Field(default=None, index=False)
    index_name: str | None = Field(default=None, index=False)
    state: int | None = Field(
        index=False, default=KnowledgeState.PUBLISHED.value, description="value from KnowledgeState"
    )
    is_released: bool = Field(default=False, description="is released to knowledge space square")
    auth_type: AuthTypeEnum = Field(default=AuthTypeEnum.PUBLIC, description="Authentication Type")
    is_shared: bool = Field(
        default=False,
        sa_column=Column(
            Boolean,
            nullable=False,
            server_default=text("0"),
            comment="F017: Root resource shared to all children (mirrors FGA shared_with tuples)",
        ),
    )
    auto_tag_enabled: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=text("0"), comment="是否启用自动标签"),
    )
    auto_tag_library_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=True, index=True, comment="绑定的自动标签库ID"),
    )

    metadata_fields: list[dict] | None = Field(
        default=None,
        sa_column=Column(JsonType, nullable=True),
        description="Metadata Field Configuration for Knowledge Base",
    )
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )

    @field_validator("model", mode="before")
    @classmethod
    def convert_model(cls, v: Any) -> str:
        if isinstance(v, int):
            v = str(v)
        return v


class Knowledge(KnowledgeBase, table=True):
    copy_source_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    copy_target_id: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    __table_args__ = (
        Index(
            "uq_knowledge_creation_request",
            "tenant_id",
            "user_id",
            "type",
            "creation_request_id",
            unique=True,
        ),
    )

    id: int | None = Field(default=None, primary_key=True)
    # Server-owned metadata lives only on the ORM model. KnowledgeBase is
    # inherited by legacy response DTOs, whose shape must remain unchanged.
    # Some legacy endpoints return this ORM directly inside an Any envelope;
    # exclude private columns there too. Owners use attributes and explicit DTOs.
    processing_defaults: dict | None = Field(default=None, exclude=True, sa_column=Column(JsonType, nullable=True))
    processing_config_version: int = Field(
        default=0, exclude=True, sa_column=Column(Integer, nullable=False, server_default=text("0"))
    )
    metadata_schema_revision: int = Field(
        default=0, exclude=True, sa_column=Column(Integer, nullable=False, server_default=text("0"))
    )
    model_config_revision: int = Field(
        default=0, exclude=True, sa_column=Column(Integer, nullable=False, server_default=text("0"))
    )
    # Effective switch settings belong to the business resource, never a job's
    # historical parameters. The owning use case validates the phase contract.
    model_transition: dict | None = Field(default=None, exclude=True, sa_column=Column(JsonType, nullable=True))
    index_generation: str | None = Field(default=None, exclude=True, max_length=64)
    migration_origin: str | None = Field(default=None, exclude=True, max_length=64)
    creation_request_id: str | None = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
    )
    creation_payload_hash: str | None = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
    )


def _personal_space_quota_count_predicate():
    """Only personal quota counts exempt a durable, nonempty migration origin."""
    return or_(col(Knowledge.migration_origin).is_(None), Knowledge.migration_origin == "")


class KnowledgeRead(KnowledgeBase):
    id: int
    user_name: str | None = None
    copiable: bool | None = None
    is_pinned: bool | None = False
    actions: list[str] | None = None
    has_abnormal_files: bool = False


class KnowledgeUpdate(BaseModel):
    knowledge_id: int
    name: str | None = None
    description: str | None = None


class KnowledgeCreate(BaseModel):
    user_id: int | None = Field(default=None, index=True)
    name: str = Field(index=True, min_length=1, max_length=200, description="Knowledge Base Name")
    type: int = Field(
        index=False,
        default=KnowledgeTypeEnum.NORMAL.value,
        description="Knowledge Base Type, value from KnowledgeTypeEnum",
    )
    description: str | None = Field(default=None, index=True)
    model: str | None = Field(
        default=None,
        index=False,
        description=(
            "Embedding model ID for types 0/1; ignored for type 3. POST /api/v2/filelib/ accepts "
            "an omitted value and then uses the default knowledge-base embedding model of the tenant."
        ),
    )
    collection_name: str | None = Field(default=None, index=False)
    index_name: str | None = Field(default=None, index=False)
    state: int | None = Field(
        index=False, default=KnowledgeState.PUBLISHED.value, description="value from KnowledgeState"
    )
    is_released: bool = Field(default=False, description="is released to knowledge space square")
    auth_type: AuthTypeEnum = Field(default=AuthTypeEnum.PUBLIC, description="Authentication Type")
    is_shared: bool = Field(default=False)
    auto_tag_enabled: bool = Field(default=False)
    auto_tag_library_id: int | None = None
    metadata_fields: list[dict] | None = Field(
        default=None, description="Metadata Field Configuration for Knowledge Base"
    )
    is_partition: bool | None = None

    @field_validator("model", mode="before")
    @classmethod
    def convert_model(cls, v: Any) -> str:
        if isinstance(v, int):
            v = str(v)
        return v


def assert_copy_ready(row):
    from bisheng.common.errcode.knowledge import KnowledgeCPError

    if (
        row is not None
        and row.copy_source_id is not None
        and row.copy_target_id is None
        and row.state != KnowledgeState.PUBLISHED.value
    ):
        raise KnowledgeCPError(msg=f"Knowledge copy is not ready: {row.id}")
    return row


class KnowledgeDao(KnowledgeBase):
    @classmethod
    async def aget_by_creation_request(
        cls,
        *,
        tenant_id: int,
        user_id: int,
        knowledge_type: int,
        creation_request_id: str,
    ) -> Knowledge | None:
        async with get_async_db_session() as session:
            statement = (
                select(Knowledge)
                .where(
                    or_(
                        Knowledge.copy_source_id.is_(None),
                        Knowledge.state == KnowledgeState.PUBLISHED.value,
                        Knowledge.copy_target_id.is_not(None),
                    )
                )
                .where(
                    Knowledge.tenant_id == tenant_id,
                    Knowledge.user_id == user_id,
                    Knowledge.type == knowledge_type,
                    Knowledge.creation_request_id == creation_request_id,
                )
            )
            return (await session.exec(statement)).first()

    @classmethod
    def insert_one(cls, data: Knowledge) -> Knowledge:
        with get_sync_db_session() as session:
            session.add(data)
            session.commit()
            session.refresh(data)
            return data

    @classmethod
    async def async_insert_one(cls, data: Knowledge) -> Knowledge:
        async with get_async_db_session() as session:
            session.add(data)
            await session.commit()
            await session.refresh(data)
            return data

    @classmethod
    def update_one(cls, data: Knowledge) -> Knowledge:
        with get_sync_db_session() as session:
            session.add(data)
            session.commit()
            session.refresh(data)
            return data

    @classmethod
    async def aupdate_one(cls, data: Knowledge) -> Knowledge:
        async with get_async_db_session() as session:
            session.add(data)
            await session.commit()
            await session.refresh(data)
            return data

    @classmethod
    async def async_update_state(cls, knowledge_id: int, state: KnowledgeState, update_time: datetime | None = None):
        async with get_async_db_session() as session:
            statement = update(Knowledge).where(col(Knowledge.id) == knowledge_id)
            statement = statement.values(state=state.value, update_time=update_time or datetime.now())
            await session.exec(statement)
            await session.commit()

    @classmethod
    def update_state(cls, knowledge_id: int, state: KnowledgeState, update_time: datetime | None = None):
        with get_sync_db_session() as session:
            statement = update(Knowledge).where(col(Knowledge.id) == knowledge_id)
            statement = statement.values(state=state.value, update_time=update_time or datetime.now())
            session.exec(statement)
            session.commit()

    @classmethod
    def update_knowledge_update_time(cls, knowledge: Knowledge):
        statement = update(Knowledge).where(Knowledge.id == knowledge.id).values(update_time=text("NOW()"))
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()

    @classmethod
    async def async_update_knowledge_update_time_by_id(cls, knowledge_id: int):
        statement = update(Knowledge).where(col(Knowledge.id) == knowledge_id).values(update_time=text("NOW()"))
        async with get_async_db_session() as session:
            await session.exec(statement)
            await session.commit()

    @classmethod
    def query_by_id(cls, knowledge_id: int) -> Knowledge:
        with get_sync_db_session() as session:
            return assert_copy_ready(session.get(Knowledge, knowledge_id))

    @classmethod
    async def aquery_by_id(cls, knowledge_id: int) -> Knowledge:
        async with get_async_db_session() as session:
            return assert_copy_ready(await session.get(Knowledge, knowledge_id))

    @classmethod
    async def async_query_by_id(cls, knowledge_id: int) -> Knowledge:
        async with get_async_db_session() as session:
            result = await session.execute(select(Knowledge).where(Knowledge.id == knowledge_id))
            return assert_copy_ready(result.scalars().first())

    @classmethod
    def get_list_by_ids(cls, ids: list[int]) -> list[Knowledge]:
        with get_sync_db_session() as session:
            return session.exec(select(Knowledge).where(Knowledge.id.in_(ids))).all()

    @classmethod
    async def aget_list_by_ids(cls, ids: list[int]) -> list[Knowledge]:
        async with get_async_db_session() as session:
            result = await session.exec(select(Knowledge).where(col(Knowledge.id).in_(ids)))
            return result.all()

    @classmethod
    async def aget_by_exact_names(cls, names: list[str]) -> list[Knowledge]:
        """Every knowledge base whose name is exactly one of ``names``.

        Unlike :meth:`aget_knowledge_by_name` this returns **all** matches rather
        than the first: a name is not unique within a tenant, and a caller that
        has to tell "one match" from "several" (F055's capability declaration
        resolves ``knowledge_bases[].name`` and must refuse an ambiguous one
        instead of binding to whichever row was created first) cannot do that
        with a ``.first()``.
        """
        if not names:
            return []
        async with get_async_db_session() as session:
            result = await session.exec(select(Knowledge).where(col(Knowledge.name).in_(names)))
            return result.all()

    @classmethod
    async def aget_knowledge_ids_created_by(
        cls,
        user_id: int,
        knowledge_type: KnowledgeTypeEnum,
    ) -> list[int]:
        """当前用户在指定类型下创建的知识库主键，用于与 OpenFGA can_read 列表取并集。"""
        async with get_async_db_session() as session:
            stmt = select(Knowledge.id).where(
                Knowledge.user_id == user_id,
                Knowledge.type == knowledge_type.value,
            )
            result = await session.exec(stmt)
            rows = result.all()
        out: list[int] = []
        for row in rows:
            if row is None:
                continue
            rid = row[0] if isinstance(row, tuple) else row
            out.append(int(rid))
        return out

    @classmethod
    def _user_knowledge_filters(
        cls,
        statement: Any,
        user_id: int,
        knowledge_id_extra: list[int] = None,
        knowledge_type: KnowledgeTypeEnum = None,
        name: str = None,
        page: int = 0,
        limit: int = 0,
        filter_knowledge: list[int] = None,
    ) -> Union[Select, SelectOfScalar]:
        if knowledge_id_extra:
            statement = statement.where(or_(Knowledge.id.in_(knowledge_id_extra), Knowledge.user_id == user_id))
        else:
            statement = statement.where(Knowledge.user_id == user_id)
        if filter_knowledge:
            statement = statement.where(Knowledge.id.in_(filter_knowledge))
        # 使用 is not None：避免 NORMAL=0 被当作「未传类型」而漏掉 type 条件
        if knowledge_type is not None:
            statement = statement.where(Knowledge.type == knowledge_type.value)
        if name:
            conditions = [col(Knowledge.name).like(f"%{name}%"), col(Knowledge.description).like(f"%{name}%")]

            file_knowledge_ids = KnowledgeFileDao.get_knowledge_ids_by_name(name)
            if file_knowledge_ids:
                conditions.append(Knowledge.id.in_(file_knowledge_ids))

            if conditions:
                statement = statement.where(or_(*conditions))

        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        return statement

    @classmethod
    def get_user_knowledge(
        cls,
        user_id: int,
        knowledge_id_extra: list[int] = None,
        knowledge_type: KnowledgeTypeEnum = None,
        name: str = None,
        page: int = 0,
        limit: int = 10,
        filter_knowledge: list[int] = None,
    ) -> list[Knowledge]:
        statement = select(Knowledge).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )

        statement = cls._user_knowledge_filters(
            statement, user_id, knowledge_id_extra, knowledge_type, name, page, limit, filter_knowledge
        )

        statement = statement.order_by(Knowledge.update_time.desc())
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    async def aget_user_knowledge(
        cls,
        user_id: int,
        knowledge_id_extra: list[int] = None,
        knowledge_type: KnowledgeTypeEnum = None,
        name: str = None,
        sort_by: str = "update_time",
        page: int = 0,
        limit: int = 10,
        filter_knowledge: list[int] = None,
        preferred_ids: list[int] | None = None,
        cursor: Sequence | None = None,
    ) -> list[Knowledge]:
        """List user-visible knowledge bases.

        F027: when ``cursor`` is provided, the OFFSET path is bypassed and a
        keyset WHERE predicate is injected for ``sort_by`` ∈
        ``{create_time, update_time}``. ``preferred_ids`` pinning is ignored
        when ``cursor`` is set (pinning is a first-page-only feature).
        """
        statement = select(Knowledge).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )

        # When using cursor-based keyset, suppress OFFSET inside _user_knowledge_filters.
        page_for_filter = 0 if cursor is not None else page
        statement = cls._user_knowledge_filters(
            statement, user_id, knowledge_id_extra, knowledge_type, name, page_for_filter, limit, filter_knowledge
        )
        if cursor is not None:
            # Cursor mode: append keyset WHERE and LIMIT only.
            statement = cls._apply_keyset_where(statement, sort_by, cursor)
            statement = statement.limit(limit)
        elif not page and limit:
            # The first cursor page uses page=0 and cursor=None.  Keep it
            # bounded instead of accidentally returning every candidate row.
            statement = statement.limit(limit)

        order_clauses = []
        # Pinning is a first-page-only UX; suppress it when continuing a cursor.
        if preferred_ids and cursor is None:
            # Float pinned ids to the top of the global sort so they land on page 1
            # no matter what sort_by is, then fall back to the requested sort.
            order_clauses.append(case((Knowledge.id.in_(preferred_ids), 0), else_=1))
        if sort_by == "create_time":
            order_clauses.append(Knowledge.create_time.desc())
            order_clauses.append(Knowledge.id.desc())  # tie-breaker for keyset
        elif sort_by == "update_time":
            order_clauses.append(Knowledge.update_time.desc())
            order_clauses.append(Knowledge.id.desc())
        elif sort_by == "name":
            db_conn = await get_database_connection()
            order_clauses.extend(name_sort_clauses(db_conn.async_engine.dialect.name))
        if order_clauses:
            statement = statement.order_by(*order_clauses)
        async with get_async_db_session() as session:
            return (await session.exec(statement)).all()

    @classmethod
    def _apply_keyset_where(cls, statement, sort_by: str, cursor: Sequence):
        """F027: inject keyset WHERE for cursor continuation.

        Only valid for sort_by ∈ {create_time, update_time}; name sort uses
        pseudo-cursor (offset) per AD-15.
        """
        from bisheng.database.utils.keyset import build_keyset_where

        if sort_by == "create_time":
            sort_cols = (Knowledge.create_time, Knowledge.id)
        elif sort_by == "update_time":
            sort_cols = (Knowledge.update_time, Knowledge.id)
        else:
            # name sort or unknown — cursor mode is invalid; service should
            # have routed this to the offset path. Defensive no-op.
            return statement
        return statement.where(build_keyset_where(sort_cols, tuple(cursor), descending=True))

    @classmethod
    def count_user_knowledge(
        cls,
        user_id: int,
        knowledge_id_extra: list[int] = None,
        knowledge_type: KnowledgeTypeEnum = None,
        name: str = None,
    ) -> int:
        statement = select(func.count(Knowledge.id)).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )
        statement = cls._user_knowledge_filters(statement, user_id, knowledge_id_extra, knowledge_type, name)
        with get_sync_db_session() as session:
            return session.scalar(statement)

    @classmethod
    async def acount_user_knowledge(
        cls,
        user_id: int,
        knowledge_id_extra: list[int] = None,
        knowledge_type: KnowledgeTypeEnum = None,
        name: str = None,
    ) -> int:
        statement = select(func.count(Knowledge.id)).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )
        statement = cls._user_knowledge_filters(statement, user_id, knowledge_id_extra, knowledge_type, name)
        async with get_async_db_session() as session:
            return await session.scalar(statement)

    @classmethod
    def count_by_filter(cls, filters: list[Any]) -> int:
        with get_sync_db_session() as session:
            return session.scalar(select(Knowledge.id).where(*filters))

    @classmethod
    def filter_knowledge_by_ids(
        cls, knowledge_ids: list[int], keyword: str = None, page: int = 0, limit: int = 0
    ) -> (list[Knowledge], int):
        """
        Based on keywords and knowledge baseidFilter out the corresponding knowledge base

        """
        statement = select(Knowledge).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )
        count_statement = select(func.count(Knowledge.id)).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )
        if knowledge_ids:
            statement = statement.where(Knowledge.id.in_(knowledge_ids))
            count_statement = count_statement.where(Knowledge.id.in_(knowledge_ids))
        if keyword:
            statement = statement.where(
                or_(Knowledge.name.like("%" + keyword + "%"), Knowledge.description.like("%" + keyword + "%"))
            )
            count_statement = count_statement.where(
                or_(Knowledge.name.like("%" + keyword + "%"), Knowledge.description.like("%" + keyword + "%"))
            )
        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        statement = statement.order_by(Knowledge.update_time.desc())
        with get_sync_db_session() as session:
            return session.exec(statement).all(), session.scalar(count_statement)

    @classmethod
    def generate_all_knowledge_filter(
        cls,
        statement,
        name: str = None,
        knowledge_type: KnowledgeTypeEnum = None,
        id_in: list[int] | None = None,
        has_abnormal: bool | None = None,
    ):
        if knowledge_type is not None:
            statement = statement.where(Knowledge.type == knowledge_type.value)

        # F048 visible-first refactor: `id_in` narrows the DB scan to the set
        # of ids the caller can already see (via OpenFGA ListObjects). An empty
        # list is treated as "nothing visible" so the caller does not need to
        # short-circuit separately. `None` keeps the historical unfiltered
        # semantics (admin-bypass path).
        if id_in is not None:
            if not id_in:
                statement = statement.where(text("0=1"))
            else:
                statement = statement.where(Knowledge.id.in_(id_in))

        if name:
            conditions = [col(Knowledge.name).like(f"%{name}%"), col(Knowledge.description).like(f"%{name}%")]

            file_knowledge_ids = KnowledgeFileDao.get_knowledge_ids_by_name(name)
            if file_knowledge_ids:
                conditions.append(Knowledge.id.in_(file_knowledge_ids))

            if conditions:
                statement = statement.where(or_(*conditions))

        # F064: only document KBs have parse-status files. Push EXISTS into
        # the keyset query so cursor pages are not emptied in memory.
        if has_abnormal:
            statement = statement.where(
                exists().where(
                    KnowledgeFile.knowledge_id == Knowledge.id,
                    KnowledgeFile.file_type == FileType.FILE.value,
                    KnowledgeFile.status.in_(sorted(ABNORMAL_FILE_STATUSES)),
                )
            )

        return statement

    @classmethod
    def get_all_knowledge(
        cls, name: str = None, knowledge_type: KnowledgeTypeEnum = None, page: int = 0, limit: int = 0
    ) -> list[Knowledge]:
        statement = select(Knowledge).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )
        statement = cls.generate_all_knowledge_filter(statement, name=name, knowledge_type=knowledge_type)

        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        statement = statement.order_by(Knowledge.update_time.desc())
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    async def aget_all_knowledge(
        cls,
        name: str = None,
        knowledge_type: KnowledgeTypeEnum = None,
        sort_by: str = "update_time",
        page: int = 0,
        limit: int = 0,
        preferred_ids: list[int] | None = None,
        cursor: Sequence | None = None,
        id_in: list[int] | None = None,
        has_abnormal: bool | None = None,
    ) -> list[Knowledge]:
        """Admin/scoped-super-admin path; same cursor semantics as
        ``aget_user_knowledge`` (F027 AD-15).

        ``id_in`` optionally scopes the SELECT to a pre-computed set of
        visible ids. Callers on the F048 visible-first path pass the id set
        returned by ``F048PermissionRuntime.list_visible_objects``; the admin
        bypass path passes ``None``.
        """
        statement = select(Knowledge).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )
        statement = cls.generate_all_knowledge_filter(
            statement,
            name=name,
            knowledge_type=knowledge_type,
            id_in=id_in,
            has_abnormal=has_abnormal,
        )

        if cursor is not None:
            statement = cls._apply_keyset_where(statement, sort_by, cursor)
            statement = statement.limit(limit)
        elif page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        elif limit:
            statement = statement.limit(limit)

        order_clauses = []
        if preferred_ids and cursor is None:
            order_clauses.append(case((Knowledge.id.in_(preferred_ids), 0), else_=1))
        if sort_by == "create_time":
            order_clauses.append(Knowledge.create_time.desc())
            order_clauses.append(Knowledge.id.desc())
        elif sort_by == "update_time":
            order_clauses.append(Knowledge.update_time.desc())
            order_clauses.append(Knowledge.id.desc())
        elif sort_by == "name":
            db_conn = await get_database_connection()
            order_clauses.extend(name_sort_clauses(db_conn.async_engine.dialect.name))
        if order_clauses:
            statement = statement.order_by(*order_clauses)
        async with get_async_db_session() as session:
            return (await session.exec(statement)).all()

    @classmethod
    def count_all_knowledge(cls, name: str = None, knowledge_type: KnowledgeTypeEnum = None) -> int:
        statement = select(func.count(Knowledge.id)).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )
        statement = cls.generate_all_knowledge_filter(statement, name=name, knowledge_type=knowledge_type)
        with get_sync_db_session() as session:
            return session.scalar(statement)

    @classmethod
    async def acount_all_knowledge(cls, name: str = None, knowledge_type: KnowledgeTypeEnum = None) -> int:
        statement = select(func.count(Knowledge.id)).where(
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            )
        )
        statement = cls.generate_all_knowledge_filter(statement, name=name, knowledge_type=knowledge_type)
        async with get_async_db_session() as session:
            return await session.scalar(statement)

    @classmethod
    def update_knowledge_list(cls, knowledge_list: list[Knowledge]):
        with get_sync_db_session() as session:
            for knowledge in knowledge_list:
                session.add(knowledge)
            session.commit()

    @classmethod
    def get_knowledge_by_name(
        cls,
        name: str,
        user_id: int = 0,
        knowledge_type: KnowledgeTypeEnum | int | None = None,
    ) -> Knowledge | None:
        """Get a knowledge base by its exact name, owner, and optional type."""
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(Knowledge.name == name)
        )
        if user_id:
            statement = statement.where(Knowledge.user_id == user_id)
        if knowledge_type is not None:
            type_value = knowledge_type.value if isinstance(knowledge_type, KnowledgeTypeEnum) else knowledge_type
            statement = statement.where(Knowledge.type == type_value)
        with get_sync_db_session() as session:
            return session.exec(statement).first()

    @classmethod
    async def aget_knowledge_by_name(
        cls,
        name: str,
        user_id: int = 0,
        knowledge_type: KnowledgeTypeEnum | int | None = None,
    ) -> Knowledge | None:
        """Async variant of :meth:`get_knowledge_by_name`."""
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(Knowledge.name == name)
        )
        if user_id:
            statement = statement.where(Knowledge.user_id == user_id)
        if knowledge_type is not None:
            type_value = knowledge_type.value if isinstance(knowledge_type, KnowledgeTypeEnum) else knowledge_type
            statement = statement.where(Knowledge.type == type_value)
        async with get_async_db_session() as session:
            return (await session.exec(statement)).first()

    @classmethod
    def delete_knowledge(cls, knowledge_id: int, only_clear: bool = False):
        """
        Delete or empty the knowledge base
        """
        # <g id="Bold">Medical Treatment:</g>knowledge file
        with get_sync_db_session() as session:
            session.exec(delete(KnowledgeFile).where(KnowledgeFile.knowledge_id == knowledge_id))
            # Do not delete knowledge base records when clearing the knowledge base
            if not only_clear:
                session.exec(delete(Knowledge).where(Knowledge.id == knowledge_id))
            session.commit()

    @classmethod
    async def async_delete_knowledge(cls, knowledge_id: int, only_clear: bool = False):
        async with get_async_db_session() as session:
            await session.exec(delete(KnowledgeFile).where(col(KnowledgeFile.knowledge_id) == knowledge_id))
            if not only_clear:
                await session.exec(delete(Knowledge).where(col(Knowledge.id) == knowledge_id))
            await session.commit()

    @classmethod
    def get_knowledge_by_time_range(
        cls, start_time: datetime, end_time: datetime, page: int = 0, page_size: int = 0
    ) -> list[Knowledge]:
        """Get a list of knowledge bases based on the creation timeframe"""
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(Knowledge.create_time >= start_time, Knowledge.create_time < end_time)
        )
        if page and page_size:
            statement = statement.offset((page - 1) * page_size).limit(page_size)
        statement = statement.order_by(col(Knowledge.id).asc())
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    def get_first_knowledge(cls) -> Knowledge | None:
        """Get the first knowledge base"""
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .order_by(col(Knowledge.id).asc())
            .limit(1)
        )
        with get_sync_db_session() as session:
            return session.exec(statement).first()

    # ─── Knowledge Space specific ────────────────────────────────────────────

    @classmethod
    def _exclude_department_spaces(cls, statement):
        from bisheng.knowledge.domain.models.department_knowledge_space import DepartmentKnowledgeSpace

        return statement.where(~col(Knowledge.id).in_(select(DepartmentKnowledgeSpace.space_id)))

    @classmethod
    def count_spaces_by_user(cls, user_id: int, exclude_department_spaces: bool = False) -> int:
        """Count how many Knowledge Spaces a user has created"""
        statement = select(func.count(Knowledge.id)).where(
            Knowledge.user_id == user_id,
            Knowledge.type == KnowledgeTypeEnum.SPACE.value,
            _personal_space_quota_count_predicate(),
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            ),
        )
        if exclude_department_spaces:
            statement = cls._exclude_department_spaces(statement)
        with get_sync_db_session() as session:
            return session.scalar(statement)

    @classmethod
    async def async_count_spaces_by_user(cls, user_id: int, exclude_department_spaces: bool = False) -> int:
        """Async: Count how many Knowledge Spaces a user has created"""
        statement = select(func.count(Knowledge.id)).where(
            Knowledge.user_id == user_id,
            Knowledge.type == KnowledgeTypeEnum.SPACE.value,
            _personal_space_quota_count_predicate(),
            or_(
                Knowledge.copy_source_id.is_(None),
                Knowledge.state == KnowledgeState.PUBLISHED.value,
                Knowledge.copy_target_id.is_not(None),
            ),
        )
        if exclude_department_spaces:
            statement = cls._exclude_department_spaces(statement)
        async with get_async_db_session() as session:
            return await session.scalar(statement)

    @classmethod
    def get_spaces_by_user(cls, user_id: int, order_by: str = "update_time") -> list[Knowledge]:
        """Get all Knowledge Spaces created by a user"""
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(Knowledge.user_id == user_id, Knowledge.type == KnowledgeTypeEnum.SPACE.value)
        )
        statement = cls._apply_space_order(statement, order_by)
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    async def async_get_spaces_by_user(cls, user_id: int, order_by: str = "update_time") -> list[Knowledge]:
        """Async: Get all Knowledge Spaces created by a user"""
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(Knowledge.user_id == user_id, Knowledge.type == KnowledgeTypeEnum.SPACE.value)
        )
        statement = cls._apply_space_order(statement, order_by)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    def get_spaces_by_ids(cls, space_ids: list[int], order_by: str = "update_time") -> list[Knowledge]:
        """Get Knowledge Spaces by a list of IDs"""
        if not space_ids:
            return []
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(Knowledge.id.in_(space_ids), Knowledge.type == KnowledgeTypeEnum.SPACE.value)
        )
        statement = cls._apply_space_order(statement, order_by)
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    async def async_get_spaces_by_ids(cls, space_ids: list[int], order_by: str = "update_time") -> list[Knowledge]:
        """Async: Get Knowledge Spaces by a list of IDs"""
        if not space_ids:
            return []
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(Knowledge.id.in_(space_ids), Knowledge.type == KnowledgeTypeEnum.SPACE.value)
        )
        statement = cls._apply_space_order(statement, order_by)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    async def async_get_joined_spaces_by_visible_ids(
        cls,
        space_ids: list[int],
        *,
        tenant_id: int,
        exclude_creator_id: int | None,
        order_by: str = "update_time",
    ) -> list[Knowledge]:
        """Load one bounded joined-space ID chunk under canonical DB filters.

        ``exclude_creator_id=None`` keeps spaces of every creator.
        """

        if not space_ids:
            return []
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(
                Knowledge.id.in_(space_ids),
                Knowledge.tenant_id == tenant_id,
                Knowledge.type == KnowledgeTypeEnum.SPACE.value,
                Knowledge.state == KnowledgeState.PUBLISHED.value,
            )
        )
        if exclude_creator_id is not None:
            statement = statement.where(Knowledge.user_id != exclude_creator_id)
        statement = cls._exclude_department_spaces(statement)
        statement = cls._apply_space_order(statement, order_by)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    def get_public_spaces(cls, order_by: str = "update_time") -> list[Knowledge]:
        """Get all PUBLIC and APPROVAL Knowledge Spaces (Knowledge Square)"""
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(
                Knowledge.type == KnowledgeTypeEnum.SPACE.value,
                Knowledge.auth_type.in_([AuthTypeEnum.PUBLIC.value, AuthTypeEnum.APPROVAL.value]),
            )
        )
        statement = cls._apply_space_order(statement, order_by)
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    async def async_get_public_spaces(cls, keyword: str = None, order_by: str = "update_time") -> list[Knowledge]:
        """Async: Get all PUBLIC and APPROVAL Knowledge Spaces (Knowledge Square)"""
        statement = (
            select(Knowledge)
            .where(
                or_(
                    Knowledge.copy_source_id.is_(None),
                    Knowledge.state == KnowledgeState.PUBLISHED.value,
                    Knowledge.copy_target_id.is_not(None),
                )
            )
            .where(
                Knowledge.type == KnowledgeTypeEnum.SPACE.value,
                Knowledge.is_released == True,  # noqa: E712 — `IS 1` is rejected by DM8; `= 1` works on both MySQL and DM8
                Knowledge.auth_type.in_([AuthTypeEnum.PUBLIC.value, AuthTypeEnum.APPROVAL.value]),
            )
        )
        if keyword:
            statement = statement.where(
                or_(Knowledge.name.like(f"%{keyword}%"), Knowledge.description.like(f"%{keyword}%"))
            )
        statement = cls._apply_space_order(statement, order_by)
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    def update_space(cls, space: Knowledge) -> Knowledge:
        """Persist an updated Knowledge Space record"""
        with get_sync_db_session() as session:
            session.add(space)
            session.commit()
            session.refresh(space)
            return space

    @classmethod
    async def async_update_space(cls, space: Knowledge) -> Knowledge:
        """Async: Persist an updated Knowledge Space record"""
        async with get_async_db_session() as session:
            session.add(space)
            await session.commit()
            await session.refresh(space)
            return space

    @classmethod
    async def async_get_public_spaces_paginated(
        cls,
        user_id: int,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> list[tuple[Any, ...]]:
        """
        Paginated query of released public/approval spaces for the Knowledge Square.
        Uses multi-table LEFT JOIN:
        - LEFT JOIN space_channel_member for current user's subscription status
        - LEFT JOIN subquery for subscriber count (status=ACTIVE)
        Returns list of tuples:
        (Knowledge, user_subscription_status, user_subscription_update_time, subscriber_count)
        """
        from bisheng.common.models.space_channel_member import (
            REJECTED_STATUS_DISPLAY_WINDOW,
            BusinessTypeEnum,
            MembershipStatusEnum,
            SpaceChannelMember,
        )

        rejection_cutoff = datetime.now() - REJECTED_STATUS_DISPLAY_WINDOW

        # StrJoinKey, not a bare cast: on MySQL the CAST result would carry
        # collation_connection (utf8mb4_0900_ai_ci by default) while
        # space_channel_member.business_id carries the table collation
        # (utf8mb4_unicode_ci) — comparing two differing IMPLICIT collations
        # raises 1267 and turned this endpoint into a 500.
        kid_str = StrJoinKey(col(Knowledge.id))

        # Subquery: count unique active subscribers per space
        subscriber_subq = (
            select(
                SpaceChannelMember.business_id,
                func.count(func.distinct(SpaceChannelMember.user_id)).label("subscriber_count"),
            )
            .where(
                SpaceChannelMember.business_type == BusinessTypeEnum.SPACE,
                SpaceChannelMember.status == MembershipStatusEnum.ACTIVE,
            )
            .group_by(SpaceChannelMember.business_id)
            .subquery()
        )

        # Main query with LEFT JOINs
        query = (
            select(
                Knowledge,
                SpaceChannelMember.status.label("user_subscription_status"),
                SpaceChannelMember.update_time.label("user_subscription_update_time"),
                func.coalesce(subscriber_subq.c.subscriber_count, 0).label("subscriber_count"),
            )
            .outerjoin(
                SpaceChannelMember,
                (kid_str == SpaceChannelMember.business_id)
                & (SpaceChannelMember.business_type == BusinessTypeEnum.SPACE)
                & (SpaceChannelMember.user_id == user_id),
            )
            .outerjoin(
                subscriber_subq,
                kid_str == subscriber_subq.c.business_id,
            )
            .where(
                Knowledge.type == KnowledgeTypeEnum.SPACE.value,
                Knowledge.is_released == True,  # noqa: E712 — `IS 1` is rejected by DM8; `= 1` works on both MySQL and DM8
                Knowledge.auth_type.in_([AuthTypeEnum.PUBLIC.value, AuthTypeEnum.APPROVAL.value]),
            )
        )

        # Keyword filter
        if keyword:
            like_pattern = f"%{keyword}%"
            query = query.where(
                or_(
                    Knowledge.name.like(like_pattern),
                    Knowledge.description.like(like_pattern),
                )
            )

        subscriber_count = func.coalesce(subscriber_subq.c.subscriber_count, 0)

        # Sort by lightweight membership facts only. Permission evaluation remains
        # a response-layer concern and does not affect SQL pagination.
        subscription_order = case(
            (SpaceChannelMember.status.is_(None), 0),
            (
                (SpaceChannelMember.status == MembershipStatusEnum.REJECTED)
                & (SpaceChannelMember.update_time < rejection_cutoff),
                0,
            ),
            else_=1,
        )
        query = query.order_by(
            subscription_order.asc(),
            subscriber_count.desc(),
            func.coalesce(Knowledge.update_time, Knowledge.create_time).desc(),
            Knowledge.id.asc(),
        )

        # Pagination
        offset = (page - 1) * page_size
        query = query.offset(offset).limit(page_size)

        async with get_async_db_session() as session:
            result = await session.exec(query)
            return list(result.all())

    @classmethod
    async def async_count_public_spaces(cls, keyword: str | None = None) -> int:
        """Count total released public/approval spaces matching the keyword filter."""
        query = (
            select(func.count())
            .select_from(Knowledge)
            .where(
                Knowledge.type == KnowledgeTypeEnum.SPACE.value,
                Knowledge.is_released == True,  # noqa: E712 — `IS 1` is rejected by DM8; `= 1` works on both MySQL and DM8
                Knowledge.auth_type.in_([AuthTypeEnum.PUBLIC.value, AuthTypeEnum.APPROVAL.value]),
            )
        )

        if keyword:
            like_pattern = f"%{keyword}%"
            query = query.where(
                or_(
                    Knowledge.name.like(like_pattern),
                    Knowledge.description.like(like_pattern),
                )
            )

        async with get_async_db_session() as session:
            return await session.scalar(query) or 0

    @staticmethod
    def _apply_space_order(statement, order_by: str):
        if order_by == "create_time":
            return statement.order_by(Knowledge.create_time.desc(), Knowledge.id.desc())
        elif order_by == "name":
            return statement.order_by(Knowledge.name.asc(), Knowledge.id.asc())
        else:
            return statement.order_by(Knowledge.update_time.desc(), Knowledge.id.desc())
