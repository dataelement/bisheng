from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.core.config.kunlian_redis import RedisUserBinding, RedisWorkflowBinding
from bisheng.kunlian_integration.application.business import ManagedWorkflowPolicy, RedisWorkflowBusiness
from bisheng.kunlian_integration.domain.models.redis_v1 import IntegrationObject, IntegrationSnapshot
from bisheng.kunlian_integration.domain.repositories.redis_v1 import digest, key
from bisheng.kunlian_integration.domain.schemas.protocol import Event, ProtocolError
from test.kunlian_integration.test_delivery import ingest
from test.kunlian_integration.test_protocol import event

USER = {"iss": "https://id.example", "sub": "alice"}
WORKFLOW = "a" * 32


async def object_in(store, kind, payload, *, domain="IDENTITY", sequence=0, status="APPLIED"):
    async with store.transaction() as (session, _):
        obj = IntegrationObject(
            id=store.object_id("demo-tenant", kind, payload),
            connection_key=store.connection_key,
            external_tenant_id="demo-tenant",
            domain=domain,
            event_type=kind,
            revision=int(payload["revision"]),
            sequence=sequence,
            payload=payload,
            digest=digest(payload),
            status=status,
        )
        session.add(obj)


def grant_payload(grant_id="g1", revision="1", operation="SET"):
    return {
        "grant_id": grant_id,
        "revision": revision,
        "operation": operation,
        "actor": USER,
        "grantee": {"kind": "USER", "user": USER},
        "resource": {"resource_type": "WORKFLOW", "resource_id": WORKFLOW, "version_id": "23"},
        "permission": {
            "actions": ["VIEW", "EXECUTE"],
            "execution_operation_ids": ["invoke"],
            "data_scope": {"kind": "NONE"},
        }
        if operation == "SET"
        else None,
        "decision_id": "00000000-0000-0000-0000-000000000001",
    }


async def setup_policy(store, registration):
    conf = registration.model_copy(
        update={
            "mode": "managed",
            "legacy_identity_writes_frozen": True,
            "user_bindings": [
                RedisUserBinding(tenant_id="demo-tenant", issuer=USER["iss"], subject="alice", local_user_id=5)
            ],
            "workflows": [
                RedisWorkflowBinding(
                    tenant_id="demo-tenant",
                    workflow_id=WORKFLOW,
                    grant_models={"EXECUTE|VIEW": "app_executor"},
                    projection_user_id=11,
                )
            ],
        }
    )
    policy = ManagedWorkflowPolicy(conf, store, person_reader=AsyncMock())
    await object_in(store, "identity.tenant.changed", event()["payload"])
    await object_in(
        store, "identity.user.changed", {"user": USER, "revision": "1", "display_name": "e2e-alice", "status": "ACTIVE"}
    )
    await object_in(
        store, "identity.member.changed", {"user": USER, "revision": "1", "status": "ACTIVE", "role_ids": []}
    )
    await object_in(
        store,
        "catalog.resource.changed",
        {
            "resource_type": "WORKFLOW",
            "resource_id": WORKFLOW,
            "revision": "1",
            "display_name": "e2e-workflow",
            "status": "PUBLISHED",
            "version_id": "23",
            "supported_actions": ["VIEW", "EXECUTE"],
            "operations": [{"operation_id": "invoke", "effect": "READ_ONLY", "execution_modes": ["USER"]}],
            "data_mode": "NONE",
            "data_scopes": [],
        },
        domain="CATALOG",
    )
    async with store.transaction() as (session, state):
        state.peer_checkpoint_at = store.now[0]
        session.add(state)
        for domain in ("IDENTITY", "CATALOG"):
            session.add(
                IntegrationSnapshot(
                    id=key(domain),
                    connection_key=store.connection_key,
                    external_tenant_id="demo-tenant",
                    snapshot_id="00000000-0000-0000-0000-000000000001",
                    domain=domain,
                    baseline=0,
                    started_sequence=1,
                    status="APPLIED",
                )
            )
    return conf, policy


