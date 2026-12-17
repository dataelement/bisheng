"""Default model for new conversations: employee setting, then tenant default, then the caller's last pick.

The server resolves up to ``source=last``; the caller (Desktop / web) applies its own
last pick and the final fallbacks locally, because only it knows what "last" was.
Run inside the employee's tenant context (``principal_scope`` or the web middleware).
"""

import asyncio
import json

from loguru import logger

from bisheng.common.errcode.dsh import DshDefaultModelUnavailableError
from bisheng.core.database.retry import retry_on_transient_db_conflict
from bisheng.dsh.domain.schemas.default_model import (
    DefaultModelState,
    DefaultModelUpdate,
    EffectiveDefault,
    PersonalDefault,
    TenantDefault,
)


def desktop_model_ids(listing: dict) -> set[int]:
    """Use the same final policy and protocol filtered list as desktop discovery."""
    return {int(item["id"].removeprefix("bisheng:")) for item in listing["data"]}


def resolve_default_model(
    mode: str | None,
    model_id: int | None,
    tenant_model_id: int | None,
    visible: set[int],
    names: dict[int, str] | None = None,
    version: int = 0,
) -> DefaultModelState:
    names = names or {}
    personal_unavailable = mode == "model" and model_id not in visible
    tenant = TenantDefault(
        model_id=tenant_model_id,
        display_name=names.get(tenant_model_id),
        visible=tenant_model_id is not None and tenant_model_id in visible,
    )
    if mode == "model" and not personal_unavailable:
        effective = EffectiveDefault(source="personal", model_id=model_id)
    elif mode == "last" or not tenant.visible:
        effective = EffectiveDefault(source="last")
    else:
        effective = EffectiveDefault(source="tenant", model_id=tenant_model_id)
    return DefaultModelState(
        personal=PersonalDefault(
            mode=mode,
            model_id=model_id if mode == "model" else None,
            display_name=names.get(model_id) if mode == "model" else None,
            unavailable=personal_unavailable,
            version=version,
        ),
        tenant=tenant,
        effective=effective,
    )


async def read_tenant_default_model_id() -> int | None:
    """The tenant's daily-chat default (``chat_default_model_id``); visibility is checked separately."""
    from bisheng.llm.application.model_default_read import get_model_default_read_runtime

    record = await get_model_default_read_runtime().aget_default("linsight_llm")
    value = json.loads(record.payload_json).get("chat_default_model_id")
    try:
        return int(value) if value else None
    except (TypeError, ValueError):
        return None


async def _visible_models(user_id: int) -> dict[int, str]:
    """Visible model id -> display name, as the employee's model list shows it."""
    from bisheng.dsh.domain.services.model_catalog import visible_workbench_models

    return {int(model.id): model.displayName for model in await visible_workbench_models(user_id)}


async def _display_names(ids: set[int | None], visible: dict[int, str]) -> dict[int, str]:
    """Names for the referenced models, including ones this employee can no longer see.

    Hidden models are read through the governed snapshot, which re-checks tenant
    ownership and Root sharing: a model whose sharing was withdrawn, or that was
    deleted, gets no name and the client shows generic copy. Names are display
    only, so a failed lookup degrades to no name instead of failing the request.
    """
    names = {model_id: visible[model_id] for model_id in ids if model_id in visible}
    missing = [model_id for model_id in ids if model_id is not None and model_id not in visible]
    if not missing:
        return names
    from bisheng.common.errcode.dsh import DshModelNotAllowedError
    from bisheng.dsh.domain.services.model_display import read_display_names
    from bisheng.llm.domain.services.llm import LLMService

    try:
        configured = await read_display_names()
    except Exception:  # display only: fall back to model names
        logger.opt(exception=True).warning("default model: configured display names unavailable")
        configured = {}
    for model_id in missing:
        try:
            model, _ = await LLMService.get_dsh_model_metadata_snapshot(model_id)
        except DshModelNotAllowedError:
            continue  # deleted or no longer shared with this tenant
        except Exception:  # display only: the state stays correct without the name
            logger.opt(exception=True).warning("default model: name lookup failed for model {}", model_id)
            continue
        names[model_id] = configured.get(str(model_id)) or model.model_name.strip() or model.name.strip()
    return names


def _read_personal(user_id: int) -> tuple[str | None, int | None, int]:
    from bisheng.core.database import get_sync_db_session
    from bisheng.dsh.domain.repositories.user_default_model import DshUserDefaultModelRepository

    with get_sync_db_session() as session:
        row = DshUserDefaultModelRepository(session).get(user_id)
        return (row.mode, row.model_id, row.version) if row else (None, None, 0)


# Concurrent first inserts can deadlock. Retry the whole transaction, including the version check.
@retry_on_transient_db_conflict()
def _save_personal(user_id: int, mode: str | None, model_id: int | None, expected_version: int | None) -> int:
    from bisheng.core.database import get_sync_db_session
    from bisheng.dsh.domain.repositories.user_default_model import DshUserDefaultModelRepository

    with get_sync_db_session() as session, session.begin():
        return DshUserDefaultModelRepository(session).save(user_id, mode, model_id, expected_version)


async def read_default_model(user_id: int, *, desktop_ids: set[int] | None = None) -> DefaultModelState:
    mode, model_id, version = await asyncio.to_thread(_read_personal, user_id)
    tenant_model_id = await read_tenant_default_model_id()
    visible = await _visible_models(user_id)
    names = await _display_names({model_id if mode == "model" else None, tenant_model_id}, visible)
    allowed = set(visible) if desktop_ids is None else desktop_ids.intersection(visible)
    return resolve_default_model(mode, model_id, tenant_model_id, allowed, names, version)


async def save_default_model(
    user_id: int, update: DefaultModelUpdate, *, desktop_ids: set[int] | None = None
) -> DefaultModelState:
    tenant_model_id = await read_tenant_default_model_id()
    visible = await _visible_models(user_id)
    allowed = set(visible) if desktop_ids is None else desktop_ids.intersection(visible)
    mode, model_id = update.mode, update.model_id
    if mode == "model":
        if model_id not in allowed:
            raise DshDefaultModelUnavailableError()
        if model_id == tenant_model_id:
            # Picking the tenant default means "follow the tenant", so later changes apply.
            mode, model_id = None, None
    # Names first: once the row is committed nothing may turn the save into an error.
    names = await _display_names({model_id, tenant_model_id}, visible)
    version = await asyncio.to_thread(_save_personal, user_id, mode, model_id, update.version)
    return resolve_default_model(mode, model_id, tenant_model_id, allowed, names, version)
