"""Read global identity creation facts without interpreting tenant membership."""

from datetime import datetime

from sqlmodel import select

from bisheng.core.database import get_sync_db_session
from bisheng.user.domain.models.user import User


class GlobalUserTelemetryRepository:
    @staticmethod
    def page(start: datetime, end: datetime, *, after_id: int = 0, page_size: int = 1000) -> list[dict]:
        statement = (
            select(User.user_id, User.user_name, User.create_time)
            .where(User.create_time >= start, User.create_time < end, User.user_id > after_id)
            .order_by(User.user_id)
            .limit(page_size)
        )
        # User is a global identity. Do not turn current/earliest membership
        # into a creation owner, or filter disabled identities from old counts.
        with get_sync_db_session() as session:
            return [
                dict(zip(("user_id", "user_name", "create_time"), row, strict=True))
                for row in session.exec(statement).all()
            ]
