"""Production composition for the business-independent F048 runtime."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
from time import monotonic
from typing import Any

from cachetools import TTLCache
from loguru import logger

from bisheng.common.errcode.permission import (
    AuthorizationModelMismatchError,
    InvalidPermissionModeError,
    PermissionDeniedError,
    PermissionEnumerationIncompleteError,
    PermissionInvalidResourceError,
    PermissionPublishNotReadyError,
    PermissionVersionConflictError,
)
from bisheng.core.openfga.client import FGAClient
from bisheng.core.openfga.contextual import contextual_operation
from bisheng.permission.application.control_state import (
    PermissionResourceSnapshot,
    RuntimeCatalogSnapshot,
    RuntimeModelSnapshot,
    SqlGrantMutationState,
    SqlModeState,
    SqlOwnerProjectionState,
    SqlPermissionControlState,
    require_owner_model,
)
from bisheng.permission.application.relation_api import PermissionRelationApplication
from bisheng.permission.application.sql_runtime import (
    DenyListObjectsPolicy,
    ExternalProjectionScopePort,
    RedisConsistencyMarker,
    SqlCatalogDecisionState,
    SqlPermissionScopeFence,
    build_sql_projection_runtime,
    stable_assignee_id,
    stable_grant_key,
)
from bisheng.permission.domain.models import ProjectionOperationStatus
from bisheng.permission.domain.repositories.creation_rollback_repository import CreationRollbackRepository
from bisheng.permission.domain.schemas import (
    VerifiedPermissionTarget,
    VisibleObjectEnumerationResult,
)
from bisheng.permission.domain.services.grant_service import (
    CanonicalGrantChange,
    GrantCapability,
    GrantMutationContext,
    GrantService,
)
from bisheng.permission.domain.services.grant_source_service import (
    GrantModelSnapshot,
    GrantSnapshot,
    GrantSourceService,
    is_visibility_only_model,
    model_snapshot_for_target,
    requires_existing_visibility_evidence,
)
from bisheng.permission.domain.services.mode_service import (
    ModeContext,
    ModeService,
    PermissionModeDraft,
)
from bisheng.permission.domain.services.owner_service import (
    F048OwnerProjectionService,
    OwnerProjectionContext,
)
from bisheng.permission.domain.services.permission_action_service import (
    DATA_SCOPE_ALL,
    F048PermissionService,
    PermissionActor,
    validate_permission_action,
)
from bisheng.permission.domain.services.permission_explain_service import (
    PermissionExplainContext,
    PermissionExplainService,
    PermissionExplanation,
)
from bisheng.permission.domain.services.personal_space_exit_policy import (
    PersonalSpaceExitStatus,
    plan_personal_space_exit,
    require_personal_space_actor,
)
from bisheng.permission.domain.services.projection_service import (
    ProjectionOutcome,
    ProjectionPlan,
    ProjectionService,
    ProjectionTupleDelta,
    restore_projection_plan,
)
from bisheng.permission.domain.services.resource_lifecycle_policy import (
    TENANT_SHARED_CAPABILITY_TYPES,
    build_delete_plan,
    build_move_plan,
    copy_permission_mode,
    default_permission_mode,
)

HIGHER_CONSISTENCY = "HIGHER_CONSISTENCY"

# A service account that creates a top-level resource gets a revocable
# "manager" grant through a CREATOR_GRANT source (see ``authorize_created``).
# The manager model stops at level 3, but delete is level 4, so that service
# account could not delete what it created. This exception adds delete only,
# only for the creating service account, and only while that source is active.
_CREATOR_DELETE_ACTION = "delete"
_CREATOR_DELETE_MODEL_KEY = "manager"


def _idempotency_key(*parts: object) -> str:
    canonical = "|".join(str(part) for part in parts)
    return f"f048:{sha256(canonical.encode()).hexdigest()[:54]}"


@dataclass(frozen=True, slots=True)
class F048RuntimeComponents:
    facade: F048PermissionRuntime
    state: SqlPermissionControlState
    projection: ProjectionService
    marker: RedisConsistencyMarker
    relations: PermissionRelationApplication


class F048PermissionRuntime:
    """Sole online facade after a business Service verifies resource facts."""

    def __init__(
        self,
        *,
        client: FGAClient,
        state: SqlPermissionControlState,
        marker: RedisConsistencyMarker,
        decision: F048PermissionService,
        projection: ProjectionService,
        sources: GrantSourceService,
        owner: F048OwnerProjectionService,
        grants: GrantService,
        modes: ModeService,
        explain: PermissionExplainService,
    ) -> None:
        self._client = client
        self._state = state
        self._marker = marker
        self._decision = decision
        self._projection = projection
        self._sources = sources
        self._owner = owner
        self._grants = grants
        self._modes = modes
        self._explain = explain
        self._listing_candidates = TTLCache(maxsize=64, ttl=10)

    @contextual_operation
    async def check_action(
        self,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        action: str,
    ) -> bool:
        if action == "visible":
            return await self._decision.check_visible(actor, target)
        allowed = await self._decision.check_action(actor, target, action)
        if not allowed and await self._creator_grant_allows_delete(actor, target, action):
            return True
        return allowed

    @contextual_operation
    async def batch_check_actions(
        self,
        actor: PermissionActor,
        targets: tuple[VerifiedPermissionTarget, ...],
        action: str,
    ) -> tuple[bool, ...]:
        if action != "visible":
            results = await self._decision.batch_check_actions(
                actor,
                targets,
                action,
            )
            if action != _CREATOR_DELETE_ACTION or actor.subject_type != "service_account" or all(results):
                return results
            return await self._creator_delete_batch(actor, targets, results)
        return await self._decision.batch_check_visible(actor, targets)

    async def _creator_delete_batch(
        self,
        actor: PermissionActor,
        targets: tuple[VerifiedPermissionTarget, ...],
        results: tuple[bool, ...],
    ) -> tuple[bool, ...]:
        remaining = [
            (index, target)
            for index, (target, allowed) in enumerate(zip(targets, results, strict=True))
            if not allowed and target.tenant_id == actor.tenant_id
        ]
        if not remaining:
            return results
        resolved = list(results)
        try:
            catalog = await self._runtime_catalog()
            models = tuple(
                item.snapshot
                for item in catalog.models
                if item.snapshot.model_key == _CREATOR_DELETE_MODEL_KEY and item.snapshot.active
            )
            if not models:
                return tuple(resolved)
            snapshots = await self._state.permission_snapshots(
                tuple(
                    dict.fromkeys(
                        (target.tenant_id, target.resource_type, target.resource_id) for _, target in remaining
                    )
                )
            )
            eligible = []
            for index, target in remaining:
                mode = snapshots.get((target.tenant_id, target.resource_type, target.resource_id))
                if mode is None or (
                    mode.version != target.resource_version
                    or mode.parent_type != target.parent_type
                    or mode.parent_id != target.parent_id
                    or mode.projection_state != "CURRENT"
                ):
                    continue
                if mode.mode == "INHERIT":
                    # Only the actual mode chooses the original ancestor path;
                    # CUSTOM files can also have a verified parent.
                    resolved[index] = await self._creator_grant_allows_delete(actor, target, _CREATOR_DELETE_ACTION)
                elif mode.mode == "CUSTOM":
                    eligible.append((index, target))
            roster_targets = {}
            for _, target in eligible:
                roster_targets.setdefault((target.tenant_id, target.resource_type, target.resource_id), target)
            grants = await self._state.load_grants_batch(targets=tuple(roster_targets.values()), models=models)
        except PermissionPublishNotReadyError:
            return tuple(resolved)
        allowed_keys = {
            key
            for key, roster in grants.items()
            if any(
                grant.active
                and grant.model.active
                and grant.model.model_key == _CREATOR_DELETE_MODEL_KEY
                and source.active
                and source.source_type == "CREATOR_GRANT"
                and source.subject_type == "service_account"
                and source.subject_id == str(actor.subject_id)
                and source.userset_relation is None
                for grant in roster
                for source in grant.sources
            )
        }
        for index, target in eligible:
            if (target.tenant_id, target.resource_type, target.resource_id) in allowed_keys:
                resolved[index] = True
                logger.info(
                    "F048 creator delete allowed subject=service_account:{} target={}:{} tenant={}",
                    str(actor.subject_id),
                    target.resource_type,
                    target.resource_id,
                    target.tenant_id,
                )
        return tuple(resolved)

    async def _creator_grant_allows_delete(
        self,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        action: str,
    ) -> bool:
        """Let a service account delete a resource it created.

        The check reads the SQL grant roster, which is the source of truth for
        the OpenFGA projection, and does not change the authorization model or
        add a second owner. It allows only when all of these are true:

        - the action is ``delete`` and the subject is a service account (a
          delegated call or a PAT authorizes as a user and never matches);
        - the target is in the caller's tenant;
        - an active "manager" grant that applies to the target has an active
          CREATOR_GRANT source for this exact service account. For a CUSTOM
          target that is its local grant. For an INHERIT target (a file or a
          folder) it is the grant on the nearest CUSTOM ancestor, so the
          exception follows the inheritance that gives the manager rights.

        When the owner revokes the source or moves it to another model, the
        exception stops at once. Any read failure denies.
        """

        if (
            action != _CREATOR_DELETE_ACTION
            or actor.subject_type != "service_account"
            or target.tenant_id != actor.tenant_id
        ):
            return False
        try:
            catalog = await self._runtime_catalog()
            models = tuple(
                item.snapshot
                for item in catalog.models
                if item.snapshot.model_key == _CREATOR_DELETE_MODEL_KEY and item.snapshot.active
            )
            if not models:
                return False
            mode = await self._require_current_target(target)
            if str(mode.mode).upper() == "CUSTOM":
                grants = await self._state.load_grants(target=target, models=models)
            else:
                inherited = await self._state.inherited_grant_set(target=target, models=models)
                grants = inherited.grants if inherited is not None else ()
        except PermissionPublishNotReadyError:
            return False
        subject_id = str(actor.subject_id)
        allowed = any(
            grant.active
            and grant.model.active
            and grant.model.model_key == _CREATOR_DELETE_MODEL_KEY
            and source.active
            and source.source_type == "CREATOR_GRANT"
            and source.subject_type == "service_account"
            and source.subject_id == subject_id
            and source.userset_relation is None
            for grant in grants
            for source in grant.sources
        )
        if allowed:
            logger.info(
                "F048 creator delete allowed subject=service_account:{} target={}:{} tenant={}",
                subject_id,
                target.resource_type,
                target.resource_id,
                target.tenant_id,
            )
        return allowed

    async def current_catalog(self) -> RuntimeCatalogSnapshot:
        return await self._runtime_catalog()

    async def effective_actions(self, resource_type: str) -> tuple[str, ...]:
        """All action codes effective for a resource type in the CURRENT catalog."""

        return await self._decision.effective_actions(resource_type)

    async def prospective_owner_grantable_models(
        self,
        *,
        resource_type: str | None = None,
    ) -> tuple[RuntimeCatalogSnapshot, tuple[RuntimeModelSnapshot, ...]]:
        """Read the owner Grant policy without constructing a resource target."""

        catalog = await self._runtime_catalog()
        owner_model = require_owner_model(catalog)
        prospective = (
            self._models_for_target(catalog, resource_type)
            if resource_type is not None
            else tuple(
                next(
                    model
                    for model in self._models_for_target(catalog, item.snapshot.visibility_only_resource_types[0])
                    if model.model_key == item.snapshot.model_key
                )
                if not item.snapshot.action_codes and item.snapshot.visibility_only_resource_types
                else item.snapshot
                for item in catalog.models
            )
        )
        grantable = self._grants.grantable_models_for_capabilities(
            models=prospective,
            capabilities=(GrantCapability(model=owner_model, source_key="prospective-owner"),),
            resource_type=resource_type,
        )
        keys = {model.model_key for model in grantable}
        by_key = {model.model_key: model for model in prospective}
        return catalog, tuple(
            replace(item, snapshot=by_key[item.snapshot.model_key])
            for item in catalog.models
            if item.snapshot.model_key in keys
        )

    async def allocate_source_ids(self, count: int) -> tuple[int, ...]:
        return await self._state.allocate_source_ids(count)

    async def require_manage_permission(
        self,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
    ) -> None:
        await self._require_manage_permission(actor, target)

    async def current_mode(
        self,
        target: VerifiedPermissionTarget,
    ):
        return await self._require_current_target(target)

    async def mode_for_target(
        self,
        target: VerifiedPermissionTarget,
    ):
        """Read mode state while a business adapter resolves its permission snapshot."""

        return await self._state.mode_for_target(target)

    @contextual_operation
    async def list_action_objects(
        self,
        actor: PermissionActor,
        *,
        resource_type: str,
        action: str,
        max_results: int,
    ) -> tuple[str, ...] | None:
        return await self._decision.list_action_objects(
            actor,
            resource_type=resource_type,
            action=action,
            max_results=max_results,
        )

    @contextual_operation
    async def list_visible_objects(
        self,
        actor: PermissionActor,
        *,
        resource_type: str,
        max_results: int,
    ) -> VisibleObjectEnumerationResult:
        """Expose complete visible enumeration through the sole online facade."""

        return await self._decision.list_visible_objects(
            actor,
            resource_type=resource_type,
            max_results=max_results,
        )

    @contextual_operation
    async def visible_page_candidates(
        self, actor: PermissionActor, *, resource_type: str, max_results: int, page: int, page_size: int
    ) -> tuple[tuple[str, ...], bool]:
        """A continuation hint only. The caller must verify every reused page with personal visible."""
        key = (actor, resource_type, max_results, page_size)
        started = monotonic()
        entry = self._listing_candidates.pop(key, None)
        if page > 1 and entry is not None and started < entry[0]:
            context = await self._listing_context(actor, resource_type)
            if context == entry[1] and monotonic() < entry[0]:
                self._listing_candidates[key] = entry
                return entry[2], True
        result = await self.list_visible_objects(actor, resource_type=resource_type, max_results=max_results)
        # Four 50-item transports per full page cost more than a short reverse lookup.
        if (
            actor.subject_type == "user"
            and actor.data_scope == DATA_SCOPE_ALL
            and len(result.object_ids) >= max(1000, 20 * page_size)
        ):
            context = await self._listing_context(actor, resource_type)
            if context is not None:
                # Never slide the expiry past a projection marker's lifetime.
                expires = started + min(self._listing_candidates.ttl, self._marker.window_seconds / 2)
                self._listing_candidates[key] = (expires, context, result.object_ids)
        return result.object_ids, False

    async def _listing_context(self, actor: PermissionActor, resource_type: str) -> tuple | None:
        try:
            consistency = await self._marker.consistency_for(
                tenant_id=actor.tenant_id, resource_type=resource_type, resource_id=None
            )
            if consistency is None:
                return await self._client.visible_context_key(actor.fga_subject, resource_type)
        except Exception:
            # Enumeration owns consistency fallback and maps upstream errors to 25014.
            logger.warning("Permission candidate reuse unavailable")
        return None

    async def get_permission_version(
        self,
        *,
        tenant_id: int,
        resource_type: str,
        resource_id: str,
    ) -> tuple[int, str]:
        return await self._state.permission_version(
            tenant_id=tenant_id,
            resource_type=resource_type,
            resource_id=resource_id,
        )

    async def get_permission_snapshots(
        self,
        resources: tuple[tuple[int, str, str], ...],
    ) -> dict[tuple[int, str, str], PermissionResourceSnapshot]:
        return await self._state.permission_snapshots(resources)

    @staticmethod
    def _models_for_target(catalog, resource_type: str) -> tuple[GrantModelSnapshot, ...]:
        """Bind all permission models to the same verified target action scope."""

        scopes = dict(catalog.action_resource_scopes)
        return tuple(
            model_snapshot_for_target(
                item.snapshot,
                resource_type=resource_type,
                applicable_action_codes=tuple(
                    code for code in item.snapshot.action_codes if resource_type in scopes.get(code, ())
                ),
            )
            for item in catalog.models
        )

    def tenant_use_grant(self, target, catalog):
        """Build a revocable grant for the current tenant's members."""
        candidates = [
            model
            for model in self._models_for_target(catalog, target.resource_type)
            if model.active and is_visibility_only_model(model, target.resource_type)
        ]
        if not candidates:
            raise PermissionPublishNotReadyError(msg="A visibility-only permission model is required")
        model = min(candidates, key=lambda item: (item.derived_level or 0, item.model_key))
        grant = self._empty_grant(target=target, model=model)
        source = self._sources.canonicalize_source(
            source_id=1,
            subject_type="tenant",
            subject_id=str(target.tenant_id),
            source_type="TENANT",
        )
        source = replace(
            source,
            source_id=stable_assignee_id(
                grant_key=grant.grant_id,
                source_fingerprint=source.source_fingerprint,
            ),
        )
        return self._sources.add_source(grant, source)

    async def authorize_created(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        owner_user_id: int | None,
        mode: str,
        source_type: str = "CREATOR",
        protected: bool = True,
        shared_with_tenant: bool = False,
        idempotency_key: str | None = None,
    ):
        if (
            owner_user_id is None
            or owner_user_id <= 0
            or source_type != "CREATOR"
            or not protected
            or target.resource_version != 0
        ):
            raise PermissionInvalidResourceError()
        expected_mode = default_permission_mode(
            target.resource_type,
            has_parent=target.parent_type is not None,
        )
        if mode.upper() != expected_mode:
            raise InvalidPermissionModeError(msg=f"{target.resource_type} must start in {expected_mode}")
        catalog = await self._runtime_catalog()
        owner_model = require_owner_model(catalog)
        grant, source_id = await self._state.owner_grant(
            target=target,
            owner_user_id=owner_user_id,
            source_service=self._sources,
            owner_model=owner_model,
        )
        creation_grants: tuple[GrantSnapshot, ...] = ()
        creation_deltas: tuple[ProjectionTupleDelta, ...] = ()
        if shared_with_tenant:
            if target.resource_type != "linsight_skill":
                raise PermissionInvalidResourceError()
            shared = self.tenant_use_grant(target, catalog)
            creation_grants = (shared.grant,)
            creation_deltas = shared.deltas
        if actor.subject_type == "service_account" and mode.upper() == "CUSTOM":
            manager_model = next(
                (
                    item.snapshot
                    for item in catalog.models
                    if item.snapshot.model_key == "manager" and item.snapshot.active
                ),
                None,
            )
            if manager_model is None:
                raise PermissionPublishNotReadyError(msg="Manager permission model is unavailable")
            manager_grant = self._empty_grant(target=target, model=manager_model)
            provisional = self._sources.canonicalize_source(
                source_id=1,
                subject_type="service_account",
                subject_id=str(actor.subject_id),
                source_type="CREATOR_GRANT",
                source_ref=f"{target.resource_type}:{target.resource_id}",
                protected=False,
            )
            creator_source = replace(
                provisional,
                source_id=stable_assignee_id(
                    grant_key=manager_grant.grant_id,
                    source_fingerprint=provisional.source_fingerprint,
                ),
            )
            creator_mutation = self._sources.add_source(manager_grant, creator_source)
            creation_grants += (creator_mutation.grant,)
            creation_deltas += creator_mutation.deltas
        return await self._owner.project_created(
            OwnerProjectionContext(
                target=target,
                owner_grant=grant,
                source_id=source_id,
                owner_user_id=owner_user_id,
                system_owned=False,
                system_predicate=False,
                store_id=catalog.store_id,
                model_id=catalog.model_id,
                operator_id=actor.user_id,
                idempotency_key=idempotency_key
                or _idempotency_key(
                    "create",
                    target.tenant_id,
                    target.resource_type,
                    target.resource_id,
                    owner_user_id,
                ),
                permission_mode=mode.upper(),
                creation_grants=creation_grants,
                creation_deltas=creation_deltas,
            )
        )

    async def authorize_system_owned(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        action_codes: tuple[str, ...],
        idempotency_key: str | None = None,
    ):
        if target.resource_version != 0:
            raise PermissionInvalidResourceError()
        expected_mode = default_permission_mode(
            target.resource_type,
            has_parent=target.parent_type is not None,
        )
        if expected_mode != "CUSTOM":
            raise InvalidPermissionModeError()
        catalog = await self._runtime_catalog()
        shared = (
            self.tenant_use_grant(target, catalog) if target.resource_type in TENANT_SHARED_CAPABILITY_TYPES else None
        )
        return await self._owner.project_created(
            OwnerProjectionContext(
                target=target,
                creation_grants=(shared.grant,) if shared else (),
                creation_deltas=shared.deltas if shared else (),
                owner_grant=None,
                source_id=1,
                owner_user_id=None,
                system_owned=True,
                system_predicate=True,
                store_id=catalog.store_id,
                model_id=catalog.model_id,
                operator_id=actor.user_id,
                idempotency_key=idempotency_key
                or _idempotency_key(
                    "system-create",
                    target.tenant_id,
                    target.resource_type,
                    target.resource_id,
                ),
                system_action_codes=tuple(sorted(set(action_codes))),
                permission_mode="CUSTOM",
            )
        )

    async def resume_created(self, *, actor, target, owner_user_id):
        """Resume a business-verified pending tool/workflow from its frozen creation ledger."""
        from bisheng.permission.domain.repositories.creation_recovery_repository import CreationRecoveryRepository

        if (
            target.resource_type not in {"tool", "workflow"}
            or target.resource_version != 0
            or actor.subject_type != "user"
            or actor.user_id != owner_user_id
            or actor.data_scope != DATA_SCOPE_ALL
        ):
            raise PermissionInvalidResourceError()
        repository = CreationRecoveryRepository()
        key = _idempotency_key("create", target.tenant_id, target.resource_type, target.resource_id, owner_user_id)
        operation = await repository.aget_operation_by_idempotency(key)
        if operation is None:
            return await self.authorize_created(
                actor=actor, target=target, owner_user_id=owner_user_id, mode="CUSTOM", idempotency_key=key
            )
        plan = restore_projection_plan(operation, await repository.aget_operation_tuples(operation.id))
        catalog = await self._runtime_catalog()
        if (
            plan.tenant_id != target.tenant_id
            or plan.scope_type != "resource"
            or plan.scope_key != f"{target.resource_type}:{target.resource_id}"
            or plan.operation_type != "RESOURCE_CREATE"
            or plan.operator_id != actor.user_id
            or plan.expected_version != 0
            or plan.target_version != 1
            or (plan.store_id, plan.model_id) != (catalog.store_id, catalog.model_id)
            or any(delta.action != "WRITE" for delta in plan.deltas)
        ):
            raise PermissionInvalidResourceError()
        if str(operation.status) == "PREPARED" and not await repository.has_prepared_owner(target, int(operation.id)):
            # Crash between durable plan and owner SQL prepare: recreate the same deterministic
            # owner context. prepare() compares the complete checksum before any mirror write.
            return await self.authorize_created(
                actor=actor, target=target, owner_user_id=owner_user_id, mode="CUSTOM", idempotency_key=key
            )
        outcome = await self._resume_creation_operation(operation)
        await repository.finalize_creation(target, int(operation.id), owner_user_id)
        return outcome

    async def _resume_creation_operation(self, operation):
        if str(operation.status) == "FAILED_CLOSED":
            preview = await self._projection.inspect_failed_closed_recovery(int(operation.id))
            return await self._projection.recover_failed_closed_operation(
                int(operation.id), confirmation_checksum=preview.confirmation_checksum
            )
        return await self._projection.reconcile_operation(int(operation.id))

    async def resume_system_owned(self, *, actor, target, idempotency_key, apply=True):
        """Resume only this system bootstrap; never replay a later grant edit."""
        repository = self._projection._repository
        operation = await repository.aget_operation_by_idempotency(idempotency_key)
        if operation is None:
            raise PermissionPublishNotReadyError(msg="System creation ledger is missing")
        plan = restore_projection_plan(operation, await repository.aget_operation_tuples(operation.id))
        catalog = await self._runtime_catalog()
        mode = await self._state.mode_for_target(target)
        if (
            plan.tenant_id != target.tenant_id
            or plan.scope_key != f"{target.resource_type}:{target.resource_id}"
            or plan.scope_type != "resource"
            or plan.operation_type != "RESOURCE_CREATE"
            or (plan.expected_version, plan.target_version) != (0, 1)
            or plan.operator_id != actor.user_id
            or (plan.store_id, plan.model_id) != (catalog.store_id, catalog.model_id)
            or mode.operation_id != operation.id
            or mode.version not in {0, 1}
            or any(delta.action != "WRITE" for delta in plan.deltas)
        ):
            raise PermissionPublishNotReadyError(msg="System creation no longer owns this resource")
        if apply:
            return await self._resume_creation_operation(operation)

    async def rollback_created(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        owner_user_id: int,
    ) -> None:
        """Undo a fresh file/folder creation using its frozen projection ledger."""
        if target.resource_type not in {"folder", "knowledge_file", "app"} or target.resource_version != 0:
            raise PermissionInvalidResourceError()
        repository = CreationRollbackRepository()
        creation = await repository.aget_operation_by_idempotency(
            _idempotency_key("create", target.tenant_id, target.resource_type, target.resource_id, owner_user_id)
        )
        if creation is None:
            # Validation failed before any durable permission mutation was prepared.
            return
        original = restore_projection_plan(creation, await repository.aget_operation_tuples(creation.id))
        if (
            original.tenant_id != target.tenant_id
            or original.scope_key != f"{target.resource_type}:{target.resource_id}"
            or original.operation_type != "RESOURCE_CREATE"
            or original.expected_version != 0
            or original.target_version != 1
            or any(delta.action != "WRITE" for delta in original.deltas)
        ):
            raise PermissionInvalidResourceError()
        catalog = await self._runtime_catalog()
        if (original.store_id, original.model_id) != (catalog.store_id, catalog.model_id):
            raise PermissionPublishNotReadyError(msg="Creation rollback catalog changed")
        # Resolve an uncertain create before issuing its inverse. Fail-closed
        # operations remain fenced and retain the business row for recovery.
        await self._projection.execute(original)
        plan = replace(
            original,
            idempotency_key=_idempotency_key("rollback-create", creation.id),
            operation_type="RESOURCE_CREATE_ROLLBACK",
            expected_version=1,
            target_version=2,
            deltas=tuple(
                replace(delta, phase="COMMIT", sequence=index, action="DELETE")
                for index, delta in enumerate(original.deltas)
            ),
        )
        operation = await self._projection.prepare(plan)
        if str(operation.status) == ProjectionOperationStatus.PREPARED.value:
            try:
                current_target = target.model_copy(update={"resource_version": 1})
                mode = await self._state.mode_for_target(current_target)
                if (
                    mode.version != 1
                    or mode.parent_type != target.parent_type
                    or mode.parent_id != target.parent_id
                    or (mode.operation_id, mode.projection_state)
                    not in {(creation.id, "CURRENT"), (operation.id, "PROJECTING")}
                ):
                    raise PermissionVersionConflictError(msg="Resource changed after creation")
                await self._state.mark_projecting(
                    target=current_target,
                    expected_catalog_release_id=catalog.release_id,
                    operation_id=int(operation.id),
                )
            except Exception as exc:
                await self._projection.abandon_prepared(plan, exc)
                raise
        outcome = await self._projection.execute(plan)
        await repository.purge(target, outcome.operation_id)

    async def project_delete(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        idempotency_key: str | None = None,
    ) -> ProjectionOutcome:
        catalog = await self._runtime_catalog()
        plan = build_delete_plan(
            target,
            store_id=catalog.store_id,
            model_id=catalog.model_id,
            operator_id=actor.user_id,
            idempotency_key=idempotency_key
            or _idempotency_key(
                "delete",
                target.tenant_id,
                target.resource_type,
                target.resource_id,
                target.resource_version,
            ),
        )
        operation = await self._projection.prepare(plan)
        if str(operation.status) == ProjectionOperationStatus.PREPARED.value:
            try:
                mode = await self._state.mode_for_target(target)
                if (
                    mode.version != target.resource_version
                    or mode.parent_type != target.parent_type
                    or mode.parent_id != target.parent_id
                    or not (
                        mode.projection_state == "CURRENT"
                        or (mode.projection_state == "PROJECTING" and mode.operation_id == int(operation.id))
                    )
                ):
                    raise PermissionPublishNotReadyError(msg="Delete target does not match its projection reservation")
                await self._state.mark_projecting(
                    target=target,
                    expected_catalog_release_id=catalog.release_id,
                    operation_id=int(operation.id),
                )
            except Exception as exc:
                await self._projection.abandon_prepared(plan, exc)
                raise
        return await self._projection.execute(plan)

    async def cleanup_deleted(self, *, actor, target, idempotency_key=None):
        """Business owners call only after their deletion transaction commits."""
        from bisheng.permission.application.deleted_resource_cleanup import DeletedResourceCleanup

        return await DeletedResourceCleanup(self).run(
            actor=actor,
            target=target,
            delete_idempotency_key=idempotency_key
            or _idempotency_key(
                "delete", target.tenant_id, target.resource_type, target.resource_id, target.resource_version
            ),
        )

    async def project_parent_change(
        self,
        *,
        actor: PermissionActor,
        old_target: VerifiedPermissionTarget,
        target: VerifiedPermissionTarget,
        mode: str,
        idempotency_key: str | None = None,
    ) -> ProjectionOutcome:
        if (
            old_target.tenant_id != target.tenant_id
            or old_target.resource_type != target.resource_type
            or old_target.resource_id != target.resource_id
            or old_target.resource_version != target.resource_version
            or old_target.parent_type is None
            or old_target.parent_id is None
            or target.parent_type is None
            or target.parent_id is None
            or (
                old_target.parent_type,
                old_target.parent_id,
            )
            == (target.parent_type, target.parent_id)
        ):
            raise PermissionInvalidResourceError()
        catalog = await self._runtime_catalog()
        await self._require_current_target(old_target)
        plan = build_move_plan(
            target,
            old_parent=(
                old_target.parent_type,
                old_target.parent_id,
            ),
            new_parent=(target.parent_type, target.parent_id),
            mode=mode,
            store_id=catalog.store_id,
            model_id=catalog.model_id,
            operator_id=actor.user_id,
            idempotency_key=idempotency_key
            or _idempotency_key(
                "move",
                target.tenant_id,
                target.resource_type,
                target.resource_id,
                target.resource_version,
                target.parent_type,
                target.parent_id,
            ),
        )
        operation = await self._projection.prepare(plan)
        if str(operation.status) == ProjectionOperationStatus.PREPARED.value:
            try:
                await self._state.mark_projecting(
                    target=old_target,
                    parent_type=target.parent_type,
                    parent_id=target.parent_id,
                    expected_catalog_release_id=catalog.release_id,
                    operation_id=int(operation.id),
                )
            except Exception as exc:
                await self._projection.abandon_prepared(plan, exc)
                raise
        return await self._projection.execute(plan)

    async def project_copy(
        self,
        *,
        actor: PermissionActor,
        source: VerifiedPermissionTarget,
        target: VerifiedPermissionTarget,
        owner_user_id: int,
        mode: str,
    ):
        if (
            source.tenant_id != target.tenant_id
            or source.resource_type != target.resource_type
            or source.resource_id == target.resource_id
            or target.resource_version != 0
            or owner_user_id <= 0
        ):
            raise PermissionInvalidResourceError()
        source_mode = await self._require_current_target(source)
        copy_mode, copy_local = copy_permission_mode(mode)
        if source_mode.mode.upper() != copy_mode:
            raise PermissionVersionConflictError(msg="Source permission mode changed before copy")
        catalog = await self._runtime_catalog()
        models = self._models_for_target(catalog, target.resource_type)
        copy_grants: tuple[GrantSnapshot, ...] = ()
        copy_deltas = ()
        owner_model = require_owner_model(catalog)
        if copy_local:
            copy_grants, copy_deltas = await self._copy_custom_grants(
                source=source,
                target=target,
                models=models,
            )
            owner_grant = next(
                (grant for grant in copy_grants if grant.model.model_key == "owner"),
                None,
            )
            if owner_grant is None:
                owner_grant = self._empty_grant(
                    target=target,
                    model=owner_model,
                )
                copy_grants = (*copy_grants, owner_grant)
            provisional = self._sources.canonicalize_source(
                source_id=1,
                subject_type="user",
                subject_id=str(owner_user_id),
                source_type="CREATOR",
                source_ref=(f"{target.resource_type}:{target.resource_id}"),
                protected=True,
            )
            source_id = stable_assignee_id(
                grant_key=owner_grant.grant_id,
                source_fingerprint=provisional.source_fingerprint,
            )
        else:
            owner_grant, source_id = await self._state.owner_grant(
                target=target,
                owner_user_id=owner_user_id,
                source_service=self._sources,
                owner_model=owner_model,
            )
        return await self._owner.project_created(
            OwnerProjectionContext(
                target=target,
                owner_grant=owner_grant,
                source_id=source_id,
                owner_user_id=owner_user_id,
                system_owned=False,
                system_predicate=False,
                store_id=catalog.store_id,
                model_id=catalog.model_id,
                operator_id=actor.user_id,
                idempotency_key=_idempotency_key(
                    "copy",
                    source.tenant_id,
                    source.resource_type,
                    source.resource_id,
                    target.resource_id,
                ),
                permission_mode=copy_mode,
                operation_type="RESOURCE_COPY",
                copy_grants=copy_grants,
                copy_deltas=copy_deltas,
            )
        )

    async def _copy_custom_grants(
        self,
        *,
        source: VerifiedPermissionTarget,
        target: VerifiedPermissionTarget,
        models: tuple[GrantModelSnapshot, ...],
    ) -> tuple[
        tuple[GrantSnapshot, ...],
        tuple[ProjectionTupleDelta, ...],
    ]:
        source_grants = await self._state.load_grants(
            target=source,
            models=models,
        )
        copied: list[GrantSnapshot] = []
        deltas: list[ProjectionTupleDelta] = []
        for source_grant in source_grants:
            target_grant = self._empty_grant(
                target=target,
                model=source_grant.model,
            )
            for source_row in source_grant.sources:
                if not source_row.active or source_row.protected:
                    continue
                provisional = self._sources.canonicalize_source(
                    source_id=1,
                    subject_type=source_row.subject_type,
                    subject_id=source_row.subject_id,
                    userset_relation=source_row.userset_relation,
                    include_children=source_row.include_children,
                    source_type=source_row.source_type,
                    source_ref=source_row.source_ref,
                    protected=False,
                )
                copied_source = self._sources.canonicalize_source(
                    source_id=stable_assignee_id(
                        grant_key=target_grant.grant_id,
                        source_fingerprint=(provisional.source_fingerprint),
                    ),
                    subject_type=source_row.subject_type,
                    subject_id=source_row.subject_id,
                    userset_relation=source_row.userset_relation,
                    include_children=source_row.include_children,
                    source_type=source_row.source_type,
                    source_ref=source_row.source_ref,
                    protected=False,
                )
                mutation = self._sources.add_source(
                    target_grant,
                    copied_source,
                )
                target_grant = mutation.grant
                deltas.extend(mutation.deltas)
            if target_grant.active:
                copied.append(target_grant)
        return tuple(copied), tuple(deltas)

    @staticmethod
    def _empty_grant(
        *,
        target: VerifiedPermissionTarget,
        model: GrantModelSnapshot,
    ) -> GrantSnapshot:
        return GrantSnapshot(
            grant_id=stable_grant_key(
                tenant_id=target.tenant_id,
                resource_type=target.resource_type,
                resource_id=target.resource_id,
                model_key=model.model_key,
            ),
            tenant_id=target.tenant_id,
            resource_type=target.resource_type,
            resource_id=target.resource_id,
            model=model,
            active=False,
            sources=(),
            version=0,
        )

    async def build_grant_context(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
    ) -> GrantMutationContext:
        catalog = await self._runtime_catalog()
        mode = await self._require_current_target(target)
        models = self._models_for_target(catalog, target.resource_type)
        grants = await self._state.load_grants(
            target=target,
            models=models,
        )
        visible_sources = await self._state.load_visible_sources(target=target)
        system_authorized = self._system_authorized(actor, target)
        capabilities = () if system_authorized else await self._grant_capabilities(actor, target)
        return GrantMutationContext(
            target=target,
            current_catalog_release_id=catalog.release_id,
            store_id=catalog.store_id,
            model_id=catalog.model_id,
            operator_id=actor.user_id,
            mode=mode.mode,
            system_authorized=system_authorized,
            capabilities=capabilities,
            models=models,
            grants=grants,
            existing_visible_sources=visible_sources,
        )

    async def grantable_models(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
    ) -> tuple[GrantModelSnapshot, ...]:
        return self._grants.grantable_models(await self.build_grant_context(actor=actor, target=target))

    async def manageable_model_keys(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
    ) -> frozenset[str]:
        """Read existing-binding eligibility without loading the complete roster."""

        await self._require_manage_permission(actor, target)
        await self._require_current_target(target)
        catalog = await self._runtime_catalog()
        return await self._manageable_model_keys(actor, target, catalog)

    async def _manageable_model_keys(
        self,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        catalog: RuntimeCatalogSnapshot,
    ) -> frozenset[str]:
        system_authorized = self._system_authorized(actor, target)
        capabilities = () if system_authorized else await self._grant_capabilities(actor, target)
        models = self._grants.manageable_models_for_capabilities(
            models=self._models_for_target(catalog, target.resource_type),
            capabilities=capabilities,
            system_authorized=system_authorized,
        )
        return frozenset(model.model_key for model in models)

    async def mutate_grants(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        changes: tuple[CanonicalGrantChange, ...],
        expected_resource_version: int,
        expected_catalog_release_id: int,
        idempotency_key: str,
    ):
        context = await self.build_grant_context(
            actor=actor,
            target=target,
        )
        return await self._grants.mutate(
            context,
            changes=changes,
            expected_resource_version=expected_resource_version,
            expected_catalog_release_id=expected_catalog_release_id,
            idempotency_key=idempotency_key,
        )

    async def migrate_capability_default(self, *, actor, target, remove_public_markers: bool):
        """Replace legacy public access with an ordinary tenant grant atomically."""
        if target.resource_type not in {"tool", "linsight_skill"} or not actor.super_admin:
            raise PermissionInvalidResourceError()
        context = await self.build_grant_context(actor=actor, target=target)
        shared = self.tenant_use_grant(target, await self.current_catalog())
        deltas = tuple(
            ProjectionTupleDelta(
                phase="STAGE",
                sequence=index,
                action="DELETE",
                user="user:*",
                relation=relation,
                object=f"{target.resource_type}:{target.resource_id}",
            )
            for index, relation in enumerate(("visible", "system_use_marker") if remove_public_markers else ())
        )
        return await self._grants.mutate(
            context,
            changes=(
                CanonicalGrantChange(
                    operation="ADD", model_key=shared.grant.model.model_key, source=shared.grant.sources[0]
                ),
            ),
            expected_resource_version=target.resource_version,
            expected_catalog_release_id=context.current_catalog_release_id,
            idempotency_key=f"capability-default-v1:{target.tenant_id}:{target.resource_type}:{target.resource_id}",
            migration_deltas=deltas,
        )

    async def remove_absent_resource_sources(
        self,
        *,
        actor: PermissionActor,
        tenant_id: int,
        resource_type: str,
        resource_id: str,
        assignees: tuple[tuple[int, int], ...],
        idempotency_key: str,
    ):
        """Remove grant sources left on a resource that no longer exists.

        Resource deletion only closes the ``permission_enabled`` gate; the grant
        roster stays. The caller must confirm through the business port that the
        resource is gone. The removal then uses the ordinary Grant mutation, so
        the SQL roster and the OpenFGA tuples change in one projection operation.
        ``assignees`` holds (assignee id, expected assignee version) pairs.
        """

        target = await self._state.absent_resource_target(
            tenant_id=tenant_id,
            resource_type=resource_type,
            resource_id=resource_id,
        )
        catalog = await self._runtime_catalog()
        return await self.mutate_grants(
            actor=actor,
            target=target,
            changes=tuple(
                CanonicalGrantChange(
                    operation="REMOVE",
                    assignee_id=assignee_id,
                    expected_assignee_version=version,
                )
                for assignee_id, version in assignees
            ),
            expected_resource_version=target.resource_version,
            expected_catalog_release_id=catalog.release_id,
            idempotency_key=idempotency_key,
        )

    async def sync_business_source_model(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        source,
        model_key: str | None,
        idempotency_key: str,
    ):
        """Project one verified business-owned membership source.

        The calling business adapter owns membership lookup and source
        canonicalization. This method only reconciles permission state and uses a
        system-authorized Grant mutation so a membership event is not constrained
        by the member/operator's own grant level.
        """

        if (
            source.protected
            or not source.active
            or source.source_type
            not in {
                "CHANNEL_MEMBERSHIP",
                "SPACE_MEMBERSHIP",
                "DEPARTMENT",
            }
        ):
            raise PermissionInvalidResourceError()
        context = replace(
            await self.build_grant_context(actor=actor, target=target),
            system_authorized=True,
            capabilities=(),
        )
        matches = tuple(
            (grant.model.model_key, row)
            for grant in context.grants
            for row in grant.sources
            if row.active and row.source_fingerprint == source.source_fingerprint
        )
        for _, existing in matches:
            if (
                existing.source_type != source.source_type
                or existing.source_ref != source.source_ref
                or existing.projected_subject != source.projected_subject
                or existing.userset_relation != source.userset_relation
                or existing.include_children != source.include_children
            ):
                raise PermissionVersionConflictError(msg="Business permission source fingerprint collision")

        changes: list[CanonicalGrantChange] = []
        if model_key is None:
            changes.extend(
                CanonicalGrantChange(
                    operation="REMOVE",
                    assignee_id=existing.source_id,
                    expected_assignee_version=existing.version,
                )
                for _, existing in matches
            )
        else:
            target_grant = next(
                (grant for grant in context.grants if grant.model.model_key == model_key),
                None,
            )
            if target_grant is None:
                raise PermissionInvalidResourceError()
            same_model = tuple(row for existing_model, row in matches if existing_model == model_key)
            other_models = tuple(row for existing_model, row in matches if existing_model != model_key)
            if same_model:
                changes.extend(
                    CanonicalGrantChange(
                        operation="REMOVE",
                        assignee_id=existing.source_id,
                        expected_assignee_version=existing.version,
                    )
                    for existing in other_models
                )
            elif other_models:
                moving, *duplicates = other_models
                changes.append(
                    CanonicalGrantChange(
                        operation="MOVE",
                        assignee_id=moving.source_id,
                        expected_assignee_version=moving.version,
                        target_model_key=model_key,
                    )
                )
                changes.extend(
                    CanonicalGrantChange(
                        operation="REMOVE",
                        assignee_id=existing.source_id,
                        expected_assignee_version=existing.version,
                    )
                    for existing in duplicates
                )
            else:
                stable_source = replace(
                    source,
                    source_id=stable_assignee_id(
                        grant_key=target_grant.grant_id,
                        source_fingerprint=source.source_fingerprint,
                    ),
                )
                stable_source = await self._state.resolve_business_source_version(
                    target=target,
                    source=stable_source,
                )
                changes.append(
                    CanonicalGrantChange(
                        operation="ADD",
                        model_key=model_key,
                        source=stable_source,
                    )
                )
        if not changes:
            return None
        return await self._grants.mutate(
            context,
            changes=tuple(changes),
            expected_resource_version=target.resource_version,
            expected_catalog_release_id=(context.current_catalog_release_id),
            idempotency_key=idempotency_key,
        )

    async def personal_space_exit_status(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        actor_projected_subjects: frozenset[str],
    ) -> PersonalSpaceExitStatus:
        """Evaluate self-exit using the same fresh canonical policy as execution."""

        require_personal_space_actor(actor, target)
        context = await self.build_grant_context(actor=actor, target=target)
        return plan_personal_space_exit(
            actor=actor,
            context=context,
            actor_projected_subjects=actor_projected_subjects,
        ).status

    async def exit_personal_space(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        actor_projected_subjects: frozenset[str],
        idempotency_key: str,
    ):
        """Remove only this user's local personal sources in one fenced mutation."""

        require_personal_space_actor(actor, target)
        context = await self.build_grant_context(actor=actor, target=target)
        plan = plan_personal_space_exit(
            actor=actor,
            context=context,
            actor_projected_subjects=actor_projected_subjects,
        )
        if plan.execution_forbidden:
            raise PermissionDeniedError()
        if not plan.changes:
            return None
        # The policy above is the authority for self-removal. Administrator
        # capability is not needed and cannot widen this frozen source list.
        return await self._grants.mutate(
            replace(context, system_authorized=True, capabilities=()),
            changes=plan.changes,
            expected_resource_version=target.resource_version,
            expected_catalog_release_id=context.current_catalog_release_id,
            idempotency_key=idempotency_key,
        )

    async def remove_ordinary_sources(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        idempotency_key: str,
    ):
        """Remove one bounded batch of non-protected local sources.

        Callers must keep resolving the current permission version and invoke
        this method until it returns ``None``.  A single Grant mutation is
        intentionally capped at 50 change items by the public contract.
        """

        context = replace(
            await self.build_grant_context(actor=actor, target=target),
            system_authorized=True,
            capabilities=(),
        )
        changes = tuple(
            CanonicalGrantChange(
                operation="REMOVE",
                assignee_id=source.source_id,
                expected_assignee_version=source.version,
            )
            for grant in context.grants
            for source in grant.sources
            if source.active and not source.protected
        )[:50]
        if not changes:
            return None
        return await self._grants.mutate(
            context,
            changes=changes,
            expected_resource_version=target.resource_version,
            expected_catalog_release_id=(context.current_catalog_release_id),
            idempotency_key=idempotency_key,
        )

    async def sync_public_reader(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        enabled: bool,
        idempotency_key: str,
    ):
        """Durably mirror one business-verified public-read predicate."""

        if target.resource_type != "knowledge_space":
            raise PermissionInvalidResourceError()
        catalog = await self._runtime_catalog()
        await self._require_current_target(target)
        tuple_key = {
            "user": "user:*",
            "relation": "public_reader",
            "object": f"{target.resource_type}:{target.resource_id}",
        }
        rows = await self._client.read_tuples(
            **tuple_key,
            consistency=HIGHER_CONSISTENCY,
        )
        present = any(
            row.get("user") == tuple_key["user"]
            and row.get("relation") == tuple_key["relation"]
            and row.get("object") == tuple_key["object"]
            for row in rows
        )
        if present is enabled:
            return None
        plan = ProjectionPlan(
            tenant_id=target.tenant_id,
            idempotency_key=idempotency_key,
            operation_type="RESOURCE_PUBLIC_READER_SYNC",
            scope_type="resource",
            scope_key=f"{target.resource_type}:{target.resource_id}",
            expected_version=target.resource_version,
            target_version=target.resource_version + 1,
            store_id=catalog.store_id,
            model_id=catalog.model_id,
            operator_id=actor.user_id,
            change_item_count=1,
            deltas=(
                ProjectionTupleDelta(
                    phase="COMMIT",
                    sequence=0,
                    action="WRITE" if enabled else "DELETE",
                    **tuple_key,
                ),
            ),
        )
        operation = await self._projection.prepare(plan)
        if str(operation.status) == ProjectionOperationStatus.PREPARED.value:
            try:
                await self._state.mark_projecting(
                    target=target,
                    expected_catalog_release_id=catalog.release_id,
                    operation_id=int(operation.id),
                )
            except Exception as exc:
                await self._projection.abandon_prepared(plan, exc)
                raise
        return await self._projection.execute(plan)

    async def create_mode_draft(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        target_mode: str,
    ) -> PermissionModeDraft:
        context = await self._mode_context(actor=actor, target=target)
        await self._require_manage_permission(actor, target)
        return await self._modes.create_draft(
            context,
            target_mode=target_mode,
        )

    async def apply_mode_draft(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        draft_id: str,
        request: Any,
    ):
        context = await self._mode_context(actor=actor, target=target)
        await self._require_manage_permission(actor, target)
        draft = await self._state.get_mode_draft(draft_id)
        if draft is None:
            raise PermissionPublishNotReadyError(msg="Permission mode draft is missing or expired")
        return await self._modes.apply(
            context,
            draft,
            expected_resource_version=request.expected_resource_version,
            expected_catalog_release_id=(request.expected_catalog_release_id),
            confirmed=request.confirmed,
            idempotency_key=request.idempotency_key,
        )

    async def explain_permissions(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        actor_projected_subjects: frozenset[str],
        include_roster: bool = True,
    ) -> PermissionExplanation:
        catalog = await self._runtime_catalog()
        mode = await self._require_current_target(target)
        models = self._models_for_target(catalog, target.resource_type)
        local = await self._state.load_grants(
            target=target,
            models=models,
        )
        inherited = await self._state.inherited_grant_set(
            target=target,
            models=models,
        )
        can_manage = include_roster and self._system_authorized(actor, target)
        if include_roster and not can_manage:
            can_manage = await self.check_action(
                actor,
                target,
                "manage_permission",
            )
        return await self._explain.explain(
            PermissionExplainContext(
                tenant_id=target.tenant_id,
                resource_type=target.resource_type,
                resource_id=target.resource_id,
                resource_version=target.resource_version,
                mode=mode.mode,
                parent_type=target.parent_type,
                parent_id=target.parent_id,
                local_grants=local,
                inherited=inherited,
                actor_projected_subjects=actor_projected_subjects,
                can_manage_roster=can_manage,
            )
        )

    async def list_permission_sources_page(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        after_id: int,
        limit: int,
    ):
        """Return one SQL-cursor roster page without materializing the roster."""

        await self._require_manage_permission(actor, target)
        catalog = await self._runtime_catalog()
        mode = await self._require_current_target(target)
        rows, has_more = await self._state.load_source_page(
            target=target,
            mode=mode.mode,
            models=self._models_for_target(catalog, target.resource_type),
            after_id=after_id,
            limit=limit,
        )
        if not any(row.editable for row in rows):
            return rows, has_more
        manageable = await self._manageable_model_keys(actor, target, catalog)
        return tuple(replace(row, editable=row.editable and row.model_key in manageable) for row in rows), has_more

    async def read_effective_action_sources(self, *, target, action):
        """Trusted business read after its own qualification; not an HTTP roster.

        The owning business service must verify the target and reader first.
        This does not change the manage_permission gate on ordinary rosters.
        """
        action = validate_permission_action(action)
        catalog = await self._runtime_catalog()
        models = self._models_for_target(catalog, target.resource_type)
        before = await self._state.source_read_stamp(target=target, models=models)
        mode = await self._require_current_target(target)
        eligible = tuple(
            model
            for model in models
            if action in model.action_codes
            or (
                action == "visible"
                and (
                    model.action_codes
                    or is_visibility_only_model(model, target.resource_type)
                    or requires_existing_visibility_evidence(model)
                )
            )
        )
        rows, after_id = [], 0
        while eligible:
            page, more = await self._state.load_source_page(
                target=target, mode=mode.mode, models=eligible, after_id=after_id, limit=500
            )
            rows.extend(page)
            if len(rows) > 5000:
                raise PermissionEnumerationIncompleteError(reason="summary_limit")
            if not more:
                break
            next_id = max((row.source_id for row in page), default=after_id)
            if next_id <= after_id or len(rows) >= 5000:
                raise PermissionEnumerationIncompleteError(reason="source_pagination_incomplete")
            after_id = next_id
        after = await self._state.source_read_stamp(target=target, models=models)
        latest = await self._runtime_catalog()
        await self._require_current_target(target)
        if before != after or (catalog.release_id, catalog.version, catalog.checksum) != (
            latest.release_id,
            latest.version,
            latest.checksum,
        ):
            raise PermissionPublishNotReadyError(reason="summary_scope_changed")
        return tuple(rows)

    async def list_effective_direct_user_ids_by_model(
        self,
        *,
        target: VerifiedPermissionTarget,
        model_keys: tuple[str, ...],
    ) -> dict[str, tuple[str, ...]]:
        """Resolve effective direct-user assignees for trusted server-side routing.

        The caller must first obtain ``target`` from the owning business adapter.
        This intentionally reads the SQL Grant roster instead of legacy direct
        OpenFGA relations, and never expands departments or user groups into users.
        """

        normalized_keys = tuple(dict.fromkeys(key.strip() for key in model_keys if key.strip()))
        if not normalized_keys:
            return {}

        catalog = await self._runtime_catalog()
        mode = await self._require_current_target(target)
        requested = set(normalized_keys)
        models = tuple(
            model for model in self._models_for_target(catalog, target.resource_type) if model.model_key in requested
        )
        result: dict[str, list[str]] = {key: [] for key in normalized_keys}
        seen: dict[str, set[str]] = {key: set() for key in normalized_keys}
        if not models:
            return dict.fromkeys(normalized_keys, ())

        after_id = 0
        while True:
            rows, has_more = await self._state.load_source_page(
                target=target,
                mode=mode.mode,
                models=models,
                after_id=after_id,
                limit=500,
            )
            for row in rows:
                if (
                    row.model_key in requested
                    and row.subject_type == "user"
                    and row.userset_relation is None
                    and row.subject_id not in seen[row.model_key]
                ):
                    seen[row.model_key].add(row.subject_id)
                    result[row.model_key].append(row.subject_id)
            if not has_more:
                break
            if not rows:
                raise PermissionPublishNotReadyError(msg="Permission source pagination did not advance")
            next_after_id = max(row.source_id for row in rows)
            if next_after_id <= after_id:
                raise PermissionPublishNotReadyError(msg="Permission source pagination did not advance")
            after_id = next_after_id

        return {key: tuple(result[key]) for key in normalized_keys}

    async def _mode_context(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
    ) -> ModeContext:
        catalog = await self._runtime_catalog()
        mode = await self._require_current_target(target)
        models = self._models_for_target(catalog, target.resource_type)
        local = await self._state.load_grants(
            target=target,
            models=models,
        )
        inherited = await self._state.inherited_grants(
            target=target,
            models=models,
        )
        visible_sources = await self._state.load_visible_sources(target=target)
        return ModeContext(
            target=target,
            mode=mode.mode,
            current_catalog_release_id=catalog.release_id,
            store_id=catalog.store_id,
            model_id=catalog.model_id,
            operator_id=actor.user_id,
            local_grants=local,
            inherited_grants=inherited,
            existing_visible_sources=visible_sources,
        )

    @contextual_operation
    async def _grant_capabilities(
        self,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
    ) -> tuple[GrantCapability, ...]:
        if not await self._decision.check_action(
            actor,
            target,
            "manage_permission",
        ):
            return ()
        consistency = await self._consistency(target)
        checks = [
            {
                "user": actor.fga_subject,
                "relation": f"can_grant_level_{level}",
                "object": f"{target.resource_type}:{target.resource_id}",
            }
            for level in range(1, 5)
        ]
        try:
            allowed = await self._client.batch_check(
                checks,
                consistency=consistency,
            )
        except Exception as exc:
            from bisheng.common.errcode.permission import (
                PermissionFGAUnavailableError,
            )

            raise PermissionFGAUnavailableError(exception=exc) from exc
        return tuple(
            GrantCapability(
                model=GrantModelSnapshot(
                    model_key=f"effective-grant-level-{level}",
                    active=True,
                    action_codes=("manage_permission",),
                    derived_level=level,
                    allow_same_level=True,
                ),
                source_key=f"openfga:can_grant_level_{level}",
            )
            for level, is_allowed in enumerate(allowed, start=1)
            if is_allowed
        )

    async def _require_manage_permission(
        self,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
    ) -> None:
        if self._system_authorized(actor, target):
            return
        if not await self.check_action(
            actor,
            target,
            "manage_permission",
        ):
            from bisheng.common.errcode.permission import (
                PermissionDeniedError,
            )

            raise PermissionDeniedError()

    async def _runtime_catalog(self) -> RuntimeCatalogSnapshot:
        catalog = await self._state.current_catalog()
        if catalog.store_id != self._client.store_id or catalog.model_id != self._client.model_id:
            raise AuthorizationModelMismatchError(msg="CURRENT Catalog does not match the process OpenFGA pin")
        return catalog

    async def _require_current_target(
        self,
        target: VerifiedPermissionTarget,
    ):
        mode = await self._state.mode_for_target(target)
        if (
            mode.version != target.resource_version
            or mode.parent_type != target.parent_type
            or mode.parent_id != target.parent_id
            or mode.projection_state != "CURRENT"
        ):
            raise PermissionPublishNotReadyError(msg="Verified target does not match permission mirror")
        return mode

    async def _consistency(
        self,
        target: VerifiedPermissionTarget,
    ) -> str | None:
        try:
            return await self._marker.consistency_for(
                tenant_id=target.tenant_id,
                resource_type=target.resource_type,
                resource_id=target.resource_id,
            )
        except Exception:
            logger.exception(
                "Failed to read the F048 recent-change marker; using higher consistency",
            )
            return HIGHER_CONSISTENCY

    @staticmethod
    def _system_authorized(
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
    ) -> bool:
        return actor.super_admin or (
            target.tenant_id == actor.current_tenant_id and target.tenant_id in actor.tenant_admin_tenant_ids
        )


