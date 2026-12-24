"""Public market settings for newly created tenants."""

from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.tenant import Tenant
from bisheng.dsh_market.domain.models import MarketInstallPolicy


async def initialize_public_markets(session: AsyncSession, tenant: Tenant) -> None:
    """Seed only on tenant creation so older tenants without a policy stay opted out."""
    tenant_id = tenant.id
    with tenant_execution_scope(tenant_id):
        session.add(
            MarketInstallPolicy(tenant_id=tenant_id, allow_third_party_plugins=True, allow_third_party_workbenches=True)
        )
        await session.flush()
