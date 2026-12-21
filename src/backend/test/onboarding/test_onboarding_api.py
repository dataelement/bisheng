"""F001 T012a: setup-guide HTTP surface (AC-01, 02, 04, 05, 07, 40).

- ``GET /api/v1/onboarding/state`` returns ``{status, current_step}``; the first read
  writes the initial state through ``OnboardingStateService.get_or_init`` (decision 10).
- ``PUT /api/v1/onboarding/state`` stores ``{status, current_step}``; ``skipped`` is a
  valid status (AC-05), ``current_step`` lets the guide resume (AC-07, AC-40).
- ``PATCH /api/v1/onboarding/settings`` takes ``{dotted.key: value}`` and calls
  ``merge_settings`` (T007); a key outside the whitelist gives 28205.
- Only the global super admin passes; a child-tenant admin or a normal user gets 28202.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from starlette.testclient import TestClient

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.onboarding.domain.services.onboarding_state_service import OnboardingStateService

SUPER = SimpleNamespace(user_id=1, user_name="admin", tenant_id=1, is_global_super=True)
CHILD_ADMIN = SimpleNamespace(user_id=55, user_name="child_admin", tenant_id=5, is_global_super=False)
NORMAL = SimpleNamespace(user_id=7, user_name="alice", tenant_id=1, is_global_super=False)


@pytest.fixture
def state(monkeypatch):
    row = SimpleNamespace(status="pending", current_step=None, updated_by=None)

    async def get_or_init():
        return row

    async def save(status, current_step, updated_by):
        row.status, row.current_step, row.updated_by = status, current_step, updated_by

    monkeypatch.setattr(OnboardingStateService, "get_or_init", get_or_init)
    monkeypatch.setattr(OnboardingStateService, "save", save)
    return row


@pytest.fixture
def merge(monkeypatch):
    from bisheng.onboarding.api.endpoints import onboarding

    mock = MagicMock()
    monkeypatch.setattr(onboarding, "merge_settings", mock)
    return mock


def _client(user) -> TestClient:
    from bisheng.main import _EXCEPTION_HANDLERS
    from bisheng.onboarding.api.router import router

    app = FastAPI(exception_handlers=_EXCEPTION_HANDLERS)
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    return TestClient(app)


def test_first_read_returns_the_initial_state(state):
    body = _client(SUPER).get("/api/v1/onboarding/state").json()
    assert body["status_code"] == 200
    assert body["data"] == {"status": "pending", "current_step": None}


def test_skip_is_stored_and_read_back(state):
    client = _client(SUPER)
    body = client.put("/api/v1/onboarding/state", json={"status": "skipped", "current_step": "models"}).json()
    assert body["status_code"] == 200
    assert body["data"] == {"status": "skipped", "current_step": "models"}
    assert state.updated_by == 1
    assert client.get("/api/v1/onboarding/state").json()["data"] == {"status": "skipped", "current_step": "models"}


def test_progress_keeps_the_current_step(state):
    client = _client(SUPER)
    client.put("/api/v1/onboarding/state", json={"status": "pending", "current_step": "file_parsing"})
    assert client.get("/api/v1/onboarding/state").json()["data"]["current_step"] == "file_parsing"


@pytest.mark.parametrize("payload", [{"status": "done"}, {"status": "pending", "current_step": "x" * 65}])
def test_invalid_state_is_rejected(state, payload):
    assert _client(SUPER).put("/api/v1/onboarding/state", json=payload).json()["status_code"] == 422
    assert state.status == "pending"


def test_settings_patch_calls_the_merge(state, merge):
    updates = {"use_captcha": False, "password_conf.max_error_times": 5}
    body = _client(SUPER).patch("/api/v1/onboarding/settings", json=updates).json()
    assert body["status_code"] == 200
    merge.assert_called_once()
    args = merge.call_args.args
    assert args[0] == updates
    assert args[1].user_id == 1


def test_settings_get_returns_the_stored_values(state, monkeypatch):
    from bisheng.onboarding.api.endpoints import onboarding

    monkeypatch.setattr(onboarding, "read_settings", lambda: {"use_captcha": True})
    body = _client(SUPER).get("/api/v1/onboarding/settings").json()
    assert body["data"] == {"use_captcha": True}


def test_settings_key_outside_whitelist_gives_28205(state):
    body = _client(SUPER).patch("/api/v1/onboarding/settings", json={"dept_id_prefix": "X"}).json()
    assert body["status_code"] == 28205


@pytest.mark.parametrize("user", [CHILD_ADMIN, NORMAL], ids=["child_admin", "normal_user"])
@pytest.mark.parametrize(
    "method, path, payload",
    [
        ("get", "/api/v1/onboarding/state", None),
        ("put", "/api/v1/onboarding/state", {"status": "completed"}),
        ("patch", "/api/v1/onboarding/settings", {"use_captcha": False}),
        ("get", "/api/v1/onboarding/settings", None),
    ],
)
def test_only_the_global_super_admin_passes(state, merge, user, method, path, payload):
    kwargs = {"json": payload} if payload is not None else {}
    body = getattr(_client(user), method)(path, **kwargs).json()
    assert body["status_code"] == 28202
    assert state.status == "pending"
    merge.assert_not_called()


def test_route_paths_avoid_config():
    from bisheng.onboarding.api.router import router

    paths = [route.path for route in router.routes if isinstance(route, APIRoute)]
    assert paths
    assert all("config" not in path.lower() for path in paths)
