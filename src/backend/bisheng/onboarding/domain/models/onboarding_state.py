"""Deployment-level state of the first-run setup guide (F001).

The table holds one row. The F001 revision writes it: ``completed`` for an upgraded
environment that already has a model provider or an app, otherwise ``pending``
(design decision 10). The row is global, so the table has no ``tenant_id``.
"""

from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String, text, update
from sqlmodel import Field, select

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database import get_async_db_session, get_sync_db_session
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT

ONBOARDING_PENDING = "pending"
ONBOARDING_SKIPPED = "skipped"
ONBOARDING_COMPLETED = "completed"


class OnboardingState(SQLModelSerializable, table=True):
    __tablename__ = "onboarding_state"

    id: int | None = Field(default=None, primary_key=True)
    status: str = Field(
        default=ONBOARDING_PENDING,
        sa_column=Column(
            String(16), nullable=False, server_default=text("'pending'"), comment="pending/skipped/completed"
        ),
    )
    current_step: str | None = Field(default=None, sa_column=Column(String(64), nullable=True))
    updated_by: int | None = Field(default=None, sa_column=Column(Integer, nullable=True))
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT)
    )


def _first():
    return select(OnboardingState).order_by(OnboardingState.id).limit(1)


class OnboardingStateDao:
    """Read and write the single guide-state row. ``save`` inserts the row if it is missing."""

    @classmethod
    def get(cls) -> OnboardingState | None:
        with get_sync_db_session() as session:
            return session.exec(_first()).first()

    @classmethod
    async def aget(cls) -> OnboardingState | None:
        async with get_async_db_session() as session:
            return (await session.exec(_first())).first()

    @classmethod
    def save(cls, status: str, current_step: str | None, updated_by: int | None) -> None:
        values = {"status": status, "current_step": current_step, "updated_by": updated_by}
        with get_sync_db_session() as session:
            row = session.exec(_first()).first()
            if row is None:
                session.add(OnboardingState(**values))
            else:
                session.exec(update(OnboardingState).where(OnboardingState.id == row.id).values(**values))
            session.commit()

    @classmethod
    async def asave(cls, status: str, current_step: str | None, updated_by: int | None) -> None:
        values = {"status": status, "current_step": current_step, "updated_by": updated_by}
        async with get_async_db_session() as session:
            row = (await session.exec(_first())).first()
            if row is None:
                session.add(OnboardingState(**values))
            else:
                await session.exec(update(OnboardingState).where(OnboardingState.id == row.id).values(**values))
            await session.commit()
