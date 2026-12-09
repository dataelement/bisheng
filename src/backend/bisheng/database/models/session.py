import asyncio
from datetime import datetime
from enum import Enum

from sqlalchemy import BigInteger, Index, Integer, String, or_
from sqlmodel import Column, DateTime, Field, col, func, select, text, update

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType
from bisheng.core.database.retry import retry_on_transient_db_conflict
from bisheng.core.database.tenant_filter import apply_strict_tenant_filter
from bisheng.database.models.org_snapshot import astamp_session, stamp_session
from bisheng.database.models.user_group import UserGroupDao


class SensitiveStatus(Enum):
    PASS = 1  # Setuju
    VIOLATIONS = 2  # violates regulation


class MessageSessionBase(SQLModelSerializable):
    """Conversation table"""

    chat_id: str = Field(default=None, primary_key=True, description="Session UniqueID")
    name: str | None = Field(default="", description="SessionName")
    flow_id: str = Field(default="", index=True, description="Apply UniqueID")
    entry_flow_id: str | None = Field(
        default=None,
        sa_column=Column(
            String(255),
            nullable=True,
            comment="F071 knowledge-space visible entry override; null uses flow_id",
        ),
    )
    flow_type: int = Field(description="App type. Skills, assistants, workflows")
    flow_name: str = Field(default="", index=True, description="Application name")
    flow_description: str | None = Field(default=None, description="App Description")
    flow_logo: str | None = Field(default=None, description="Applicationslogo")
    user_id: int = Field(index=True, description="User who created the sessionID")
    # F017 INV-T13: session tenant_id = user leaf (not resource tenant).
    # DB column + idx_message_session_tenant_id exist since v2.5.0/F001.
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(
            Integer,
            nullable=False,
            server_default=text("1"),
            index=True,
            comment="F017: user leaf tenant for INV-T13 derived-data attribution",
        ),
    )
    api_subject_type: str | None = Field(
        default=None,
        sa_column=Column(String(32), nullable=True),
    )
    api_subject_id: int | None = Field(
        default=None,
        sa_column=Column(BigInteger().with_variant(Integer, "sqlite"), nullable=True),
    )
    external_user_id: str | None = Field(
        default=None,
        sa_column=Column(String(128), nullable=True),
    )
    group_ids: list[int] | None = Field(
        default=None, sa_column=Column(JsonType), description="Belongs to a user groupIDVertical"
    )
    is_delete: bool | None = Field(
        default=False, description="Whether the corresponding skill or the session itself was deleted"
    )
    like: int | None = Field(default=0, description="Number of liked messages")
    dislike: int | None = Field(default=0, description="Number of messages clicked")
    copied: int | None = Field(default=0, description="Number of messages copied")
    sensitive_status: int = Field(default=SensitiveStatus.PASS.value, description="Review Status")
    # F003: initiator's primary department when the session was created; later
    # messages inherit it. Sentinels as in ``database/models/org_snapshot.py``.
    operator_dept_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=True, index=True, comment="F003: initiator primary department snapshot"),
    )
    operator_dept_path: str | None = Field(
        default=None,
        sa_column=Column(String(1024), nullable=True, comment="F003: department name path at the time"),
    )
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, index=True, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


class MessageSession(MessageSessionBase, table=True):
    __tablename__ = "message_session"
    __table_args__ = (
        Index("idx_message_session_entry_flow_id", "entry_flow_id"),
        Index(
            "idx_message_session_api_subject",
            "tenant_id",
            "api_subject_type",
            "api_subject_id",
            "update_time",
        ),
    )


