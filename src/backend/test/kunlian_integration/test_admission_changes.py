from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from bisheng.core.config.kunlian_redis import KunlianRedisConf
from bisheng.kunlian_integration.application.business import RedisWorkflowBusiness
from bisheng.kunlian_integration.domain.models.redis_v1 import IntegrationObject
from bisheng.kunlian_integration.domain.repositories.redis_v1 import digest
from bisheng.kunlian_integration.domain.schemas.protocol import ProtocolError
from bisheng.kunlian_integration.domain.services.adapter import RedisV1Adapter
from bisheng.open_endpoints.api.endpoints import kunlian_workflow_candidate as endpoint
from test.kunlian_integration.test_authorization import USER, object_in, setup_policy
from test.kunlian_integration.test_delivery import ingest
from test.kunlian_integration.test_protocol import event


async def test_role_permission_change_recomputes_admission(store, registration):
    conf, policy = await setup_policy(store, registration)
    conf = conf.model_copy(update={"role_bindings": {"r1": ["workflow.read"]}})
    policy.config = conf
    role = {
        "role_id": "r1",
        "revision": "1",
        "code": "member",
        "display_name": "e2e-role",
        "status": "ACTIVE",
        "permission_codes": ["workflow.read"],
    }
    await object_in(store, "identity.role.changed", role)
    member = await store.get_object("demo-tenant", "identity.member.changed", {"user": USER})
    async with store.transaction() as (session, _):
        stored = await session.get(IntegrationObject, member.id)
        stored.payload = {**stored.payload, "role_ids": ["r1"]}
        stored.digest = digest(stored.payload)
        session.add(stored)
    assert await policy.identity("demo-tenant", USER) == 5
    business = RedisWorkflowBusiness(SimpleNamespace(redis_v1=conf), store, person_reader=AsyncMock())
    await ingest(store, event(1, "identity.role.changed", {**role, "revision": "2", "permission_codes": []}))
    await RedisV1Adapter(conf, store, AsyncMock(), business).process_one()
    with pytest.raises(ProtocolError, match="PERMISSION_DENIED"):
        await policy.identity("demo-tenant", USER)


def test_root_tenant_cannot_become_a_managed_external_scope(registration):
    data = registration.model_dump()
    data.update(mode="managed", legacy_identity_writes_frozen=True, tenant_bindings={"demo-tenant": 1})
    with pytest.raises(ValidationError, match="control/root tenant"):
        KunlianRedisConf.model_validate(data)


async def test_oversized_v1_body_rejected_before_authentication(monkeypatch):
    native_auth = AsyncMock()
    monkeypatch.setattr(endpoint, "_authenticate_candidate", native_auth)
    app = FastAPI()
    app.include_router(endpoint.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        response = await client.post(
            "/api/v2/workflow/invoke", content=b"x" * (65536 + 1), headers={"X-Kunlian-Execution-Token": "e2e-fixture"}
        )
    assert response.status_code == 413
    native_auth.assert_not_awaited()


async def test_disabling_transport_does_not_release_managed_permissions(store, registration):
    from bisheng.common.errcode.sso_sync import KunlianDependencyUnavailableError
    from bisheng.kunlian_integration.application.composition import identity_admission
    from test.kunlian_integration.test_authorization import WORKFLOW, grant_payload

    conf, policy = await setup_policy(store, registration)
    await object_in(store, "access.grant.changed", grant_payload(), domain="GRANT")
    actor = SimpleNamespace(tenant_id=2, subject_type="user", user_id=5)
    assert await policy.allows(actor=actor, resource_type="workflow", resource_id=WORKFLOW, action="use")
    policy.config = conf.model_copy(update={"enabled": False})
    assert not await policy.allows(actor=actor, resource_type="workflow", resource_id=WORKFLOW, action="use")
    reader = identity_admission(SimpleNamespace(redis_v1=policy.config))
    assert reader is not None
    with pytest.raises(KunlianDependencyUnavailableError):
        await reader("demo-tenant", USER["iss"], USER["sub"])


async def test_inbound_workflow_audience_is_separate_from_outgoing_agent(registration, monkeypatch):
    from bisheng.workflow.domain.clients.kunlian_resources import WorkflowExecutionIntrospection
    from test.kunlian_integration.test_execution import http_request

    conf = registration.model_copy(update={"mode": "managed"})
    client = SimpleNamespace(
        client_id="workflow-client", client_secret=None, oidc_token_url="https://id.example/oidc/token"
    )
    settings = SimpleNamespace(
        sso_sync=SimpleNamespace(kunlian=SimpleNamespace(connection_id="sso", redis_v1=conf)),
        get_workflow_conf=lambda: SimpleNamespace(
            platform_agent=SimpleNamespace(
                oidc_token_url=client.oidc_token_url,
                resource_audience="outgoing-agent-client",
                list_timeout_seconds=2,
            )
        ),
    )
    monkeypatch.setattr(endpoint, "settings", settings)
    monkeypatch.setattr(endpoint, "resolve_kunlian_client_credentials_material", AsyncMock(return_value=client))
    introspection = AsyncMock(
        return_value=WorkflowExecutionIntrospection("native-context", "alice", external_tenant_id="demo-tenant")
    )
    monkeypatch.setattr(endpoint, "introspect_workflow_execution_token", introspection)
    monkeypatch.setattr(
        endpoint, "_resolve_candidate_user", AsyncMock(return_value=(SimpleNamespace(user_id=5, tenant_id=2), "sso"))
    )
    request = http_request({"Authorization": "Bearer native-fixture"})
    request.scope["app"] = SimpleNamespace()
    await endpoint._authenticate_candidate(request)
    assert introspection.await_args.kwargs["expected_audience"] == "workflow-client"


async def test_legacy_adapter_preserves_removed_identity_checks(monkeypatch):
    from contextlib import asynccontextmanager

    from bisheng.common.errcode.open_api import OpenApiRemovedIdentityInputError
    from test.kunlian_integration.test_execution import http_request

    @asynccontextmanager
    async def application_context(**arguments):
        assert arguments["authorization"] == "Bearer native-fixture"
        await arguments["before_identity_check"]()
        yield "original-principal"

    monkeypatch.setattr(endpoint, "open_api_access_context", application_context)
    request = http_request({"Authorization": "Bearer native-fixture"})
    async with endpoint._legacy_open_api_context(request, {"workflow_id": "a" * 32}) as principal:
        assert principal == "original-principal"
    with pytest.raises(OpenApiRemovedIdentityInputError):
        async with endpoint._legacy_open_api_context(request, {"workflow_id": "a" * 32, "user_id": 99}):
            pytest.fail("forbidden legacy identity was admitted")
    assert request.scope["open_api_error_code"] == OpenApiRemovedIdentityInputError.Code
