"""Result of one check item in a self-check run (F001 design §4.2)."""

from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, Integer, String, Text, text
from sqlmodel import Field, select

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database import get_async_db_session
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


# Longest stored length of each free-text column. Checks may return long text (a node list
# that joins every node), and a value over the column size fails the insert under MySQL strict
# mode (error 1406), which would abort the whole run. reason is TEXT: 65535 bytes, 3 per CJK char.
_CLIP = {"reason": 20000, "failed_step": 255, "screenshot_key": 512, "node": 255}
_ELLIPSIS = "…"


def _clip(value: str | None, size: int) -> str | None:
    # Keep a few characters spare: a database that counts bytes stores the ellipsis as 3.
    if value is None or len(value) <= size:
        return value
    return value[: size - 5] + _ELLIPSIS


class SelfcheckResultDao:
    @classmethod
    async def aadd(cls, result: SelfcheckResult) -> SelfcheckResult:
        """Insert one result; free-text columns longer than their column are cut and end with "…"."""
        for field, size in _CLIP.items():
            setattr(result, field, _clip(getattr(result, field), size))
        async with get_async_db_session() as session:
            session.add(result)
            await session.commit()
            await session.refresh(result)
            return result

    @classmethod
    async def alist_by_run(cls, run_id: int) -> list[SelfcheckResult]:
        async with get_async_db_session() as session:
            return list((await session.exec(_by_run(run_id))).all())
