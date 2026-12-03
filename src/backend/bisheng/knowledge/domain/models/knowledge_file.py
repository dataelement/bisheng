import json
from datetime import datetime
from enum import Enum
from typing import Any, Literal

# if TYPE_CHECKING:
from pydantic import field_validator
from sqlalchemy import Column, DateTime, Index, Integer, String, Text, or_, text
from sqlmodel import Field, col, delete, func, select, update

from bisheng.common.errcode.http_error import NotFoundError
from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType
from bisheng.core.database.tenant_filter import apply_strict_tenant_filter
from bisheng.database.base import async_get_count, get_count

KNOWLEDGE_FILE_NAME_MAX_LENGTH = 500
KNOWLEDGE_REMARK_MAX_LENGTH = 4096


def _limit_remark(remark: str | None) -> str | None:
    """Keep persisted knowledge remarks within the configured column length."""
    if remark is None:
        return None
    return remark[:KNOWLEDGE_REMARK_MAX_LENGTH]


class KnowledgeFileStatus(int, Enum):
    PROCESSING = 1  # Sedang diproses
    SUCCESS = 2  # Berhasil
    FAILED = 3  # Parse Failure
    REBUILDING = 4  # Rebuilding
    WAITING = 5  # In queue:
    TIMEOUT = 6  # Super24Hour not parsed, parsing timeout
    VIOLATION = 7  # Content safety violation

    @classmethod
    def abnormal_values(cls) -> frozenset[int]:
        """Statuses that surface as an actionable file anomaly."""

        return frozenset(
            {
                cls.FAILED.value,
                cls.TIMEOUT.value,
                cls.VIOLATION.value,
            }
        )

    @classmethod
    def is_abnormal(cls, status: int | None) -> bool:
        return status in cls.abnormal_values()


class QAStatus(Enum):
    DISABLED = 0  # User manually closedQA
    ENABLED = 1  # Enabled
    PROCESSING = 2  # Sedang diproses
    FAILED = 3  # QAFailed to insert vector library


class ParseType(Enum):
    LOCAL = "local"  # Local mode resolution
    UNS = "uns"  # unsService resolution, all converted topdfDoc.

    # 1.3.0After the enumeration, the previous belongs to the file parsed on the version
    ETL4LM = "etl4lm"  # etl4lmService Insights, includingpdfLayout Analysis for
    UN_ETL4LM = "un_etl4lm"  # Nonetl4lmService parsing, nobboxContent, only source files andmdDoc.
    MINERU = "mineru"
    MINERU_V4 = "mineru_v4"
    PADDLE_OCR = "paddle_ocr"
    MINICPM_OCR = "minicpm_ocr"


class FileSource(Enum):
    UPLOAD = "upload"  # user upload
    CHANNEL = "channel"
    SPACE_UPLOAD = "space_upload"
    AUDIO_TRANSCRIPT = "audio_transcript"
    VIDEO_TRANSCRIPT = "video_transcript"
    WEB_LINK = "web_link"


PORTAL_USER_UPLOAD_FILE_SOURCES = (
    FileSource.SPACE_UPLOAD.value,
    FileSource.AUDIO_TRANSCRIPT.value,
    FileSource.VIDEO_TRANSCRIPT.value,
)


class FileType(int, Enum):
    DIR = 0
    FILE = 1


# Library-level "abnormal" for the document-KB outer list (F064) and the
# knowledge-space folder rollup: parse failed, timed out, or content violation.
# Queuing / processing / rebuilding are in-flight, not abnormal.
ABNORMAL_FILE_STATUSES = frozenset(
    {
        KnowledgeFileStatus.FAILED.value,
        KnowledgeFileStatus.TIMEOUT.value,
        KnowledgeFileStatus.VIOLATION.value,
    }
)


class KnowledgeFileBase(SQLModelSerializable):
    user_id: int | None = Field(default=None, index=True)
    user_name: str | None = Field(default=None, index=True)
    knowledge_id: int = Field(index=True)
    thumbnails: str | None = Field(default=None, description="File thumbnails in Stored object name")
    file_name: str = Field(max_length=KNOWLEDGE_FILE_NAME_MAX_LENGTH, index=True)
    file_type: int = Field(default=FileType.FILE.value, description="File type. 0: dir; 1: file")
    file_source: str | None = Field(default=FileSource.UPLOAD.value, description="File source")
    level: int | None = Field(default=0)
    file_level_path: str | None = Field(default=None, index=True)
    abstract: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    file_size: int | None = Field(default=None, index=False, description="File size inbytes")
    md5: str | None = Field(default=None, index=False)
    parse_type: str | None = Field(default=ParseType.LOCAL.value, index=False, description="Files parsed in what mode")
    split_rule: str | None = Field(default=None, sa_column=Column(Text), description="Files parsed in what mode")
    preview_file_object_name: str | None = Field(default=None, index=True, description="Preview File Object name")
    bbox_object_name: str | None = Field(default="", description="bboxFiles inminioStored object name")
    status: int | None = Field(default=KnowledgeFileStatus.WAITING.value)
    object_name: str | None = Field(default=None, index=False, description="Files in Stored object name")
    user_metadata: dict[str, Any] | None = Field(
        default_factory=dict, sa_column=Column(JsonType, nullable=True), description="User-defined metadata"
    )
    remark: str | None = Field(default="", sa_column=Column(String(length=KNOWLEDGE_REMARK_MAX_LENGTH)))
    file_encoding: str | None = Field(
        default=None,
        max_length=64,
        sa_column=Column(String(64), nullable=True),
        description='File encoding for shougang deployment, e.g. "GF-STD-SC-20260500000001". '
        "NULL when shougang is disabled or encoding generation has not run yet.",
    )
    simhash: str | None = Field(
        default=None,
        max_length=16,
        sa_column=Column(String(16), nullable=True),
        description="64-bit SimHash hex (16 chars). Computed after parse. NULL when not yet computed.",
    )
    similar_status: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default=text("0")),
        description="0=no similar / 1=pending (similar detected) / 2=resolved (associated or dismissed).",
    )
    updater_id: int | None = Field(default=None, index=True, description="Last updated by userID")
    updater_name: str | None = Field(default=None, index=True)
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text("1"), index=True, comment="Tenant ID"),
    )
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


