"""F048 resource HTTP application adapter."""

from __future__ import annotations

import asyncio
import base64
import json
from collections import defaultdict
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Protocol
from uuid import uuid4

from loguru import logger

from bisheng.common.errcode.permission import (
    PermissionDeniedError,
    PermissionInvalidResourceError,
    PermissionVersionConflictError,
)
from bisheng.permission.application.resource_authorization import (
    ResourceAuthorizationRegistry,
)
from bisheng.permission.application.runtime import F048PermissionRuntime
from bisheng.permission.domain.repositories.grant_repository import (
    GrantRepository,
    ResourcePermissionModeRepository,
)
from bisheng.permission.domain.schemas import (
    GrantMutationChange,
    GrantMutationOperation,
    GrantMutationRequest,
    PermissionModeApplyRequest,
    PermissionModeDraftRequest,
    VerifiedPermissionTarget,
)
from bisheng.permission.domain.services.grant_service import (
    CanonicalGrantChange,
)
from bisheng.permission.domain.services.grant_source_service import (
    GrantSourceRecord,
)
from bisheng.permission.domain.services.permission_action_service import (
    PermissionActor,
)
from bisheng.permission.domain.services.permission_explain_service import (
    PermissionExplanation,
)
from bisheng.permission.domain.services.resource_lifecycle_policy import TENANT_SHARED_CAPABILITY_TYPES


class PermissionSubjectDirectoryPort(Protocol):
    """Business-owned subject validation and optional display decoration."""

    async def actor_projected_subjects(
        self,
        actor: PermissionActor,
    ) -> frozenset[str]: ...

    async def canonical_source(
        self,
        *,
        tenant_id: int,
        source_id: int,
        subject_type: str,
        subject_id: str,
        userset_relation: str | None,
        include_children: bool,
    ) -> GrantSourceRecord: ...

    async def display_names(
        self,
        subjects: tuple[tuple[str, str], ...],
    ) -> dict[tuple[str, str], str]: ...

    async def resource_user_avatar_urls(
        self, target: VerifiedPermissionTarget, user_ids: tuple[int, ...]
    ) -> dict[int, str]: ...

    async def resource_display_names(
        self,
        resources: tuple[tuple[str, str], ...],
    ) -> dict[tuple[str, str], str]: ...

    async def search_resource_names(
        self,
        *,
        keyword: str,
        resource_type: str | None,
        limit: int,
    ) -> tuple[tuple[str, str], ...]: ...


async def grant_management_closed(resource_type: str, resource_id: str) -> bool:
    """F007: a cloud workbench's service (``app.kind == "workbench"``) is not granted on its own.

    Who may use it is decided once, on the enterprise workbench (``dsh_market_workbench``);
    opening the service's own grants would let the two sets drift apart (plan v1.4 §4.4).
    """
    from bisheng.core.context.tenant import bypass_tenant_filter

    if resource_type in ("dsh_market_plugin", "dsh_market_workbench"):
        # F008: an employee import under review (or rejected) is not granted until approved.
        from starlette.concurrency import run_in_threadpool

        from bisheng.core.database import get_sync_db_session

        if resource_type == "dsh_market_workbench":
            from bisheng.dsh_market.domain.workbench_repository import WorkbenchRepository as Repository
        else:
            from bisheng.dsh_market.domain.repository import MarketRepository as Repository
        with bypass_tenant_filter():
            state = await run_in_threadpool(Repository(get_sync_db_session).review_state_of, str(resource_id))
        return state is not None and state != "approved"
    if resource_type != "app":
        return False
    from bisheng.core.database import get_async_db_session
    from bisheng.database.models.app import AppDao

    with bypass_tenant_filter():
        async with get_async_db_session() as session:
            app = await AppDao.aget(session, str(resource_id))
    return getattr(app, "kind", None) == "workbench"


def _split_resource_key(resource_key: str) -> tuple[str, str]:
    """Split "knowledge_space:3377" into its type and id."""

    resource_type, _, resource_id = resource_key.partition(":")
    return resource_type, resource_id


