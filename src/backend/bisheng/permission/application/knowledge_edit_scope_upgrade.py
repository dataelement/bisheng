"""Publish one fixed action scope increment without changing Grants or the OpenFGA schema."""

from dataclasses import asdict, replace
from datetime import timedelta
from hashlib import sha256

from loguru import logger

from bisheng.common.errcode.permission import (
    PermissionImpactExpiredError,
    PermissionPublishNotReadyError,
    PermissionVersionConflictError,
)
from bisheng.permission.application.catalog_api import ZERO_CHECKSUM, SqlCatalogImpact, SqlCatalogState, _utc_now_naive
from bisheng.permission.application.control_state import SqlPermissionControlState
from bisheng.permission.domain.repositories.catalog_impact_repository import CatalogImpactRepository
from bisheng.permission.domain.services.catalog_policy import calculate_action_impact, derive_action_release
from bisheng.permission.domain.services.catalog_service import CatalogDraftBuildInput, CatalogService, _checksum
from bisheng.permission.domain.services.model_policy import (
    CustomModelSelection,
    calculate_model_impact,
    derive_permission_models,
)

UPGRADE_KEY = "file-folder-edit-v1:"
EDIT_TYPES = frozenset({"folder", "knowledge_file"})


def publication_key(key: str, *, prefix: str = UPGRADE_KEY) -> str:
    if not isinstance(key, str) or not key.strip() or len(key) > 128:
        raise ValueError("A non-empty idempotency key of at most 128 characters is required")
    return prefix + _checksum(key)[:32]


def _selection(snapshot):
    customs = tuple(
        CustomModelSelection(
            model_key=model.model_key,
            name=model.name,
            action_codes=model.selected_action_codes,
            active=model.active,
            allow_same_level=model.allow_same_level,
            config_scope=model.config_scope,
            visibility_only_resource_types=model.visibility_only_resource_types,
            visibility_level=model.visibility_level,
            retired_use_level_floor=model.retired_use_level_floor,
        )
        for model in snapshot.model_release.models
        if model.kind == "CUSTOM"
    )
    standard_policy = {
        model.model_key: model.allow_same_level for model in snapshot.model_release.models if model.kind == "STANDARD"
    }
    standard_actions = {
        model.model_key: model.selected_action_codes
        for model in snapshot.model_release.models
        if model.kind == "STANDARD"
    }
    return customs, standard_policy, standard_actions


def _target(snapshot, code: str, scopes: frozenset[str]):
    if snapshot.action_release is None or snapshot.model_release is None:
        raise PermissionPublishNotReadyError(msg="Complete Catalog payload is required")
    actions = derive_action_release(
        replace(action, resource_types=action.resource_types | scopes) if action.code == code else action
        for action in snapshot.action_release.actions
    )
    customs, standard_policy, standard_actions = _selection(snapshot)
    models = derive_permission_models(
        actions,
        custom_models=customs,
        standard_allow_same_level=standard_policy,
        standard_action_codes=standard_actions or None,
    )
    if models.blockers:
        raise PermissionPublishNotReadyError(msg="Catalog models are blocked: " + ", ".join(models.blockers))
    return actions, models, customs, standard_policy, standard_actions


async def _scope_impact(impact, before, actions, models):
    action_impact = calculate_action_impact(
        before.action_release,
        actions,
        custom_model_actions={
            model.model_key: frozenset(model.selected_action_codes)
            for model in before.model_release.models
            if model.kind == "CUSTOM"
        },
    )
    return await impact.analyze_draft(
        action_impact=action_impact,
        model_impact=calculate_model_impact(before.model_release, models, grant_references={}),
        before_actions=before.action_release,
        after_actions=actions,
        before_models=before.model_release,
        after_models=models,
    )


