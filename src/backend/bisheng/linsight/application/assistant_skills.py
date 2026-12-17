"""Skill-owner port for already-authorized assistant configurations."""

import asyncio
from collections import Counter

from loguru import logger

from bisheng.common.errcode.assistant import AssistantInitError, AssistantSkillUnavailableError
from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
from bisheng.linsight.application.assistant_skill_contracts import SkillBindingSummary, SkillRuntimeSnapshot
from bisheng.linsight.domain.repositories.assistant_skills import AssistantSkillRepository
from bisheng.linsight.domain.services.skill_store import SkillStore
from bisheng.linsight.domain.services.user_skills import UserSkillsService


def _owner(row):
    owner = int(row.owner_user_id or 0)
    return owner or (int(row.created_by or 0) if getattr(row, "source", "") == "personal" else 0)


def _binding_status(row, binding, tenant_id):
    if (
        row is None
        or row.tenant_id != tenant_id
        or _owner(row) != int(binding.owner_user_id or 0)
        or ("personal" if _owner(row) else "tenant") != binding.kind
    ):
        return "deleted"
    return "enabled" if row.enabled else "disabled"


class AssistantSkillsPort:
    def __init__(self, repository=None, store=None):
        self.repository = repository or AssistantSkillRepository()
        self._store = store

    @property
    def store(self):
        if self._store is None:
            self._store = SkillStore()
        return self._store

    async def candidates(self, editor):
        rows = await self.repository.alist_candidates(editor.user_id)
        # The builder picks from what they may use; their own chat switches do not narrow it (INV-ASST-02).
        records = await UserSkillsService(editor.user_id).records(candidates=rows, actor=editor, honor_switch=False)
        return [
            SkillBindingSummary(
                skill_id=row.id,
                name=row.display_name or row.name,
                kind="personal" if _owner(row) else "tenant",
                owner_user_id=_owner(row),
            )
            for row, enabled in records
            if enabled and row.enabled
        ]

    async def validate_new_bindings(self, ids, editor, existing):
        if any(type(value) is not int or value <= 0 for value in ids):
            raise AssistantSkillUnavailableError(skill_name="", kind="tenant", status="invalid")
        ids = list(dict.fromkeys(ids))
        retained = {item.skill_id: item for item in existing}
        additions = set(ids) - retained.keys()
        candidates = {item.skill_id: item for item in await self.candidates(editor)} if additions else {}
        if additions - candidates.keys():
            raise AssistantSkillUnavailableError(skill_name="", kind="tenant", status="unavailable")
        return [retained.get(value) or candidates[value] for value in ids]

    async def resolve_bindings(self, bindings, *, source_tenant_id):
        with tenant_execution_scope(source_tenant_id), strict_tenant_filter():
            rows = await self.repository.aget_many([item.skill_id for item in bindings])
        snapshots = []
        for item in bindings:
            row = rows.get(item.skill_id)
            status = _binding_status(row, item, source_tenant_id)
            if status != "enabled":
                raise AssistantSkillUnavailableError(skill_name=item.name, kind=item.kind, status=status)
            snapshots.append(
                SkillRuntimeSnapshot(
                    row.id,
                    row.tenant_id,
                    row.name,
                    row.display_name or row.name,
                    row.description,
                    item.kind,
                    _owner(row),
                    int(row.owner_user_id or 0),
                    row.content_hash,
                )
            )
        return snapshots

    async def binding_states(self, bindings, *, source_tenant_id):
        with tenant_execution_scope(source_tenant_id), strict_tenant_filter():
            rows = await self.repository.aget_many([item.skill_id for item in bindings])
        return [
            item.model_copy(update={"status": _binding_status(rows.get(item.skill_id), item, source_tenant_id)})
            for item in bindings
        ]

    async def materialize_bindings(self, snapshots, backend):
        files = {}
        try:
            for item in snapshots:
                with tenant_execution_scope(item.tenant_id), strict_tenant_filter():
                    root = await asyncio.to_thread(
                        self.store.materialize,
                        item.tenant_id,
                        item.name,
                        item.content_hash,
                        owner_user_id=item.storage_owner_user_id,
                    )
                for path in root.rglob("*"):
                    if path.is_file():
                        files[f"{item.path}/{path.relative_to(root).as_posix()}"] = path
        except Exception as error:
            logger.exception("Assistant skill package load failed")
            raise AssistantInitError(exception="Configured skill package could not be loaded") from error
        backend.skill_files = files
        counts = Counter(item.name for item in snapshots)
        backend.skill_aliases = {f"skills/{item.name}": item.path for item in snapshots if counts[item.name] == 1}
        backend.ambiguous_skills = {
            name: [item.skill_id for item in snapshots if item.name == name]
            for name, count in counts.items()
            if count > 1
        }
