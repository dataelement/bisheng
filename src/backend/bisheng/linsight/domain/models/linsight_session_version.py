import logging
from datetime import datetime
from enum import Enum

from sqlalchemy import CHAR, Boolean, Column, DateTime, ForeignKey, Integer, Text, text
from sqlalchemy import Enum as SQLEnum
from sqlmodel import Field, col, delete, select, update

from bisheng.common.models.base import SQLModelSerializable
from bisheng.common.services.failure_context import FailureContextAdapter
from bisheng.common.services.llm_error_classifier import recover_model_transport_failure
from bisheng.core.database import get_async_db_session
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType, json_search_exists
from bisheng.database.base import uuid_hex

logger = logging.getLogger(__name__)

# F004 decision 7: the LangGraph thread a run uses is stored on the run record,
# inside the existing ``api_meta`` JSON column (no schema change). The key sits
# next to the Open API keys; ``is_unattended_run`` only looks at ``channel``, so a
# workbench run that carries just this key stays an attended run.
RUN_THREAD_ID_KEY = "thread_id"


def get_run_thread_id(version) -> str:
    """The LangGraph thread id of this run record.

    Records written before F004 (and records written while a tenant had the
    unified runtime switched off, before the switch was removed) store nothing:
    their thread id is the session version id.
    """
    meta = getattr(version, "api_meta", None)
    stored = meta.get(RUN_THREAD_ID_KEY) if isinstance(meta, dict) else None
    if isinstance(stored, str) and stored.strip():
        return stored
    return str(version.id)


def has_stored_run_thread_id(version) -> bool:
    meta = getattr(version, "api_meta", None)
    stored = meta.get(RUN_THREAD_ID_KEY) if isinstance(meta, dict) else None
    return isinstance(stored, str) and bool(stored.strip())


def set_run_thread_id(version, thread_id: str) -> None:
    """Record ``thread_id`` on the run record. Builds a new dict so the ORM sees the change."""
    meta = getattr(version, "api_meta", None)
    version.api_meta = {**(meta if isinstance(meta, dict) else {}), RUN_THREAD_ID_KEY: str(thread_id)}


class SessionVersionStatusEnum(str, Enum):
    """
    Ideas Session Version Status Enumeration
    """

    # not implemented
    NOT_STARTED = "not_started"
    # Sedang berlangsung
    IN_PROGRESS = "in_progress"
    # Run Completed
    COMPLETED = "completed"
    #  has failed to run...
    FAILED = "failed"
    # SOP Generation Failed
    SOP_GENERATION_FAILED = "sop_generation_failed"
    # TERMINATION
    TERMINATED = "terminated"
    # Parked on an ask_user interrupt, waiting for the user's answer
    # (park-and-release). A dedicated state — NOT IN_PROGRESS — so the
    # worker-startup crash sweep (check_and_terminate_incomplete_tasks, which
    # terminates IN_PROGRESS tasks whose Redis owner key is gone) does not
    # mistake a legitimately parked task for a crashed one. Resume flips it back
    # to IN_PROGRESS.
    WAITING_FOR_USER_INPUT = "waiting_for_user_input"


