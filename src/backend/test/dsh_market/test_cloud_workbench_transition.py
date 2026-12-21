"""F005: disabling / enabling an enterprise workbench, and what a cloud one does to its app."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from bisheng.app_runtime.domain.services.app_state_service import AppStateService
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.dsh_market import MarketWorkbenchCloudAppError
from bisheng.dsh_market.api.auth import MarketActor, market_actor, market_admin
from bisheng.dsh_market.api.endpoints import router
from bisheng.dsh_market.domain import cloud_workbench_transition as module
from bisheng.dsh_market.domain import permission
from bisheng.dsh_market.domain.workbench_repository import WorkbenchDisableRequiredError
from bisheng.dsh_market.infrastructure import get_workbench_service
from bisheng.user.application import runtime_identity
from test.dsh_market.test_cloud_workbench_publish import publish as cloud_publish  # noqa: F401 - pytest fixture
from test.dsh_market.test_cloud_workbench_publish import service as cloud_service  # noqa: F401 - pytest fixture
from test.dsh_market.test_market_manager_scope import Decisions
from test.dsh_market.test_workbench import archive

HOLDER = MarketActor(2, 30)
ADMIN = MarketActor(2, 20, admin=True)
ROOT = "/api/v1/dsh/market/admin/workbenches"


@pytest.fixture
def service(request):
    """The in-memory market plus ``app`` table of the publish tests, under its usual name."""
    return request.getfixturevalue("cloud_service")


@pytest.fixture
def publish(request):
    return request.getfixturevalue("cloud_publish")


@pytest.fixture
def hosted_app(monkeypatch):
    """The hosted application behind ``app-1`` and the fakes that operate it."""
    app = SimpleNamespace(id="app-1", owner_user_id=30, state="online")
    operators = []

    async def load(app_id):
        return app if app_id == "app-1" else None

    async def preview_person(user_id):
        operators.append(user_id)
        return SimpleNamespace(user_id=user_id)

    stop = AsyncMock(return_value=SimpleNamespace(ok=True, state="stopped", reason=""))
    resume = AsyncMock(return_value=SimpleNamespace(ok=True, state="online", reason=""))
    monkeypatch.setattr(module, "_load_app", load)
    monkeypatch.setattr(runtime_identity, "resolve_preview_person", preview_person)
    monkeypatch.setattr(AppStateService, "stop", stop)
    monkeypatch.setattr(AppStateService, "resume", resume)
    return SimpleNamespace(app=app, stop=stop, resume=resume, operators=operators)


async def test_disabled_workbench_hides_from_employees_but_stays_manageable(service, publish):
    record = await publish()
    repository = service.repository
    updated = repository.set_disabled(2, record["id"], record["revision"], True)
    assert updated["disabled"] is True and updated["revision"] == record["revision"] + 1
    assert repository.employee_candidates(2) == []
    assert repository.employee_views(2, [record["id"]]) == []
    assert [row["id"] for row in repository.admin_candidates(2)] == [record["id"]]
    assert repository.admin_views(2, [record["id"]])[0]["disabled"] is True
    assert repository.list(2)["data"][0]["disabled"] is True
    assert repository.get(2, record["id"])["disabled"] is True
    # The entry keeps refusing it (entry_authz_service reads this binding).
    assert repository.cloud_binding(2, "app-1")["disabled"] is True
    enabled = repository.set_disabled(2, record["id"], updated["revision"], False)
    assert enabled["disabled"] is False
    assert [row["id"] for row in repository.employee_candidates(2)] == [record["id"]]


async def test_a_cloud_workbench_must_be_disabled_before_deletion(service, publish):
    record = await publish()
    with pytest.raises(WorkbenchDisableRequiredError):
        service.repository.delete(2, record["id"], record["revision"])
    disabled = service.repository.set_disabled(2, record["id"], record["revision"], True)
    service.repository.delete(2, record["id"], disabled["revision"])
    assert service.repository.list(2)["data"] == []


async def test_disable_hides_the_record_first_then_stops_the_app_as_the_owner(service, publish, hosted_app):
    record = await publish()
    updated = await module.transition(HOLDER, service, record["id"], record["revision"], "disable")
    assert updated["disabled"] is True
    hosted_app.stop.assert_awaited_once()
    assert hosted_app.stop.await_args.args == ("app-1",)
    assert hosted_app.operators == [30]  # the holder acts on behalf of the application owner
    hosted_app.resume.assert_not_awaited()


async def test_admin_operates_the_app_as_themselves_and_skips_a_stopped_app(service, publish, hosted_app):
    record = await publish()
    hosted_app.app.state = "stopped"
    updated = await module.transition(ADMIN, service, record["id"], record["revision"], "disable")
    assert updated["disabled"] is True
    hosted_app.stop.assert_not_awaited()
    hosted_app.resume.return_value = SimpleNamespace(ok=True, state="online", reason="")
    enabled = await module.transition(ADMIN, service, record["id"], updated["revision"], "enable")
    assert enabled["disabled"] is False
    hosted_app.resume.assert_awaited_once()
    assert hosted_app.operators == [20]


async def test_enable_keeps_the_workbench_disabled_when_the_app_cannot_resume(service, publish, hosted_app):
    record = await publish()
    disabled = service.repository.set_disabled(2, record["id"], record["revision"], True)
    hosted_app.app.state = "stopped"
    hosted_app.resume.return_value = SimpleNamespace(ok=False, state="stopped", reason="capacity exhausted")
    with pytest.raises(MarketWorkbenchCloudAppError):
        await module.transition(ADMIN, service, record["id"], disabled["revision"], "enable")
    assert service.repository.get(2, record["id"])["disabled"] is True
    hosted_app.app.state = "draft"
    with pytest.raises(MarketWorkbenchCloudAppError):
        await module.transition(ADMIN, service, record["id"], disabled["revision"], "enable")


async def test_an_imported_workbench_toggles_and_deletes_without_touching_any_app(service, hosted_app):
    # An uploaded workbench has no running service and deletes straight away.
    service.import_bundle(2, 20, archive())
    item = service.repository.list(2)["data"][0]
    assert item["source"] == "import"
    service.repository.delete(2, item["id"], item["revision"])
    assert service.repository.list(2)["data"] == []
    service.import_bundle(2, 20, archive(version="0.12.7"))
    item = service.repository.list(2)["data"][0]
    updated = await module.transition(ADMIN, service, item["id"], item["revision"], "disable")
    assert updated["disabled"] is True
    hosted_app.stop.assert_not_awaited()
    assert hosted_app.operators == []


@pytest.fixture
def client(service):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    @app.exception_handler(BaseErrorCode)
    async def error_handler(request, error):
        return JSONResponse(error.to_dict())

    app.dependency_overrides[get_workbench_service] = lambda: service
    app.dependency_overrides[market_actor] = lambda: HOLDER
    app.dependency_overrides[market_admin] = lambda: HOLDER
    return TestClient(app)


@pytest.fixture
def decisions(monkeypatch):
    fake = Decisions()
    monkeypatch.setattr(permission, "_actionable_ids", fake.actionable_ids)
    return fake


async def test_route_follows_the_holder_actions_and_guards_deletion(client, service, publish, hosted_app, decisions):
    record = await publish()
    detail = f"{ROOT}/{record['id']}"
    body = {"revision": record["revision"], "action": "disable"}
    assert client.post(f"{detail}/transition", json=body).json()["status_code"] == 26207
    decisions.allowed.add((record["id"], permission.DELETE_ACTION))
    assert client.delete(detail, params={"revision": record["revision"]}).json()["status_code"] == 26209
    decisions.allowed.add((record["id"], permission.DISABLE_ACTION))
    changed = client.post(f"{detail}/transition", json=body).json()
    assert changed["status_code"] == 200 and changed["data"]["disabled"] is True
    hosted_app.stop.assert_awaited_once()
    revision = changed["data"]["revision"]
    assert client.post(f"{detail}/transition", json=body).json()["status_code"] == 26206  # stale revision
    enable = {"revision": revision, "action": "enable"}
    assert client.post(f"{detail}/transition", json=enable).json()["status_code"] == 26207
    client.app.dependency_overrides[market_admin] = lambda: ADMIN
    hosted_app.app.state = "stopped"
    enabled = client.post(f"{detail}/transition", json=enable).json()
    assert enabled["status_code"] == 200 and enabled["data"]["disabled"] is False
    hosted_app.resume.assert_awaited_once()
    assert client.post(f"{ROOT}/{'0' * 32}/transition", json=enable).json()["status_code"] == 26207