class QAKnowledgeBase(SQLModelSerializable):
    user_id: int | None = Field(default=None, index=True)
    knowledge_id: int = Field(index=True)
    questions: list[str] = Field(index=False)
    answers: str = Field(index=False)
    source: int | None = Field(
        default=0, index=False, description="0: Unknown 1: Manual2: Audit, 3: api, 4: Batch import"
    )
    status: int | None = Field(
        default=1,
        index=False,
        description="1: Activate0: Close, the user manually closes;2: Sedang diproses3Failed to insert",
    )
    extra_meta: str | None = Field(default=None, index=False)
    remark: str | None = Field(default="", sa_column=Column(String(length=KNOWLEDGE_REMARK_MAX_LENGTH)))
    tenant_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, nullable=False, server_default=text("1"), index=True, comment="Tenant ID"),
    )
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )

    @field_validator("questions")
    @classmethod
    def validate_json(cls, v):
        # dict_keys(['description', 'name', 'id', 'data'])
        if not v:
            return v
        if not isinstance(v, list):
            raise ValueError("question must be a valid JSON")

        return v

    @field_validator("answers")
    @classmethod
    def validate_answer(cls, v):
        # dict_keys(['description', 'name', 'id', 'data'])
        if not v:
            return v
        if isinstance(v, list):
            return json.dumps(v, ensure_ascii=False)

        return v


class KnowledgeFile(KnowledgeFileBase, table=True):
    __table_args__ = (Index("ix_knowledgefile_kb_status_type", "knowledge_id", "status", "file_type"),)

    id: int | None = Field(default=None, primary_key=True)


class QAKnowledge(QAKnowledgeBase, table=True):
    id: int | None = Field(default=None, primary_key=True)
    questions: list[str] | None = Field(default=None, sa_column=Column(JsonType))
    answers: str | None = Field(default=None, sa_column=Column(Text))


class KnowledgeFileRead(KnowledgeFileBase):
    id: int


class KnowledgeFileCreate(KnowledgeFileBase):
    pass


class QAKnowledgeUpsert(QAKnowledgeBase):
    """Support modification"""

    id: int | None = None
    answers: list[str] | str | None = None


