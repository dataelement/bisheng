"""Bind the existing session service at the authenticated transport boundary."""

from dataclasses import dataclass

from bisheng.core.session_activity import AuthenticatedActivity
from bisheng.dsh.domain.services.access import DshPrincipal
from bisheng.dsh.domain.services.local_session import DshLocalSessionService
from bisheng.user.application.dsh_session import desktop_auth_error
from bisheng.user.application.platform_authentication import PlatformActivity


@dataclass(frozen=True)
class DshSessionActivity(AuthenticatedActivity):
    sessions: DshLocalSessionService
    principal: DshPrincipal

    async def record(self) -> None:
        await self.sessions.record_activity(self.principal)


class DesktopPlatformActivity(PlatformActivity):
    """Compatibility adapter preserving the Desktop error envelope."""

    def __init__(self, sessions, token):
        super().__init__(sessions, token, error_mapper=desktop_auth_error)
