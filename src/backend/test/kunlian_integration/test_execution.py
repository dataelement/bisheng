import hashlib
import hmac
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr
from starlette.requests import Request

from bisheng.kunlian_integration.application.execution import (
    ExecutionAdmission,
    canonical_strings,
    request_digest,
    verify_gateway_peer,
)
from bisheng.kunlian_integration.domain.clients.execution import introspect_execution
from bisheng.kunlian_integration.domain.schemas.protocol import ExecutionActive, ProtocolError

USER = {"iss": "https://id.example", "sub": "alice"}


def claims(**changes):
    return {
        "active": True,
        "token_kind": "integration_execution",
        "purpose": "INVOKE",
        "iss": "https://id.example",
        "aud": "workflow-client",
        "iat": 1800000000,
        "exp": 1800000120,
        "integration_id": "bisheng-workflow",
        "tenant_id": "demo-tenant",
        "sender_client_id": "sender",
        "cnf": {"x5t#S256": "a" * 43},
        "actor": USER,
        "principal": {"kind": "USER", "user": USER},
        "mode": "USER",
        "agent_id": "agent",
        "agent_version_id": "agent-v1",
        "run_id": "run-1",
        "call_id": "call-1",
        "resource_type": "WORKFLOW",
        "resource_id": "a" * 32,
        "version_id": "23",
        "operation_id": "invoke",
        "action": "EXECUTE",
        "grant_id": "grant-1",
        "grant_revision": "1",
        "data_scope": {"kind": "NONE"},
        "approval_id": None,
        "request_sha256": request_digest("a" * 32, "23", "invoke", {"q": "hello"}),
        **changes,
    }


def http_request(headers=None, peer="10.0.0.2"):
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v2/workflow/invoke",
            "raw_path": b"/api/v2/workflow/invoke",
            "query_string": b"",
            "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
            "client": (peer, 443),
        }
    )


def test_canonicalization_uses_utf16_order_and_preserves_unicode():
    assert canonical_strings({"\ue000": "last", "😀": "first"}) == '{"😀":"first","\ue000":"last"}'.encode()
    with pytest.raises(ProtocolError):
        request_digest("a", "1", "invoke", {"x": 1})
    with pytest.raises(ProtocolError):
        request_digest("a", "1", "invoke", {"\ud800": "x"})


async def test_introspection_is_basic_form_and_raw_oauth_only():
    credentials = SimpleNamespace(
        client_id="client",
        client_secret=SecretStr("e2e-synthetic-secret"),
        oidc_token_url="https://id.example/oidc/token",
    )
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=claims())

    result = await introspect_execution("opaque", credentials, transport=httpx.MockTransport(handler))
    assert result.call_id == "call-1"
    assert seen[0].url.path == "/oidc/introspect"
    assert seen[0].headers["Authorization"].startswith("Basic ")
    assert seen[0].content == b"token=opaque"
    assert "cookie" not in seen[0].headers
    for response in (
        {"active": False},
        {"data": claims()},
        {**claims(), "active": "true"},
        {**claims(), "purpose": "QUERY"},
    ):
        with pytest.raises(ProtocolError):
            await introspect_execution(
                "opaque",
                credentials,
                transport=httpx.MockTransport(lambda _, body=response: httpx.Response(200, json=body)),
            )


def test_mtls_attestation_binds_sender_token_path_time_and_trusted_peer(registration):
    conf = registration.model_copy(
        update={"gateway_networks": ["10.0.0.0/24"], "gateway_proof_secret_reference": "env:KL_PROOF"}
    )
    ts, thumb, token, secret = "1800000000", "a" * 43, "opaque", "e2e-synthetic-proof-secret-000000000"
    message = "\n".join((ts, "POST", "/api/v2/workflow/invoke", hashlib.sha256(token.encode()).hexdigest(), thumb))
    headers = {
        "X-Kunlian-Execution-Token": token,
        "X-Kunlian-Peer-Timestamp": ts,
        "X-Kunlian-Peer-Thumbprint": thumb,
        "X-Kunlian-Peer-Signature": hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest(),
    }
    assert (
        verify_gateway_peer(http_request(headers), token, conf, now=1800000000, secret_reader=lambda _: secret) == thumb
    )
    for request, submitted, now in [
        (http_request(headers, "203.0.113.1"), token, 1800000000),
        (http_request(headers), "different-token", 1800000000),
        (http_request(headers), token, 1800000031),
    ]:
        with pytest.raises(ProtocolError):
            verify_gateway_peer(request, submitted, conf, now=now, secret_reader=lambda _: secret)


async def setup_admission(store, registration):
    from bisheng.core.config.kunlian_redis import RedisUserBinding, RedisWorkflowBinding

    conf = registration.model_copy(
        update={
            "mode": "managed",
            "execution_enabled": True,
            "execution_audience": "workflow-client",
            "execution_sender_thumbprints": {"sender": ["a" * 43]},
            "workflows": [RedisWorkflowBinding(tenant_id="demo-tenant", workflow_id="a" * 32)],
            "user_bindings": [
                RedisUserBinding(tenant_id="demo-tenant", issuer=USER["iss"], subject=USER["sub"], local_user_id=5)
            ],
        }
    )
    introspector = AsyncMock(return_value=ExecutionActive.model_validate(claims()))
    admission = ExecutionAdmission(
        SimpleNamespace(redis_v1=conf, issuer=USER["iss"], introspection_timeout_seconds=2),
        store,
        introspector=introspector,
        peer_verifier=lambda *_a, **_kw: "a" * 43,
        clock=store.clock,
    )
    admission.policy.identity = AsyncMock(return_value=5)
    admission.policy.require_grant = AsyncMock()
    return admission


async def test_same_call_id_cannot_change_actor_approval_or_arguments(store, registration):
    admission = await setup_admission(store, registration)
    native = SimpleNamespace(user_id=5, tenant_id=2)
    body = {"workflow_id": "a" * 32, "workflow_version_id": "23", "input": {"q": "hello"}}
    first = await admission.admit(http_request({"X-Kunlian-Execution-Token": "opaque"}), native, body, "call-1", None)
    assert (await admission.admit(http_request(), native, body, "call-1", None))[1] == first[1]
    admission.introspector.return_value = ExecutionActive.model_validate(claims(approval_id="changed-approval"))
    with pytest.raises(ProtocolError, match="EVENT_CONFLICT"):
        await admission.admit(http_request(), native, body, "call-1", None)


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"aud": "wrong"}, "PERMISSION_DENIED"),
        ({"exp": 1800000000, "iat": 1799999900}, "PERMISSION_DENIED"),
        ({"version_id": "24"}, "PERMISSION_DENIED"),
        ({"resource_id": "b" * 32}, "PERMISSION_DENIED"),
        ({"request_sha256": "b" * 64}, "EVENT_CONFLICT"),
        ({"data_scope": {"kind": "PROFILE", "scope_id": "restricted"}}, "INVALID_DATA_SCOPE"),
    ],
)
async def test_execution_rejects_wrong_binding_before_reserving_call(store, registration, changes, code):
    admission = await setup_admission(store, registration)
    admission.introspector.return_value = ExecutionActive.model_validate(claims(**changes))
    with pytest.raises(ProtocolError, match=code):
        await admission.admit(
            http_request(),
            SimpleNamespace(user_id=5, tenant_id=2),
            {"workflow_id": "a" * 32, "workflow_version_id": "23", "input": {"q": "hello"}},
            "call-1",
            None,
        )
