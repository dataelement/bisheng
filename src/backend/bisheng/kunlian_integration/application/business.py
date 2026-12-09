"""Application-owned bridge to registered identities, Workflow and F048.

Protocol projections are additional admission bounds, never an ALLOW replacing
F048. Unsupported capability registrations fail explicitly.
"""

from contextlib import contextmanager
from contextvars import ContextVar

from loguru import logger

from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.kunlian_integration.domain.repositories.redis_v1 import key
from bisheng.kunlian_integration.domain.schemas.protocol import ProtocolError
from bisheng.kunlian_integration.domain.services.adapter import BusinessOutcome

_projection_resource: ContextVar[str | None] = ContextVar("kunlian_v1_projection_resource", default=None)
ACTION_MAP = {"VIEW": "visible", "EDIT": "edit", "EXECUTE": "use"}


@contextmanager
def projection_scope(resource_id):
    token = _projection_resource.set(resource_id)
    try:
        yield
    finally:
        _projection_resource.reset(token)


def connection_key(sso_config):
    # Stream sequence ownership survives OIDC/client rotation.
    return key("bisheng-workflow", sso_config.redis_v1.inbound_stream)


async def current_person(user_id, tenant_id):
    from bisheng.user.application.runtime_identity import read_current_person_facts

    with tenant_execution_scope(tenant_id):
        facts = (await read_current_person_facts([user_id])).get(user_id)
    if not facts or facts["state"] != "active" or facts["tenant_id"] != tenant_id:
        raise ProtocolError("PERMISSION_DENIED")
    return facts


