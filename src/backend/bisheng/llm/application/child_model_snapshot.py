"""F005: a child tenant's five system-model settings are its own copy.

Two producers write a child's settings on behalf of a Root super admin:

* ``asnapshot_child_model_defaults`` copies Root's settings when the child is
  mounted (and once on upgrade), keeps only models the child can use, fills the
  empty slots from those models, and reports what is still empty.
* ``aprune_unshared_model_defaults`` removes references to a Root provider that
  is no longer shared with the child. It only removes, it never fills.

Both write in the child's own tenant view (C3), one key at a time, and keep the
reference index in step through ``notify_reference_sync``.
"""

import json
from dataclasses import dataclass

from sqlmodel import col, select

from bisheng.common.errcode.knowledge import KnowledgeOperationPlanConflictError
from bisheng.core.context.tenant import bypass_tenant_filter, management_tenant_scope
from bisheng.core.database import get_async_db_session
from bisheng.database.models.tenant import ROOT_TENANT_ID
from bisheng.llm.application.model_default import ModelDefaultApplication
from bisheng.llm.application.system_model_settings import diagnose_model_reference
from bisheng.llm.domain.models.llm_server import LLMDao, LLMModel, LLMServer
from bisheng.llm.domain.repositories.model_default_repository import ModelDefaultRepository
from bisheng.llm.domain.services.default_reference_extractor import (
    MODEL_DEFAULT_SCHEMAS,
    extract_model_default_references,
    project_model_default,
)
from bisheng.resource_reference.application.source_contracts import canonical_payload_json
from bisheng.resource_reference.application.source_sync import notify_reference_sync


@dataclass(frozen=True, slots=True)
class ClearedSlot:
    key: str
    slot_key: str
    model_id: int
    model_name: str | None


@dataclass(frozen=True, slots=True)
class PendingSlot:
    key: str
    slot_ids: tuple[str, ...]


async def _read_models(model_ids):
    """Models and their servers by id, across tenants (names are only shown to Root)."""
    ids = sorted({int(item) for item in model_ids})
    models, servers = {}, {}
    with bypass_tenant_filter():
        for offset in range(0, len(ids), 200):
            models.update({row.id: row for row in await LLMDao.aget_model_by_ids(ids[offset : offset + 200])})
        server_ids = sorted({row.server_id for row in models.values() if row.server_id})
        for offset in range(0, len(server_ids), 200):
            servers.update({row.id: row for row in await LLMDao.aget_server_by_ids(server_ids[offset : offset + 200])})
    return models, servers


async def _usable_models(child_id, shared_server_ids):
    """Models the child may select, ascending by id: its own plus Root-shared, online only."""
    async with get_async_db_session() as session:
        with bypass_tenant_filter():
            own = (await session.exec(select(LLMServer.id).where(LLMServer.tenant_id == child_id))).all()
            server_ids = sorted(set(own) | set(shared_server_ids))
            if not server_ids:
                return []
            rows = (
                await session.exec(
                    select(LLMModel).where(col(LLMModel.server_id).in_(server_ids)).order_by(col(LLMModel.id))
                )
            ).all()
    return [row for row in rows if row.online]


async def _read_own(key):
    async with get_async_db_session() as session:
        resolved = await ModelDefaultRepository().aresolve(session, key)
    return resolved.own if resolved.source is not None else None


async def _write_removal(child_id, key, own, payload):
    """Write a payload that only drops references; the dropped ones need no checks."""
    async with get_async_db_session() as session:
        repository = ModelDefaultRepository()
        current = await repository.alock_root(session, key)
        if current != own:
            raise KnowledgeOperationPlanConflictError(reason="model_default_changed")
        old = {ref.target for ref in extract_model_default_references(key, json.loads(own.payload_json))}
        new = {ref.target for ref in extract_model_default_references(key, payload)}
        if not new <= old:
            raise KnowledgeOperationPlanConflictError(reason="model_default_changed")
        await repository.aput(session, key, canonical_payload_json(payload))
        await session.commit()
    await notify_reference_sync(child_id, "model_default", key)