class _HostedAppShareImpact(SqlCatalogImpact):
    def __init__(self, *, session_factory, confirmed=None):
        super().__init__(session_factory=session_factory)
        self.confirmed = confirmed

    async def analyze_draft(self, *, model_impact, **kwargs):
        impact = await super().analyze_draft(model_impact=model_impact, **kwargs)
        if model_impact.changed_model_keys:
            # A share-only standard loses its visibility-only app fallback. Bind its
            # Grant references like describe(), but without loading all Grants into memory.
            digest = sha256(impact.checksum.encode())
            repository = CatalogImpactRepository(session_factory=self._session_factory)
            async for page in repository.agrant_pages(model_impact.changed_model_keys):
                for row in page:
                    digest.update(
                        repr((row.tenant_id, row.resource_type, row.resource_id, row.model_key, row.id)).encode()
                        + b"\n"
                    )
            impact = replace(impact, checksum=digest.hexdigest())
        # An unconfirmed draft must never become resumable via save_draft.
        if self.confirmed is not None and impact.checksum != self.confirmed:
            raise PermissionImpactExpiredError(msg="Upgrade impact changed before publication")
        return impact

    async def recalculate(self, draft):
        before = await self._state.load_snapshot(draft.predecessor_release_id)
        return (await _scope_impact(self, before, draft.action_release, draft.model_release)).checksum


