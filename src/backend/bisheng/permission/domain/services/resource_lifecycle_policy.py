"""Pure F048 resource lifecycle projection-plan compiler."""

from __future__ import annotations

from dataclasses import replace

from bisheng.common.errcode.permission import InvalidPermissionModeError
from bisheng.core.openfga.authorization_model_f048 import TECHNICAL_MARKER_SUBJECTS
from bisheng.permission.domain.schemas import VerifiedPermissionTarget
from bisheng.permission.domain.services.projection_service import (
    ProjectionPlan,
    ProjectionTupleDelta,
)

FLEXIBLE_MODE_TYPES = frozenset({"folder", "knowledge_file"})
FIXED_CUSTOM_TYPES = frozenset(
    {
        "knowledge_space",
        "knowledge_library",
        "workflow",
        "assistant",
        "tool",
        "channel",
        "dashboard",
        "linsight_skill",
        # F054 hosted applications: CUSTOM from the first moment, so a new app
        # is visible to its owner alone (AC-11). INHERIT is not an option — an
        # app has no canonical parent resource to inherit an audience from.
        "app",
        # F022 enterprise market items: system-owned, audience set by grants.
        "dsh_market_plugin",
        "dsh_market_workbench",
        # F017 data sources: visible to the creator alone until granted.
        "data_source",
    }
)

# System-owned capabilities whose default audience is an ordinary, revocable
# grant to the tenant's members (never the `user:*` public marker).
TENANT_SHARED_CAPABILITY_TYPES = frozenset({"tool", "linsight_skill", "dsh_market_plugin", "dsh_market_workbench"})


def default_permission_mode(resource_type: str, *, has_parent: bool) -> str:
    if resource_type in FLEXIBLE_MODE_TYPES:
        if not has_parent:
            raise InvalidPermissionModeError(msg=f"{resource_type} requires a canonical parent")
        return "INHERIT"
    if resource_type in FIXED_CUSTOM_TYPES:
        return "CUSTOM"
    raise InvalidPermissionModeError(msg=f"Unsupported permission-mode resource: {resource_type}")


def copy_permission_mode(source_mode: str) -> tuple[str, bool]:
    normalized = source_mode.upper()
    if normalized == "INHERIT":
        return "INHERIT", False
    if normalized == "CUSTOM":
        return "CUSTOM", True
    raise InvalidPermissionModeError(msg=f"Invalid copy mode: {source_mode}")


def _marker_deltas(
    target: VerifiedPermissionTarget,
    *,
    relation: str,
    action: str,
    phase: str,
    sequence: int,
) -> tuple[ProjectionTupleDelta, ...]:
    return tuple(
        ProjectionTupleDelta(
            phase=phase,
            sequence=sequence + offset,
            action=action,
            user=subject,
            relation=relation,
            object=f"{target.resource_type}:{target.resource_id}",
        )
        for offset, subject in enumerate(TECHNICAL_MARKER_SUBJECTS)
    )


def _lifecycle_plan(
    target: VerifiedPermissionTarget,
    *,
    operation_type: str,
    deltas: tuple[ProjectionTupleDelta, ...],
    store_id: str,
    model_id: str,
    operator_id: int,
    idempotency_key: str,
    expected_version: int | None = None,
    target_version: int | None = None,
) -> ProjectionPlan:
    return ProjectionPlan(
        tenant_id=target.tenant_id,
        idempotency_key=idempotency_key,
        operation_type=operation_type,
        scope_type="resource",
        scope_key=f"{target.resource_type}:{target.resource_id}",
        expected_version=(target.resource_version if expected_version is None else expected_version),
        target_version=(target.resource_version + 1 if target_version is None else target_version),
        store_id=store_id,
        model_id=model_id,
        operator_id=operator_id,
        change_item_count=1,
        deltas=deltas,
    )


