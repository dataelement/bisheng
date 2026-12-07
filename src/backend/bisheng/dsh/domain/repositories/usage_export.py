"""Read-only, dialect-neutral call facts for ordinary T+1 statistics."""

from datetime import UTC, datetime

from sqlalchemy import and_, func, or_
from sqlmodel import select

from bisheng.core.database import get_sync_db_session
from bisheng.core.database.tenant_filter import apply_strict_tenant_filter
from bisheng.dsh.domain.models.model_call import DshModelCall


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class UsageExportRepository:
    @staticmethod
    def page(start: datetime, end: datetime, *, after=None, page_size=1000) -> list[dict]:
        statement = select(DshModelCall).where(DshModelCall.started_at >= start, DshModelCall.started_at < end)
        if after is not None:
            statement = statement.where(
                or_(
                    DshModelCall.started_at > after[0],
                    and_(DshModelCall.started_at == after[0], DshModelCall.request_id > after[1]),
                )
            )
        # The shared context-based helper also covers models imported after
        # startup's metadata discovery. No caller-selected tenant predicate.
        statement = apply_strict_tenant_filter(statement, DshModelCall.tenant_id)
        statement = statement.order_by(DshModelCall.started_at, DshModelCall.request_id).limit(page_size)
        with get_sync_db_session() as session:
            rows = session.exec(statement).all()
            fields = (
                "tenant_id",
                "user_id",
                "request_id",
                "model_id",
                "status",
                "usage_source",
                "input_tokens",
                "output_tokens",
                "total_tokens",
                "cache_read_tokens",
                "cache_creation_tokens",
            )
            return [
                {**{field: getattr(row, field) for field in fields}, "started_at": _utc(row.started_at)} for row in rows
            ]

    @staticmethod
    def count_missing_started(start: datetime, end: datetime) -> int:
        statement = (
            select(func.count())
            .select_from(DshModelCall)
            .where(
                DshModelCall.started_at.is_(None),
                or_(
                    and_(DshModelCall.create_time >= start, DshModelCall.create_time < end),
                    and_(DshModelCall.update_time >= start, DshModelCall.update_time < end),
                ),
            )
        )
        statement = apply_strict_tenant_filter(statement, DshModelCall.tenant_id)
        with get_sync_db_session() as session:
            return int(session.exec(statement).one())
