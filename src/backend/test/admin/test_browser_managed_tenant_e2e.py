"""Exercise real request admission with two clients sharing one administrator."""

import asyncio
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI, WebSocket
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from starlette.websockets import WebSocketDisconnect

from bisheng.admin.application import request_admission
from bisheng.admin.domain.services import tenant_scope as domain
from bisheng.common.request_scope import RequestScope, request_scope
from bisheng.core.context.tenant import get_current_tenant_id


@pytest.fixture
def tenant_app(monkeypatch):
    actor = SimpleNamespace(user_id=191, tenant_id=1, is_global_super=True)
    monkeypatch.setattr(request_admission, "authenticate_browser", AsyncMock(return_value=actor))
    monkeypatch.setattr(domain, "settings", SimpleNamespace(multi_tenant=SimpleNamespace(enabled=True)))
    monkeypatch.setattr(
        domain.TenantScopeRepository,
        "status",
        AsyncMock(side_effect=lambda tid: "active" if tid in {1, 60, 65} else None),
    )
    redis = AsyncMock(side_effect=AssertionError("Management targets must not read shared Redis state"))
    monkeypatch.setattr(import_module("bisheng.core.cache.redis_manager"), "get_redis_client", redis)
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    rows = {60: [], 65: []}

    @app.post("/resources")
    @request_scope(RequestScope.TENANT)
    async def write(body: dict):
        tenant = get_current_tenant_id()
        await asyncio.sleep(0)
        rows[tenant].append(body["name"])
        return {"tenant": tenant, "user": actor.user_id}

    @app.get("/resources")
    @request_scope(RequestScope.TENANT)
    async def read():
        tenant = get_current_tenant_id()
        return {"tenant": tenant, "rows": rows[tenant]}

    @app.websocket("/socket")
    @request_scope(RequestScope.TENANT)
    async def socket(connection: WebSocket):
        await connection.accept()
        await connection.send_json({"tenant": get_current_tenant_id()})
        await connection.receive_text()
        await connection.send_json({"tenant": get_current_tenant_id()})
        await connection.close()

    @app.get("/events")
    @request_scope(RequestScope.TENANT)
    async def events():
        async def frames():
            yield f"data: {get_current_tenant_id()}\n\n"
            await asyncio.sleep(0)
            yield f"data: {get_current_tenant_id()}\n\n"

        return StreamingResponse(frames(), media_type="text/event-stream")

    request_admission.install_request_admission(app)
    return app, actor, redis


async def test_same_account_clients_read_and_write_different_tenants(tenant_app):
    app, _, redis = tenant_app
    transport = ASGITransport(app=app)
    async with (
        AsyncClient(transport=transport, base_url="http://test", headers={"X-Management-Tenant": "60"}) as a,
        AsyncClient(transport=transport, base_url="http://test", headers={"X-Management-Tenant": "65"}) as b,
    ):
        first, second = await asyncio.gather(
            a.post("/resources", json={"name": "A"}), b.post("/resources", json={"name": "B"})
        )
        assert first.json() == {"tenant": 60, "user": 191}
        assert second.json() == {"tenant": 65, "user": 191}
        first, second = await asyncio.gather(a.get("/resources"), b.get("/resources"))
        assert first.json()["rows"] == ["A"] and second.json()["rows"] == ["B"]
        assert first.headers["X-Management-Tenant"] == "60"
        assert second.headers["X-Management-Tenant"] == "65"
    redis.assert_not_awaited()
    assert get_current_tenant_id() is None


@pytest.mark.parametrize(
    "headers,code", [({}, 19703), ({"X-Management-Tenant": "99"}, 19702), ({"X-Management-Tenant": "-1"}, 19703)]
)
async def test_invalid_target_is_refused_before_body_parsing(tenant_app, headers, code):
    app, _, _ = tenant_app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/resources", headers=headers, content="invalid json")
    assert response.status_code == 400
    assert response.json()["status_code"] == code


def test_websocket_target_is_explicit_and_connection_local(tenant_app):
    app, _, redis = tenant_app
    with (
        TestClient(app) as client,
        client.websocket_connect("/socket?management_tenant_id=60") as a,
        client.websocket_connect("/socket?management_tenant_id=65") as b,
    ):
        assert a.receive_json()["tenant"] == 60
        assert b.receive_json()["tenant"] == 65
        a.send_text("next")
        b.send_text("next")
        assert a.receive_json()["tenant"] == 60
        assert b.receive_json()["tenant"] == 65
    redis.assert_not_awaited()


@pytest.mark.parametrize("query", ["", "?management_tenant_id=99", "?management_tenant_id=60&management_tenant_id=65"])
def test_websocket_without_valid_target_never_enters_business(tenant_app, query):
    app, _, _ = tenant_app
    with TestClient(app) as client, pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/socket" + query):
            pytest.fail("Invalid target entered the application")


async def test_ordinary_identity_cannot_forge_foreign_target(tenant_app):
    app, actor, _ = tenant_app
    actor.is_global_super = False
    actor.tenant_id = 60
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/resources", headers={"X-Management-Tenant": "65"})
    assert response.status_code == 409


async def test_native_event_sources_keep_each_client_target_through_the_stream(tenant_app):
    app, _, redis = tenant_app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        a, b = await asyncio.gather(
            client.get("/events?management_tenant_id=60"), client.get("/events?management_tenant_id=65")
        )
    assert a.status_code == b.status_code == 200
    assert a.text == "data: 60\n\ndata: 60\n\n"
    assert b.text == "data: 65\n\ndata: 65\n\n"
    redis.assert_not_awaited()


@pytest.mark.parametrize(
    "query,headers",
    [
        ("?management_tenant_id=60&management_tenant_id=65", {}),
        ("?management_tenant_id=60", {"X-Management-Tenant": "65"}),
    ],
)
async def test_conflicting_native_stream_targets_are_rejected(tenant_app, query, headers):
    app, _, _ = tenant_app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/events" + query, headers=headers)
    assert response.status_code == 409
    assert response.json()["status_code"] == 19704
