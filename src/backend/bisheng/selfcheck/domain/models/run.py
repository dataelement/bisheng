"""One system self-check run (F001 design §4.2). Deployment-level, so no ``tenant_id``."""

from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, Integer, String, delete, text, update
from sqlmodel import Field, select

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType

RUN_RUNNING = "running"
RUN_SUCCEEDED = "succeeded"
RUN_FAILED = "failed"
RUN_CANCELLED = "cancelled"
RUN_INTERRUPTED = "interrupted"


class SelfcheckRun(SQLModelSerializable, table=True):
    __tablename__ = "selfcheck_run"

    id: int | None = Field(default=None, primary_key=True)
    # Prefix of every temporary object the run creates: ``selfcheck_<run_no>``.
    run_no: str = Field(sa_column=Column(String(32), nullable=False, unique=True))
    # Required switch and selected optional groups.
    scope: dict[str, Any] | None = Field(default=None, sa_column=Column(JsonType, nullable=True))
    status: str = Field(
        default=RUN_RUNNING,
        sa_column=Column(
            String(16),
            nullable=False,
            server_default=text("'running'"),
            comment="running/succeeded/failed/cancelled/interrupted",
        ),
    )
    started_by: int = Field(sa_column=Column(Integer, nullable=False))
    heartbeat_at: datetime | None = Field(default=None, sa_column=Column(DateTime, nullable=True))
    summary: dict[str, Any] | None = Field(default=None, sa_column=Column(JsonType, nullable=True))
    finish_time: datetime | None = Field(default=None, sa_column=Column(DateTime, nullable=True))
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, index=True, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


def _recent(limit: int):
    return select(SelfcheckRun).order_by(SelfcheckRun.id.desc()).limit(limit)


class SelfcheckRunDao:
    @classmethod
    def create(cls, run: SelfcheckRun) -> SelfcheckRun:
        with get_sync_db_session() as session:
            session.add(run)
            session.commit()
            session.refresh(run)
            return run

    @classmethod
    async def acreate(cls, run: SelfcheckRun) -> SelfcheckRun:
        async with get_async_db_session() as session:
            session.add(run)
            await session.commit()
            await session.refresh(run)
            return run

    @classmethod
    def get(cls, run_id: int) -> SelfcheckRun | None:
        with get_sync_db_session() as session:
            return session.get(SelfcheckRun, run_id)

    @classmethod
    async def aget(cls, run_id: int) -> SelfcheckRun | None:
        async with get_async_db_session() as session:
            return await session.get(SelfcheckRun, run_id)

    @classmethod
    def update_fields(cls, run_id: int, **fields) -> None:
        """Single UPDATE without reading the row back (the heartbeat writes this often)."""
        if not fields:
            return
        with get_sync_db_session() as session:
            session.exec(update(SelfcheckRun).where(SelfcheckRun.id == run_id).values(**fields))
            session.commit()

    @classmethod
    async def aupdate_fields(cls, run_id: int, **fields) -> None:
        if not fields:
            return
        async with get_async_db_session() as session:
            await session.exec(update(SelfcheckRun).where(SelfcheckRun.id == run_id).values(**fields))
            await session.commit()

    @classmethod
    def list_recent(cls, limit: int = 20) -> list[SelfcheckRun]:
        with get_sync_db_session() as session:
            return list(session.exec(_recent(limit)).all())

    @classmethod
    async def alist_recent(cls, limit: int = 20) -> list[SelfcheckRun]:
        async with get_async_db_session() as session:
            return list((await session.exec(_recent(limit))).all())

    @classmethod
    async def alist_running(cls) -> list[SelfcheckRun]:
        async with get_async_db_session() as session:
            return list((await session.exec(select(SelfcheckRun).where(SelfcheckRun.status == RUN_RUNNING))).all())

    @classmethod
    async def adelete(cls, run_ids: list[int]) -> None:
        """Delete runs and their results; the caller picks which runs fall outside the kept history."""
        from bisheng.selfcheck.domain.models.result import SelfcheckResult

        if not run_ids:
            return
        async with get_async_db_session() as session:
            await session.exec(delete(SelfcheckResult).where(SelfcheckResult.run_id.in_(run_ids)))
            await session.exec(delete(SelfcheckRun).where(SelfcheckRun.id.in_(run_ids)))
            await session.commit()
