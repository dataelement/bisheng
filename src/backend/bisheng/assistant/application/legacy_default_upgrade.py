"""Explicit recovery of historical assistants that used their original default model."""

import json
from datetime import datetime
from hashlib import sha256

from bisheng.assistant.domain.repositories.assistant_repository import AssistantRepository
from bisheng.common.errcode.assistant import AssistantModelNotConfigError
from bisheng.common.errcode.knowledge import ResourceReferenceInvalidError
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.core.database import get_async_db_session
from bisheng.llm.application.model_selection import read_models
from bisheng.llm.domain.repositories.model_default_repository import ModelDefaultRepository
from bisheng.resource_reference.application.contracts import TargetKey
from bisheng.resource_reference.application.source_sync import notify_reference_sync


def original_default_model(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("llm_list"), list):
        raise AssistantModelNotConfigError()
    for item in payload["llm_list"]:
        if isinstance(item, dict) and item.get("default") is True:
            value = item.get("model_id")
            if type(value) not in (str, int) or not str(value).isdigit() or int(value) <= 0:
                raise AssistantModelNotConfigError()
            return str(int(value))
    raise AssistantModelNotConfigError()


async def restore_legacy_assistant_defaults(
    *,
    tenant_id,
    assistant_ids,
    created_before,
    apply=False,
    expected_default_sha=None,
    session_factory=get_async_db_session,
):
    ids = tuple(dict.fromkeys(assistant_ids))
    if (
        type(tenant_id) is not int
        or tenant_id <= 0
        or not 1 <= len(ids) <= 100
        or any(type(value) is not str or not value or len(value) > 100 for value in ids)
        or not isinstance(created_before, datetime)
        or created_before.tzinfo is not None
        or (apply and not expected_default_sha)
    ):
        raise ValueError(
            "Specify tenant, at most 100 historical assistant IDs, database-local cutoff, and apply digest"
        )
    with tenant_execution_scope(tenant_id):
        async with session_factory() as session, session.begin():
            default = await ModelDefaultRepository().aget_own(session, "assistant_llm", for_update=apply)
            payload_json = default.payload_json if default is not None else "{}"
            digest = sha256(payload_json.encode()).hexdigest()
            if expected_default_sha is not None and digest != expected_default_sha:
                raise ResourceReferenceInvalidError(reason="legacy_default_changed")
            model_id = original_default_model(json.loads(payload_json))
            repository = AssistantRepository()
            pending, unchanged = [], []
            for assistant_id in sorted(ids):
                row = await repository.aget(session, assistant_id, for_update=apply)
                if (
                    row is None
                    or row.is_delete
                    or row.create_time is None
                    or row.create_time >= created_before
                    or row.model_name not in (None, "", model_id)
                ):
                    raise ResourceReferenceInvalidError(reason="legacy_assistant_not_eligible")
                (unchanged if row.model_name == model_id else pending).append(row)
            if pending:
                models = await read_models(session, (model_id,))
                model = models.get(TargetKey("model", model_id))
                if model is None or not model.online or model.model_type != "llm":
                    raise ResourceReferenceInvalidError(reason="legacy_default_unavailable")
            if apply:
                for row in pending:
                    row.model_name = model_id
                    await repository.asave(session, row)
            report = {
                "tenant_id": tenant_id,
                "apply": apply,
                "model_id": model_id,
                "default_sha256": digest,
                "assistant_ids": [row.id for row in pending],
                "already_restored": [row.id for row in unchanged],
            }
        if apply:
            for assistant_id in report["assistant_ids"]:
                await notify_reference_sync(tenant_id, "assistant", assistant_id)
        return report
