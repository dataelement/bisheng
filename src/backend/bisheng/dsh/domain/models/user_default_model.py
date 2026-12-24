"""An employee's own default model for new conversations.

No row, or a row with ``mode`` NULL, means "follow the tenant". Rows are kept once
created so ``version`` only grows: a delayed save can be told apart from a newer one.
"""

from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Integer, String, UniqueConstraint, text
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT


class DshUserDefaultModel(SQLModelSerializable, table=True):
    __tablename__ = "dsh_user_default_model"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_dsh_user_default_model"),)

    id: int | None = Field(
        default=None, sa_column=Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    )
    tenant_id: int | None = Field(default=None, sa_column=Column(BigInteger, nullable=False, index=True))
    user_id: int = Field(sa_column=Column(BigInteger, nullable=False))
    # "model" pins model_id; "last" keeps the caller's own last pick; NULL follows the tenant.
    mode: str | None = Field(default=None, sa_column=Column(String(16), nullable=True))
    model_id: int | None = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    # Bumped by every save; a save that names an older version is refused.
    version: int = Field(default=0, sa_column=Column(BigInteger, nullable=False, server_default=text("0")))
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT, onupdate=text("CURRENT_TIMESTAMP")
        ),
    )
