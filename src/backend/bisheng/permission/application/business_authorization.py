"""Business-service entry points for concrete F048 actions."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from loguru import logger

from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.common.errcode.permission import (
    InvalidCatalogActionError,
    PermissionInvalidResourceError,
    PermissionPublishNotReadyError,
)
from bisheng.core.openfga.contextual import contextual_operation
from bisheng.permission.application.access import (
    get_f048_resource_registry,
    get_f048_runtime,
)
from bisheng.permission.application.identity import (
    LoginPermissionIdentity,
    resolve_permission_actor,
)
from bisheng.permission.domain.schemas import VerifiedPermissionTarget
from bisheng.permission.domain.services.data_scope import DATA_SCOPE_ALL
from bisheng.permission.domain.services.permission_action_service import PermissionActor, validate_permission_action

_MAX_BATCH_CHECKS = 100


def _tenant_admin_business_visibility(actor: PermissionActor, target: VerifiedPermissionTarget, action: str) -> bool:
    """Business access differs from personal membership's exact visibility."""
    return (
        action == "visible"
        and actor.data_scope == DATA_SCOPE_ALL
        and actor.current_tenant_id in actor.tenant_admin_tenant_ids
        and target.tenant_id == actor.current_tenant_id
    )


async def _require_creation_ready(resource_type, resource_ids):
    from bisheng.core.context.tenant import get_current_tenant_id

    if resource_type == "knowledge_library":
        from bisheng.knowledge.application.copy_execution import require_copy_ready

        await require_copy_ready(resource_ids)
        return
    if resource_type == "tool":
        from bisheng.tool.application.creation import require_creation_ready
    elif resource_type == "workflow":
        from bisheng.workflow.application.creation import require_creation_ready
    else:
        return
    await require_creation_ready(get_current_tenant_id(), resource_ids)


async def _management_target_loader(resource_type):
    """Return ``(expected_tenant_id, port)``, or ``None`` when no proof is due."""

    from bisheng.permission.application.request_boundary import request_business_target

    expected = request_business_target()
    if expected is None:
        return None
    registry = await get_f048_resource_registry()
    port = registry.port_for(resource_type)
    loader = getattr(port, "load_permission_record", None)
    if loader is None:
        raise PermissionInvalidResourceError()
    return expected, port


async def _require_management_target(resource_type, resource_ids):
    proof = await _management_target_loader(resource_type)
    if proof is None:
        return
    expected, port = proof
    # This is a business boundary check, not a second authorization decision.
    # Domain-owned shared-resource scopes deliberately clear the admin override.
    for resource_id in resource_ids:
        record = await port.load_permission_record(resource_id=str(resource_id))
        if record is None or record.tenant_id != expected:
            raise PermissionInvalidResourceError()


async def _admitted_management_targets(resource_type, resource_ids):
    """Batch form of ``_require_management_target``: keep only the proven ids.

    A listing asks "which of these can the caller act on", and its candidates
    often come from stored references (a workstation config, a reference
    ledger) that outlive the resource. One deleted or foreign id used to raise
    25022 for the whole batch, which took every other candidate down with it:
    a single deleted knowledge base in ``orgKbs`` failed the workstation config
    for every super admin. An unproven id is left out, so it gets no action; a
    resource with an unavailable projection is also excluded. Unexpected
    loader failures still raise instead of returning a partial success.
    """

    proof = await _management_target_loader(resource_type)
    if proof is None:
        return resource_ids
    expected, port = proof
    batch = getattr(port, "load_permission_records", None)
    records = await batch(resource_ids=tuple(str(value) for value in resource_ids)) if batch is not None else None
    if records is None:
        records = {}
        for resource_id in resource_ids:
            try:
                records[str(resource_id)] = await port.load_permission_record(resource_id=resource_id)
            except (PermissionInvalidResourceError, PermissionPublishNotReadyError):
                # Deny this candidate without making unrelated valid resources
                # unavailable. Single-resource operations retain the error.
                logger.opt(exception=True).warning(
                    "Excluded unreadable listing candidate: tenant={} resource={}:{}",
                    expected,
                    resource_type,
                    resource_id,
                )
    admitted = []
    for resource_id in resource_ids:
        record = records.get(str(resource_id))
        if record is not None and record.tenant_id == expected:
            admitted.append(resource_id)
    return tuple(admitted)


