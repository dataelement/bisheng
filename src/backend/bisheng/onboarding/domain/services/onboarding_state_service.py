"""Setup-guide state rules (F001)."""

from bisheng.onboarding.domain.models.onboarding_state import (
    ONBOARDING_COMPLETED,
    ONBOARDING_PENDING,
    OnboardingState,
)
from bisheng.onboarding.domain.repositories.onboarding_state_repository import OnboardingStateRepository

# A row in any of these tables marks an environment that was set up before the guide existed.
EXISTING_SETUP_TABLES = ("llm_server", "flow", "assistant")


class OnboardingStateService:
    @classmethod
    async def get_or_init(cls) -> OnboardingState:
        """Return the state; on first read, write the initial status (decision 10).

        An environment that already has a model provider or an app is an upgrade: ``completed``.
        Otherwise the super admin is sent to the guide: ``pending``.
        """
        row = await OnboardingStateRepository.aget()
        if row is not None:
            return row
        set_up = await OnboardingStateRepository.aany_rows(EXISTING_SETUP_TABLES)
        return await OnboardingStateRepository.ainsert_first(ONBOARDING_COMPLETED if set_up else ONBOARDING_PENDING)

    @classmethod
    async def save(cls, status: str, current_step: str | None, updated_by: int | None) -> None:
        await OnboardingStateRepository.asave(status, current_step, updated_by)