async def build_f048_permission_runtime(
    client: FGAClient,
    *,
    external_scopes: dict[str, ExternalProjectionScopePort] | None = None,
) -> F048RuntimeComponents:
    """Compose SQL/Redis/OpenFGA adapters once for the current process."""

    sql_projection = await build_sql_projection_runtime(
        client,
        external_scopes=external_scopes,
    )
    projection = ProjectionService(
        repository=sql_projection.repository,
        marker=sql_projection.marker,
        scope_guard=sql_projection.scope_guard,
        fga=sql_projection.fga,
        finalizer=sql_projection.finalizer,
    )
    state = SqlPermissionControlState()
    decision = F048PermissionService(
        catalog=SqlCatalogDecisionState(
            expected_store_id=client.store_id,
            expected_model_id=client.model_id,
        ),
        scope_fence=SqlPermissionScopeFence(),
        marker=sql_projection.marker,
        fga=client,
        list_policy=DenyListObjectsPolicy(),
    )
    sources = GrantSourceService()
    owner = F048OwnerProjectionService(
        source_service=sources,
        projection=projection,
        state=SqlOwnerProjectionState(state),
    )
    grants = GrantService(
        source_service=sources,
        projection=projection,
        state=SqlGrantMutationState(state),
    )
    modes = ModeService(
        source_service=sources,
        projection=projection,
        state=SqlModeState(state),
    )
    facade = F048PermissionRuntime(
        client=client,
        state=state,
        marker=sql_projection.marker,
        decision=decision,
        projection=projection,
        sources=sources,
        owner=owner,
        grants=grants,
        modes=modes,
        explain=PermissionExplainService(),
    )
    await facade._runtime_catalog()
    return F048RuntimeComponents(
        facade=facade,
        state=state,
        projection=projection,
        marker=sql_projection.marker,
        relations=PermissionRelationApplication(client),
    )
