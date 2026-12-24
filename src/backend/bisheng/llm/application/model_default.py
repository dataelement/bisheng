"""Default configurations and R2 bindings share the caller's transaction."""

import json

from pydantic import BaseModel

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.knowledge import (
    KnowledgeOperationPlanConflictError,
    ResourceReferenceInvalidError,
)
from bisheng.common.errcode.llm import WorkbenchChatDefaultModelError
from bisheng.common.errcode.llm_tenant import LLMSystemConfigForbiddenError
from bisheng.common.errcode.tenant import NoTenantContextError
from bisheng.core.context.tenant import is_tenant_filter_bypassed
from bisheng.core.database.tenant_filter import _resolve_tenant_id
from bisheng.database.models.tenant import ROOT_TENANT_ID
from bisheng.llm.application.model_default_validation import require_callable_default_models
from bisheng.llm.application.model_selection import require_new_models
from bisheng.llm.domain.repositories.model_default_repository import ModelDefaultRepository
from bisheng.llm.domain.services.default_reference_extractor import (
    MODEL_DEFAULT_SCHEMAS,
    extract_model_default_references,
)
from bisheng.open_api.application.access_context import get_current_open_api_principal
from bisheng.permission.application.data_scope import DATA_SCOPE_ALL
from bisheng.permission.application.identity import PermissionActor, resolve_permission_actor
from bisheng.public_endpoints.application.access_context import get_current_public_api_principal
from bisheng.resource_reference.application.contracts import (
    canonical_target_id,
)
from bisheng.resource_reference.application.source_contracts import canonical_payload_json


def current_model_default_tenant(expected=None):
    try:
        tenant = _resolve_tenant_id()
    except NoTenantContextError as error:
        raise ResourceReferenceInvalidError(reason="model_default_tenant_required") from error
    if (
        type(tenant) is not int
        or tenant <= 0
        or is_tenant_filter_bypassed()
        or (expected is not None and (type(expected) is not int or expected != tenant))
    ):
        raise ResourceReferenceInvalidError(reason="model_default_tenant_required")
    return tenant


class ModelDefaultApplication:
    @staticmethod
    async def _authorize(login_user, tenant):
        if (
            not isinstance(login_user, UserPayload)
            or get_current_open_api_principal() is not None
            or get_current_public_api_principal() is not None
        ):
            raise LLMSystemConfigForbiddenError()
        actor = await resolve_permission_actor(login_user)
        if (
            not isinstance(actor, PermissionActor)
            or actor.subject_type != "user"
            or actor.subject_id != login_user.user_id
            or actor.data_scope != DATA_SCOPE_ALL
        ):
            raise LLMSystemConfigForbiddenError()
        if actor.super_admin:
            return
        if actor.current_tenant_id != tenant or tenant == ROOT_TENANT_ID or tenant not in actor.tenant_admin_tenant_ids:
            raise LLMSystemConfigForbiddenError()

    @staticmethod
    def _config(key, payload, own):
        if key not in MODEL_DEFAULT_SCHEMAS:
            raise ResourceReferenceInvalidError(reason="model_default_key_invalid")
        if isinstance(payload, BaseModel):
            payload = payload.model_dump(mode="json", exclude_unset=key == "assistant_llm")
        if not isinstance(payload, dict):
            raise ResourceReferenceInvalidError(reason="model_default_configuration_invalid")
        if key == "assistant_llm" and own is not None:
            original = json.loads(own.payload_json)
            # Only auto_llm remains editable. Keep the retired bytes for rollback;
            # a partial request must not erase the current optimization model.
            payload = {**original, **payload, "llm_list": original.get("llm_list", [])}
        if key == "assistant_llm":
            # Retired entries are opaque rollback data, even when their legacy
            # shape is no longer accepted by today's model-item schema.
            payload = {**payload, "llm_list": []}
        config = MODEL_DEFAULT_SCHEMAS[key].model_validate(payload)
        if key == "linsight_llm":
            if config.models is None:
                original = (
                    MODEL_DEFAULT_SCHEMAS[key].model_validate_json(own.payload_json)
                    if own is not None
                    else MODEL_DEFAULT_SCHEMAS[key]()
                )
                config.models = original.models
            if config.chat_default_model_id is not None:
                try:
                    selected = canonical_target_id(config.chat_default_model_id)
                except (TypeError, ValueError) as error:
                    raise WorkbenchChatDefaultModelError() from error
                try:
                    choices = {canonical_target_id(item.id) for item in config.models or ()}
                except (TypeError, ValueError) as error:
                    raise ResourceReferenceInvalidError(reason="model_default_configuration_invalid") from error
                if selected not in choices:
                    raise WorkbenchChatDefaultModelError()
        return config

    @classmethod
    async def _asave(cls, session, key, payload, *, login_user, optimization_model_id=None):
        tenant = current_model_default_tenant()
        await cls._authorize(login_user, tenant)
        repository = ModelDefaultRepository()
        own = await repository.aget_own(session, key)
        effective = (
            await repository.aresolve(session, key)
            if key == "linsight_llm" or optimization_model_id is not None
            else None
        )
        if effective is not None and effective.own != own:
            raise KnowledgeOperationPlanConflictError(reason="model_default_changed")
        source = effective.source if effective is not None else own
        if optimization_model_id is not None:
            original = (json.loads(source.payload_json).get("auto_llm") or {}) if source is not None else {}
            payload = {"auto_llm": {**original, "model_id": optimization_model_id}}
        config = cls._config(key, payload, source if key == "linsight_llm" else own)
        try:
            references = extract_model_default_references(key, config)
        except (TypeError, ValueError) as error:
            raise ResourceReferenceInvalidError(reason="model_default_configuration_invalid") from error

        async def lock_root(active_session):
            current = await repository.alock_root(active_session, key)
            await cls._authorize(login_user, tenant)
            if current != own:
                raise KnowledgeOperationPlanConflictError(reason="model_default_changed")
            if effective is not None and await repository.aresolve(active_session, key, for_update=True) != effective:
                raise KnowledgeOperationPlanConflictError(reason="model_default_changed")

        # A default is copied into a space only when that space is created.
        # Saving it never reads or rewrites existing Knowledge roots or R2 slots.
        await lock_root(session)
        previous = json.loads(own.payload_json) if own is not None else {}
        old_references = extract_model_default_references(key, previous) if own is not None else ()
        await require_new_models(session, references, old_references)
        states = await repository.aread_slot_models(
            session, tuple(int(reference.target.target_id) for reference in references)
        )
        # Unchanged missing selections remain editable; new IDs were checked above.
        existing = tuple(reference for reference in references if int(reference.target.target_id) in states)
        require_callable_default_models(key, existing, states)
        await cls._authorize(login_user, tenant)
        stored = config.model_dump(mode="json")
        # A legacy child snapshot with no chat models already contains [] and null.
        # Remember a clear in the stored JSON only, independent of optional model labels.
        if key == "linsight_llm" and config.chat_default_model_id is None:
            if previous.get("chat_default_model_id") or previous.get("chat_default_cleared") or previous.get("models"):
                stored["chat_default_cleared"] = True
        if key == "assistant_llm" and own is not None:
            stored["llm_list"] = previous.get("llm_list", [])
        await repository.aput(session, key, canonical_payload_json(stored))
        return config

    @classmethod
    async def asave(cls, session, key, payload, *, login_user):
        return await cls._asave(session, key, payload, login_user=login_user)

    @classmethod
    async def asave_assistant_optimization(cls, session, model_id, *, login_user):
        return await cls._asave(session, "assistant_llm", None, login_user=login_user, optimization_model_id=model_id)
