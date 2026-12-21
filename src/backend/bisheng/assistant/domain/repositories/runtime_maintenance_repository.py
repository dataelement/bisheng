"""Restricted system enumeration; no business contents and no cross-tenant writes."""

from sqlmodel import select

from bisheng.assistant.domain.models.runtime import AssistantWorkspace
from bisheng.core.context.tenant import bypass_tenant_filter


class RuntimeMaintenanceRepository:
    async def atenant_ids(self, session, *, after=0, limit=100):
        if type(after) is not int or after < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid maintenance page")
        with bypass_tenant_filter():
            result = await session.exec(
                select(AssistantWorkspace.tenant_id)
                .where(AssistantWorkspace.tenant_id > after)
                .distinct()
                .order_by(AssistantWorkspace.tenant_id)
                .limit(limit)
            )
        return list(result.all())
