"""Read access addresses with business access enabled for deployed DSH."""

from loguru import logger

from bisheng.common.errcode.dsh import DshAuthorizationUnavailableError, DshDshDisabledError
from bisheng.dsh.domain.repositories.settings import DshSettingsRepository
from bisheng.dsh.domain.schemas.settings import DshManagementSettings


class DshSettingsService:
    def __init__(self, repository=None):
        self.repository = repository if repository is not None else DshSettingsRepository()

    async def read(self) -> DshManagementSettings:
        try:
            raw = await self.repository.read()
            value = DshManagementSettings.model_validate_json(raw) if raw is not None else DshManagementSettings()
            return value.model_copy(update={"enabled": True})
        except Exception:
            logger.exception("Cannot read DSH management settings")
            raise DshAuthorizationUnavailableError() from None

    async def require_enabled(self) -> None:
        if not (await self.read()).enabled:
            raise DshDshDisabledError()

    async def save(self, value: DshManagementSettings) -> DshManagementSettings:
        value = value.model_copy(update={"enabled": True})
        if "download_url" not in value.model_fields_set:
            async with self.repository.locked(DshManagementSettings().model_dump_json()) as row:
                prior = DshManagementSettings.model_validate_json(row.value)
                value = value.model_copy(update={"download_url": prior.download_url})
                row.value = value.model_dump_json()
        else:
            await self.repository.save(value.model_dump_json())
        return value
