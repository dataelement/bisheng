"""Bounded, assistant-default-only reverse-hint compatibility refresh."""

import json
from hashlib import sha256

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.core.database import get_async_db_session
from bisheng.llm.domain.repositories.model_default_repository import ModelDefaultRepository
from bisheng.llm.domain.services.default_reference_extractor import extract_model_default_references
from bisheng.resource_reference.application.source_sync import refresh_root


async def refresh_assistant_default(*, tenant_id, apply=False, session_factory=get_async_db_session):
    if type(tenant_id) is not int or tenant_id <= 0:
        raise ValueError("A positive tenant ID is required")
    with tenant_execution_scope(tenant_id):
        async with session_factory() as session:
            record = await ModelDefaultRepository().aget_own(session, "assistant_llm")
            payload_json = record.payload_json if record is not None else "{}"
            payload = json.loads(payload_json)
            refs = extract_model_default_references("assistant_llm", payload)
    report = {
        "tenant_id": tenant_id,
        "source_type": "model_default",
        "source_id": "assistant_llm",
        "apply": apply,
        "configuration_sha256": sha256(payload_json.encode()).hexdigest(),
        "retired_list_entries": len(payload.get("llm_list") or []),
        "remaining_model_slots": [ref.slot_key for ref in refs],
    }
    if apply:
        report["projection"] = await refresh_root(
            tenant_id, "model_default", "assistant_llm", session_factory=session_factory
        )
    return report