@contextual_operation
async def check_business_action(
    login_user: LoginPermissionIdentity,
    *,
    resource_type: str,
    resource_id: str | int,
    action: str,
    actor: PermissionActor | None = None,
) -> bool:
    """Check one business-verified resource through the sole F048 facade."""

    action = validate_permission_action(action)
    await _require_management_target(resource_type, [resource_id])
    await _require_creation_ready(resource_type, [resource_id])
    actor = actor or await resolve_permission_actor(login_user)
    if action == "visible" and resource_type in {"workflow", "assistant"}:
        from bisheng.public_endpoints.domain.services.guest_policy import (
            ensure_guest_link_enabled,
            is_public_published_resource,
        )

        if is_public_published_resource(str(resource_id), resource_type):
            await ensure_guest_link_enabled(resource_type, str(resource_id))
            return True
    if actor.super_admin and actor.data_scope == DATA_SCOPE_ALL:
        # The decision layer allows a super admin unconditionally, but only after
        # the target is resolved. Resolution runs business data-validity guards
        # (e.g. owner/tenant/status checks in the F048 resource adapter) that do
        # not exempt super admins, so a legitimate-but-imperfect record would
        # raise before the decision is ever reached. The batch path already
        # short-circuits super admins for the same reason; mirror it here so the
        # single-resource path (detail, delete, etc.) stays consistent.
        # F066: a data-scope-narrowed token never takes this shortcut — the
        # narrowing is enforced inside the runtime, so the call must reach it.
        return True
    registry = await get_f048_resource_registry()
    target = await registry.resolve(
        resource_type=resource_type,
        resource_id=str(resource_id),
        actor=actor,
        action=action,
    )
    if _tenant_admin_business_visibility(actor, target, action):
        return True
    runtime = await get_f048_runtime()
    return await runtime.check_action(actor, target, action)


async def require_business_action(
    login_user: LoginPermissionIdentity,
    *,
    resource_type: str,
    resource_id: str | int,
    action: str,
    actor: PermissionActor | None = None,
) -> None:
    if not await check_business_action(
        login_user,
        resource_type=resource_type,
        resource_id=resource_id,
        action=action,
        actor=actor,
    ):
        raise UnAuthorizedError()


async def list_business_effective_direct_user_ids_by_model(
    *,
    actor: PermissionActor,
    resource_type: str,
    resource_id: str | int,
    model_keys: Iterable[str],
) -> dict[str, tuple[str, ...]]:
    """Resolve effective direct-user Grant assignees for internal workflows."""

    registry = await get_f048_resource_registry()
    target = await registry.resolve(
        resource_type=resource_type,
        resource_id=str(resource_id),
        actor=actor,
        action="visible",
    )
    runtime = await get_f048_runtime()
    return await runtime.list_effective_direct_user_ids_by_model(
        target=target,
        model_keys=tuple(model_keys),
    )