class LinsightSessionVersionBase(SQLModelSerializable):
    """
    Inspiration Conversation Version Model Base Class
    """

    session_id: str = Field(
        ...,
        description="SessionsID",
        sa_column=Column(CHAR(36), ForeignKey("message_session.chat_id"), nullable=False, index=True),
    )
    user_id: int = Field(..., description="UsersID", foreign_key="user.user_id", nullable=False)
    question: str = Field(..., description="User Questions", sa_type=Text, nullable=False)
    title: str | None = Field(None, description="Session title", sa_type=Text, nullable=True)
    tools: list[dict] | None = Field(
        None, description="List of available tools", sa_column=Column(JsonType, nullable=True)
    )
    # Personal Knowledge Base
    personal_knowledge_enabled: bool = Field(
        False, description="Whether or not to enable Personal Knowledge Base", sa_type=Boolean
    )
    # Organization Knowledge Base
    org_knowledge_enabled: bool = Field(
        False, description="Whether to enable organization knowledge base", sa_type=Boolean
    )
    # Exact knowledge selection threaded from the daily picker (unified entry,
    # use_knowledge_base). These are the SPECIFIC ids the user chose, so the task
    # agent searches exactly those — not all KBs of a coarse type. organization =
    # NORMAL-type KB ids; knowledge_space = SPACE-type KB ids. Nullable for
    # backward compatibility with sessions created before this column existed.
    organization_knowledge_ids: list[int] | None = Field(
        None, description="Selected organization knowledge base ids", sa_column=Column(JsonType, nullable=True)
    )
    knowledge_space_ids: list[int] | None = Field(
        None, description="Selected knowledge space ids", sa_column=Column(JsonType, nullable=True)
    )
    # F002: the tag the user pinned on a space, {space_id: tag_id}. Deep research
    # searches only that tag's files, like daily chat does.
    knowledge_space_tag_filters: dict[int, int] | None = Field(
        None, description="Pinned tag per knowledge space", sa_column=Column(JsonType, nullable=True)
    )
    files: list[dict] | None = Field(
        None, description="Uploaded files list:", sa_column=Column(JsonType, nullable=True)
    )
    # Raw submitted file refs the worker still has to ingest. Attachment parsing
    # runs the full ETL (minutes on a multi-PDF batch) and used to happen inside
    # the submit request, which nginx cut at 300s; it now happens in the worker
    # right before the run. ``files`` keeps meaning "ingested and usable", so
    # nothing downstream had to learn about this staging column. Worker-only:
    # API responses go through ``public_dump``, which drops it.
    pending_files: list[dict] | None = Field(
        None,
        description="Submitted file refs awaiting worker-side ingestion",
        sa_column=Column(JsonType, nullable=True),
    )
    # F035: per-task execution model id chosen at submit time (nullable; falls
    # back to the tenant linsight_default_model_id when empty).
    model: str | None = Field(None, description="Per-task execution model id", sa_type=Text, nullable=True)
    # F035 Track D: skill names the user picked for this run, persisted so resume /
    # continue (which reload this row) materialize the same skills. The worker copies
    # the matched bundles into the workspace at startup; unselected ones never load.
    # Nullable for back-compat with sessions created before this column existed.
    skills: list[str] | None = Field(
        None, description="Selected skill names for this run", sa_column=Column(JsonType, nullable=True)
    )
    # F073: set only for runs submitted through the Open API (``channel`` ==
    # "open_api_v2"). The worker switches to unattended assembly (no ask_user,
    # no clarify step) and fails fast on missing skills when it is present;
    # workbench runs leave it NULL and keep their behaviour. Also carries the
    # caller's business-context instructions and audit hints (credential id,
    # identity mode). Never exposed through ``public_dump``.
    api_meta: dict | None = Field(
        None, description="Open API submission metadata", sa_column=Column(JsonType, nullable=True)
    )
    # Which skill row owns each directory copied into this session. The name
    # alone is not enough when a personal skill and a tenant skill share it.
    # Not a retention record: deleting a skill does not consult this column.
    skill_snapshot: list[dict] | None = Field(
        None,
        description="Directory ownership for skills copied into this session",
        sa_column=Column(JsonType, nullable=True),
    )
    sop: str | None = Field(None, description="SOPContents", sa_type=Text, nullable=True)
    output_result: dict | None = Field(None, description="Output Results", sa_column=Column(JsonType, nullable=True))
    status: SessionVersionStatusEnum = Field(
        default=SessionVersionStatusEnum.NOT_STARTED,
        description="Session Version Status",
        # Plain VARCHAR (no native ENUM / CHECK): a native ENUM created at table
        # time freezes the allowed set, so a newly-added status like
        # WAITING_FOR_USER_INPUT is rejected with "Data truncated" on upgraded
        # DBs. Storage stays the enum NAME (back-compatible with existing rows).
        sa_column=Column(
            SQLEnum(SessionVersionStatusEnum, native_enum=False, length=50, create_constraint=False),
            nullable=False,
        ),
    )
    score: int | None = Field(None, description="Session Score", ge=1, le=5, nullable=True)
    # Execution Result Feedback Information
    execute_feedback: str | None = Field(
        None, description="Execution Result Feedback Information", sa_type=Text, nullable=True
    )

    # Is there a re-execution
    has_reexecute: bool = Field(default=False, description="Is there a re-execution", sa_type=Boolean, nullable=False)

    # Version
    version: datetime = Field(
        default_factory=datetime.now, description="Session Version Created Time", sa_type=DateTime
    )
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text("1"), index=True, comment="Tenant ID"),
    )


class LinsightSessionVersion(LinsightSessionVersionBase, table=True):
    """
    Inspiration Conversation Version Model
    """

    id: str = Field(
        default_factory=uuid_hex,
        description="Session VersionID",
        sa_column=Column(CHAR(36), unique=True, nullable=False, primary_key=True),
    )

    create_time: datetime = Field(
        default_factory=datetime.now,
        description="Creation Time",
        sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=True, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )

    __tablename__ = "linsight_session_version"

    def public_dump(self) -> dict:
        """``model_dump`` for anything that leaves the server.

        Drops ``pending_files``: each entry carries the presigned temp-bucket
        link the browser uploaded with (7-day validity), and the version list is
        reachable through a share link — echoing them would hand a share
        recipient direct URLs to the submitter's originals. The worker reads the
        column off the row / Redis snapshot, never off an API response.
        """
        data = self.model_dump()
        data.pop("pending_files", None)
        # F073: credential id and caller instructions are internal to the run.
        data.pop("api_meta", None)
        # Directory ownership is for the worker's read and execute checks.
        data.pop("skill_snapshot", None)
        if isinstance(data.get("output_result"), dict):
            if self.status == SessionVersionStatusEnum.FAILED:
                data["output_result"] = recover_model_transport_failure(data["output_result"])
            data["output_result"] = FailureContextAdapter.public_payload(data["output_result"])
        if isinstance(data.get("files"), list):
            data["files"] = [
                FailureContextAdapter.public_payload(item) if isinstance(item, dict) else item for item in data["files"]
            ]
        return data


