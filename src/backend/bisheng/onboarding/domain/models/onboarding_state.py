"""Deployment-level state of the first-run setup guide (F001).

The table holds one row, written on first read (design decision 10): ``completed`` for an
upgraded environment that already has a model provider or an app, otherwise ``pending``.
The migration stays DDL-only. The row is global, so the table has no ``tenant_id``.
"""

from datetime import datetime

from sqlalchemy import Column, DateTime, Integer, String, text
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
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
