"""Process composition root for the ordinary telemetry context provider."""

from bisheng.common.services.telemetry.telemetry_service import BaseTelemetryService
from bisheng.user.application.telemetry_context import UserTelemetryContextProvider


def register() -> None:
    BaseTelemetryService.configure_context_provider(UserTelemetryContextProvider())
