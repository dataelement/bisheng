"""F003: a menu holder manages only the items they hold manager-level actions on.

Administrators keep the whole tenant. The F048 decision is faked below the
market's own functions (``_actionable_ids``), exactly as the visibility tests
fake ``_visible_ids``; the business behaviour above them is what is asserted.
"""

from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.dsh_market.api.auth import MarketActor, market_actor, market_admin
from bisheng.dsh_market.api.endpoints import router
from bisheng.dsh_market.domain import permission
from bisheng.dsh_market.infrastructure import get_market_service
from test.dsh_market.test_market import bundle, published
from test.dsh_market.test_market import service as market_service  # noqa: F401 - pytest fixture

HOLDER = MarketActor(2, 30)
ADMIN = MarketActor(2, 20, admin=True)
ROOT = "/api/v1/dsh/market"


class Decisions:
    """Which (resource id, action) pairs the holder owns."""

    def __init__(self):
        self.allowed: set[tuple[str, str]] = set()

    async def actionable_ids(self, actor, resource_type, records, action):
        return {record.id for record in records if (record.id, action) in self.allowed}


@pytest.fixture
def service(request):
    """The in-memory market of test_market.py, under its usual fixture name."""
    return request.getfixturevalue("market_service")


@pytest.fixture
def decisions(monkeypatch):
    fake = Decisions()
    monkeypatch.setattr(permission, "_actionable_ids", fake.actionable_ids)
    return fake


@pytest.fixture
def client(service, monkeypatch):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    @app.exception_handler(BaseErrorCode)
    async def error_handler(request, error):
        return JSONResponse(error.to_dict())

    app.dependency_overrides[get_market_service] = lambda: service
    app.dependency_overrides[market_actor] = lambda: HOLDER
    app.dependency_overrides[market_admin] = lambda: HOLDER
    return TestClient(app)


def as_admin(client):
    client.app.dependency_overrides[market_admin] = lambda: ADMIN


def test_holder_lists_only_managed_items_and_admins_see_all(client, service, decisions):
    plugin = published(service)
    assert client.get(f"{ROOT}/admin/plugins").json()["data"] == {"data": [], "total": 0}
    decisions.allowed.add((plugin["id"], permission.MANAGE_ACTION))
    page = client.get(f"{ROOT}/admin/plugins").json()["data"]
    assert [row["id"] for row in page["data"]] == [plugin["id"]] and page["total"] == 1
    assert page["data"][0]["revision"] >= 1  # management view, not the employee projection
    assert client.get(f"{ROOT}/admin/plugins", params={"page": 2, "size": 1}).json()["data"]["data"] == []
    decisions.allowed.clear()
    as_admin(client)
    assert [row["id"] for row in client.get(f"{ROOT}/admin/plugins").json()["data"]["data"]] == [plugin["id"]]


def test_holder_detail_transition_and_delete_follow_item_actions(client, service, decisions):
    plugin = published(service)
    detail = f"{ROOT}/admin/plugins/{plugin['id']}"
    assert client.get(detail).json()["status_code"] == 26203
    decisions.allowed.add((plugin["id"], permission.MANAGE_ACTION))
    assert client.get(detail).json()["status_code"] == 200
    transition = {"revision": plugin["revision"], "action": "unpublish"}
    assert client.post(f"{detail}/transition", json=transition).json()["status_code"] == 26203
    decisions.allowed.add((plugin["id"], permission.DISABLE_ACTION))
    changed = client.post(f"{detail}/transition", json=transition).json()
    assert changed["status_code"] == 200
    revision = changed["data"]["revision"]
    assert client.delete(detail, params={"revision": revision}).json()["status_code"] == 26203
    decisions.allowed.add((plugin["id"], permission.DELETE_ACTION))
    assert client.delete(detail, params={"revision": revision}).json()["status_code"] == 200


def test_holder_import_goes_to_review_and_admin_import_registers_at_once(
    client, service, monkeypatch, market_import_approval
):
    """F003 made the holder the owner at once; F008 puts an approval in between."""
    owned = AsyncMock(return_value=None)
    system = AsyncMock(return_value=None)
    monkeypatch.setattr(permission, "ensure_owned_registered", owned)
    monkeypatch.setattr(permission, "ensure_registered", system)
    response = client.post(f"{ROOT}/admin/imports", files={"file": ("plugin.zip", bundle(), "application/zip")})
    body = response.json()["data"]
    assert body["status"] == "completed" and body["review_state"] == "pending"
    market_import_approval.assert_awaited_once()
    assert market_import_approval.await_args.args[2].user_id == 30
    owned.assert_not_awaited()
    system.assert_not_awaited()
    row = service.repository.get(2, body["resource_id"])
    assert row["review_state"] == "pending" and row["publisher_user_id"] == 30
    # The importer sees their pending record in the management list although nothing is registered.
    assert [item["id"] for item in client.get(f"{ROOT}/admin/plugins").json()["data"]["data"]] == [body["resource_id"]]
    as_admin(client)
    response = client.post(f"{ROOT}/admin/imports", files={"file": ("plugin.zip", bundle("1.1.0"), "application/zip")})
    assert response.json()["data"]["status"] == "completed"
    system.assert_awaited_once()
    owned.assert_not_awaited()


def test_holder_sees_only_their_import_tasks_and_no_devices(client, service):
    service.import_bundle(2, 20, bundle())
    service.import_bundle(2, 30, bundle("1.2.0"))
    mine = client.get(f"{ROOT}/admin/imports").json()["data"]
    assert {task["actor_id"] for task in mine} == {30}
    assert client.get(f"{ROOT}/admin/devices").json()["status_code"] == 26204
    as_admin(client)
    assert {task["actor_id"] for task in client.get(f"{ROOT}/admin/imports").json()["data"]} == {20, 30}
    assert client.get(f"{ROOT}/admin/context").json()["data"]["is_admin"] is True
