"""System-only tenant enumeration for existing periodic statistics workers."""

from sqlmodel import select

from bisheng.core.database import get_sync_db_session
from bisheng.database.models.tenant import Tenant


class StatisticsTenantRepository:
    @staticmethod
    def active_ids() -> list[int]:
        # Tenant is the global tenant catalog, not tenant-owned business rows.
        with get_sync_db_session() as session:
            return [
                int(value)
                for value in session.exec(select(Tenant.id).where(Tenant.status == "active").order_by(Tenant.id)).all()
            ]
