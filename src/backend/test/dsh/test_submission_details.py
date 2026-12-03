"""F002 覆盖 AC: AC-11, AC-12, AC-14, AC-17, AC-19, AC-21, AC-28."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fastapi import FastAPI

from bisheng.common.errcode.dsh import DshInvalidAccessTokenError
from bisheng.common.errcode.telemetry import UsageScopeDeniedError
from bisheng.common.telemetry.tenant_scope import TelemetryReadScope
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.constants import AdminRole
from bisheng.dsh.api.endpoints import usage_analytics as endpoint
from test.fixtures.submission_details import parameters

PATH = "/api/v1/dsh/usage-analytics/submissions/query"


@pytest.fixture
async def harness():
    app = FastAPI()
    app.include_router(endpoint.router, prefix="/api/v1")
    service = AsyncMock(
        return_value={
            "data": [{"query_text": "本次正文", "has_attachment": True}],
            "total": 1,
            "has_more": False,
            "next_cursor": None,
        }
    )
    app.dependency_overrides[endpoint.submission_read_context] = lambda: (TelemetryReadScope(6), 100)
    app.dependency_overrides[endpoint.submission_query_service] = lambda: service
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        yield app, client, service


async def test_route_uses_verified_tenant_reader_and_no_store(harness):
    _, client, service = harness
    response = await client.post(PATH, json=parameters())
    assert response.status_code == 200
    assert response.json()["data"]["data"][0] == {"query_text": "本次正文", "has_attachment": True}
    scope, reader, query = service.call_args.args
    assert scope.tenant_id == 6 and reader == 100 and query.limit == 2
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("changes", [{"tenant_id": 2}, {"query_text": "private-sentinel"}, {"cursor": "x" * 4097}])
async def test_untrusted_parameters_are_not_echoed_or_forwarded(harness, changes):
    _, client, service = harness
    response = await client.post(PATH, json={**parameters(), **changes})
    assert response.status_code == 400 and response.json()["error"]["code"] == "usage_invalid_query"
    assert "private-sentinel" not in response.text
    service.assert_not_called()


@pytest.mark.parametrize("error,status", [(UsageScopeDeniedError, 403), (DshInvalidAccessTokenError, 401)])
async def test_read_denied_before_query(harness, error, status):
    app, client, service = harness

    async def denied():
        raise error()

    app.dependency_overrides[endpoint.submission_read_context] = denied
    response = await client.post(PATH, json=parameters())
    assert response.status_code == status and "data" not in response.json()
    service.assert_not_called()


async def test_shared_management_policy_rejects_narrow_actor_before_admin(monkeypatch):
    user = SimpleNamespace(user_id=100, tenant_id=6, is_admin=Mock(return_value=True))
    monkeypatch.setattr(endpoint.UserPayload, "get_login_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        endpoint,
        "resolve_permission_actor",
        AsyncMock(return_value=SimpleNamespace(subject_type="user", data_scope="personal", super_admin=True)),
    )
    with tenant_execution_scope(6), pytest.raises(UsageScopeDeniedError):
        await endpoint.submission_read_context(object())
    user.is_admin.assert_not_called()


@pytest.mark.parametrize("global_super", [False, True])
async def test_shared_management_policy_keeps_selected_scope_and_reader(monkeypatch, global_super):
    user = endpoint.UserPayload(
        user_id=100, tenant_id=1, user_role=[] if global_super else [AdminRole], is_global_super=global_super
    )
    monkeypatch.setattr(endpoint.UserPayload, "get_login_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        endpoint,
        "resolve_permission_actor",
        AsyncMock(return_value=SimpleNamespace(subject_type="user", data_scope=endpoint.DATA_SCOPE_ALL)),
    )
    with tenant_execution_scope(6):
        scope, reader = await endpoint.submission_read_context(object())
        assert scope.tenant_id == 6 and reader == 100
        assert (await endpoint.usage_read_scope(object())).tenant_id == 6


@pytest.mark.parametrize("path", [PATH, "/api/v1/dsh/usage-analytics/query"])
async def test_tenant_admin_cannot_read_either_usage_endpoint(harness, monkeypatch, path):
    app, client, service = harness
    user = endpoint.UserPayload(user_id=100, tenant_id=6, user_role=[])
    monkeypatch.setattr(endpoint.UserPayload, "get_login_user", AsyncMock(return_value=user))
    monkeypatch.setattr(
        endpoint,
        "resolve_permission_actor",
        AsyncMock(
            return_value=SimpleNamespace(
                subject_type="user", data_scope=endpoint.DATA_SCOPE_ALL, tenant_admin_tenant_ids={6}
            )
        ),
    )
    app.dependency_overrides.pop(endpoint.submission_read_context)
    app.dependency_overrides[endpoint.AuthJwt] = object
    with tenant_execution_scope(6):
        response = await client.post(path, json=parameters())
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "usage_scope_denied" and "data" not in response.json()
    service.assert_not_called()
