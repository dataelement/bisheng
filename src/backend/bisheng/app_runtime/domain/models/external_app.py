"""External targets. Approval columns are retained for pre-upgrade requests only."""

from sqlalchemy import Column, Text
from sqlmodel import Field, SQLModel


class ExternalAppLink(SQLModel, table=True):
    __tablename__ = "external_app_link"

    app_id: str = Field(primary_key=True, max_length=64)
    tenant_id: int = Field(index=True)
    draft_url: str = Field(sa_column=Column(Text, nullable=False))
    published_url: str | None = Field(default=None, sa_column=Column(Text))
    revision: int = 1
    pending_release_id: str | None = Field(default=None, max_length=36)
    approval_instance_id: int | None = None