def _encode_cursor(payload: dict[str, object]) -> str:
    raw = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _decode_cursor(value: str) -> dict[str, object]:
    try:
        padding = "=" * (-len(value) % 4)
        raw = base64.urlsafe_b64decode(f"{value}{padding}")
        payload = json.loads(raw)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise PermissionVersionConflictError(msg="Permission roster cursor is invalid") from exc
    if not isinstance(payload, dict):
        raise PermissionVersionConflictError(msg="Permission roster cursor is invalid")
    return payload


class GrantChangeListenerPort(Protocol):
    """Business-owned subscriber to a successful grant mutation.

    Implementations live in the module that owns the resource type, so this
    layer never learns a business audit namespace (``app.*`` and friends). A
    listener **must not raise**: it runs after the mutation has already been
    committed and projected, so an exception here would report a failure for
    work that succeeded.
    """

    async def on_grants_changed(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        request: GrantMutationRequest,
        result,
        roster_before: Mapping[int, tuple[str, str]],
        roster_complete: bool,
    ) -> None: ...


class GrantChangeListenerRegistry:
    """Explicit resource_type → listener registry, wired at the composition root.

    An instance rather than a module-level dict, and populated by the
    composition root rather than by an import side effect: otherwise whether the
    hook is installed depends on module import order, and the failure mode is a
    silently missing audit trail with no error anywhere.
    """

    def __init__(self) -> None:
        self._listeners: dict[str, GrantChangeListenerPort] = {}

    def register(self, resource_type: str, listener: GrantChangeListenerPort) -> None:
        normalized = resource_type.strip().lower()
        if not normalized:
            raise ValueError("resource_type must not be empty")
        if normalized in self._listeners:
            raise ValueError(f"grant change listener already registered: {normalized}")
        self._listeners[normalized] = listener

    def get(self, resource_type: str) -> GrantChangeListenerPort | None:
        return self._listeners.get(resource_type.strip().lower())

    def registered_types(self) -> frozenset[str]:
        return frozenset(self._listeners)


#: One page is enough to name the subjects a REMOVE addresses: protected rows
#: aside, a roster long enough to overflow this is already past what the dialog
#: renders. Beyond it the record says so (``roster_truncated``) rather than
#: paying for a full scan on every revocation.
_ROSTER_SNAPSHOT_PAGE_SIZE = 50


