"""Storage access for the single setup-guide state row (F001)."""

from sqlalchemy import delete, literal, table, update
from sqlmodel import select

from bisheng.core.context.tenant import bypass_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.onboarding.domain.models.onboarding_state import OnboardingState


def _first():
    return select(OnboardingState).order_by(OnboardingState.id).limit(1)


class OnboardingStateRepository:
    """The table has no unique key, so every read takes the row with the lowest id."""

    @classmethod
    async def aget(cls) -> OnboardingState | None:
        async with get_async_db_session() as session:
            return (await session.exec(_first())).first()

    @classmethod
    async def aany_rows(cls, table_names: tuple[str, ...]) -> bool:
        """Return True if any of the tables holds a row, in any tenant."""
        async with get_async_db_session() as session:
            with bypass_tenant_filter():
                for name in table_names:
                    if (await session.exec(select(literal(1)).select_from(table(name)).limit(1))).first() is not None:
                        return True
        return False

    @classmethod
    async def ainsert_first(cls, status: str) -> OnboardingState:
        """Insert the first row and return the row that wins.

        Two workers can both find the table empty and both insert. The row with the lowest id
        wins, and the loser deletes its own row, so every caller returns the same row.
        """
        async with get_async_db_session() as session:
            row = OnboardingState(status=status)
            session.add(row)
            await session.commit()
            await session.refresh(row)
            winner = (await session.exec(_first())).first()
            if winner.id != row.id:
                await session.exec(delete(OnboardingState).where(OnboardingState.id == row.id))
                await session.commit()
            return winner

    @classmethod
    async def asave(cls, status: str, current_step: str | None, updated_by: int | None) -> None:
        values = {"status": status, "current_step": current_step, "updated_by": updated_by}
        async with get_async_db_session() as session:
            row = (await session.exec(_first())).first()
            if row is None:
                session.add(OnboardingState(**values))
            else:
                await session.exec(update(OnboardingState).where(OnboardingState.id == row.id).values(**values))
            await session.commit()
