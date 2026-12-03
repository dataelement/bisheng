"""F005: what a Root super admin loses by removing children from a provider's share list.

Read-only. The answer is advice for the confirm dialog, not a save gate: the
sharing write decides the final receiver set. For each child that would lose
the provider it reports

* the system-model settings slots that the save will clear (the same dry run
  the save uses, so the preview and the save cannot disagree), and
* the child's applications, workflows and knowledge spaces that reference a
  model of the provider, counted by type, with names read in the child's view.

When the reference index cannot answer in time, ``check_complete`` is False and
only the settings slots are reported.
"""

import asyncio
from dataclasses import asdict

from loguru import logger

from bisheng.common.errcode.knowledge import KnowledgeOperationPlanChangedError
from bisheng.common.errcode.llm_tenant import LLMModelNotAccessibleError
from bisheng.core.context.tenant import bypass_tenant_filter, management_tenant_scope
from bisheng.core.database import get_async_db_session
from bisheng.database.models.tenant import ROOT_TENANT_ID, TenantDao
from bisheng.llm.domain.models.llm_server import LLMDao
from bisheng.resource_reference.application.contracts import SourceKey, SourceType, TargetKey

SOURCE_PAGE = 50


async def _reference_sources(child_id, model_ids, identity):
    """Sources in ``child_id`` that reference any of ``model_ids``: (counts, named sources)."""
    from bisheng.resource_reference.disclosure_composition import get_runtime
    from bisheng.resource_reference.domain.repositories.reference_hint_repository import ReferenceHintRepository

    targets = tuple(TargetKey("model", str(model_id)) for model_id in sorted(model_ids))
    async with asyncio.timeout(2), get_async_db_session() as session:
        rows = await ReferenceHintRepository().aread(session, targets)
        keys = sorted(
            {
                SourceKey(row.tenant_id, row.source_type, row.source_id, row.source_version)
                for row in rows
                # Settings slots are reported separately as cleared slots.
                if row.tenant_id == child_id and row.source_type != SourceType.MODEL_DEFAULT.value
            },
            key=lambda key: (key.source_type.value, key.source_id, key.source_version),
        )
        counts = {}
        for key in keys:
            counts[key.source_type.value] = counts.get(key.source_type.value, 0) + 1
        disclosed = await get_runtime().adisclose_sources(
            session, identity=identity, source_keys=tuple(keys[:SOURCE_PAGE])
        )
    sources = [
        {"type": item.source.source_type.value, "id": item.source.source_id, "name": item.name}
        for item in disclosed
        if item is not None
    ]
    return counts, sources, len(keys) > SOURCE_PAGE


async def apreview_sharing_change(*, identity, server_id, child_ids):
    """Impact of saving ``child_ids`` as the share list of Root provider ``server_id``."""
    from bisheng.llm.application.child_model_snapshot import aprune_unshared_model_defaults
    from bisheng.tenant.domain.services.resource_share_service import ResourceShareService
    from bisheng.utils.http_middleware import _check_is_global_super

    if (
        type(server_id) is not int
        or server_id <= 0
        or not isinstance(child_ids, (list, tuple))
        or any(type(item) is not int or item <= 0 for item in child_ids)
    ):
        raise KnowledgeOperationPlanChangedError()
    if not await _check_is_global_super(identity.user_id):
        raise LLMModelNotAccessibleError()
    with bypass_tenant_filter():
        server = await LLMDao.aget_server_by_id(server_id)
    if server is None or server.tenant_id != ROOT_TENANT_ID:
        raise LLMModelNotAccessibleError()
    active = set(await TenantDao.aget_children_ids_active(ROOT_TENANT_ID))
    current = set(await ResourceShareService.list_sharing_children("llm_server", str(server_id)))
    if not set(child_ids) <= active | current:
        raise LLMModelNotAccessibleError()
    removed = sorted((current & active) - set(child_ids))
    if not removed:
        return {"server_id": server_id, "removed": [], "check_complete": True}

    with bypass_tenant_filter():
        model_ids = [model.id for model in await LLMDao.aget_model_by_server_ids([server_id])]
        names = {tenant.id: tenant.tenant_name for tenant in await TenantDao.aget_by_ids(removed)}
    complete = True
    result = []
    for child_id in removed:
        cleared = await aprune_unshared_model_defaults(child_id, server_id, login_user=identity, dry_run=True)
        entry = {
            "tenant_id": child_id,
            "tenant_name": names.get(child_id),
            "cleared_slots": [asdict(slot) for slot in cleared],
            "source_counts": {},
            "sources": [],
            "sources_more": False,
        }
        if complete and model_ids:
            try:
                with management_tenant_scope(child_id):
                    counts, sources, more = await _reference_sources(child_id, model_ids, identity)
                entry.update(source_counts=counts, sources=sources, sources_more=more)
            except Exception as error:
                # Advice only: a slow or unavailable index must not block the dialog.
                logger.warning(
                    "Sharing preview references unavailable server={} child={} error={}",
                    server_id,
                    child_id,
                    type(error).__name__,
                )
                complete = False
        result.append(entry)
    if not complete:
        for entry in result:
            entry.update(source_counts={}, sources=[], sources_more=False)
    return {"server_id": server_id, "removed": result, "check_complete": complete}
