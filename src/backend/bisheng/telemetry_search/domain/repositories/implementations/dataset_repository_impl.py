from loguru import logger
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.repositories.implementations.base_repository_impl import BaseRepositoryImpl
from bisheng.telemetry_search.domain.models.dashboard_dataset import DashboardDataset
from bisheng.telemetry_search.domain.repositories.interfaces.dataset_repository import DashboardDatasetRepository


class DashboardDatasetRepositoryImpl(BaseRepositoryImpl[DashboardDataset, int], DashboardDatasetRepository):
    """
    Dashboard Dataset Repository Implementation
    Responsible for handling DashboardDataset Entity database operations
    """

    def __init__(self, session: AsyncSession):
        super().__init__(session, DashboardDataset)

    async def ensure_builtin(self, entity: DashboardDataset) -> DashboardDataset:
        """Bootstrap one definition without overwriting installed customization."""
        existing = await self.find_one(dataset_code=entity.dataset_code)
        if existing is not None:
            return existing
        try:
            return await self.save(entity)
        except IntegrityError:
            # Concurrent API processes can race on the unique dataset_code.
            # Roll back the failed transaction before reading the winner.
            await self.session.rollback()
            existing = await self.find_one(dataset_code=entity.dataset_code)
            if existing is None:
                raise
            logger.debug("Statistics dataset initialized concurrently: {}", entity.dataset_code)
            return existing