class ManagedWorkflowPolicy:
    def __init__(self, config, repository, *, person_reader=current_person):
        self.config, self.repository, self.person_reader = config, repository, person_reader

    def workflow(self, tenant, resource_id):
        return next((b for b in self.config.workflows if b.tenant_id == tenant and b.workflow_id == resource_id), None)

    def user_id(self, tenant, user):
        return next(
            (
                b.local_user_id
                for b in self.config.user_bindings
                if (b.tenant_id, b.issuer, b.subject) == (tenant, user["iss"], user["sub"])
            ),
            None,
        )

    async def identity(self, tenant, user):
        uid = self.user_id(tenant, user)
        if uid is None:
            raise ProtocolError("USER_MAPPING_REQUIRED")
        for kind, payload in (
            ("identity.tenant.changed", {}),
            ("identity.user.changed", {"user": user}),
            ("identity.member.changed", {"user": user}),
        ):
            obj = await self.repository.get_object(tenant, kind, payload)
            if obj is None or obj.status != "APPLIED":
                raise ProtocolError("USER_MAPPING_REQUIRED" if "user" in payload else "TENANT_MAPPING_REQUIRED")
            if obj.payload["status"] != "ACTIVE" or await self.repository.pending_for_object(obj.id, obj.revision):
                raise ProtocolError("PERMISSION_DENIED")
            if kind == "identity.member.changed":
                for rid in obj.payload["role_ids"]:
                    role = await self.repository.get_object(tenant, "identity.role.changed", {"role_id": rid})
                    if rid not in self.config.role_bindings or role is None or role.status != "APPLIED":
                        raise ProtocolError("ROLE_MAPPING_REQUIRED")
                    if role.payload["status"] != "ACTIVE" or await self.repository.pending_for_object(
                        role.id, role.revision
                    ):
                        raise ProtocolError("PERMISSION_DENIED")
                    if set(role.payload["permission_codes"]) != set(self.config.role_bindings[rid]):
                        raise ProtocolError("PERMISSION_DENIED")
        await self.person_reader(uid, self.config.tenant_bindings[tenant])
        return uid

    async def stream_ready(self, tenant):
        state = await self.repository.state()
        now = int(self.repository.clock())
        if not state or state.conflicted or state.highest_received > state.received:
            raise ProtocolError("SEQUENCE_GAP")
        # Match execution-token clock skew without extending checkpoint expiry.
        if not -5 <= now - state.peer_checkpoint_at <= 120:
            raise ProtocolError("DEPENDENCY_UNAVAILABLE")
        if not await self.repository.baselines_ready(tenant):
            raise ProtocolError("RESOURCE_MAPPING_REQUIRED")

    async def require_grant(
        self, tenant, user, resource_id, action, *, grant_id=None, revision=None, version=None, operation=None
    ):
        await self.stream_ready(tenant)
        await self.identity(tenant, user)
        if self.workflow(tenant, resource_id) is None:
            raise ProtocolError("RESOURCE_UNAVAILABLE")
        catalog = await self.repository.get_object(tenant, "catalog.resource.changed", {"resource_id": resource_id})
        if catalog is None or catalog.payload["status"] != "PUBLISHED":
            raise ProtocolError("RESOURCE_UNAVAILABLE")
        if version is not None and catalog.payload["version_id"] != version:
            raise ProtocolError("RESOURCE_UNAVAILABLE")
        grants = await self.repository.list_objects(tenant, "GRANT")
        for obj in grants:
            p = obj.payload
            if p["resource"]["resource_id"] != resource_id or p["grantee"] != {"kind": "USER", "user": user}:
                continue
            if (grant_id is not None and p["grant_id"] != grant_id) or (
                revision is not None and p["revision"] != revision
            ):
                continue
            if (
                obj.status != "APPLIED"
                or p["operation"] != "SET"
                or await self.repository.pending_for_object(obj.id, obj.revision)
            ):
                continue
            if p["resource"]["version_id"] != catalog.payload["version_id"] or action not in p["permission"]["actions"]:
                continue
            if operation is not None and operation not in p["permission"]["execution_operation_ids"]:
                continue
            return obj
        raise ProtocolError("PERMISSION_DENIED")

    async def allows(self, *, actor, resource_type, resource_id, action):
        if self.config.mode != "managed" or resource_type != "workflow":
            return True
        binding = next((b for b in self.config.workflows if b.workflow_id == resource_id), None)
        if binding is None:
            return True
        if not self.config.enabled:
            return False
        if _projection_resource.get() == resource_id:
            # Internal projection still passes F048 actor/tenant/catalog checks.
            return True
        if actor.tenant_id != self.config.tenant_bindings[binding.tenant_id] or actor.subject_type != "user":
            return False
        # DISTRIBUTE is a Kunlian eligibility, never a local grant-write right.
        translated = {"visible": "VIEW", "use": "EXECUTE", "edit": "EDIT"}.get(action)
        if translated is None:
            return False
        users = [
            b
            for b in self.config.user_bindings
            if b.tenant_id == binding.tenant_id and b.local_user_id == actor.user_id
        ]
        if len(users) != 1:
            return False
        try:
            await self.require_grant(
                binding.tenant_id, {"iss": users[0].issuer, "sub": users[0].subject}, resource_id, translated
            )
        except ProtocolError:
            return False
        return True


