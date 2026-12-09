"""Import authorization, stale approval and artifact review boundaries."""

import io
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.dsh_market import MarketWorkbenchNotFoundError
from bisheng.dsh_market.api.auth import MarketActor, market_actor, market_admin
from bisheng.dsh_market.api.endpoints import router
from bisheng.dsh_market.domain import import_approval, permission
from bisheng.dsh_market.infrastructure import get_market_service, get_workbench_service
from test.dsh_market.test_import_approval import gate as gate
from test.dsh_market.test_import_approval import plugins as plugins
from test.dsh_market.test_import_approval import workbenches as workbenches
from test.dsh_market.test_market import bundle
from test.dsh_market.test_market import service as market_service  # noqa: F401 - pytest fixture dependency
from test.dsh_market.test_workbench import archive

REAL_IMPORT_APPROVAL = True
ACTOR = MarketActor(tenant_id=2, user_id=30)
PREFIX = "/api/v1/dsh/market"


def client_for(service, dependency):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    @app.exception_handler(BaseErrorCode)
    async def error_handler(request, error):
        return JSONResponse(error.to_dict())

    app.dependency_overrides[dependency] = lambda: service
    app.dependency_overrides[market_actor] = lambda: ACTOR
    app.dependency_overrides[market_admin] = lambda: ACTOR
    return TestClient(app)


@pytest.mark.parametrize("kind", ["plugin", "workbench"])
def test_holder_without_item_actions_cannot_replace_another_item(kind, plugins, workbenches, gate, monkeypatch):
    service, factory, dependency, collection, imports = (
        (plugins, bundle, get_market_service, "plugins", "imports")
        if kind == "plugin"
        else (workbenches, archive, get_workbench_service, "workbenches", "workbenches/imports")
    )
    original = service.import_bundle(2, 20, factory())
    item_id = service.repository.item_for_version(2, original["version_id"])
    monkeypatch.setattr(permission, "_actionable_ids", AsyncMock(return_value=set()))
    client = client_for(service, dependency)
    not_found = 26203 if kind == "plugin" else MarketWorkbenchNotFoundError.Code
    assert client.get(f"{PREFIX}/admin/{collection}/{item_id}").json()["status_code"] == not_found
    response = client.post(
        f"{PREFIX}/admin/{imports}", files={"file": ("bundle", factory("1.1.0"), "application/octet-stream")}
    ).json()
    changed = service.repository.get(2, item_id)
    assert response["status_code"] == not_found
    current_version = changed["current_version_id"] if kind == "plugin" else changed["current_version"]["id"]
    assert current_version == original["version_id"]
    assert changed["review_state"] == "approved"


@pytest.mark.parametrize("registered", [False, True])
async def test_own_pending_retry_does_not_bypass_revoked_resource_management(plugins, monkeypatch, registered):
    data = bundle()
    task = plugins.import_bundle(2, ACTOR.user_id, data, review_required=True)
    ident = plugins.repository.item_for_version(2, task["version_id"])
    key = (2, permission.PLUGIN_RESOURCE_TYPE, ident)
    runtime = SimpleNamespace(get_permission_snapshots=AsyncMock(return_value={key: object()} if registered else {}))
    monkeypatch.setattr(permission, "_actionable_ids", AsyncMock(return_value=set()))
    monkeypatch.setattr(permission, "get_f048_runtime", AsyncMock(return_value=runtime))
    if registered:
        with pytest.raises(LookupError):
            await permission.importable_ids(ACTOR, permission.PLUGIN_RESOURCE_TYPE, plugins.repository, data)
    else:
        assert await permission.importable_ids(ACTOR, permission.PLUGIN_RESOURCE_TYPE, plugins.repository, data) == {
            ident
        }


def test_holder_cannot_resume_another_importers_task(plugins):
    task = plugins.import_bundle(2, 20, bundle())
    response = client_for(plugins, get_market_service).post(f"{PREFIX}/admin/imports/{task['id']}/resume").json()
    assert response["status_code"] == 26203


def test_import_write_refuses_a_target_created_after_authorization(plugins):
    original = plugins.import_bundle(2, 20, bundle())
    with pytest.raises(LookupError):
        plugins.import_bundle(2, 30, bundle("1.1.0"), review_required=True, allowed_resource_ids=set())
    ident = plugins.repository.item_for_version(2, original["version_id"])
    assert plugins.repository.get(2, ident)["current_version_id"] == original["version_id"]


def test_employee_import_is_pending_before_approval_submission(plugins, monkeypatch):
    from bisheng.dsh_market.api import endpoints

    async def registered(resource_type, repository, actor, task):
        ident = repository.item_for_version(actor.tenant_id, task["version_id"])
        assert repository.get(actor.tenant_id, ident)["review_state"] == "pending"
        return task

    monkeypatch.setattr(endpoints, "registered_import", registered)
    response = (
        client_for(plugins, get_market_service)
        .post(f"{PREFIX}/admin/imports", files={"file": ("plugin.zip", bundle(), "application/zip")})
        .json()
    )
    assert response["status_code"] == 200


@pytest.mark.parametrize("kind", ["plugin", "workbench"])
@pytest.mark.parametrize("same_version", [False, True])
async def test_old_approval_cannot_approve_a_new_pending_version(kind, same_version, plugins, workbenches, gate):
    service, factory, resource_type = (
        (plugins, bundle, permission.PLUGIN_RESOURCE_TYPE)
        if kind == "plugin"
        else (workbenches, archive, permission.WORKBENCH_RESOURCE_TYPE)
    )
    first = service.import_bundle(2, 30, factory("1.0.0"))
    first = await import_approval.submit_import_request(resource_type, service.repository, ACTOR, first)
    frozen = gate["requests"][0].payload_snapshot
    replacement = factory("1.1.0")
    if same_version:
        if kind == "plugin":
            stream = io.BytesIO(factory("1.0.0"))
            with zipfile.ZipFile(stream, "a") as package:
                package.comment = b"replacement digest"
            replacement = stream.getvalue()
        else:
            replacement = factory("1.0.0", extra={"package/review-marker.txt": b"replacement"})
    second = service.import_bundle(2, 30, replacement)
    second = await import_approval.submit_import_request(resource_type, service.repository, ACTOR, second)
    service.repository.set_review_instance(2, second["resource_id"], 502)
    await import_approval.MarketImportScenarioHandler().on_approved(501, frozen)
    current = service.repository.get(2, second["resource_id"])
    assert current["review_state"] == "pending"
    gate["registered"].assert_not_awaited()


async def test_pending_same_version_replacement_cannot_be_downloaded(workbenches, gate):
    original = workbenches.import_bundle(2, 20, archive("1.0.0"))
    item_id = workbenches.repository.item_for_version(2, original["version_id"])
    replacement_bytes = archive("1.0.0", extra={"package/client.js": b"export const client = 'not reviewed'"})
    replacement = workbenches.import_bundle(2, 30, replacement_bytes)
    pending = await import_approval.submit_import_request(
        permission.WORKBENCH_RESOURCE_TYPE, workbenches.repository, ACTOR, replacement
    )
    assert pending["review_state"] == "pending"
    assert replacement["version_id"] == original["version_id"]
    client = client_for(workbenches, get_workbench_service)
    response = client.get(f"{PREFIX}/workbenches/{item_id}/versions/{original['version_id']}/artifact")
    assert response.json()["status_code"] == MarketWorkbenchNotFoundError.Code