class MessageSessionDao(MessageSessionBase):
    @classmethod
    def insert_one(cls, data: MessageSession) -> MessageSession:

        if not data.group_ids:
            user_groups = UserGroupDao.get_user_group(data.user_id)
            data.group_ids = [ug.group_id for ug in user_groups]
        stamp_session(data)

        with get_sync_db_session() as session:
            session.add(data)
            session.commit()
            session.refresh(data)
            return data

    @classmethod
    @retry_on_transient_db_conflict()
    async def async_insert_one(cls, data: MessageSession) -> MessageSession:

        if not data.group_ids:
            user_groups = await UserGroupDao.aget_user_group(data.user_id)
            data.group_ids = [ug.group_id for ug in user_groups]
        await astamp_session(data)

        async with get_async_db_session() as session:
            session.add(data)
            await session.commit()
            await session.refresh(data)
            return data

    @classmethod
    async def delete_session(cls, chat_id: str):
        statement = (
            apply_strict_tenant_filter(update(MessageSession), MessageSession.tenant_id)
            .where(MessageSession.chat_id == chat_id)
            .values(is_delete=True)
        )
        async with get_async_db_session() as session:
            await session.exec(statement)
            await session.commit()

    @classmethod
    def get_one(cls, chat_id: str) -> MessageSession | None:
        statement = select(MessageSession).where(MessageSession.chat_id == chat_id)
        with get_sync_db_session() as session:
            return session.exec(statement).first()

    @classmethod
    async def async_get_one(cls, chat_id: str) -> MessageSession | None:
        statement = select(MessageSession).where(MessageSession.chat_id == chat_id)
        async with get_async_db_session() as session:
            return (await session.exec(statement)).first()

    @classmethod
    def generate_filter_session_statement(
        cls,
        statement,
        chat_ids: list[str] = None,
        sensitive_status: list[SensitiveStatus] = None,
        flow_ids: list[str] = None,
        user_ids: list[int] = None,
        feedback: str = None,
        start_date: datetime = None,
        end_date: datetime = None,
        include_delete: bool = True,
        exclude_chats: list[str] = None,
        flow_type: int = None,
    ):
        if chat_ids:
            statement = statement.where(MessageSession.chat_id.in_(chat_ids))
        if flow_ids:
            statement = statement.where(MessageSession.flow_id.in_(flow_ids))
        if user_ids:
            statement = statement.where(MessageSession.user_id.in_(user_ids))

        if feedback == "like":
            statement = statement.where(MessageSession.like > 0)
        elif feedback == "dislike":
            statement = statement.where(MessageSession.dislike > 0)
        elif feedback == "copied":
            statement = statement.where(MessageSession.copied > 0)

        if not include_delete:
            statement = statement.where(MessageSession.is_delete == False)  # noqa
        if exclude_chats:
            statement = statement.where(MessageSession.chat_id.not_in(exclude_chats))
        if start_date:
            statement = statement.where(MessageSession.create_time >= start_date)
        if end_date:
            statement = statement.where(MessageSession.create_time <= end_date)
        if sensitive_status:
            statement = statement.where(MessageSession.sensitive_status.in_([one.value for one in sensitive_status]))
        if flow_type:
            statement = statement.where(MessageSession.flow_type.in_(flow_type))
        return statement

    @classmethod
    def filter_session(
        cls,
        chat_ids: list[str] = None,
        sensitive_status: list[SensitiveStatus] = None,
        flow_ids: list[str] = None,
        user_ids: list[int] = None,
        feedback: str = None,
        start_date: datetime = None,
        end_date: datetime = None,
        include_delete: bool = True,
        exclude_chats: list[str] = None,
        page: int = 0,
        limit: int = 0,
        flow_type: list[int] = None,
        order_by_update_time: bool = False,
    ) -> list[MessageSession]:
        statement = select(MessageSession)
        statement = cls.generate_filter_session_statement(
            statement,
            chat_ids,
            sensitive_status,
            flow_ids,
            user_ids,
            feedback,
            start_date,
            end_date,
            include_delete,
            exclude_chats,
            flow_type=flow_type,
        )
        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        # Order by update_time or create_time
        if order_by_update_time:
            statement = statement.order_by(MessageSession.update_time.desc())
        else:
            statement = statement.order_by(MessageSession.create_time.desc())
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    def get_statement_results_sync(cls, statement, page: int = 0, limit: int = 0) -> list[MessageSession]:
        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        with get_sync_db_session() as session:
            return list(session.exec(statement).all())

    @classmethod
    async def afilter_session(
        cls,
        chat_ids: list[str] = None,
        sensitive_status: list[SensitiveStatus] = None,
        flow_ids: list[str] = None,
        user_ids: list[int] = None,
        feedback: str = None,
        start_date: datetime = None,
        end_date: datetime = None,
        include_delete: bool = True,
        exclude_chats: list[str] = None,
        page: int = 0,
        limit: int = 0,
        flow_type: list[int] = None,
    ) -> list[MessageSession]:

        statement = select(MessageSession)
        statement = cls.generate_filter_session_statement(
            statement,
            chat_ids,
            sensitive_status,
            flow_ids,
            user_ids,
            feedback,
            start_date,
            end_date,
            include_delete,
            exclude_chats,
            flow_type=flow_type,
        )
        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        statement = statement.order_by(MessageSession.create_time.desc())

        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    async def get_statement_results(cls, statement, page: int = 0, limit: int = 0) -> list[MessageSession]:
        if page and limit:
            statement = statement.offset((page - 1) * limit).limit(limit)
        statement = statement.order_by(MessageSession.create_time.desc())
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()

    @classmethod
    async def get_statement_count(cls, statement) -> int:
        count_statement = select(func.count()).select_from(statement.subquery())
        async with get_async_db_session() as session:
            result = await session.exec(count_statement)
            return result.first()

    @classmethod
    async def filter_session_count(
        cls,
        chat_ids: list[str] = None,
        sensitive_status: list[SensitiveStatus] = None,
        flow_ids: list[str] = None,
        user_ids: list[int] = None,
        feedback: str = None,
        start_date: datetime = None,
        end_date: datetime = None,
        include_delete: bool = True,
        exclude_chats: list[str] = None,
        flow_type: list[int] = None,
    ) -> int:
        statement = select(func.count(MessageSession.chat_id))
        statement = cls.generate_filter_session_statement(
            statement,
            chat_ids,
            sensitive_status,
            flow_ids,
            user_ids,
            feedback,
            start_date,
            end_date,
            include_delete,
            exclude_chats,
            flow_type=flow_type,
        )
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.first()

    @classmethod
    def update_sensitive_status(cls, chat_id: str, sensitive_status: SensitiveStatus):
        statement = (
            apply_strict_tenant_filter(update(MessageSession), MessageSession.tenant_id)
            .where(MessageSession.chat_id == chat_id)
            .values(sensitive_status=sensitive_status.value)
        )
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()

    @classmethod
    def add_like_count(cls, chat_id: str, like_count: int):
        if like_count == 0:
            return
        statement = (
            apply_strict_tenant_filter(update(MessageSession), MessageSession.tenant_id)
            .where(MessageSession.chat_id == chat_id)
            .values(like=MessageSession.like + like_count)
        )
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()

    @classmethod
    def add_dislike_count(cls, chat_id: str, dislike_count: int):
        if dislike_count == 0:
            return
        statement = (
            apply_strict_tenant_filter(update(MessageSession), MessageSession.tenant_id)
            .where(MessageSession.chat_id == chat_id)
            .values(dislike=MessageSession.dislike + dislike_count)
        )
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()

    @classmethod
    def add_copied_count(cls, chat_id: str, copied_count: int):
        if copied_count == 0:
            return
        statement = (
            apply_strict_tenant_filter(update(MessageSession), MessageSession.tenant_id)
            .where(MessageSession.chat_id == chat_id)
            .values(copied=MessageSession.copied + copied_count)
        )
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()

    @classmethod
    def update_session_info_by_flow(cls, name: str, description: str, logo: str, flow_id: str, flow_type: int):
        statement = (
            apply_strict_tenant_filter(update(MessageSession), MessageSession.tenant_id)
            .where(MessageSession.flow_id == flow_id, MessageSession.flow_type == flow_type)
            .values(flow_name=name, flow_description=description, flow_logo=logo)
        )
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()

    @classmethod
    @retry_on_transient_db_conflict()
    async def update_session_name(
        cls, chat_id: str, name: str, *, only_if_default: bool = False, tenant_id: int | None = None
    ) -> bool:
        statement = (
            apply_strict_tenant_filter(update(MessageSession), MessageSession.tenant_id)
            .where(col(MessageSession.chat_id) == chat_id)
            .values(name=name, update_time=datetime.now())
        )
        if only_if_default:
            if tenant_id is None:
                raise ValueError("tenant_id is required for a generated session title")
            statement = statement.where(
                col(MessageSession.tenant_id) == tenant_id,
                or_(col(MessageSession.name).is_(None), col(MessageSession.name) == ""),
                or_(col(MessageSession.is_delete) == False, col(MessageSession.is_delete).is_(None)),  # noqa: E712
            )
        async with get_async_db_session() as session:
            result = await session.exec(statement)
            await session.commit()
            return result.rowcount > 0

    @classmethod
    @retry_on_transient_db_conflict()
    async def touch_session(cls, chat_id: str):
        statement = (
            apply_strict_tenant_filter(update(MessageSession), MessageSession.tenant_id)
            .where(col(MessageSession.chat_id) == chat_id)
            .values(update_time=datetime.now())
        )

        async def _run() -> None:
            async with get_async_db_session() as session:
                await session.exec(statement)
                await session.commit()

        # Shield the UPDATE -> COMMIT so a cancelled request cannot interrupt it
        # between taking the row lock and committing, which would leak the lock
        # (idle-in-transaction) and stall the pool. AUTOCOMMIT was avoided
        # because the dmAsync dialect cannot reset the isolation level on
        # connection checkin while a transaction is open ([CODE:-6510]).
        await asyncio.shield(_run())

    @classmethod
    @retry_on_transient_db_conflict()
    def update_session_name_sync(
        cls, chat_id: str, name: str, *, only_if_default: bool = False, tenant_id: int | None = None
    ) -> bool:
        statement = (
            apply_strict_tenant_filter(update(MessageSession), MessageSession.tenant_id)
            .where(col(MessageSession.chat_id) == chat_id)
            .values(name=name, update_time=datetime.now())
        )
        if only_if_default:
            if tenant_id is None:
                raise ValueError("tenant_id is required for a generated session title")
            # Bulk UPDATEs do not receive the automatic tenant SELECT filter.
            statement = statement.where(
                col(MessageSession.tenant_id) == tenant_id,
                or_(col(MessageSession.name).is_(None), col(MessageSession.name) == ""),
                or_(col(MessageSession.is_delete) == False, col(MessageSession.is_delete).is_(None)),  # noqa: E712
            )
        with get_sync_db_session() as session:
            result = session.exec(statement)
            session.commit()
            return result.rowcount > 0

    @classmethod
    async def get_user_used_apps(
        cls, user_id: int = None, flow_types: list[int] = None, use_create_time: bool = False
    ) -> list[tuple]:
        """
        Query the list of apps used by the user (or all users if user_id is None).
        Deduplicate by flow_id, keeping the record with the latest time.

        Args:
            user_id: User ID, or None to query across all users
            flow_types: List of flow types to filter (e.g., [FlowType.ASSISTANT.value, FlowType.WORKFLOW.value])
            use_create_time: If True, use create_time instead of update_time

        Returns:
            List of tuples: [(flow_id, last_used_time, flow_type), ...]
        """
        # Subquery: get the max time for each flow_id
        time_col = MessageSession.create_time if use_create_time else MessageSession.update_time
        conditions = [MessageSession.is_delete == False]  # noqa
        if user_id is not None:
            conditions.append(MessageSession.user_id == user_id)

        subquery = select(
            MessageSession.flow_id, func.max(time_col).label("last_used_time"), MessageSession.flow_type
        ).where(*conditions)

        if flow_types:
            subquery = subquery.where(MessageSession.flow_type.in_(flow_types))

        subquery = subquery.group_by(MessageSession.flow_id, MessageSession.flow_type).subquery()

        # Main query: order by last_used_time desc
        statement = select(subquery.c.flow_id, subquery.c.last_used_time, subquery.c.flow_type).order_by(
            subquery.c.last_used_time.desc()
        )

        async with get_async_db_session() as session:
            result = await session.exec(statement)
            return result.all()