class F048ResourcePermissionApi:
    """Coordinate verified resources without loading business rows itself."""

    def __init__(
        self,
        *,
        resources: ResourceAuthorizationRegistry,
        runtime: F048PermissionRuntime,
        subjects: PermissionSubjectDirectoryPort,
        grant_listeners: GrantChangeListenerRegistry | None = None,
    ) -> None:
        self._resources = resources
        self._runtime = runtime
        self._subjects = subjects
        self._grant_listeners = grant_listeners or GrantChangeListenerRegistry()

    async def get_grantable_models(
        self,
        *,
        resource_type: str,
        resource_id: str,
        actor: PermissionActor,
    ) -> list[dict]:
        target = await self._target(
            resource_type,
            resource_id,
            actor,
            "manage_permission",
        )
        await self._runtime.require_manage_permission(actor, target)
        models = await self._runtime.grantable_models(
            actor=actor,
            target=target,
        )
        names = {item.snapshot.model_key: item.name for item in (await self._runtime.current_catalog()).models}
        return [
            {
                "key": model.model_key,
                "name": names.get(model.model_key, model.model_key),
                "level": model.derived_level,
                "active": model.active,
                "visibility_only": getattr(model, "visibility_only", False),
            }
            for model in models
        ]

    async def list_service_account_grants(
        self,
        *,
        tenant_id: int,
        service_account_id: int,
        include_absent_resources: bool = False,
    ) -> list[dict]:
        """List the account's active grants.

        Resource deletion only closes the permission gate and keeps the grant
        roster, so a grant can point at a resource that no longer exists. Those
        rows grant nothing and cannot be edited, so the list hides them.
        Account deletion passes ``include_absent_resources`` to revoke them too.
        """

        rows = await GrantRepository().alist_active_subject_grants(
            tenant_id=tenant_id,
            subject_type="service_account",
            subject_id=str(service_account_id),
        )
        resources = tuple(dict.fromkeys((grant.resource_type, grant.resource_id) for _assignee, grant in rows))
        names = await self._subjects.resource_display_names(resources) if resources else {}
        if not include_absent_resources:
            absent = await self._absent_resources(resource for resource in resources if resource not in names)
            rows = [
                (assignee, grant) for assignee, grant in rows if (grant.resource_type, grant.resource_id) not in absent
            ]
        catalog = await self._runtime.current_catalog()
        model_names = {item.snapshot.model_key: item.name for item in catalog.models}
        return [
            {
                "resource_type": grant.resource_type,
                "resource_id": grant.resource_id,
                "resource_name": names.get((grant.resource_type, grant.resource_id), grant.resource_id),
                "model_key": grant.model_key,
                "model_name": model_names.get(grant.model_key, grant.model_key),
                "assignee_id": str(assignee.id),
                "assignee_version": assignee.version,
                "source_type": assignee.source_type,
                "granted_at": assignee.create_time,
                "protected": assignee.protected,
                "editable": not assignee.protected,
            }
            for assignee, grant in rows
        ]

    async def revoke_service_account_grants(
        self,
        *,
        tenant_id: int,
        service_account_id: int,
        actor: PermissionActor,
    ) -> list[dict]:
        """Remove every grant for a service account before its lifecycle deletion."""

        grants = await self.list_service_account_grants(
            tenant_id=tenant_id,
            service_account_id=service_account_id,
            include_absent_resources=True,
        )
        grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for grant in grants:
            grouped[(grant["resource_type"], grant["resource_id"])].append(grant)
        for (resource_type, resource_id), resource_grants in grouped.items():
            for offset in range(0, len(resource_grants), 50):
                batch = resource_grants[offset : offset + 50]
                try:
                    context = await self.get_context(
                        resource_type=resource_type,
                        resource_id=resource_id,
                        actor=actor,
                    )
                except PermissionInvalidResourceError:
                    # 25022 also covers cross-tenant and unauthorizable states.
                    # Only a business-confirmed absence may skip the resource
                    # check; every other case keeps the deletion blocked.
                    if not await self._resources.confirm_absent(
                        resource_type=resource_type,
                        resource_id=resource_id,
                    ):
                        raise
                    await self._runtime.remove_absent_resource_sources(
                        actor=actor,
                        tenant_id=tenant_id,
                        resource_type=resource_type,
                        resource_id=resource_id,
                        assignees=tuple((int(grant["assignee_id"]), int(grant["assignee_version"])) for grant in batch),
                        idempotency_key=f"sa-delete-{service_account_id}-{uuid4().hex}",
                    )
                    continue
                await self.mutate_grants(
                    resource_type=resource_type,
                    resource_id=resource_id,
                    actor=actor,
                    request=GrantMutationRequest(
                        idempotency_key=f"sa-delete-{service_account_id}-{uuid4().hex}",
                        expected_resource_version=context["resource_version"],
                        expected_catalog_release_id=context["catalog_release_id"],
                        changes=tuple(
                            GrantMutationChange(
                                op=GrantMutationOperation.REMOVE,
                                assignee_id=grant["assignee_id"],
                                expected_assignee_version=grant["assignee_version"],
                            )
                            for grant in batch
                        ),
                    ),
                )
        return grants

    async def _absent_resources(
        self,
        resources,
    ) -> set[tuple[str, str]]:
        """Return the resources whose business Service confirms they are gone.

        This only filters a display list, so a probe error keeps the row.
        """

        absent: set[tuple[str, str]] = set()
        for resource_type, resource_id in resources:
            try:
                if await self._resources.confirm_absent(
                    resource_type=resource_type,
                    resource_id=resource_id,
                ):
                    absent.add((resource_type, resource_id))
            except Exception:  # display-only probe; keep the row
                logger.warning(
                    "Could not confirm resource absence for grant list resource={}:{}",
                    resource_type,
                    resource_id,
                )
        return absent

    async def list_grantable_resources(
        self,
        *,
        tenant_id: int,
        resource_type: str | None,
        keyword: str | None,
    ) -> list[dict]:
        # Filter in SQL before the limit; filtering after it hid every resource past the first page.
        # shortcut: a keyword matching >500 names of one type only searches the newest 500; page if that bites.
        keyword = (keyword or "").strip()
        name_matches = (
            await self._subjects.search_resource_names(keyword=keyword, resource_type=resource_type, limit=500)
            if keyword
            else ()
        )
        rows = await ResourcePermissionModeRepository().alist_current_resources(
            tenant_id=tenant_id,
            resource_type=resource_type,
            exclude_types=("folder", "knowledge_file"),
            keyword=keyword or None,
            name_matches=name_matches,
        )
        resources = tuple((row.resource_type, row.resource_id) for row in rows)
        names = await self._subjects.resource_display_names(resources) if resources else {}
        result = []
        for row in rows:
            name = names.get((row.resource_type, row.resource_id))
            if name is None:
                continue
            result.append(
                {
                    "resource_type": row.resource_type,
                    "resource_id": row.resource_id,
                    "resource_name": name,
                    "mode": row.mode,
                    "resource_version": row.version,
                }
            )
        return result[:200]

    async def get_context(
        self,
        *,
        resource_type: str,
        resource_id: str,
        actor: PermissionActor,
    ) -> dict:
        target = await self._target(
            resource_type,
            resource_id,
            actor,
            "visible",
        )
        can_manage = await self._can_manage(actor, target)
        if not can_manage:
            # A manager -- the owner, a granted manager, or an admin via the
            # identity short-circuit in check_action -- may always load the
            # permission context to render the management dialog. Everyone
            # else must be able to SEE the resource, which keeps the
            # read-only view for viewers. Gating on visibility ALONE wrongly
            # excluded admins: `visible` is deliberately not expanded for
            # super / tenant admins (see check_visible), so an admin who did
            # not own the resource got 19000 opening its authorization dialog
            # -- the sibling list_grants already gates on manage_permission,
            # not visibility. (F048 hosted-app authorization via the UI.)
            await self._require_visible(actor, target)
        mode = await self._runtime.current_mode(target)
        catalog = await self._runtime.current_catalog()
        can_manage = await self._can_manage(actor, target) and not await grant_management_closed(
            resource_type, resource_id
        )
        sharing = {}
        if can_manage and resource_type in TENANT_SHARED_CAPABILITY_TYPES:
            grant_context = await self._runtime.build_grant_context(actor=actor, target=target)
            shared = self._runtime.tenant_use_grant(target, catalog)
            sharing = {
                "tenant_id": str(target.tenant_id),
                "all_members_model_key": shared.grant.model.model_key,
                "all_members_sources": [
                    {"assignee_id": str(source.source_id), "assignee_version": source.version}
                    for grant in grant_context.grants
                    if grant.active
                    for source in grant.sources
                    if source.active and source.subject_type == "tenant"
                ],
            }
        return {
            **sharing,
            "mode": mode.mode,
            "parent_type": target.parent_type,
            "parent_id": target.parent_id,
            "resource_version": target.resource_version,
            "catalog_release_id": catalog.release_id,
            "projection_state": mode.projection_state,
            "can_manage_permission": can_manage,
        }

    async def list_grants(
        self,
        *,
        resource_type: str,
        resource_id: str,
        actor: PermissionActor,
        cursor: str | None,
        page_size: int,
        keyword: str = "",
        subject_type: str | None = None,
    ) -> dict:
        target = await self._target(
            resource_type,
            resource_id,
            actor,
            "manage_permission",
        )
        catalog = await self._runtime.current_catalog()
        after_id = self._after_id(
            cursor,
            target=target,
            catalog_release_id=catalog.release_id,
        )
        if keyword.strip() or subject_type:
            from .roster_search import search_source_page

            selected, has_more = await search_source_page(
                runtime=self._runtime,
                subjects=self._subjects,
                actor=actor,
                target=target,
                after_id=after_id,
                page_size=page_size,
                keyword=keyword,
                subject_type=subject_type,
                model_names={item.snapshot.model_key: item.name for item in catalog.models},
            )
        else:
            selected, has_more = await self._runtime.list_permission_sources_page(
                actor=actor,
                target=target,
                after_id=after_id,
                limit=page_size,
            )
        names = await self._subjects.display_names(
            tuple(dict.fromkeys((row.subject_type, row.subject_id) for row in selected))
        )
        user_ids = tuple(
            dict.fromkeys(
                int(row.subject_id) for row in selected if row.subject_type == "user" and row.subject_id.isdecimal()
            )
        )
        avatar_urls = await self._subjects.resource_user_avatar_urls(target, user_ids) if user_ids else {}
        avatars = {str(user_id): url for user_id, url in avatar_urls.items()}
        # The permission layer holds a resource's identity, never its label — the
        # roster used to render "knowledge_space:3377" at users. Resolved through
        # the business side, the same way subject names already are.
        parents = tuple(
            dict.fromkeys(_split_resource_key(row.inherited_from) for row in selected if row.inherited_from)
        )
        parent_names = await self._subjects.resource_display_names(parents) if parents else {}
        model_names = {item.snapshot.model_key: item.name for item in catalog.models}
        model_states = {item.snapshot.model_key: item.snapshot.active for item in catalog.models}
        target_models = {
            item.snapshot.model_key: (
                catalog.model_for_target(item.snapshot, resource_type=target.resource_type)
                if callable(getattr(catalog, "model_for_target", None))
                else item.snapshot
            )
            for item in catalog.models
        }
        if any(row.model_key not in model_states for row in selected):
            raise PermissionVersionConflictError(msg="Permission Catalog changed while reading sources")
        data = [
            {
                "assignee_id": str(row.source_id),
                "assignee_version": row.source_version,
                "subject": {
                    "type": row.subject_type,
                    "id": row.subject_id,
                    "name": names.get((row.subject_type, row.subject_id)),
                    **({"avatar": avatars.get(row.subject_id)} if row.subject_type == "user" else {}),
                },
                "model": {
                    "key": row.model_key,
                    "name": model_names.get(
                        row.model_key,
                        row.model_key,
                    ),
                    "level": getattr(target_models[row.model_key], "derived_level", row.model_level),
                    "active": model_states[row.model_key],
                    "visibility_only": getattr(target_models[row.model_key], "visibility_only", False),
                },
                "source": {
                    "type": row.source_type,
                    "include_children": row.include_children,
                    "userset_relation": row.userset_relation,
                },
                "scope": row.scope,
                "inherited_from": row.inherited_from,
                "inherited_from_name": (
                    parent_names.get(_split_resource_key(row.inherited_from)) if row.inherited_from else None
                ),
                "protected": row.protected,
                "editable": row.editable,
            }
            for row in selected
        ]
        next_cursor = None
        if has_more and selected:
            next_cursor = _encode_cursor(
                {
                    "after_id": selected[-1].source_id,
                    "catalog_release_id": catalog.release_id,
                    "resource_id": target.resource_id,
                    "resource_type": target.resource_type,
                    "resource_version": target.resource_version,
                    "tenant_id": target.tenant_id,
                }
            )
        return {
            "data": data,
            "page_size": page_size,
            "has_more": has_more,
            "next_cursor": next_cursor,
        }

    async def get_my_permissions(
        self,
        *,
        resource_type: str,
        resource_id: str,
        actor: PermissionActor,
    ) -> dict:
        target = await self._target(
            resource_type,
            resource_id,
            actor,
            "visible",
        )
        await self._require_visible(actor, target)
        mode = await self._runtime.mode_for_target(target)
        projection_degraded = mode.projection_state != "CURRENT" or mode.version != target.resource_version
        if self._privileged(actor, target):
            # A super admin / tenant admin is authorized on identity and holds
            # no grant rows, so the grant-derived explanation would report an
            # empty action set — "visible but powerless", which is exactly what
            # made the client show them as having no permissions. Report the
            # full effective action set for the resource type instead.
            actions = await self._runtime.effective_actions(resource_type)
            return {
                "mode": mode.mode,
                "actions": list(actions),
                "sources": [],
                "roster_complete": False,
                "projection_state": mode.projection_state,
                "projection_degraded": projection_degraded,
            }
        if projection_degraded:
            effective_actions = await self._runtime.effective_actions(resource_type)
            allowed = await asyncio.gather(
                *(self._runtime.check_action(actor, target, action) for action in effective_actions)
            )
            return {
                "mode": mode.mode,
                "actions": [
                    action for action, is_allowed in zip(effective_actions, allowed, strict=True) if is_allowed
                ],
                "sources": [],
                "roster_complete": False,
                "projection_state": mode.projection_state,
                "projection_degraded": True,
            }
        explanation = await self._explanation(
            actor,
            target,
            include_roster=False,
        )
        return {
            "mode": explanation.mode,
            "actions": list(explanation.action_codes),
            "sources": [
                {
                    "type": row.source_type,
                    "include_children": row.include_children,
                }
                for row in explanation.sources
            ],
            "roster_complete": False,
            "projection_state": mode.projection_state,
            "projection_degraded": False,
        }

    async def mutate_grants(
        self,
        *,
        resource_type: str,
        resource_id: str,
        actor: PermissionActor,
        request: GrantMutationRequest,
    ) -> dict:
        """Apply grant changes."""
        if await grant_management_closed(resource_type, resource_id):
            raise PermissionDeniedError(reason="use_workbench_permission")
        target = await self._target(
            resource_type,
            resource_id,
            actor,
            "manage_permission",
        )
        listener = self._grant_listeners.get(resource_type)
        roster_before, roster_complete = await self._roster_snapshot(
            actor=actor,
            target=target,
            request=request,
            listener=listener,
        )
        add_count = sum(change.op.value == "ADD" for change in request.changes)
        source_ids = iter(await self._runtime.allocate_source_ids(add_count))
        canonical: list[CanonicalGrantChange] = []
        for change in request.changes:
            source = None
            if change.subject is not None:
                if change.subject.type == "tenant" and resource_type not in TENANT_SHARED_CAPABILITY_TYPES:
                    raise PermissionInvalidResourceError()
                source = await self._subjects.canonical_source(
                    tenant_id=target.tenant_id,
                    source_id=next(source_ids),
                    subject_type=change.subject.type,
                    subject_id=change.subject.id,
                    userset_relation=change.subject.userset_relation,
                    include_children=change.subject.include_children,
                )
            canonical.append(
                CanonicalGrantChange(
                    operation=change.op.value,
                    model_key=change.model_key,
                    source=source,
                    assignee_id=change.assignee_row_id,
                    expected_assignee_version=(change.expected_assignee_version),
                    target_model_key=change.target_model_key,
                )
            )
        manageable = await self._runtime.manageable_model_keys(actor=actor, target=target)
        result = await self._runtime.mutate_grants(
            actor=actor,
            target=target,
            changes=tuple(canonical),
            expected_resource_version=request.expected_resource_version,
            expected_catalog_release_id=(request.expected_catalog_release_id),
            idempotency_key=request.idempotency_key,
        )
        items = [
            {
                "assignee_id": str(source.source_id),
                "assignee_version": source.version,
                "subject": {
                    "type": source.subject_type,
                    "id": source.subject_id,
                    "name": None,
                },
                "model": {
                    "key": grant.model.model_key,
                    "name": grant.model.model_key,
                    "level": grant.model.derived_level,
                    "active": grant.model.active,
                    "visibility_only": getattr(grant.model, "visibility_only", False),
                },
                "source": {
                    "type": source.source_type,
                    "include_children": source.include_children,
                },
                "scope": "LOCAL",
                "inherited_from": None,
                "protected": source.protected,
                "editable": not source.protected and grant.model.model_key in manageable,
            }
            for grant in result.grants
            if grant.active
            for source in grant.sources
            if source.active
        ]
        if listener is not None:
            await listener.on_grants_changed(
                actor=actor,
                target=target,
                request=request,
                result=result,
                roster_before=roster_before,
                roster_complete=roster_complete,
            )
        elif not getattr(getattr(result, "projection", None), "idempotent", False):
            _audit_resource_grant_change(
                actor,
                resource_type,
                resource_id,
                request,
                roster_before,
                roster_complete=roster_complete,
                object_name=await self._audit_object_name(resource_type, resource_id),
            )
        return {
            "resource_version": result.resource_version,
            "items": items,
        }

    async def _audit_object_name(self, resource_type: str, resource_id: str) -> str:
        key = (resource_type, resource_id)
        try:
            return (await self._subjects.resource_display_names((key,))).get(key, "")
        except Exception:
            # The change is already committed; a missing label must not fail it.
            logger.exception("audit object name lookup failed resource={}/{}", resource_type, resource_id)
            return ""

    async def _roster_snapshot(
        self,
        *,
        actor: PermissionActor,
        target: VerifiedPermissionTarget,
        request: GrantMutationRequest,
        listener: GrantChangeListenerPort | None,
    ) -> tuple[dict[int, tuple[str, str]], bool]:
        """``{source_id: (subject_type, subject_id)}`` read **before** the mutation.

        There is no way to recover it afterwards. A REMOVE/MOVE request carries
        only ``assignee_id`` plus a version — never the subject — and the result
        cannot fill the gap either: ``remove_source`` drops the revoked source
        row outright instead of marking it inactive, so the returned grants
        contain no trace of who lost access. Without this snapshot the audit
        record would read ``removed: [{assignee_id: 8143}]``, which no
        investigator can use.

        Paid for only when something actually needs it: no listener, or a
        request that only adds, and this returns immediately. ADD carries its
        own subject.
        """
        if listener is None:
            return {}, True
        if not any(change.op.value in ("REMOVE", "MOVE") for change in request.changes):
            return {}, True
        selected, has_more = await self._runtime.list_permission_sources_page(
            actor=actor,
            target=target,
            after_id=0,
            limit=_ROSTER_SNAPSHOT_PAGE_SIZE,
        )
        return {row.source_id: (row.subject_type, row.subject_id) for row in selected}, not has_more

    async def create_mode_draft(
        self,
        *,
        resource_type: str,
        resource_id: str,
        actor: PermissionActor,
        request: PermissionModeDraftRequest,
    ) -> dict:
        target = await self._target(
            resource_type,
            resource_id,
            actor,
            "manage_permission",
        )
        catalog = await self._runtime.current_catalog()
        if (
            target.resource_version != request.expected_resource_version
            or catalog.release_id != request.expected_catalog_release_id
        ):
            raise PermissionVersionConflictError()
        draft = await self._runtime.create_mode_draft(
            actor=actor,
            target=target,
            target_mode=request.target_mode.value,
        )
        return {
            "draft_id": draft.draft_id,
            "target_mode": draft.target_mode,
            "impact_checksum": draft.impact_checksum,
            # Either direction disturbs people: CUSTOM copies the inherited members
            # down, INHERIT drops the local ones. Counting only the copies reported
            # zero for a switch that was about to remove grants.
            "affected_assignees": (len(draft.snapshot_sources) + len(draft.discarded_sources)),
            "expires_at": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
        }

    async def apply_mode_draft(
        self,
        *,
        resource_type: str,
        resource_id: str,
        draft_id: str,
        actor: PermissionActor,
        request: PermissionModeApplyRequest,
    ) -> dict:
        target = await self._target(
            resource_type,
            resource_id,
            actor,
            "manage_permission",
        )
        result = await self._runtime.apply_mode_draft(
            actor=actor,
            target=target,
            draft_id=draft_id,
            request=request,
        )
        if resource_type != "app" and result.applied and not getattr(result.projection, "idempotent", False):
            _audit_resource_mode(
                actor,
                resource_type,
                resource_id,
                result.mode,
                object_name=await self._audit_object_name(resource_type, resource_id),
            )
        return {
            "applied": result.applied,
            "mode": result.mode,
            "resource_version": result.resource_version,
        }

    async def _target(
        self,
        resource_type: str,
        resource_id: str,
        actor: PermissionActor,
        action: str,
    ):
        return await self._resources.resolve(
            resource_type=resource_type,
            resource_id=resource_id,
            actor=actor,
            action=action,
        )

    async def _explanation(
        self,
        actor,
        target,
        *,
        include_roster: bool,
    ) -> PermissionExplanation:
        projected = await self._subjects.actor_projected_subjects(actor)
        return await self._runtime.explain_permissions(
            actor=actor,
            target=target,
            actor_projected_subjects=projected,
            include_roster=include_roster,
        )

    @staticmethod
    def _privileged(actor: PermissionActor, target) -> bool:
        """A super admin (any tenant) or a tenant admin of the target's tenant.

        This mirrors the identity shortcut the action decision path already
        applies in ``check_action``. It is intentionally NOT applied by
        ``check_visible``, which only consults FGA ``visible`` tuples — so an
        admin who can plainly manage a resource (``check_action`` waves them
        through for ``manage_permission``) was still denied at the visibility
        gate of the permission-management endpoints.
        """
        if actor.super_admin:
            return True
        return target.tenant_id == actor.current_tenant_id and target.tenant_id in actor.tenant_admin_tenant_ids

    async def _require_visible(self, actor, target) -> None:
        if self._privileged(actor, target):
            return
        if not await self._runtime.check_action(
            actor,
            target,
            "visible",
        ):
            raise PermissionDeniedError()

    async def _can_manage(self, actor, target) -> bool:
        try:
            return await self._runtime.check_action(
                actor,
                target,
                "manage_permission",
            )
        except PermissionDeniedError:
            return False

    @staticmethod
    def _after_id(
        cursor: str | None,
        *,
        target,
        catalog_release_id: int,
    ) -> int:
        if cursor is None:
            return 0
        payload = _decode_cursor(cursor)
        expected = {
            "tenant_id": target.tenant_id,
            "resource_type": target.resource_type,
            "resource_id": target.resource_id,
            "resource_version": target.resource_version,
            "catalog_release_id": catalog_release_id,
        }
        if any(payload.get(key) != value for key, value in expected.items()):
            raise PermissionVersionConflictError(msg="Permission roster cursor snapshot changed")
        after_id = payload.get("after_id")
        if not isinstance(after_id, int) or after_id < 0:
            raise PermissionVersionConflictError(msg="Permission roster cursor is invalid")
        return after_id


