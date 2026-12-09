"""F005: a child tenant's own copy of the price of a Root model shared with it.

Root's price and the prices of a tenant's own models stay in
``llm_model.config["pricing"]``; only the Root model x child tenant pair lives here.
"""

from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, Integer, UniqueConstraint, text
from sqlmodel import Field

from bisheng.common.models.base import SQLModelSerializable
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType


class ModelTenantPricing(SQLModelSerializable, table=True):
    __tablename__ = "llm_model_tenant_pricing"
    __table_args__ = (UniqueConstraint("tenant_id", "model_id", name="uq_llm_model_tenant_pricing"),)

    id: int | None = Field(
        default=None, sa_column=Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    )
    tenant_id: int | None = Field(default=None, sa_column=Column(BigInteger, nullable=False, index=True))
    model_id: int = Field(sa_column=Column(BigInteger, nullable=False))
    pricing: dict = Field(sa_column=Column(JsonType, nullable=False))
    updated_by: int = Field(sa_column=Column(BigInteger, nullable=False))
    create_time: datetime | None = Field(
        default=None, sa_column=Column(DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"))
    )
    update_time: datetime | None = Field(
        default=None,
        sa_column=Column(
            DateTime, nullable=False, server_default=UPDATE_TIME_SERVER_DEFAULT, onupdate=text("CURRENT_TIMESTAMP")
        ),
    )
