from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from bisheng.kunlian_integration.application import execution
from bisheng.open_endpoints.api.endpoints import kunlian_workflow_candidate as endpoint
from bisheng.workflow.domain.schemas.kunlian_workflow_invocation import RunError, RunSubject
from test.kunlian_integration.test_execution import setup_admission


async def test_native_auth_plus_v1_admission_reuses_one_durable_call(store, registration, monkeypatch):
    """AC-06: ASGI parsing/admission/call DB, simulated native run boundary."""
    admission = await setup_admission(store, registration)
    subject = RunSubject(tenant_id=2, connection_id="native-sso", user_id=5)
    monkeypatch.setattr(
        endpoint,
        "_authenticate_candidate",
        AsyncMock(return_value=(subject, SimpleNamespace(context_id="native-context"))),
    )
    monkeypatch.setattr(endpoint, "resolve_kunlian_client_credentials_material", AsyncMock(return_value=None))
    monkeypatch.setattr(endpoint, "execution_admission", lambda: admission)
    monkeypatch.setattr(execution, "execution_admission", lambda: admission)
    monkeypatch.setattr(
        endpoint,
        "settings",
        SimpleNamespace(
            get_workflow_conf=lambda: SimpleNamespace(
                platform_agent=SimpleNamespace(oidc_token_url="https://id.example/oidc/token")
            ),
            sso_sync=SimpleNamespace(kunlian=SimpleNamespace(redis_v1=admission.config)),
        ),
    )
    created = []

    class NativeRuns:
        async def submit(self, subject, operation_key, request, **options):
            row = SimpleNamespace(
                session_id="e2e-v1-session",
                workflow_id=request.workflow_id,
                workflow_version_id=23,
                status="QUEUED",
                material=options["extra_material"],
                connection_id=subject.connection_id,
                user_id=subject.user_id,
            )
            created.append(row)
            return row, True

        async def query(self, subject, session_id):
            row = created[0]
            if (
                subject.connection_id != row.connection_id
                or subject.user_id != row.user_id
                or session_id != row.session_id
            ):
                raise RunError("SESSION_NOT_FOUND")
            return row

        async def lookup_operation(self, subject, operation_key):
            assert operation_key == "call-1"
            return await self.query(subject, "e2e-v1-session")

    monkeypatch.setattr(endpoint, "_build_candidate_runtime_service", AsyncMock(return_value=NativeRuns()))
    app = FastAPI()
    app.include_router(endpoint.router)
    body = {"workflow_id": "a" * 32, "workflow_version_id": "23", "input": {"q": "hello"}}
    headers = {
        "Authorization": "Bearer native-fixture",
        "X-Kunlian-Execution-Token": "opaque-fixture",
        "Idempotency-Key": "call-1",
    }
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        first = await client.post("/api/v2/workflow/invoke", json=body, headers=headers)
        assert first.status_code == 202
        assert first.json()["status_code"] == 200
        assert first.json()["data"]["operation_key"] == "call-1"
        replay = await client.post("/api/v2/workflow/invoke", json=body, headers=headers)
        assert replay.status_code == 200 and replay.json()["data"]["session_id"] == first.json()["data"]["session_id"]
        assert len(created) == 1
        conflict = await client.post(
            "/api/v2/workflow/invoke", json={**body, "input": {"q": "changed"}}, headers=headers
        )
        assert conflict.status_code == 409
        assert len(created) == 1
        denied = await client.get("/api/v2/workflow/invocations/call-1", headers=headers)
        assert denied.status_code == 403
        queried = await client.get(
            "/api/v2/workflow/invocations/call-1", headers={"Authorization": "Bearer native-query-fixture"}
        )
        assert queried.status_code == 200
        assert queried.json()["data"]["session_id"] == "e2e-v1-session"


async def test_missing_v1_proof_does_not_create_call(store, registration):
    from bisheng.kunlian_integration.domain.schemas.protocol import ProtocolError
    from test.kunlian_integration.test_execution import http_request

    admission = await setup_admission(store, registration)
    admission.peer_verifier = execution.verify_gateway_peer
    with pytest.raises(ProtocolError):
        await admission.admit(http_request(), SimpleNamespace(user_id=5, tenant_id=2), {}, "call-1", None)
    assert await store.get_call("demo-tenant", "call-1") is None