class RedisWorkflowBusiness:
    def __init__(
        self,
        sso_config,
        repository,
        *,
        permissions=None,
        actor_reader=None,
        person_reader=current_person,
        model_actions=None,
    ):
        self.sso_config, self.config, self.repository = sso_config, sso_config.redis_v1, repository
        self.policy = ManagedWorkflowPolicy(self.config, repository, person_reader=person_reader)
        self.permissions, self.actor_reader, self.person_reader = permissions, actor_reader, person_reader
        self.model_actions = model_actions

    async def _model_actions(self, model):
        if self.model_actions:
            return set(await self.model_actions(model))
        from bisheng.permission.application.access import get_f048_runtime

        runtime = await get_f048_runtime()
        catalog = await runtime.current_catalog()
        current = next(
            (m.snapshot for m in catalog.models if m.snapshot.model_key == model and m.snapshot.active), None
        )
        if current is None:
            raise ProtocolError("UNSUPPORTED_PERMISSION")
        # Shared models also contain actions belonging to other resource types.
        return set(current.action_codes) & set(await runtime.effective_actions("workflow"))

    async def _permission_api(self):
        if self.permissions:
            return self.permissions
        from bisheng.permission.application.access import (
            get_f048_resource_registry,
            get_f048_runtime,
            get_grant_subject_directory,
        )
        from bisheng.permission.application.resource_api import F048ResourcePermissionApi

        return F048ResourcePermissionApi(
            resources=await get_f048_resource_registry(),
            runtime=await get_f048_runtime(),
            subjects=await get_grant_subject_directory(),
        )

    async def _actor(self, uid, tenant):
        if self.actor_reader:
            return await self.actor_reader(uid, tenant)
        from bisheng.permission.application.identity import resolve_permission_actor
        from bisheng.user.application.runtime_identity import resolve_preview_person

        await self.person_reader(uid, tenant)
        with tenant_execution_scope(tenant):
            user = await resolve_preview_person(uid)
            actor = await resolve_permission_actor(user)
        if actor.tenant_id != tenant or actor.super_admin:
            raise ProtocolError("PERMISSION_DENIED")
        return actor

    async def prepare(self, event, previous):
        if self.config.mode == "shadow":
            return {"mode": "shadow"}
        if event.event_type != "access.grant.changed":
            return {"mode": "identity"}
        p = event.payload
        # A stable grant cannot change its principal/resource identity; version
        # changes are allowed with a newer revision and a fresh decision.
        if previous and (
            previous["grantee"] != p["grantee"]
            or (previous["resource"]["resource_type"], previous["resource"]["resource_id"])
            != (p["resource"]["resource_type"], p["resource"]["resource_id"])
        ):
            raise ProtocolError("EVENT_CONFLICT")
        if p["grantee"]["kind"] != "USER":
            raise ProtocolError("EXECUTION_MODE_UNSUPPORTED")
        binding = self.policy.workflow(event.tenant_id, p["resource"]["resource_id"])
        if binding is None:
            return {"mode": "waiting", "code": "RESOURCE_MAPPING_REQUIRED"}
        uid = self.policy.user_id(event.tenant_id, p["grantee"]["user"])
        if uid is None:
            return {"mode": "waiting", "code": "USER_MAPPING_REQUIRED"}
        # The contract specifies ONE stable grant_id for this boundary. Reject
        # a second identifier instead of sharing/deleting an F048 DIRECT source.
        for other in await self.repository.list_objects(event.tenant_id, "GRANT"):
            q = other.payload
            if (
                q["grant_id"] != p["grant_id"]
                and q["grantee"] == p["grantee"]
                and q["resource"]["resource_id"] == p["resource"]["resource_id"]
            ):
                raise ProtocolError("EVENT_CONFLICT")
        if p["operation"] == "SET":
            try:
                await self.policy.stream_ready(event.tenant_id)
                await self.policy.identity(event.tenant_id, p["grantee"]["user"])
            except ProtocolError as exc:
                if str(exc).endswith("MAPPING_REQUIRED"):
                    return {"mode": "waiting", "code": str(exc)}
                raise
            permission = p["permission"]
            if "EDIT" in permission["actions"]:
                # Native draft editors do not yet carry v1 fixed-version bounds.
                raise ProtocolError("UNSUPPORTED_PERMISSION")
            if permission["data_scope"]["kind"] != "NONE":
                raise ProtocolError("INVALID_DATA_SCOPE")
            catalog = await self.repository.get_object(
                event.tenant_id, "catalog.resource.changed", {"resource_id": binding.workflow_id}
            )
            if (
                not catalog
                or catalog.payload["status"] != "PUBLISHED"
                or catalog.payload["version_id"] != p["resource"]["version_id"]
            ):
                raise ProtocolError("RESOURCE_UNAVAILABLE")
            if not set(permission["actions"]) <= set(catalog.payload["supported_actions"]):
                raise ProtocolError("UNSUPPORTED_PERMISSION")
            operations = {o["operation_id"] for o in catalog.payload["operations"] if "USER" in o["execution_modes"]}
            if not set(permission["execution_operation_ids"]) <= operations:
                raise ProtocolError("UNSUPPORTED_PERMISSION")
            model = binding.grant_models.get("|".join(sorted(set(permission["actions"]) - {"DISTRIBUTE"})))
            local_actions = set(permission["actions"]) - {"DISTRIBUTE"}
            if local_actions and not model:
                raise ProtocolError("UNSUPPORTED_PERMISSION")
            if model:
                actual = await self._model_actions(model)
                requested = {ACTION_MAP[a] for a in local_actions}
                if not actual <= requested or not (requested - {"visible"}) <= actual:
                    raise ProtocolError("UNSUPPORTED_PERMISSION")
        else:
            model = None
        tenant = self.config.tenant_bindings[event.tenant_id]
        if binding.projection_user_id is None:
            raise ProtocolError("DEPENDENCY_UNAVAILABLE")
        actor_uid = binding.projection_user_id
        actor, api = await self._actor(actor_uid, tenant), await self._permission_api()
        with tenant_execution_scope(tenant), projection_scope(binding.workflow_id):
            context = await api.get_context(resource_type="workflow", resource_id=binding.workflow_id, actor=actor)
            if context["projection_state"] != "CURRENT" or not context["can_manage_permission"]:
                raise ProtocolError("DEPENDENCY_UNAVAILABLE")
            rows, cursor = [], None
            while True:
                page = await api.list_grants(
                    resource_type="workflow", resource_id=binding.workflow_id, actor=actor, cursor=cursor, page_size=100
                )
                rows.extend(page["data"])
                if not page["has_more"]:
                    break
                cursor = page["next_cursor"]
                if len(rows) > 10000 or not cursor:
                    raise ProtocolError("DEPENDENCY_UNAVAILABLE")
            # Only our previous frozen projection owns a removable assignee.
            owned = await self.repository.grant_source(event.tenant_id, p["grant_id"])
            source = next((r for r in rows if owned and r["assignee_id"] == owned), None)
            relevant = [
                r
                for r in rows
                if r["scope"] == "LOCAL" and r["subject"]["type"] == "user" and r["subject"]["id"] == str(uid)
            ]
            if any(r["assignee_id"] != owned and not r["protected"] for r in relevant):
                raise ProtocolError("UNSUPPORTED_PERMISSION")
            changes = []
            if source and (p["operation"] == "REVOKE" or source["model"]["key"] != model):
                if source["protected"] or not source["editable"]:
                    raise ProtocolError("PERMISSION_DENIED")
                changes.append(
                    {
                        "op": "REMOVE",
                        "assignee_id": source["assignee_id"],
                        "expected_assignee_version": source["assignee_version"],
                    }
                )
            if model and not (source and source["model"]["key"] == model):
                models = await api.get_grantable_models(
                    resource_type="workflow", resource_id=binding.workflow_id, actor=actor
                )
                if not any(r["key"] == model and r["active"] for r in models):
                    raise ProtocolError("UNSUPPORTED_PERMISSION")
                changes.append({"op": "ADD", "subject": {"type": "user", "id": str(uid)}, "model_key": model})
        return {
            "mode": "grant",
            "actor_id": actor_uid,
            "decision_actor": p["actor"],
            "user_id": uid,
            "local_tenant_id": tenant,
            "workflow_id": binding.workflow_id,
            "model": model,
            "idempotency_key": key(self.repository.connection_key, event.event_id),
            "request": {
                "idempotency_key": key(self.repository.connection_key, event.event_id),
                "expected_resource_version": context["resource_version"],
                "expected_catalog_release_id": context["catalog_release_id"],
                "changes": changes,
            },
        }

    async def identity_outcome(self, tenant, kind, payload):
        if tenant not in self.config.tenant_bindings:
            return BusinessOutcome("WAITING_MAPPING", "TENANT_MAPPING_REQUIRED")
        refs = {"external_tenant_id": str(self.config.tenant_bindings[tenant])}
        if kind == "identity.role.changed":
            if payload["role_id"] not in self.config.role_bindings:
                return BusinessOutcome("WAITING_MAPPING", "ROLE_MAPPING_REQUIRED")
            if not set(payload["permission_codes"]) <= set(self.config.role_bindings[payload["role_id"]]):
                return BusinessOutcome("REJECTED", "UNSUPPORTED_PERMISSION")
        if "user" in payload:
            if payload["user"]["iss"] != self.sso_config.issuer:
                return BusinessOutcome("REJECTED", "PERMISSION_DENIED")
            uid = self.policy.user_id(tenant, payload["user"])
            if uid is None:
                return BusinessOutcome("WAITING_MAPPING", "USER_MAPPING_REQUIRED")
            refs["external_user_id"] = str(uid)
            if payload["status"] == "ACTIVE":
                await self.person_reader(uid, self.config.tenant_bindings[tenant])
            for rid in payload.get("role_ids", []):
                if rid not in self.config.role_bindings:
                    return BusinessOutcome("WAITING_MAPPING", "ROLE_MAPPING_REQUIRED")
        return BusinessOutcome(references=refs)

    async def validate_snapshot(self, tenant, records):
        if not records:
            return BusinessOutcome()
        users = {key(r["payload"]["user"]) for r in records if r["event_type"] == "identity.user.changed"}
        roles = {r["payload"]["role_id"] for r in records if r["event_type"] == "identity.role.changed"}
        if sum(r["event_type"] == "identity.tenant.changed" for r in records) != 1:
            return BusinessOutcome("REJECTED", "SNAPSHOT_INVALID")
        mappings = {}
        for record in records:
            p, kind = record["payload"], record["event_type"]
            result = await self.identity_outcome(tenant, kind, p)
            if result.status != "APPLIED":
                return result
            if kind in {"identity.tenant.changed", "identity.user.changed"}:
                mappings[self.repository.object_id(tenant, kind, p)] = result.references
            if kind == "identity.member.changed" and (key(p["user"]) not in users or not set(p["role_ids"]) <= roles):
                return BusinessOutcome("REJECTED", "SNAPSHOT_INVALID")
        return BusinessOutcome(mapping_references=mappings)

    async def apply(self, event, plan):
        if plan["mode"] == "shadow":
            return BusinessOutcome("RECEIVED")
        if plan["mode"] == "waiting":
            # Re-prepare with current mappings on the next durable retry.
            return BusinessOutcome("WAITING_MAPPING", plan["code"])
        if plan["mode"] == "identity":
            return await self.identity_outcome(event.tenant_id, event.event_type, event.payload)
        if event.payload["operation"] == "SET":
            await self.policy.stream_ready(event.tenant_id)
            await self.policy.identity(event.tenant_id, event.payload["grantee"]["user"])
        actor = await self._actor(plan["actor_id"], plan["local_tenant_id"])
        api = await self._permission_api()
        with tenant_execution_scope(plan["local_tenant_id"]), projection_scope(plan["workflow_id"]):
            outcome = await api.get_workflow_grant_outcome(
                resource_id=plan["workflow_id"], actor=actor, idempotency_key=plan["idempotency_key"]
            )
            if plan["request"]["changes"] and outcome is None:
                from bisheng.permission.application.resource_api import GrantMutationRequest

                try:
                    await api.mutate_grants(
                        resource_type="workflow",
                        resource_id=plan["workflow_id"],
                        actor=actor,
                        request=GrantMutationRequest.model_validate(plan["request"]),
                    )
                except Exception as exc:
                    # SQL/FGA may have accepted the original operation. Never
                    # construct a new operation/expected version to hide it.
                    logger.warning(
                        "Kunlian grant projection needs lookup event={} error_type={}",
                        event.event_id,
                        type(exc).__name__,
                    )
                outcome = await api.get_workflow_grant_outcome(
                    resource_id=plan["workflow_id"], actor=actor, idempotency_key=plan["idempotency_key"]
                )
            if plan["request"]["changes"] and (outcome is None or outcome[0] != "FINALIZED"):
                raise ProtocolError("DEPENDENCY_UNAVAILABLE")
            # Record our assignee ownership only after FINALIZED; protected
            # creator grants and pre-existing DIRECT sources are never adopted.
            if plan["model"]:
                page = await api.list_grants(
                    resource_type="workflow", resource_id=plan["workflow_id"], actor=actor, cursor=None, page_size=100
                )
                source = next(
                    (
                        r
                        for r in page["data"]
                        if r["subject"]["type"] == "user"
                        and r["subject"]["id"] == str(plan["user_id"])
                        and r["model"]["key"] == plan["model"]
                        and not r["protected"]
                        and r["scope"] == "LOCAL"
                    ),
                    None,
                )
                if source is None:
                    raise ProtocolError("DEPENDENCY_UNAVAILABLE")
                await self.repository.save_grant_source(
                    event.tenant_id, event.payload["grant_id"], source["assignee_id"]
                )
        return BusinessOutcome(
            references={"grant_id": event.payload["grant_id"], "grant_revision": event.payload["revision"]}
        )