class KnowledgeFileDao(KnowledgeFileBase):
    @classmethod
    async def query_by_id(cls, file_id: int) -> KnowledgeFile | None:
        async with get_async_db_session() as session:
            result = await session.execute(select(KnowledgeFile).where(KnowledgeFile.id == file_id))
            return result.scalars().first()

    @classmethod
    def query_by_id_sync(cls, file_id: int) -> KnowledgeFile | None:
        with get_sync_db_session() as session:
            return session.exec(select(KnowledgeFile).where(KnowledgeFile.id == file_id)).first()

    @classmethod
    def get_file_simple_by_knowledge_id(cls, knowledge_id: int, page: int, page_size: int):
        offset = (page - 1) * page_size
        with get_sync_db_session() as session:
            return (
                session.query(
                    KnowledgeFile.id,
                    KnowledgeFile.object_name,
                    KnowledgeFile.preview_file_object_name,
                    KnowledgeFile.bbox_object_name,
                    KnowledgeFile.thumbnails,
                )
                .filter(KnowledgeFile.knowledge_id == knowledge_id)
                .order_by(KnowledgeFile.id.asc())
                .offset(offset)
                .limit(page_size)
                .all()
            )

    @classmethod
    def count_file_by_knowledge_id(cls, knowledge_id: int):
        with get_sync_db_session() as session:
            return (
                session.query(func.count(KnowledgeFile.id)).filter(KnowledgeFile.knowledge_id == knowledge_id).scalar()
            )

    @classmethod
    async def async_count_file_by_knowledge_id(cls, knowledge_id: int):
        statement = select(func.count()).where(KnowledgeFile.knowledge_id == knowledge_id)
        async with get_async_db_session() as session:
            return await session.scalar(statement)

    @classmethod
    async def alist_by_knowledge_id_cursor(
        cls,
        knowledge_id: int,
        *,
        after_id: int | None = None,
        limit: int = 100,
    ) -> list[KnowledgeFile]:
        statement = (
            select(KnowledgeFile)
            .where(KnowledgeFile.knowledge_id == knowledge_id)
            .order_by(col(KnowledgeFile.id).asc())
            .limit(limit)
        )
        if after_id is not None:
            statement = statement.where(KnowledgeFile.id > after_id)
        async with get_async_db_session() as session:
            return (await session.exec(statement)).all()

    @classmethod
    async def async_count_success_files_batch(cls, knowledge_ids: list[int]) -> dict:
        """Async: Batch count SUCCESS files for multiple knowledge spaces.

        Returns a dict mapping knowledge_id (int) -> success file count.
        """
        if not knowledge_ids:
            return {}
        statement = (
            select(KnowledgeFile.knowledge_id, func.count().label("cnt"))
            .where(
                KnowledgeFile.knowledge_id.in_(knowledge_ids),
                KnowledgeFile.file_type == 1,
                KnowledgeFile.status == KnowledgeFileStatus.SUCCESS.value,
            )
            .group_by(KnowledgeFile.knowledge_id)
        )
        async with get_async_db_session() as session:
            rows = (await session.exec(statement)).all()
        return {row[0]: row[1] for row in rows}

    @classmethod
    async def async_exists_abnormal_files_batch(cls, knowledge_ids: list[int]) -> set[int]:
        """Return knowledge_ids that have at least one abnormal FILE row.

        Abnormal = status in FAILED / TIMEOUT / VIOLATION. Folders are ignored.
        An empty input short-circuits without hitting the DB.
        """
        if not knowledge_ids:
            return set()
        statement = (
            select(col(KnowledgeFile.knowledge_id))
            .where(
                KnowledgeFile.knowledge_id.in_(knowledge_ids),
                KnowledgeFile.file_type == FileType.FILE.value,
                KnowledgeFile.status.in_(sorted(ABNORMAL_FILE_STATUSES)),
            )
            .distinct()
        )
        async with get_async_db_session() as session:
            rows = (await session.exec(statement)).all()
        found: set[int] = set()
        for row in rows:
            value = row[0] if isinstance(row, tuple | list) else getattr(row, "knowledge_id", row)
            found.add(int(value))
        return found

    @classmethod
    async def async_count_root_files_batch(cls, knowledge_ids: list[int]) -> dict:
        """Async: Batch count root-directory files for multiple knowledge spaces.

        Counts files (file_type == 1) sitting directly in the space root —
        file_level_path is "" or NULL — across all statuses, grouped by
        knowledge_id. Folders and nested (sub-folder) files are excluded.
        This is a raw count: it intentionally skips per-file ReBAC filtering,
        matching the count semantics already used by the in-space folder badges.

        Returns a dict mapping knowledge_id (int) -> root file count.
        """
        if not knowledge_ids:
            return {}
        statement = (
            select(KnowledgeFile.knowledge_id, func.count().label("cnt"))
            .where(
                KnowledgeFile.knowledge_id.in_(knowledge_ids),
                KnowledgeFile.file_type == 1,
                or_(
                    KnowledgeFile.file_level_path == "",
                    KnowledgeFile.file_level_path.is_(None),
                ),
            )
            .group_by(KnowledgeFile.knowledge_id)
        )
        async with get_async_db_session() as session:
            rows = (await session.exec(statement)).all()
        return {row[0]: row[1] for row in rows}

    @classmethod
    def delete_batch(cls, file_ids: list[int]) -> bool:
        with get_sync_db_session() as session:
            session.exec(
                apply_strict_tenant_filter(delete(KnowledgeFile), KnowledgeFile.tenant_id).where(
                    KnowledgeFile.id.in_(file_ids)
                )
            )
            session.commit()
            return True

    @classmethod
    async def adelete_batch(cls, file_ids: list[int]) -> bool:
        async with get_async_db_session() as session:
            await session.exec(
                apply_strict_tenant_filter(delete(KnowledgeFile), KnowledgeFile.tenant_id).where(
                    KnowledgeFile.id.in_(file_ids)
                )
            )
            await session.commit()
            return True

    @classmethod
    def add_file(cls, knowledge_file: KnowledgeFile) -> KnowledgeFile:
        knowledge_file.remark = _limit_remark(knowledge_file.remark)
        with get_sync_db_session() as session:
            session.add(knowledge_file)
            session.commit()
            session.refresh(knowledge_file)
        return knowledge_file

    @classmethod
    def get_user_upload_total_file_size(cls, user_id: int) -> int:
        """Total bytes for active files uploaded by a user."""
        statement = select(func.sum(KnowledgeFile.file_size)).where(
            KnowledgeFile.user_id == user_id,
            KnowledgeFile.file_type == FileType.FILE.value,
            KnowledgeFile.status.in_(
                [
                    KnowledgeFileStatus.PROCESSING.value,
                    KnowledgeFileStatus.SUCCESS.value,
                    KnowledgeFileStatus.WAITING.value,
                ]
            ),
        )
        with get_sync_db_session() as session:
            return session.scalar(statement) or 0

    @classmethod
    async def aget_user_upload_total_file_size(cls, user_id: int) -> int:
        """Async total bytes for active files uploaded by a user."""
        statement = select(func.sum(KnowledgeFile.file_size)).where(
            KnowledgeFile.user_id == user_id,
            KnowledgeFile.file_type == FileType.FILE.value,
            KnowledgeFile.status.in_(
                [
                    KnowledgeFileStatus.PROCESSING.value,
                    KnowledgeFileStatus.SUCCESS.value,
                    KnowledgeFileStatus.WAITING.value,
                ]
            ),
        )
        async with get_async_db_session() as session:
            return await session.scalar(statement) or 0

    @classmethod
    async def aadd_file(cls, knowledge_file: KnowledgeFile) -> KnowledgeFile:
        knowledge_file.remark = _limit_remark(knowledge_file.remark)
        async with get_async_db_session() as session:
            session.add(knowledge_file)
            await session.commit()
            await session.refresh(knowledge_file)
            return knowledge_file

    @classmethod
    def update(cls, knowledge_file):
        knowledge_file.remark = _limit_remark(knowledge_file.remark)
        with get_sync_db_session() as session:
            session.add(knowledge_file)
            session.commit()
            session.refresh(knowledge_file)
        return knowledge_file

    @classmethod
    async def async_update(cls, knowledge_file):
        knowledge_file.remark = _limit_remark(knowledge_file.remark)
        async with get_async_db_session() as session:
            session.add(knowledge_file)
            await session.commit()
            await session.refresh(knowledge_file)
        return knowledge_file

    @classmethod
    async def async_update_batch(cls, knowledge_files: list[KnowledgeFile]) -> bool:
        if not knowledge_files:
            return False
        for knowledge_file in knowledge_files:
            knowledge_file.remark = _limit_remark(knowledge_file.remark)
        async with get_async_db_session() as session:
            session.add_all(knowledge_files)
            await session.commit()
            return True

    @classmethod
    def update_file_status(cls, file_ids: list[int], status: KnowledgeFileStatus, reason: str | None = None):
        """Batch update file status"""
        statement = (
            apply_strict_tenant_filter(update(KnowledgeFile), KnowledgeFile.tenant_id)
            .where(KnowledgeFile.id.in_(file_ids))
            .values(status=status.value, remark=_limit_remark(reason))
        )
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()

    @classmethod
    async def aupdate_file_status(cls, file_ids: list[int], status: KnowledgeFileStatus, reason: str | None = None):
        """Batch update file status"""
        statement = (
            apply_strict_tenant_filter(update(KnowledgeFile), KnowledgeFile.tenant_id)
            .where(KnowledgeFile.id.in_(file_ids))
            .values(status=status.value, remark=_limit_remark(reason))
        )
        async with get_async_db_session() as session:
            await session.exec(statement)
            await session.commit()

    @staticmethod
    def _current_version_filter():
        """Rows the file list can show: legacy rows without any version, or the primary of their chain.

        Non-primary revisions are hidden from the list, so upload dedup must not
        match them either -- otherwise a leftover the user can neither see nor
        delete keeps rejecting every re-upload of the same content or name.
        """
        from sqlalchemy import exists

        from bisheng.knowledge.domain.models.knowledge_document_version import (
            KnowledgeDocumentVersion,
        )

        primary_version = (
            select(KnowledgeDocumentVersion.id)
            .where(KnowledgeDocumentVersion.knowledge_file_id == KnowledgeFile.id)
            .where(KnowledgeDocumentVersion.is_primary == True)  # noqa: E712
        )
        any_version = select(KnowledgeDocumentVersion.id).where(
            KnowledgeDocumentVersion.knowledge_file_id == KnowledgeFile.id
        )
        return or_(
            ~exists(any_version),  # legacy file outside the version system
            exists(primary_version),  # current primary of its chain
        )

    @classmethod
    def get_file_by_condition(
        cls,
        knowledge_id: int,
        md5_: str | None = None,
        file_name: str | None = None,
        current_versions_only: bool = False,
    ):
        """Files of one knowledge base matching md5 OR name.

        ``current_versions_only`` is for upload dedup: it applies the same rule as
        the file list (see ``_current_version_filter``). Callers that need every
        physical row, such as copying a whole knowledge base, leave it off.
        """
        with get_sync_db_session() as session:
            sql = select(KnowledgeFile).where(KnowledgeFile.knowledge_id == knowledge_id)
            if current_versions_only:
                sql = sql.where(cls._current_version_filter())
            if md5_ and file_name:
                sql = sql.where(or_(KnowledgeFile.md5 == md5_, KnowledgeFile.file_name == file_name))
            elif md5_:
                sql = sql.where(KnowledgeFile.md5 == md5_)
            elif file_name:
                sql = sql.where(KnowledgeFile.file_name == file_name)
            return session.exec(sql).all()

    @classmethod
    async def get_repeat_file(cls, knowledge_id: int, md5_: str | None = None, file_name: str | None = None):
        # Same visibility rule as the upload write path (get_file_by_condition with
        # current_versions_only=True), so the precheck and the real dedup agree.
        sql = select(KnowledgeFile).where(KnowledgeFile.knowledge_id == knowledge_id)
        sql = sql.where(cls._current_version_filter())

        if md5_ and file_name:
            sql = sql.where(or_(KnowledgeFile.md5 == md5_, KnowledgeFile.file_name == file_name))
        elif md5_:
            sql = sql.where(KnowledgeFile.md5 == md5_)
        elif file_name:
            sql = sql.where(KnowledgeFile.file_name == file_name)
        async with get_async_db_session() as session:
            result = await session.exec(sql)
            return result.first()

    @classmethod
    def select_list(cls, file_ids: list[int]):
        if not file_ids:
            return []
        with get_sync_db_session() as session:
            knowledge_files = session.exec(select(KnowledgeFile).where(KnowledgeFile.id.in_(file_ids))).all()
        if not knowledge_files:
            raise ValueError("Doc.IDDoes not exist")
        return knowledge_files

    @classmethod
    def get_file_by_ids(cls, file_ids: list[int]) -> list[KnowledgeFile]:
        if not file_ids:
            return []
        with get_sync_db_session() as session:
            return session.exec(select(KnowledgeFile).where(KnowledgeFile.id.in_(file_ids))).all()

    @classmethod
    def list_document_ids(cls, knowledge_id: int) -> list[int]:
        """Return non-directory file ids stored in one knowledge container."""
        statement = select(KnowledgeFile.id).where(
            KnowledgeFile.knowledge_id == knowledge_id,
            KnowledgeFile.file_type != FileType.DIR.value,
        )
        with get_sync_db_session() as session:
            rows = session.exec(statement).all()
        return [int(row if isinstance(row, int) else row[0]) for row in rows]

    @classmethod
    async def aget_file_by_ids(cls, file_ids: list[int]) -> list[KnowledgeFile]:
        if not file_ids:
            return []
        stat = select(KnowledgeFile).where(KnowledgeFile.id.in_(file_ids))
        async with get_async_db_session() as session:
            return (await session.exec(stat)).all()

    @classmethod
    def _build_file_filters_statement(
        cls,
        statement,
        file_name: str | None = None,
        status: list[int] | None = None,
        file_ids: list[int] | None = None,
        file_level_path: str | None = None,
        extra_file_ids: list[int] | None = None,
        *,
        order_by: str | None = None,
        order_field: str | None = None,
        order_sort: str = "desc",
    ):
        and_statement = []
        if status:
            and_statement.append(KnowledgeFile.status.in_(status))
        if file_ids:
            and_statement.append(KnowledgeFile.id.in_(file_ids))
        if file_level_path:
            and_statement.append(KnowledgeFile.file_level_path.like(f"{file_level_path}%"))

        keyword_statement = None
        if file_name and extra_file_ids:
            keyword_statement = or_(
                KnowledgeFile.file_name.like(f"%{file_name}%"),
                KnowledgeFile.id.in_(extra_file_ids),
            )
        elif file_name:
            keyword_statement = KnowledgeFile.file_name.like(f"%{file_name}%")
        elif extra_file_ids:
            keyword_statement = KnowledgeFile.id.in_(extra_file_ids)

        if keyword_statement is not None:
            and_statement.append(keyword_statement)

        statement = statement.where(*and_statement)

        if order_field and order_sort:
            from bisheng.knowledge.domain.models.knowledge_space_file import SpaceFileDao

            statement = statement.order_by(text(SpaceFileDao.order_field_text(order_field, order_sort)))
        elif order_by == "file_type":
            statement = statement.order_by(col(KnowledgeFile.file_type).asc())
        elif order_by == "update_time":
            statement = statement.order_by(col(KnowledgeFile.update_time).desc())
        return statement

    @classmethod
    def get_file_by_filters(
        cls,
        knowledge_id: int,
        file_name: str | None = None,
        status: list[int] | None = None,
        page: int = 0,
        page_size: int = 0,
        file_ids: list[int] | None = None,
    ) -> list[KnowledgeFile]:
        statement = select(KnowledgeFile).where(KnowledgeFile.knowledge_id == knowledge_id)
        statement = cls._build_file_filters_statement(statement, file_name, status, file_ids, order_by="update_time")
        if page and page_size:
            statement = statement.offset((page - 1) * page_size).limit(page_size)
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    async def aget_file_by_filters(
        cls,
        knowledge_id: int,
        file_name: str | None = None,
        status: list[int] | None = None,
        file_ids: list[int] | None = None,
        extra_file_ids: list[int] | None = None,
        file_level_path: str | None = None,
        order_by: str | None = None,
        order_field: str | None = None,
        order_sort: str = "desc",
        *,
        page: int = 0,
        page_size: int = 0,
        exclude_file_ids: list[int] | None = None,
        id_tiebreaker: bool = False,
    ) -> list[KnowledgeFile]:
        """Offset-paginated file filter query.

        ``id_tiebreaker``: append ``, id ASC`` to the ORDER BY so the row order is
        fully deterministic. F040 space-search batch-scans this query in
        successive OFFSET windows; without a unique tie-breaker, rows sharing the
        same sort key (file_type / ext_rank / update_time) could be re-ordered
        across batches, causing duplicates or skips. Off by default so existing
        callers keep their current ordering.
        """
        statement = select(KnowledgeFile).where(KnowledgeFile.knowledge_id == knowledge_id)
        statement = cls._build_file_filters_statement(
            statement,
            file_name,
            status,
            file_ids,
            file_level_path,
            extra_file_ids=extra_file_ids,
            order_by=order_by,
            order_field=order_field,
            order_sort=order_sort,
        )
        if id_tiebreaker:
            statement = statement.order_by(col(KnowledgeFile.id).asc())
        if exclude_file_ids:
            statement = statement.where(col(KnowledgeFile.id).notin_(exclude_file_ids))
        if page and page_size:
            statement = statement.offset((page - 1) * page_size).limit(page_size)
        async with get_async_db_session() as session:
            return (await session.exec(statement)).all()

    @classmethod
    async def aget_file_by_filters_keyset(
        cls,
        knowledge_id: int,
        file_name: str | None = None,
        status: list[int] | None = None,
        file_ids: list[int] | None = None,
        extra_file_ids: list[int] | None = None,
        *,
        after_id: int | None = None,
        limit: int,
    ) -> list[KnowledgeFile]:
        """Keyset-paginated file filter query ordered by ``id DESC``.

        ``id`` is unique and never changes, so successive pages neither skip
        nor repeat rows, even while parsing updates ``update_time`` or several
        files share the same timestamp. ``after_id`` is the id of the last row
        of the previous page (``None`` for the first page); the predicate is a
        strict ``id < after_id``.
        """
        statement = select(KnowledgeFile).where(KnowledgeFile.knowledge_id == knowledge_id)
        statement = cls._build_file_filters_statement(
            statement,
            file_name,
            status,
            file_ids,
            extra_file_ids=extra_file_ids,
        )
        if after_id is not None:
            statement = statement.where(col(KnowledgeFile.id) < after_id)
        statement = statement.order_by(col(KnowledgeFile.id).desc()).limit(limit)
        async with get_async_db_session() as session:
            return (await session.exec(statement)).all()

    @classmethod
    async def acount_file_by_filters(
        cls,
        knowledge_id: int,
        file_name: str | None = None,
        status: list[int] | None = None,
        file_ids: list[int] | None = None,
        extra_file_ids: list[int] | None = None,
        file_level_path: str | None = None,
    ) -> int:
        statement = select(func.count()).where(KnowledgeFile.knowledge_id == knowledge_id)
        statement = cls._build_file_filters_statement(
            statement, file_name, status, file_ids, file_level_path, extra_file_ids=extra_file_ids
        )
        async with get_async_db_session() as session:
            return await session.scalar(statement)

    @classmethod
    def get_files_by_multiple_status(cls, knowledge_id: int, status_list: list[int]) -> list[KnowledgeFile]:
        """
        Based on Knowledge BaseIDand status list query file

        Args:
            knowledge_id: The knowledge base uponID
            status_list: List of status values

        Returns:
            List[KnowledgeFile]: Matching Files List
        """
        statement = select(KnowledgeFile).where(
            KnowledgeFile.knowledge_id == knowledge_id, KnowledgeFile.status.in_(status_list)
        )

        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    def count_file_by_filters(
        cls,
        knowledge_id: int,
        file_name: str | None = None,
        status: list[int] | None = None,
        file_ids: list[int] | None = None,
    ) -> int:
        statement = select(func.count(KnowledgeFile.id)).where(KnowledgeFile.knowledge_id == knowledge_id)
        if file_name:
            statement = statement.where(KnowledgeFile.file_name.like(f"%{file_name}%"))
        if status:
            statement = statement.where(KnowledgeFile.status.in_(status))
        if file_ids:
            statement = statement.where(KnowledgeFile.id.in_(file_ids))
        with get_sync_db_session() as session:
            return session.scalar(statement)

    @classmethod
    async def async_count_file_by_filters(
        cls,
        knowledge_id: int,
        file_name: str | None = None,
        status: list[int] | None = None,
        file_ids: list[int] | None = None,
    ) -> int:
        statement = select(func.count(KnowledgeFile.id)).where(KnowledgeFile.knowledge_id == knowledge_id)
        if file_name:
            statement = statement.where(KnowledgeFile.file_name.like(f"%{file_name}%"))
        if status:
            statement = statement.where(KnowledgeFile.status.in_(status))
        if file_ids:
            statement = statement.where(KnowledgeFile.id.in_(file_ids))
        async with get_async_db_session() as session:
            result = await session.execute(statement)
            return result.scalar_one()

    @classmethod
    def get_knowledge_ids_by_name(cls, file_name: str) -> list[int]:
        statement = (
            select(KnowledgeFile.knowledge_id)
            .where(KnowledgeFile.file_name.like(f"%{file_name}%"))
            .group_by(KnowledgeFile.knowledge_id)
        )
        with get_sync_db_session() as session:
            return session.exec(statement).all()

    @classmethod
    def update_status_bulk(cls, file_ids: list[int], status: KnowledgeFileStatus, remark: str = "") -> None:
        """
        Batch update file status

        Args:
            file_ids: Doc.IDVertical
            status: New status value

        Returns:
            None
        """
        if not file_ids:
            return

        statement = apply_strict_tenant_filter(update(KnowledgeFile), KnowledgeFile.tenant_id).where(
            col(KnowledgeFile.id).in_(file_ids)
        )

        statement = statement.values(status=status.value)

        if remark:
            statement = statement.values(remark=_limit_remark(remark))

        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()

    @classmethod
    def filter_file_by_metadata_fields(
        cls, knowledge_id: int, logical: Literal["and", "or"], metadata_filters: list[dict[str, dict[str, Any]]]
    ) -> list[int]:
        """Filter knowledge files based on user-defined metadata fields.

        MySQL: builds a raw SQL WHERE clause using the sql_key from each filter,
        which may contain MySQL JSON path expressions like JSON_UNQUOTE(JSON_EXTRACT(...)).

        DaMeng/others: fetches all files for the knowledge and filters in Python
        using the py_field tuple stored alongside each filter entry.
        """
        with get_sync_db_session() as session:
            dialect = session.bind.dialect.name if session.bind else "mysql"

            if dialect == "mysql":
                return cls._filter_sql(session, knowledge_id, logical, metadata_filters)
            return cls._filter_python(session, knowledge_id, logical, metadata_filters)

    @classmethod
    def _filter_sql(cls, session, knowledge_id: int, logical: str, metadata_filters: list[dict]) -> list[int]:
        """MySQL path: inject SQL expressions directly into the WHERE clause."""
        statement = "select id from knowledgefile where knowledge_id = :knowledge_id and "
        params = {"knowledge_id": knowledge_id}
        params_index = 1
        field_statement = []
        for metadata_filter in metadata_filters:
            for key, key_info in metadata_filter.items():
                key_comparison = key_info["comparison"]
                key_value = key_info["value"]
                extra_filter = key_info.get("extra_filter")
                if key_value is not None:
                    params_key = f"tmp_params_{params_index}"
                    params[params_key] = key_value
                    sub_statement = f"{key} {key_comparison} :{params_key}"
                else:
                    sub_statement = f"{key} {key_comparison}"
                if extra_filter:
                    for sub_info in extra_filter:
                        params_index += 1
                        params_key = f"tmp_params_{params_index}"
                        params[params_key] = sub_info["value"]
                        sub_statement += f" AND {key} {sub_info['comparison']} :{params_key}"
                    sub_statement = f"({sub_statement})"
                field_statement.append(sub_statement)
                params_index += 1
        field_statement = f" {logical} ".join(field_statement)
        statement += f"({field_statement})"
        file_ids = []
        result = session.execute(text(statement), params)
        for one in result:
            file_ids.append(one[0])
        return file_ids

    @classmethod
    def _filter_python(cls, session, knowledge_id: int, logical: str, metadata_filters: list[dict]) -> list[int]:
        """DaMeng/others: fetch all files and apply filters in Python.

        Each filter entry must have a 'py_field' key in its value dict that
        specifies how to retrieve the value from the file object:
          - str: attribute name on KnowledgeFileDao (preset fields)
          - tuple ('user_metadata', field_name): nested JSON lookup
        """
        from sqlmodel import select as _select

        rows = session.exec(_select(KnowledgeFileDao).where(KnowledgeFileDao.knowledge_id == knowledge_id)).all()

        file_ids = []
        for file in rows:
            results = []
            for metadata_filter in metadata_filters:
                for key, key_info in metadata_filter.items():
                    py_field = key_info.get("py_field", key)
                    target_value = key_info["value"]
                    comparison = key_info["comparison"]
                    extra_filter = key_info.get("extra_filter")

                    # Resolve actual value from file
                    if isinstance(py_field, tuple) and py_field[0] == "user_metadata":
                        field_name = py_field[1]
                        meta = file.user_metadata or {}
                        field_data = meta.get(field_name, {})
                        actual = field_data.get("field_value") if isinstance(field_data, dict) else None
                    else:
                        actual = getattr(file, py_field, None)
                        if actual is not None:
                            actual = str(actual)

                    match = cls._compare(actual, comparison, target_value)
                    if match and extra_filter:
                        for sub_info in extra_filter:
                            if not cls._compare(actual, sub_info["comparison"], sub_info["value"]):
                                match = False
                                break
                    results.append(match)

            matched = all(results) if logical.lower() == "and" else any(results)
            if matched:
                file_ids.append(file.id)
        return file_ids

    @staticmethod
    def _compare(actual, op: str, target) -> bool:
        if actual is None:
            return op in ("!=", "<>") and target is not None
        try:
            a, t = float(actual), float(target)
            if op == "=":
                return a == t
            if op == "!=":
                return a != t
            if op == "<>":
                return a != t
            if op == ">":
                return a > t
            if op == "<":
                return a < t
            if op == ">=":
                return a >= t
            if op == "<=":
                return a <= t
        except (TypeError, ValueError):
            pass
        s_actual, s_target = str(actual), str(target) if target is not None else ""
        if op == "=":
            return s_actual == s_target
        if op in ("!=", "<>"):
            return s_actual != s_target
        return False

    @classmethod
    async def aget_files_by_similar_status(
        cls,
        knowledge_id: int,
        similar_status: int,
    ) -> list["KnowledgeFile"]:
        """Files in a space whose similar_status equals the given value.

        Only parsed-SUCCESS files are returned — pending similar UI shouldn't surface
        files that aren't yet usable.
        """
        statement = select(KnowledgeFile).where(
            KnowledgeFile.knowledge_id == knowledge_id,
            KnowledgeFile.similar_status == similar_status,
            KnowledgeFile.status == KnowledgeFileStatus.SUCCESS.value,
        )
        async with get_async_db_session() as session:
            result = await session.execute(statement)
            return list(result.scalars().all())

    @classmethod
    def update_file_updater(cls, file_id: int, updater_id: int, updater_name: str) -> None:
        """
        Update Knowledge File Updater Information
        :param file_id: Knowledge DocumentsID
        :param updater_id: User who updated  ID
        :param updater_name: Updated By Username
        :return: None
        """

        statement = apply_strict_tenant_filter(update(KnowledgeFile), KnowledgeFile.tenant_id).where(
            col(KnowledgeFile.id) == file_id
        )

        statement = statement.values(updater_id=updater_id, updater_name=updater_name)
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()