class _ActionScopeUpgrade:
    code: str
    scopes: frozenset[str]
    prefix: str
    label: str
    impact_type = SqlCatalogImpact

    def __init__(self, *, state: SqlCatalogState, projector):
        self.state, self.projector = state, projector
        self.impact = self.impact_type(session_factory=state._session_factory)
        self.service = CatalogService(state=state, impact=self.impact, projector=projector)
        self.control = SqlPermissionControlState(session_factory=state._session_factory)

    def _draft_service(self, confirmed: str):
        return self.service

    async def plan(self):
        """Read-only: bind the complete baseline and current impact to a digest."""
        current = await self.control.current_catalog()
        before = await self.state.load_snapshot(current.release_id)
        actions, models, _, _, _ = _target(before, self.code, self.scopes)
        action = next(row for row in before.action_release.actions if row.code == self.code)
        missing = sorted(self.scopes - action.resource_types)
        impact = await _scope_impact(self.impact, before, actions, models)
        payload = {
            "upgrade": self.prefix,
            "base_release_id": current.release_id,
            "base_checksum": current.checksum,
            "store_id": current.store_id,
            "model_id": current.model_id,
            "model_checksum": current.model_checksum,
            "action_checksum": actions.checksum,
            "model_selection_checksum": models.checksum,
            "impact_checksum": impact.checksum,
        }
        return {
            "event": "noop" if not missing else "plan",
            **payload,
            "missing_scopes": [[self.code, kind] for kind in missing],
            f"{self.code}_active": action.active,
            f"{self.code}_level": action.level,
            "impact": asdict(impact),
            "plan_digest": _checksum(payload),
        }

    async def apply(self, *, plan_digest: str, operator_id: int, idempotency_key: str):
        if type(operator_id) is not int or operator_id <= 0:
            raise ValueError("A positive audit operator ID is required")
        key = publication_key(idempotency_key, prefix=self.prefix)
        existing = await self.state.release_for_idempotency(key)
        if existing is not None and existing.draft_owner_id != operator_id:
            raise PermissionVersionConflictError(msg="Upgrade operator differs from the reserved operation")
        if existing is not None and existing.checksum != ZERO_CHECKSUM:
            return await self.resume(draft_id=existing.id, operator_id=operator_id, idempotency_key=idempotency_key)
        plan = await self.plan()
        if plan["event"] == "noop":
            return await self.verify()
        if plan_digest != plan["plan_digest"]:
            raise PermissionVersionConflictError(msg="Catalog or upgrade impact changed; run plan again")
        reservation = await self.state.reserve_draft(
            base_release_id=plan["base_release_id"],
            operator_id=operator_id,
            idempotency_key=key,
            expires_at=_utc_now_naive() + timedelta(minutes=10),
        )
        logger.info("{} upgrade reserved Catalog draft_id={}", self.label, reservation.release_id)
        if not reservation.complete:
            before = await self.state.load_snapshot(reservation.predecessor_id)
            if before.release_checksum != plan["base_checksum"]:
                raise PermissionVersionConflictError(msg="Catalog baseline changed during reservation")
            actions, _, customs, policy, standard_actions = _target(before, self.code, self.scopes)
            draft = await self._draft_service(plan["impact_checksum"]).build_draft(
                CatalogDraftBuildInput(
                    release_id=reservation.release_id,
                    release_key=reservation.release_key,
                    predecessor_release_id=reservation.predecessor_id,
                    predecessor_release_key=reservation.predecessor_key,
                    before_actions=before.action_release,
                    before_models=before.model_release,
                    actions=actions.actions,
                    custom_models=customs,
                    standard_allow_same_level=policy,
                    standard_action_codes=standard_actions,
                    draft_owner_id=operator_id,
                    idempotency_key=key,
                    expires_at=_utc_now_naive() + timedelta(minutes=10),
                )
            )
            if draft.impact_checksum != plan["impact_checksum"]:
                raise PermissionImpactExpiredError(msg="Upgrade impact changed before publication")
        return await self.resume(
            draft_id=reservation.release_id, operator_id=operator_id, idempotency_key=idempotency_key
        )

    async def resume(self, *, draft_id: int, operator_id: int, idempotency_key: str):
        """Resume only this operation; never commit a partially staged release."""
        row = await self.state.release_row(draft_id)
        if (
            row.idempotency_key != publication_key(idempotency_key, prefix=self.prefix)
            or row.draft_owner_id != operator_id
        ):
            raise PermissionVersionConflictError(msg="Upgrade draft belongs to another operation or operator")
        draft = await self.state.load_snapshot(draft_id)
        before = await self.state.load_snapshot(draft.predecessor_release_id)
        actions, models, _, _, _ = _target(before, self.code, self.scopes)
        if draft.action_release != actions or draft.model_release != models:
            raise PermissionVersionConflictError(
                msg=f"Upgrade draft changes more than {self.label.lower()} applicability"
            )
        current = await self.state.current_release()
        if current.id == draft_id and row.status == "CURRENT":
            return await self.verify()
        if current.id != draft.predecessor_release_id:
            raise PermissionVersionConflictError(msg="Upgrade predecessor is no longer CURRENT")
        active = await self.projector.read_active_release_keys()
        if active == frozenset({draft.release_key}):
            await self.service.reconcile(draft_id=draft_id)
        elif active == frozenset({before.release_key}) and row.status in {"DRAFT", "PROJECTING"}:
            # publish re-stages and verifies every tuple, including a crash
            # before staging completed. Expired drafts require a new plan/key.
            await self.service.publish(
                draft_id=draft_id,
                expected_current_release_id=draft.predecessor_release_id,
                idempotency_key=row.idempotency_key,
            )
        else:
            raise PermissionPublishNotReadyError(msg="Catalog publication requires explicit failed-closed recovery")
        return await self.verify()

    async def verify(self):
        """Check SQL integrity and the actual active OpenFGA Catalog pointer."""
        current = await self.control.current_catalog()
        snapshot = await self.state.load_snapshot(current.release_id)
        # The runtime intentionally omits disabled actions, so check the persisted scopes.
        action = next(row for row in snapshot.action_release.actions if row.code == self.code)
        if not self.scopes <= action.resource_types:
            raise PermissionPublishNotReadyError(msg=f"{self.label} scope upgrade is incomplete")
        if await self.projector.read_active_release_keys() != frozenset({current.release_key}):
            raise PermissionPublishNotReadyError(msg="SQL and OpenFGA Catalog pointers differ")
        await self.projector.validate_required_actions(snapshot.required_action_codes)
        await self.projector.run_model_tests(snapshot)
        return {
            "event": "verified",
            "catalog_release_id": current.release_id,
            "catalog_checksum": current.checksum,
            "store_id": current.store_id,
            "model_id": current.model_id,
            f"{self.code}_scopes": sorted(action.resource_types),
            f"{self.code}_active": action.active,
            f"{self.code}_level": action.level,
        }


class KnowledgeEditScopeUpgrade(_ActionScopeUpgrade):
    code = "edit"
    scopes = EDIT_TYPES
    prefix = UPGRADE_KEY
    label = "File/folder edit"


class HostedAppShareUpgrade(_ActionScopeUpgrade):
    code = "share"
    scopes = frozenset({"app"})
    prefix = "hosted-app-share-v1:"
    label = "Hosted app share"
    impact_type = _HostedAppShareImpact

    def _draft_service(self, confirmed: str):
        impact = self.impact_type(session_factory=self.state._session_factory, confirmed=confirmed)
        return CatalogService(state=self.state, impact=impact, projector=self.projector)