@contextual_operation
async def batch_check_business_actions(
    login_user: LoginPermissionIdentity,
    *,
    resource_type: str,
    resource_ids: Iterable[str | int],
    actions: Iterable[str],
) -> dict[str, frozenset[str]]:
    """Resolve a bounded candidate batch, then BatchCheck exact actions."""

    normalized_ids = tuple(dict.fromkeys(str(value) for value in resource_ids))
    normalized_actions = tuple(dict.fromkeys(validate_permission_action(action) for action in actions))
    if not normalized_ids or not normalized_actions:
        return {}

    # Ids outside the admitted management target keep an empty action set, the
    # same answer the resolver below gives for an id it cannot resolve.
    result: dict[str, set[str]] = {resource_id: set() for resource_id in normalized_ids}
    normalized_ids = await _admitted_management_targets(resource_type, normalized_ids)
    if not normalized_ids:
        return {resource_id: frozenset() for resource_id in result}
    await _require_creation_ready(resource_type, normalized_ids)
    actor = await resolve_permission_actor(login_user)
    if actor.super_admin and actor.data_scope == DATA_SCOPE_ALL:
        # The decision layer already allows a super admin unconditionally, but it
        # only says so after every candidate has been resolved — several queries
        # each, per action. Listing a page of 100 candidates against 5 actions
        # therefore paid 500 resolutions to reach a foregone conclusion.
        # F066: a narrowed token pays the full path instead — the runtime is
        # where the data-scope denial lives, and it must not be skipped.
        granted = frozenset(normalized_actions)
        return {resource_id: granted if resource_id in normalized_ids else frozenset() for resource_id in result}

    registry = await get_f048_resource_registry()
    runtime = await get_f048_runtime()
    for action in normalized_actions:
        resolved = await asyncio.gather(
            *(
                registry.resolve(
                    resource_type=resource_type,
                    resource_id=resource_id,
                    actor=actor,
                    action=action,
                )
                for resource_id in normalized_ids
            ),
            return_exceptions=True,
        )
        targets: list[VerifiedPermissionTarget] = []
        target_ids: list[str] = []
        for resource_id, resolution in zip(
            normalized_ids,
            resolved,
            strict=True,
        ):
            if isinstance(
                resolution,
                (
                    InvalidCatalogActionError,
                    PermissionInvalidResourceError,
                    PermissionPublishNotReadyError,
                ),
            ):
                continue
            if isinstance(resolution, BaseException):
                raise resolution
            if _tenant_admin_business_visibility(actor, resolution, action):
                result[resource_id].add(action)
                continue
            targets.append(resolution)
            target_ids.append(resource_id)
        for offset in range(0, len(targets), _MAX_BATCH_CHECKS):
            batch_targets = tuple(targets[offset : offset + _MAX_BATCH_CHECKS])
            batch_ids = target_ids[offset : offset + _MAX_BATCH_CHECKS]
            try:
                allowed = await runtime.batch_check_actions(
                    actor,
                    batch_targets,
                    action,
                )
            except InvalidCatalogActionError:
                # The Catalog has this action switched off for the resource type,
                # so nobody holds it. Asking "which actions does this caller have"
                # must answer that by leaving the action out, the way an action the
                # resolver already rejected above is left out. Raising instead
                # turned one disabled action into a failure of the whole listing:
                # every knowledge space detail returned 25001 the moment an admin
                # disabled upload_file, and the client read that as a missing space.
                # Executing the action still fails loudly - require_business_action
                # and the single check keep the raise.
                break
            for resource_id, is_allowed in zip(
                batch_ids,
                allowed,
                strict=True,
            ):
                if is_allowed:
                    result[resource_id].add(action)
    return {resource_id: frozenset(action_codes) for resource_id, action_codes in result.items()}


@contextual_operation
async def batch_check_business_visible(
    login_user: LoginPermissionIdentity,
    *,
    resource_type: str,
    resource_ids: Iterable[str | int],
    actor: PermissionActor | None = None,
) -> dict[str, bool]:
    """Resolve bounded business candidates and check final visible without admin expansion."""

    normalized_ids = tuple(dict.fromkeys(str(value) for value in resource_ids))
    if not normalized_ids:
        return {}

    actor = actor or await resolve_permission_actor(login_user)
    registry = await get_f048_resource_registry()
    resolved = await asyncio.gather(
        *(
            registry.resolve(
                resource_type=resource_type,
                resource_id=resource_id,
                actor=actor,
                action="visible",
            )
            for resource_id in normalized_ids
        ),
        return_exceptions=True,
    )
    result = dict.fromkeys(normalized_ids, False)
    targets: list[VerifiedPermissionTarget] = []
    target_ids: list[str] = []
    for resource_id, resolution in zip(normalized_ids, resolved, strict=True):
        if isinstance(
            resolution,
            (
                InvalidCatalogActionError,
                PermissionInvalidResourceError,
                PermissionPublishNotReadyError,
            ),
        ):
            continue
        if isinstance(resolution, BaseException):
            raise resolution
        targets.append(resolution)
        target_ids.append(resource_id)

    runtime = await get_f048_runtime()
    for offset in range(0, len(targets), _MAX_BATCH_CHECKS):
        batch_targets = tuple(targets[offset : offset + _MAX_BATCH_CHECKS])
        batch_ids = target_ids[offset : offset + _MAX_BATCH_CHECKS]
        allowed = await runtime.batch_check_actions(
            actor,
            batch_targets,
            "visible",
        )
        for resource_id, is_allowed in zip(batch_ids, allowed, strict=True):
            result[resource_id] = bool(is_allowed)
    return result