async def aprune_unshared_model_defaults(child_id, server_id, *, login_user, dry_run=False):
    """Drop the child's references to ``server_id`` when Root no longer shares it.

    Idempotent: a server that is still shared, or settings without such
    references, produce no write. ``dry_run`` reports the same slots without
    writing, so the preview matches what a save does.
    """
    shared = set(await LLMDao.aget_shared_server_ids_for_leaf(child_id, raise_on_error=True))
    if child_id == ROOT_TENANT_ID or (server_id in shared and not dry_run):
        return []
    cleared = []
    with management_tenant_scope(child_id):
        if not dry_run:
            await ModelDefaultApplication._authorize(login_user, child_id)
        for key in MODEL_DEFAULT_SCHEMAS:
            own = await _read_own(key)
            if own is None:
                continue
            payload = json.loads(own.payload_json)
            references = extract_model_default_references(key, payload)
            models, _ = await _read_models(ref.target.target_id for ref in references)
            dropped = [
                ref
                for ref in references
                if (model := models.get(int(ref.target.target_id))) is not None
                and model.server_id == server_id
                and model.tenant_id == ROOT_TENANT_ID
            ]
            if not dropped:
                continue
            cleared.extend(
                ClearedSlot(key, ref.slot_key, int(ref.target.target_id), models[int(ref.target.target_id)].model_name)
                for ref in dropped
            )
            if dry_run:
                continue
            kept = tuple(ref.slot_key for ref in references if ref not in dropped)
            await _write_removal(child_id, key, own, project_model_default(key, payload, kept))
    return cleared


def _pending(key, config):
    from bisheng.common.models.config import ConfigKeyEnum
    from bisheng.llm.domain.services.system_model_autofill import SLOTS

    return tuple(slot.id for slot in SLOTS if slot.config_key == ConfigKeyEnum(key) and not slot.is_set(config))


async def asnapshot_child_model_defaults(child_id, *, login_user, only_missing=True, dry_run=False):
    """Give a child its own copy of Root's settings; return the slots still empty.

    For each key: keep Root's references the child can use, fill the empty
    slots from the child's usable models in ascending id order, then save
    through the normal settings write. With ``only_missing`` a key the child
    already configured is left as it is. ``dry_run`` computes the same result
    without writing.
    """
    from bisheng.common.models.config import ConfigKeyEnum
    from bisheng.llm.domain.services.llm import LLMService
    from bisheng.llm.domain.services.system_model_autofill import fill_empty_slots

    if child_id == ROOT_TENANT_ID:
        raise ValueError("Root has no inherited settings to copy")
    shared = await LLMDao.aget_shared_server_ids_for_leaf(child_id, raise_on_error=True)
    usable = await _usable_models(child_id, shared)
    root_payloads = {}
    async with get_async_db_session() as session:
        repository = ModelDefaultRepository()
        with management_tenant_scope(ROOT_TENANT_ID):
            for key in MODEL_DEFAULT_SCHEMAS:
                resolved = await repository.aresolve(session, key)
                root_payloads[key] = json.loads(resolved.payload_json)
        from bisheng.llm.domain.services.privacy_settings import is_pro, read_settings, save_settings

        with management_tenant_scope(ROOT_TENANT_ID):
            privacy_defaults = await read_settings(ROOT_TENANT_ID) if is_pro() and not dry_run else None
    pending = []
    with management_tenant_scope(child_id):
        await ModelDefaultApplication._authorize(login_user, child_id)
        if privacy_defaults is not None and await read_settings(child_id) is None:
            await save_settings(child_id, privacy_defaults.rules)
        for key, schema in MODEL_DEFAULT_SCHEMAS.items():
            if only_missing and await _read_own(key) is not None:
                continue
            payload = root_payloads[key]
            references = extract_model_default_references(key, payload)
            models, servers = await _read_models(ref.target.target_id for ref in references)
            kept = tuple(
                ref.slot_key
                for ref in references
                if diagnose_model_reference(
                    ref,
                    models.get(int(ref.target.target_id)),
                    servers.get(getattr(models.get(int(ref.target.target_id)), "server_id", None)),
                    tenant_id=child_id,
                    shared_server_ids=set(shared),
                    config_key=key,
                )["status"]
                == "available"
            )
            config = schema.model_validate(project_model_default(key, payload, kept))
            for model in usable:
                fill_empty_slots(ConfigKeyEnum(key), config, model, preserve_chat_default=False)
            if not dry_run:
                await LLMService._save_model_default(key, config, tenant_id=child_id, login_user=login_user)
            empty = _pending(key, config)
            if empty:
                pending.append(PendingSlot(key, empty))
    return pending


async def apending_model_slots(child_id):
    """The child's settings slots that are still empty, read from its own rows."""
    pending = []
    with management_tenant_scope(child_id):
        for key, schema in MODEL_DEFAULT_SCHEMAS.items():
            own = await _read_own(key)
            payload = json.loads(own.payload_json) if own is not None and own.payload_json else {}
            empty = _pending(key, schema.model_validate(payload))
            if empty:
                pending.append(PendingSlot(key, empty))
    return pending


async def amissing_model_keys(child_id):
    """Settings keys the child has no own row for; a mount snapshot fills them."""
    with management_tenant_scope(child_id):
        return [key for key in MODEL_DEFAULT_SCHEMAS if await _read_own(key) is None]