class LinsightSessionVersionDao:
    """
    Inspiration Session Version Data Access Objects
    """

    @staticmethod
    async def insert_one(session_version: LinsightSessionVersion) -> LinsightSessionVersion:
        """
        Insert an Invisible Sessions version record
        :param session_version: Inspiration Conversation Version Object
        :return: Invisible Conversation Version Object Created
        """

        async with get_async_db_session() as session:
            session.add(session_version)
            await session.commit()
            await session.refresh(session_version)
            return session_version

    @staticmethod
    async def adelete_by_ids(ids: list[str]) -> int:
        """Delete session versions with their execution tasks; return removed version count."""
        unique = list(dict.fromkeys(str(item) for item in ids if item))
        if not unique:
            return 0
        from bisheng.linsight.domain.models.linsight_execute_task import LinsightExecuteTask

        async with get_async_db_session() as session:
            existing = (
                await session.exec(select(LinsightSessionVersion.id).where(col(LinsightSessionVersion.id).in_(unique)))
            ).all()
            task_filter = col(LinsightExecuteTask.session_version_id).in_(unique)
            await session.exec(update(LinsightExecuteTask).where(task_filter).values(parent_task_id=None))
            await session.exec(delete(LinsightExecuteTask).where(task_filter))
            await session.exec(delete(LinsightSessionVersion).where(col(LinsightSessionVersion.id).in_(unique)))
            await session.commit()
            return len(existing)

    @staticmethod
    async def get_by_id(linsight_session_version_id: str) -> LinsightSessionVersion | None:
        """
        According to the Inspiration Conversation versionIDGet Ideas Conversation Version
        :param linsight_session_version_id: Inspiration Conversation VersionID
        :return: Inspiration Conversation Version Object
        """
        async with get_async_db_session() as session:
            statement = select(LinsightSessionVersion).where(
                LinsightSessionVersion.id == str(linsight_session_version_id)
            )  # Explicit Transfer str
            result = await session.exec(statement)
            return result.first()

    @staticmethod
    async def get_session_versions_by_session_id(session_id: str) -> list[LinsightSessionVersion]:
        """Versions of one conversation, newest first.

        Do not ``ORDER BY`` the full row. MySQL filesort packs every selected
        JSON and TEXT column into ``sort_buffer_size``; a session whose files
        or output exceed that buffer fails with error 1038 and the version
        list 500s. Sort the primary key only, then load the rows and keep
        that order.
        """
        async with get_async_db_session() as session:
            id_statement = (
                select(LinsightSessionVersion.id)
                .where(LinsightSessionVersion.session_id == str(session_id))
                .order_by(col(LinsightSessionVersion.version).desc())
            )
            ordered_ids = list((await session.exec(id_statement)).all())
            if not ordered_ids:
                return []
            rows = (
                await session.exec(
                    select(LinsightSessionVersion).where(col(LinsightSessionVersion.id).in_(ordered_ids))
                )
            ).all()
            by_id = {row.id: row for row in rows}
            return [by_id[version_id] for version_id in ordered_ids if version_id in by_id]

    @staticmethod
    async def get_session_version_by_file_id(file_id: str) -> LinsightSessionVersion | None:
        """
        According to DOCUMENTIDGet Ideas Conversation Version
        :param file_id: Doc.ID
        :return: Inspiration Conversation Version Object
        """
        async with get_async_db_session() as session:
            dialect = session.get_bind().dialect.name
            statement = select(LinsightSessionVersion).where(
                json_search_exists(LinsightSessionVersion.files, file_id, dialect)
            )
            result = await session.exec(statement)
            return result.first()

    # Get a list of Ideas session versions based on task status
    @staticmethod
    async def get_session_versions_by_status(status: SessionVersionStatusEnum) -> list[LinsightSessionVersion]:
        """
        Get a list of Ideas session versions based on task status
        :param status: Session Version Status
        :return: Inspiration Session Version List
        """
        async with get_async_db_session() as session:
            statement = select(LinsightSessionVersion).where(LinsightSessionVersion.status == status)
            result = await session.exec(statement)
            return result.all()

    # Bulk Update Ideas Session Version Status
    @staticmethod
    async def batch_update_session_versions_status(
        session_version_ids: list[str], status: SessionVersionStatusEnum, **kwargs
    ) -> None:
        """
        Bulk Update Ideas Session Version Status
        :param session_version_ids: Session VersionIDVertical
        :param status: New Session Version Status
        """
        async with get_async_db_session() as session:
            stmt = (
                update(LinsightSessionVersion)
                .where(col(LinsightSessionVersion.id).in_(session_version_ids))
                .values(status=status, **kwargs)  # Support for additional field updates
            )
            await session.exec(stmt)
            await session.commit()
