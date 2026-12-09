"""Result of one check item in a self-check run (F001 design §4.2)."""

from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, Integer, String, Text, text
from sqlmodel import Field, select

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import JsonType


class SelfcheckResult(SQLModelSerializable, table=True):
    __tablename__ = "selfcheck_result"

    id: int | None = Field(default=None, primary_key=True)
    run_id: int = Field(sa_column=Column(Integer, nullable=False, index=True))
    item_id: str = Field(sa_column=Column(String(64), nullable=False))
    layer: str = Field(sa_column=Column(String(16), nullable=False, comment="probe/api/ui"))
    status: str = Field(
        sa_column=Column(String(16), nullable=False, comment="pass/fail/ops/skip/disabled/unchecked/not_run")
    )
    duration_ms: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    reason: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    failed_step: str | None = Field(default=None, sa_column=Column(String(255), nullable=True))
    screenshot_key: str | None = Field(default=None, sa_column=Column(String(512), nullable=True, comment="MinIO key"))
    node: str | None = Field(default=None, sa_column=Column(String(255), nullable=True))
    # Data the cleanup could not delete (AC-29).
    retained: list[Any] | None = Field(default=None, sa_column=Column(JsonType, nullable=True))
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )


def _by_run(run_id: int):
    return select(SelfcheckResult).where(SelfcheckResult.run_id == run_id).order_by(SelfcheckResult.id)


class SelfcheckResultDao:
    @classmethod
    def add(cls, result: SelfcheckResult) -> SelfcheckResult:
        with get_sync_db_session() as session:
            session.add(result)
            session.commit()
            session.refresh(result)
            return result

    @classmethod
    async def aadd(cls, result: SelfcheckResult) -> SelfcheckResult:
        async with get_async_db_session() as session:
            session.add(result)
            await session.commit()
            await session.refresh(result)
            return result

    @classmethod
    def list_by_run(cls, run_id: int) -> list[SelfcheckResult]:
        with get_sync_db_session() as session:
            return list(session.exec(_by_run(run_id)).all())

    @classmethod
    async def alist_by_run(cls, run_id: int) -> list[SelfcheckResult]:
        async with get_async_db_session() as session:
            return list((await session.exec(_by_run(run_id))).all())