@pytest.mark.parametrize(
    ("model", "model_actions", "workflow_actions", "allowed"),
    [
        ("viewer", ("download", "use"), ("use", "edit"), True),
        ("editor", ("download", "use", "edit"), ("use", "edit"), False),
        ("app_executor", ("use",), ("edit",), False),
    ],
)
async def test_grant_models_respect_effective_workflow_actions(
    store, registration, monkeypatch, model, model_actions, workflow_actions, allowed
):
    """AC-05: shared models neither reject file-only actions nor grant disabled Workflow actions."""
    from bisheng.permission.application import access

    conf, policy = await setup_policy(store, registration)
    conf.workflows[0].grant_models = {"EXECUTE|VIEW": model}
    runtime = SimpleNamespace(
        current_catalog=AsyncMock(
            return_value=SimpleNamespace(
                models=[
                    SimpleNamespace(snapshot=SimpleNamespace(model_key=model, active=True, action_codes=model_actions))
                ]
            )
        ),
        effective_actions=AsyncMock(return_value=workflow_actions),
    )
    monkeypatch.setattr(access, "get_f048_runtime", AsyncMock(return_value=runtime))
    api = AsyncMock()
    api.get_context.return_value = {
        "projection_state": "CURRENT",
        "can_manage_permission": True,
        "resource_version": 1,
        "catalog_release_id": 1,
    }
    api.list_grants.return_value = {"data": [], "has_more": False, "next_cursor": None}
    api.get_grantable_models.return_value = [{"key": model, "active": True}]
    business = RedisWorkflowBusiness(
        SimpleNamespace(redis_v1=conf),
        store,
        permissions=api,
        actor_reader=AsyncMock(return_value=SimpleNamespace(user_id=11, tenant_id=2)),
        person_reader=AsyncMock(),
    )
    business.policy = policy
    value = Event.model_validate(event(kind="access.grant.changed", payload=grant_payload()))

    if allowed:
        plan = await business.prepare(value, None)
        assert plan["request"]["changes"] == [{"op": "ADD", "subject": {"type": "user", "id": "5"}, "model_key": model}]
    else:
        with pytest.raises(ProtocolError, match="UNSUPPORTED_PERMISSION"):
            await business.prepare(value, None)
        api.get_context.assert_not_awaited()
    api.mutate_grants.assert_not_awaited()
    runtime.effective_actions.assert_awaited_once_with("workflow")


async def test_pending_revocation_blocks_native_access_before_business_projection(store, registration):
    _, policy = await setup_policy(store, registration)
    await object_in(store, "access.grant.changed", grant_payload(), domain="GRANT")
    actor = SimpleNamespace(tenant_id=2, subject_type="user", user_id=5, super_admin=True)
    assert await policy.allows(actor=actor, resource_type="workflow", resource_id=WORKFLOW, action="use")
    await ingest(store, event(1, "access.grant.changed", grant_payload(revision="2", operation="REVOKE")))
    assert not await policy.allows(actor=actor, resource_type="workflow", resource_id=WORKFLOW, action="use")
    assert not await policy.allows(
        actor=actor, resource_type="workflow", resource_id=WORKFLOW, action="manage_permission"
    )


@pytest.mark.parametrize("age", [-6, -5, -1, 0, 120, 121])
async def test_peer_checkpoint_clock_skew_keeps_expiry_and_future_bounds(store, registration, age):
    _, policy = await setup_policy(store, registration)
    async with store.transaction() as (session, state):
        state.peer_checkpoint_at = store.now[0] - age
        session.add(state)
    if -5 <= age <= 120:
        await policy.stream_ready("demo-tenant")
    else:
        with pytest.raises(ProtocolError, match="DEPENDENCY_UNAVAILABLE"):
            await policy.stream_ready("demo-tenant")


async def test_checkpoint_age_gap_and_local_disabled_identity_fail_closed(store, registration):
    _, policy = await setup_policy(store, registration)
    await object_in(store, "access.grant.changed", grant_payload(), domain="GRANT")
    await policy.require_grant("demo-tenant", USER, WORKFLOW, "EXECUTE")
    store.now[0] += 121
    with pytest.raises(ProtocolError, match="DEPENDENCY_UNAVAILABLE"):
        await policy.require_grant("demo-tenant", USER, WORKFLOW, "EXECUTE")
    store.now[0] -= 121
    await ingest(store, event(2))
    with pytest.raises(ProtocolError, match="SEQUENCE_GAP"):
        await policy.require_grant("demo-tenant", USER, WORKFLOW, "EXECUTE")


async def test_second_grant_id_for_same_stable_boundary_is_rejected(store, registration):
    conf, _ = await setup_policy(store, registration)
    await object_in(store, "access.grant.changed", grant_payload(), domain="GRANT")
    business = RedisWorkflowBusiness(SimpleNamespace(redis_v1=conf), store)
    with pytest.raises(ProtocolError, match="EVENT_CONFLICT"):
        await business.prepare(
            Event.model_validate(event(kind="access.grant.changed", payload=grant_payload("g2"))), None
        )


