"""AC-03, AC-04, AC-05, AC-20..23, AC-38, AC-41: authenticated metadata HTTP."""

from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, Request

from bisheng.common.errcode.dsh import DshInvalidAccessTokenError
from bisheng.core.context.tenant import get_current_tenant_id, tenant_execution_scope
from bisheng.dsh.api.endpoints import usage_telemetry as endpoint
from bisheng.dsh.domain.services.access import DshPrincipal
from bisheng.telemetry.domain.services.client_usage_ingest import ClientUsageIngestService

PATH = "/api/v1/dsh/telemetry/events"
EVENT = {
    "event_type": "dsh_user_submission",
    "submission_id": "e2e-client-usage-request",
    "agent_session_id": "e2e-client-usage-root",
    "accepted_at_ms": 1796092800123,
}


@pytest.fixture
async def harness(monkeypatch):
    calls = []

    class Writer:
        async def log_event(self, user_id, event_type, trace_id, event_data, **kwargs):
            calls.append((user_id, event_type, event_data, kwargs, get_current_tenant_id()))
            return True

    async def principal(request: Request):
        if request.headers.get("authorization") != "Bearer e2e-client-usage":
            raise DshInvalidAccessTokenError()
        return DshPrincipal(tenant_id="6", user_id="42", session_id="e2e-client-usage-session")

    monkeypatch.setattr(endpoint, "settings", SimpleNamespace(client_usage_telemetry=SimpleNamespace(enabled=True)))
    app = FastAPI()
    app.include_router(endpoint.router, prefix="/api/v1")
    app.dependency_overrides[endpoint.desktop_principal] = principal
    app.dependency_overrides[endpoint.usage_ingest_service] = lambda: ClientUsageIngestService(Writer())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        yield client, calls


async def test_accepted_metadata_uses_verified_identity_and_queued_semantics(harness):
    client, calls = harness
    with tenant_execution_scope(1):
        response = await client.post(
            PATH, headers={"authorization": "Bearer e2e-client-usage"}, json={"version": 1, "events": [EVENT, EVENT]}
        )
        assert get_current_tenant_id() == 1
    assert response.status_code == 200
    assert response.json()["data"] == {"accepted_count": 2, "ingest_status": "queued"}
    assert len(calls) == 2
    assert all(c[0] == 42 and c[3]["tenant_id"] == 6 and c[4] == 6 for c in calls)
    assert calls[0][3]["event_id"] == calls[1][3]["event_id"]
    assert calls[0][3]["occurred_at_ms"] == 1796092800123


@pytest.mark.parametrize(
    "extra", [{"tenant_id": 1}, {"user_id": 9}, {"text": "private-sentinel"}, {"arguments": {"private-sentinel": True}}]
)
async def test_identity_and_content_are_rejected_without_echo(harness, extra):
    client, calls = harness
    response = await client.post(
        PATH, headers={"authorization": "Bearer e2e-client-usage"}, json={"version": 1, "events": [{**EVENT, **extra}]}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "usage_invalid_events"
    assert "private-sentinel" not in response.text and not calls


async def test_requires_desktop_auth_before_accepting_payload(harness):
    client, calls = harness
    response = await client.post(PATH, json={"version": 1, "events": [EVENT]})
    assert response.status_code == 401 and not calls


async def test_streaming_and_batch_budgets(harness):
    client, calls = harness
    headers = {"authorization": "Bearer e2e-client-usage", "content-type": "application/json"}
    for payload in [{"version": 1, "events": [EVENT] * 33}, {"unused": "x" * 262144}]:
        response = await client.post(PATH, headers=headers, json=payload)
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "usage_payload_too_large"
    assert not calls


async def test_duplicate_json_keys_and_disabled_collection_fail_closed(harness, monkeypatch):
    client, calls = harness
    response = await client.post(
        PATH,
        headers={"authorization": "Bearer e2e-client-usage", "content-type": "application/json"},
        content='{"version":1,"version":2,"events":[]}',
    )
    assert response.status_code == 400 and not calls
    monkeypatch.setattr(endpoint.settings.client_usage_telemetry, "enabled", False)
    response = await client.post(
        PATH, headers={"authorization": "Bearer e2e-client-usage"}, json={"version": 1, "events": [EVENT]}
    )
    assert response.status_code == 503 and not calls
