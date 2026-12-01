from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

PROBE_PATH = "/api/v1/user/qwenwork-probe"
QWEN_HEADERS = {"User-Agent": "Mozilla/5.0 QwenWorkCN/2.3.0"}
IDENTITY = {"qwen_user_id": "test-bridge-user"}


@pytest.fixture()
def probe(monkeypatch):
    from bisheng.user.api import qwenwork_probe
    from bisheng.user.domain.services import qwenwork_probe as service
    from bisheng.user.domain.services.auth import LoginUser

    values = {}

    async def store(key, value, *, nx, ex):
        assert nx is True
        assert ex == 3600
        if key in values:
            return None
        values[key] = value
        return True

    async def read(key):
        return values.get(key)

    redis = SimpleNamespace(
        acluster_nodes=AsyncMock(),
        async_connection=SimpleNamespace(set=store, get=read),
    )

    monkeypatch.setattr(service, "get_redis_client", AsyncMock(return_value=redis))
    audit = Mock()
    monkeypatch.setattr(qwenwork_probe, "logger", audit)
    app = FastAPI()
    app.include_router(qwenwork_probe.router, prefix="/api/v1")

    async def session(request: Request):
        if account := request.cookies.get("test_account"):
            return SimpleNamespace(user_id=int(account), tenant_id=17)
        raise HTTPException(status_code=401)

    app.dependency_overrides[LoginUser.get_login_user] = session
    with TestClient(app, headers=QWEN_HEADERS) as client:
        yield client, values, audit


def test_binding_uses_the_authenticated_account_and_keeps_the_first_match(probe):
    client, values, audit = probe
    assert client.post(f"{PROBE_PATH}/binding", json=IDENTITY).status_code == 401
    assert not values

    client.cookies.set("test_account", "42")
    result = client.post(f"{PROBE_PATH}/binding", json=IDENTITY)
    assert result.status_code == 200
    assert list(values.values()) == ["17:42"]
    assert IDENTITY["qwen_user_id"] not in next(iter(values))

    client.cookies.set("test_account", "43")
    assert client.post(f"{PROBE_PATH}/binding", json=IDENTITY).status_code == 200
    assert list(values.values()) == ["17:42"]
    audit.info.assert_called_with("qwenwork_sso_probe binding={}", "conflict")


def test_restart_probe_logs_match_without_returning_account_or_session(probe):
    client, _, audit = probe
    miss = client.post(f"{PROBE_PATH}/check", json=IDENTITY)
    audit.info.assert_called_with("qwenwork_sso_probe check={}", "miss")

    client.cookies.set("test_account", "42")
    client.post(f"{PROBE_PATH}/binding", json=IDENTITY)
    client.cookies.clear()
    hit = client.post(f"{PROBE_PATH}/check", json=IDENTITY)

    audit.info.assert_called_with("qwenwork_sso_probe check={}", "hit")
    assert hit.status_code == miss.status_code == 200
    assert hit.json() == miss.json()
    assert hit.json()["data"] is None
    assert "set-cookie" not in hit.headers


def test_regular_browser_and_malformed_ids_do_not_create_bindings(probe):
    client, values, audit = probe
    client.cookies.set("test_account", "42")
    response = client.post(f"{PROBE_PATH}/binding", json=IDENTITY, headers={"User-Agent": "Mozilla/5.0"})
    assert response.status_code == 404
    assert client.post(f"{PROBE_PATH}/binding", json={"qwen_user_id": " "}).status_code == 422
    assert not values
    audit.info.assert_not_called()
