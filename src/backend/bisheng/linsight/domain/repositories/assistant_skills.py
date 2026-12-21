"""Exact skill reads; candidates retain IDs even when names collide."""

from sqlmodel import or_, select

from bisheng.core.context.tenant import get_current_tenant_id, strict_tenant_filter
from bisheng.core.database import get_async_db_session
from bisheng.linsight.domain.models.linsight_skill import LinsightSkill


class AssistantSkillRepository:
    def __init__(self, sessions=get_async_db_session):
        self.sessions = sessions

    async def alist_candidates(self, user_id):
        with strict_tenant_filter():
            async with self.sessions() as session:
                return list(
                    (
                        await session.exec(
                            select(LinsightSkill)
                            .where(
                                LinsightSkill.tenant_id == get_current_tenant_id(),
                                LinsightSkill.enabled.is_(True),
                                or_(LinsightSkill.owner_user_id == 0, LinsightSkill.owner_user_id == user_id),
                            )
                            .order_by(LinsightSkill.id)
                        )
                    ).all()
                )

    async def aget_many(self, ids):
        if not ids:
            return {}
        with strict_tenant_filter():
            async with self.sessions() as session:
                rows = (
                    await session.exec(
                        select(LinsightSkill).where(
                            LinsightSkill.tenant_id == get_current_tenant_id(), LinsightSkill.id.in_(ids)
                        )
                    )
                ).all()
                return {row.id: row for row in rows}