def build_create_plan(
    target: VerifiedPermissionTarget,
    *,
    store_id: str,
    model_id: str,
    operator_id: int,
    idempotency_key: str,
    protected_deltas: tuple[ProjectionTupleDelta, ...],
    permission_mode: str | None = None,
    operation_type: str = "RESOURCE_CREATE",
) -> ProjectionPlan:
    default_mode = default_permission_mode(
        target.resource_type,
        has_parent=target.parent_type is not None,
    )
    mode = (permission_mode or default_mode).upper()
    if (
        mode not in {"INHERIT", "CUSTOM"}
        or (target.resource_type not in FLEXIBLE_MODE_TYPES and mode != default_mode)
        or (mode == "INHERIT" and (target.parent_type is None or target.parent_id is None))
    ):
        raise InvalidPermissionModeError(msg=f"Invalid initial mode for {target.resource_type}: {mode}")
    if operation_type not in {"RESOURCE_CREATE", "RESOURCE_COPY"}:
        raise ValueError("Unsupported resource create operation type")
    staging: list[ProjectionTupleDelta] = []
    if target.parent_type and target.parent_id:
        staging.append(
            ProjectionTupleDelta(
                phase="STAGE",
                sequence=0,
                action="WRITE",
                user=f"{target.parent_type}:{target.parent_id}",
                relation="parent",
                object=f"{target.resource_type}:{target.resource_id}",
            )
        )
    staging.extend(
        _marker_deltas(
            target,
            relation=f"{mode.lower()}_mode",
            action="WRITE",
            phase="STAGE",
            sequence=len(staging),
        )
    )
    protected_offset = len(staging)
    staging.extend(
        replace(delta, phase="STAGE", sequence=protected_offset + index) for index, delta in enumerate(protected_deltas)
    )
    enabled = _marker_deltas(
        target,
        relation="permission_enabled",
        action="WRITE",
        phase="COMMIT",
        sequence=len(staging),
    )
    return _lifecycle_plan(
        target,
        operation_type=operation_type,
        deltas=(*staging, *enabled),
        store_id=store_id,
        model_id=model_id,
        operator_id=operator_id,
        idempotency_key=idempotency_key,
        expected_version=0,
        target_version=1,
    )


def build_move_plan(
    target: VerifiedPermissionTarget,
    *,
    old_parent: tuple[str, str],
    new_parent: tuple[str, str],
    mode: str,
    store_id: str,
    model_id: str,
    operator_id: int,
    idempotency_key: str,
) -> ProjectionPlan:
    if mode.upper() not in {"INHERIT", "CUSTOM"}:
        raise InvalidPermissionModeError(msg="Invalid move permission mode")
    object_key = f"{target.resource_type}:{target.resource_id}"
    disabled = _marker_deltas(
        target,
        relation="permission_enabled",
        action="DELETE",
        phase="STAGE",
        sequence=0,
    )
    parent_sequence = len(disabled)
    enabled = _marker_deltas(
        target,
        relation="permission_enabled",
        action="WRITE",
        phase="COMMIT",
        sequence=parent_sequence + 2,
    )
    deltas = (
        *disabled,
        ProjectionTupleDelta(
            phase="COMMIT",
            sequence=parent_sequence,
            action="DELETE",
            user=f"{old_parent[0]}:{old_parent[1]}",
            relation="parent",
            object=object_key,
        ),
        ProjectionTupleDelta(
            phase="COMMIT",
            sequence=parent_sequence + 1,
            action="WRITE",
            user=f"{new_parent[0]}:{new_parent[1]}",
            relation="parent",
            object=object_key,
        ),
        *enabled,
    )
    return _lifecycle_plan(
        target,
        operation_type="RESOURCE_MOVE",
        deltas=deltas,
        store_id=store_id,
        model_id=model_id,
        operator_id=operator_id,
        idempotency_key=idempotency_key,
    )


def build_delete_plan(
    target: VerifiedPermissionTarget,
    *,
    store_id: str,
    model_id: str,
    operator_id: int,
    idempotency_key: str,
) -> ProjectionPlan:
    return _lifecycle_plan(
        target,
        operation_type="RESOURCE_DELETE",
        deltas=_marker_deltas(
            target,
            relation="permission_enabled",
            action="DELETE",
            phase="COMMIT",
            sequence=0,
        ),
        store_id=store_id,
        model_id=model_id,
        operator_id=operator_id,
        idempotency_key=idempotency_key,
    )


def compile_existing_mode_tuples(mode) -> tuple[ProjectionTupleDelta, ...]:
    """Pure stored Mode facts; this does not construct a verified target."""
    if mode.mode not in {"CUSTOM", "INHERIT"} or (mode.parent_type is None) != (mode.parent_id is None):
        raise InvalidPermissionModeError()
    result = (
        *_marker_deltas(mode, relation=f"{mode.mode.lower()}_mode", action="WRITE", phase="STAGE", sequence=0),
        *_marker_deltas(mode, relation="permission_enabled", action="WRITE", phase="COMMIT", sequence=0),
    )
    if mode.parent_type:
        result = (
            *result,
            ProjectionTupleDelta(
                phase="STAGE",
                sequence=len(result),
                action="WRITE",
                user=f"{mode.parent_type}:{mode.parent_id}",
                relation="parent",
                object=f"{mode.resource_type}:{mode.resource_id}",
            ),
        )
    return result
