"""Selection changes share the owning assistant configuration transaction."""

from bisheng.assistant.domain.repositories.runtime_repository import RuntimeRepository
from bisheng.assistant.domain.schemas.runtime import SkillBindingSummary
from bisheng.linsight.application.assistant_skills import AssistantSkillsPort


class SkillBindingService:
    def __init__(self, *, repository=None, port=None):
        self.repository = repository or RuntimeRepository()
        self.port = port or AssistantSkillsPort()

    async def load(self, session, assistant_id):
        rows = await self.repository.alist_bindings(session, assistant_id)
        return [
            SkillBindingSummary(
                skill_id=row.skill_id, name=row.name_snapshot, kind=row.kind, owner_user_id=row.owner_user_id
            )
            for row in rows
        ]

    async def save(self, session, assistant_id, requested_ids, editor):
        old = await self.load(session, assistant_id)
        if requested_ids is None:
            return old
        selected = await self.port.validate_new_bindings(requested_ids, editor, old)
        await self.repository.areplace_bindings(session, assistant_id, selected, editor.user_id)
        return selected