def _audit_scope_brief(items: list[str]) -> str:
    if not items:
        return "无"
    shown = ",".join(items[:20])
    return shown if len(items) <= 20 else f"{shown} 等{len(items)}项"


def _audit_subject_label(change, roster_before: dict) -> str:
    subject = change.subject
    if subject is not None:
        return f"{subject.type}:{subject.id}"
    row_id = change.assignee_row_id
    resolved = roster_before.get(row_id) if row_id is not None else None
    if resolved:
        return f"{resolved[0]}:{resolved[1]}"
    return f"assignee:{row_id}"


def _audit_resource_grant_change(
    actor,
    resource_type: str,
    resource_id: str,
    request,
    roster_before: dict | None = None,
    *,
    roster_complete: bool = True,
    object_name: str = "",
) -> None:
    from bisheng.api.services.audit_log import AuditLogService

    roster = roster_before or {}
    granted: list[str] = []
    adjusted: list[str] = []
    revoked: list[str] = []
    for change in request.changes:
        who = _audit_subject_label(change, roster)
        op = change.op.value
        if op == "ADD":
            model = change.model_key or ""
            granted.append(f"{who}/{model}" if model else who)
        elif op == "MOVE":
            model = change.target_model_key or ""
            adjusted.append(f"{who}→{model}" if model else who)
        elif op == "REMOVE":
            revoked.append(who)
    operator_id = int(getattr(actor, "user_id", 0) or getattr(actor, "subject_id", 0) or 0)
    incomplete = "" if roster_complete else "；名册不完整"
    if granted or adjusted:
        AuditLogService.record(
            operator_id=operator_id,
            operator_name="",
            system_id="system",
            event_type="grant_resource",
            object_type=resource_type,
            object_id=resource_id,
            object_name=object_name,
            note=(
                f"资源={resource_type}/{resource_id}；范围={_audit_scope_brief(granted)}；"
                f"调整={_audit_scope_brief(adjusted)}；结果=成功{incomplete}"
            ),
        )
    if revoked:
        AuditLogService.record(
            operator_id=operator_id,
            operator_name="",
            system_id="system",
            event_type="revoke_resource",
            object_type=resource_type,
            object_id=resource_id,
            object_name=object_name,
            note=f"资源={resource_type}/{resource_id}；范围={_audit_scope_brief(revoked)}；结果=成功{incomplete}",
        )


def _audit_resource_mode(actor, resource_type: str, resource_id: str, mode: str, *, object_name: str = "") -> None:
    from bisheng.api.services.audit_log import AuditLogService

    AuditLogService.record(
        operator_id=int(getattr(actor, "user_id", 0) or getattr(actor, "subject_id", 0) or 0),
        operator_name="",
        system_id="system",
        event_type="update_resource_mode",
        object_type=resource_type,
        object_id=resource_id,
        object_name=object_name,
        note=f"资源={resource_type}/{resource_id}；模式={mode}；结果=成功",
    )