@contextual_operation
async def batch_check_verified_business_visible(
    *,
    actor: PermissionActor,
    targets: Iterable[VerifiedPermissionTarget],
) -> dict[tuple[str, str], bool]:
    """Decide business-verified targets without resolving their ids again."""

    normalized_targets = tuple({(target.resource_type, target.resource_id): target for target in targets}.values())
    if not normalized_targets:
        return {}

    runtime = await get_f048_runtime()
    result: dict[tuple[str, str], bool] = {
        (target.resource_type, target.resource_id): False for target in normalized_targets
    }
    for offset in range(0, len(normalized_targets), _MAX_BATCH_CHECKS):
        batch_targets = normalized_targets[offset : offset + _MAX_BATCH_CHECKS]
        allowed = await runtime.batch_check_actions(
            actor,
            batch_targets,
            "visible",
        )
        for target, is_allowed in zip(batch_targets, allowed, strict=True):
            result[(target.resource_type, target.resource_id)] = bool(is_allowed)
    return result


@contextual_operation
async def batch_check_verified_business_actions(
    *,
    actor: PermissionActor,
    targets: Iterable[VerifiedPermissionTarget],
    actions: Iterable[str],
) -> dict[tuple[str, str], frozenset[str]]:
    """Check already business-verified targets without resolving IDs again.

    Disabled Catalog actions are absent from a listing's capability set, just
    as in ``batch_check_business_actions``. Runtime and transport failures
    continue to propagate; the caller cannot substitute membership roles.
    Business visibility admits same-tenant administrators; membership queries
    retain ``batch_check_verified_business_visible`` and its exact grants.
    """
    normalized_targets = tuple({(target.resource_type, target.resource_id): target for target in targets}.values())
    normalized_actions = tuple(dict.fromkeys(actions))
    result: dict[tuple[str, str], set[str]] = {
        (target.resource_type, target.resource_id): set() for target in normalized_targets
    }
    if not normalized_targets or not normalized_actions:
        return {key: frozenset() for key in result}
    runtime = await get_f048_runtime()
    for action in normalized_actions:
        action_targets = []
        for target in normalized_targets:
            if _tenant_admin_business_visibility(actor, target, action):
                result[(target.resource_type, target.resource_id)].add(action)
            else:
                action_targets.append(target)
        for offset in range(0, len(action_targets), _MAX_BATCH_CHECKS):
            batch = action_targets[offset : offset + _MAX_BATCH_CHECKS]
            try:
                allowed = await runtime.batch_check_actions(actor, batch, action)
            except InvalidCatalogActionError:
                # A Catalog change during a multi-batch list must not retain
                # grants collected earlier for an action now unavailable.
                for target in action_targets:
                    result[(target.resource_type, target.resource_id)].discard(action)
                break
            if len(allowed) != len(batch):
                raise PermissionPublishNotReadyError(msg="Permission batch returned an incomplete result")
            for target, is_allowed in zip(batch, allowed, strict=True):
                if is_allowed:
                    result[(target.resource_type, target.resource_id)].add(action)
    return {key: frozenset(value) for key, value in result.items()}