async def test_applied_requires_finalized_f048_and_preserves_frozen_operation(store, registration):
    conf, policy = await setup_policy(store, registration)
    await object_in(store, "access.grant.changed", grant_payload(), domain="GRANT", status="PENDING")
    api = AsyncMock()
    api.get_workflow_grant_outcome.return_value = ("PROJECTING", None)
    business = RedisWorkflowBusiness(
        SimpleNamespace(redis_v1=conf),
        store,
        permissions=api,
        actor_reader=AsyncMock(return_value=SimpleNamespace()),
        person_reader=AsyncMock(),
    )
    business.policy = policy
    plan = {
        "mode": "grant",
        "actor_id": 5,
        "user_id": 5,
        "local_tenant_id": 2,
        "workflow_id": WORKFLOW,
        "idempotency_key": "original-operation",
        "model": None,
        "request": {"changes": [{"op": "ADD"}]},
    }
    with pytest.raises(ProtocolError, match="DEPENDENCY_UNAVAILABLE"):
        await business.apply(Event.model_validate(event(kind="access.grant.changed", payload=grant_payload())), plan)
    api.mutate_grants.assert_not_awaited()
    api.get_workflow_grant_outcome.return_value = ("FINALIZED", 7)
    assert (
        await business.apply(Event.model_validate(event(kind="access.grant.changed", payload=grant_payload())), plan)
    ).status == "APPLIED"


async def test_f048_identity_shortcut_does_not_bypass_business_constraint(monkeypatch):
    from bisheng.permission.application import business_authorization as auth
    from bisheng.permission.application import business_constraints as constraints

    monkeypatch.setattr(constraints, "_constraints", {"e2e": AsyncMock(return_value=False)})
    actor = SimpleNamespace(super_admin=True, data_scope="ALL")
    assert not await auth.check_business_action(
        SimpleNamespace(), resource_type="workflow", resource_id=WORKFLOW, action="use", actor=actor
    )


async def test_frozen_projection_survives_restart_and_unknown_f048_response(store, registration):
    """AC-05: durable original plan, technical executor and FINALIZED lookup."""
    from bisheng.kunlian_integration.domain.services.adapter import RedisV1Adapter

    conf, policy = await setup_policy(store, registration)
    payload = {**grant_payload(), "actor": {"iss": USER["iss"], "sub": "kunlian-decision-operator"}}
    value = Event.model_validate(event(kind="access.grant.changed", payload=payload))
    await ingest(store, value.model_dump())
    iid, fence, _, _ = await store.claim()
    previous, proceed = await store.prepare_object(iid, fence, value)
    assert proceed and previous is None
    api = AsyncMock()
    api.get_context.return_value = {
        "projection_state": "CURRENT",
        "can_manage_permission": True,
        "resource_version": 1,
        "catalog_release_id": 1,
    }
    source = {
        "assignee_id": "7",
        "assignee_version": 1,
        "subject": {"type": "user", "id": "5"},
        "model": {"key": "app_executor"},
        "protected": False,
        "scope": "LOCAL",
        "editable": True,
    }
    api.list_grants.side_effect = [
        {"data": [], "has_more": False, "next_cursor": None},
        {"data": [source], "has_more": False, "next_cursor": None},
    ]
    api.get_grantable_models.return_value = [{"key": "app_executor", "active": True}]
    actor_reader = AsyncMock(return_value=SimpleNamespace(user_id=11, tenant_id=2))
    business = RedisWorkflowBusiness(
        SimpleNamespace(redis_v1=conf),
        store,
        permissions=api,
        actor_reader=actor_reader,
        person_reader=AsyncMock(),
        model_actions=AsyncMock(return_value={"use"}),
    )
    business.policy = policy
    plan = await business.prepare(value, None)
    assert plan["actor_id"] == 11 and plan["decision_actor"] == payload["actor"]
    assert await store.freeze_plan(iid, fence, plan)
    # Crash before any FGA dispatch. Another worker reuses the same frozen plan.
    store.now[0] += 61
    api.get_workflow_grant_outcome.side_effect = [None, ("FINALIZED", 2)]
    api.mutate_grants.side_effect = TimeoutError("unknown original result")
    adapter = RedisV1Adapter(conf, store, AsyncMock(), business)
    assert await adapter.process_one()
    request = api.mutate_grants.await_args.kwargs["request"]
    assert request.idempotency_key == plan["idempotency_key"]
    assert request.expected_resource_version == 1
    assert (await store.get_object("demo-tenant", "access.grant.changed", payload)).status == "APPLIED"
    assert await store.grant_source("demo-tenant", "g1") == "7"