class QAKnoweldgeDao(QAKnowledgeBase):
    @classmethod
    def get_qa_knowledge_by_knowledge_id(cls, knowledge_id: int, page: int, page_size: int):
        offset = (page - 1) * page_size
        state = (
            select(QAKnowledge)
            .where(
                QAKnowledge.knowledge_id == knowledge_id,
            )
            .offset(offset)
            .limit(page_size)
        )
        with get_sync_db_session() as session:
            return session.exec(state).all()

    @classmethod
    def get_qa_knowledge_by_knowledge_ids(cls, knowledge_ids: list[int]) -> list[QAKnowledge]:
        with get_sync_db_session() as session:
            return session.exec(select(QAKnowledge).where(QAKnowledge.knowledge_id.in_(knowledge_ids))).all()

    @classmethod
    async def aget_qa_knowledge_by_knowledge_ids(cls, knowledge_ids: list[int]) -> list[QAKnowledge]:
        async with get_async_db_session() as session:
            result = await session.exec(select(QAKnowledge).where(col(QAKnowledge.knowledge_id).in_(knowledge_ids)))
            return result.all()

    @classmethod
    def get_qa_knowledge_by_primary_id(cls, qa_id: int) -> QAKnowledge:
        with get_sync_db_session() as session:
            return session.exec(select(QAKnowledge).where(QAKnowledge.id == qa_id)).first()

    @classmethod
    def get_qa_knowledge_by_name(
        cls, question: list[str], knowledge_id: int, exclude_id: int | None = None
    ) -> QAKnowledge:
        from bisheng.core.database.dialect_helpers import json_array_contains

        with get_sync_db_session() as session:
            dialect = session.bind.dialect.name if session.bind else "mysql"
            group_filters = []
            for one in question:
                group_filters.append(json_array_contains(QAKnowledge.questions, json.dumps(one), dialect))
            statement = select(QAKnowledge).where(or_(*group_filters)).where(QAKnowledge.knowledge_id == knowledge_id)
            if exclude_id:
                statement = statement.where(QAKnowledge.id != exclude_id)
            return session.exec(statement).first()

    @classmethod
    def update(cls, qa_knowledge: QAKnowledge):
        if qa_knowledge.id is None:
            raise ValueError("idTidak boleh kosong.")
        with get_sync_db_session() as session:
            session.add(qa_knowledge)
            session.commit()
            session.refresh(qa_knowledge)
        return qa_knowledge

    @classmethod
    def delete_batch(cls, qa_ids: list[int], *, knowledge_id: int | None = None, tenant_id: int | None = None) -> bool:
        statement = delete(QAKnowledge).where(QAKnowledge.id.in_(qa_ids))
        if knowledge_id is not None:
            if tenant_id is None:
                raise ValueError("QA deletion requires tenant scope")
            statement = statement.where(QAKnowledge.knowledge_id == knowledge_id, QAKnowledge.tenant_id == tenant_id)
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()
            return True

    @classmethod
    def select_list(cls, ids: list[int]) -> list[QAKnowledge]:
        with get_sync_db_session() as session:
            QAKnowledges = session.exec(select(QAKnowledge).where(QAKnowledge.id.in_(ids))).all()
        # Never let a partially filtered batch feed its original IDs to a write.
        if not ids or {row.id for row in QAKnowledges} != set(ids):
            raise NotFoundError()
        return QAKnowledges

    @classmethod
    def insert_qa(cls, qa_knowledge: QAKnowledgeUpsert):
        with get_sync_db_session() as session:
            qa = QAKnowledge.model_validate(qa_knowledge)
            session.add(qa)
            session.commit()
            session.refresh(qa)
        return qa

    @classmethod
    def batch_insert_qa(cls, qa_knowledges: list[QAKnowledgeUpsert]) -> list[QAKnowledge]:
        with get_sync_db_session() as session:
            qas = []
            for qa_knowledge in qa_knowledges:
                qa = QAKnowledge.model_validate(qa_knowledge)
                qas.append(qa)
            session.add_all(qas)
            session.commit()
            for qa in qas:
                session.refresh(qa)
            return qas

    @classmethod
    async def total_count(cls, sql):
        async with get_async_db_session() as session:
            return await async_get_count(session, sql)

    @classmethod
    async def query_by_condition(cls, sql):
        async with get_async_db_session() as session:
            result = await session.exec(sql)
            return result.all()

    @classmethod
    def query_by_condition_v1(cls, create_start: str, create_end: str, source: list[int] | None = None):
        """Return QA rows created in the time range; ``source=None`` means every source."""
        with get_sync_db_session() as session:
            sql = select(QAKnowledge).where(QAKnowledge.create_time.between(create_start, create_end))
            if source is not None:
                sql = sql.where(QAKnowledge.source.in_(source))

            return session.exec(sql).all()

    # accordingqa_idTotal Fetched
    @classmethod
    async def async_count_by_id(cls, qa_id: int) -> int:
        async with get_async_db_session() as session:
            statement = select(func.count(QAKnowledge.id)).where(QAKnowledge.knowledge_id == qa_id)
            return await async_get_count(session, statement)

    @classmethod
    def count_by_id(cls, qa_id: int) -> int:
        with get_sync_db_session() as session:
            statement = select(func.count(QAKnowledge.id)).where(QAKnowledge.knowledge_id == qa_id)
            return get_count(session, statement)

    @classmethod
    def batch_update_status_by_ids(cls, qa_ids: list[int], status: QAStatus, remark: str = "") -> None:
        """
        accordingQAkey learning pointsIDBulk Update Status
        :param qa_ids: QAkey learning pointsIDVertical
        :param status: Status
        :param remark: Remark
        :return:
        """

        statement = apply_strict_tenant_filter(update(QAKnowledge), QAKnowledge.tenant_id).where(
            col(QAKnowledge.id).in_(qa_ids)
        )

        statement = statement.values(status=status.value).values(remark=_limit_remark(remark))
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()

    # according knowledge_id Update status
    @classmethod
    def update_status_by_knowledge_id(cls, knowledge_id: int, status: QAStatus, remark: str = "") -> None:
        """
        according knowledge_id Update status
        :param knowledge_id: The knowledge base uponID
        :param status: Status
        :param remark: Remark
        :return:
        """

        statement = apply_strict_tenant_filter(update(QAKnowledge), QAKnowledge.tenant_id).where(
            col(QAKnowledge.knowledge_id) == knowledge_id
        )

        statement = statement.values(status=status.value).values(remark=_limit_remark(remark))
        with get_sync_db_session() as session:
            session.exec(statement)
            session.commit()


# ─── Space Folder / File helpers (Space-scoped operations on KnowledgeFile) ──
