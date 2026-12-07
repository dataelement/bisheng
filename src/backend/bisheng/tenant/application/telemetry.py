"""Read-only system dispatch seam; not a tenant statistics HTTP capability."""

from bisheng.tenant.domain.repositories.statistics_tenants import StatisticsTenantRepository


def active_statistics_tenants() -> list[int]:
    return StatisticsTenantRepository.active_ids()
