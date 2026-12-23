from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.app_runtime.domain.models.external_app import ExternalAppLink
from bisheng.app_runtime.domain.schemas.external_app import ExternalAppInput
from bisheng.app_runtime.domain.services import external_app_service as service
from bisheng.app_runtime.domain.services.external_app_service import ExternalAppService
from bisheng.common.errcode.app_factory import AppEntryForbiddenError, AppEntryNotOnlineError, AppNotFoundError
from bisheng.database.models.app import App

URL = "http://192.168.1.8:8080/report?a=1#today"


@pytest.mark.parametrize("url", [URL, "https://[2001:db8::1]/", "https://测试.example/你好?a=%20#test"])
def test_address(url):
    assert ExternalAppInput(name="Test", external_url=url).external_url == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "192.168.1.8:8080",
        "https://",
        "https:///path",
        "ftp://host",
        "javascript:alert(1)",
        "http://host:65536",
        "http://bad host",
        "https://host\n",
    ],
)
def test_invalid(url):
    with pytest.raises(ValueError):
        ExternalAppInput(name="Test", external_url=url)


async def test_entry_and_approval(app_db, app_owner, tenant_scope, monkeypatch):
    app_owner = app_owner.payload
    tenant_scope(app_owner.tenant_id)
    monkeypatch.setattr(service, "check_business_action", AsyncMock(return_value=True))
    monkeypatch.setattr(service.UserLinkDao, "touch_user_link", Mock())
    app = App(
        name="External",
        kind="external",
        slug="external-test",
        owner_user_id=app_owner.user_id,
        tenant_id=app_owner.tenant_id,
        state="online",
    )
    link = ExternalAppLink(
        app_id=app.id,
        tenant_id=app.tenant_id,
        draft_url=URL,
        published_url="https://old.example",
        pending_release_id="release",
        approval_instance_id=42,
    )
    async with app_db() as session:
        session.add_all([app, link])
        await session.commit()
    payload = {
        "app_id": app.id,
        "tenant_id": app.tenant_id,
        "revision": 1,
        "release_id": "release",
        "external_url": URL,
    }
    assert await ExternalAppService.finish(41, payload, True) == {"status": "obsolete"}
    assert await ExternalAppService.resolve_entry(app_owner, app.id) == {"url": "https://old.example"}
    await ExternalAppService.finish(42, payload, True)
    assert await ExternalAppService.finish(42, payload, True) == {"status": "obsolete"}
    assert await ExternalAppService.resolve_entry(app_owner, app.id) == {"url": URL}
    with pytest.raises(AppNotFoundError):
        await ExternalAppService.resolve_entry(Mock(tenant_id=app.tenant_id + 1), app.id)
    service.check_business_action.return_value = False
    with pytest.raises(AppEntryForbiddenError):
        await ExternalAppService.resolve_entry(app_owner, app.id)
    async with app_db() as session:
        row = await session.get(App, app.id)
        row.state = "stopped"
        await session.commit()
    with pytest.raises(AppEntryNotOnlineError):
        await ExternalAppService.resolve_entry(app_owner, app.id)
    assert service.UserLinkDao.touch_user_link.call_count == 2


async def test_edit_publish_withdraw_and_republish(app_db, app_owner, tenant_scope, monkeypatch):
    from bisheng.app_publish.domain.services import publish_approval_service as approval
    from bisheng.app_publish.domain.services.app_publish_scenario_handler import AppPublishScenarioHandler
    from bisheng.app_runtime.domain.schemas.external_app import ExternalAppEdit
    from bisheng.common.errcode.app_factory import AppStateConflictError

    user = app_owner.payload
    tenant_scope(user.tenant_id)
    monkeypatch.setattr(service, "_authorize", AsyncMock())
    monkeypatch.setattr(service.AppStateService, "_audit", AsyncMock())
    monkeypatch.setattr(
        approval, "submit_external", AsyncMock(return_value=Mock(decision="pending", instance_id=45, outbox_id=None))
    )
    app = App(
        name="Site", kind="external", slug="site", owner_user_id=user.user_id, tenant_id=user.tenant_id, state="online"
    )
    async with app_db() as session:
        session.add_all(
            [
                app,
                ExternalAppLink(
                    app_id=app.id, tenant_id=user.tenant_id, draft_url="http://old", published_url="http://old"
                ),
            ]
        )
        await session.commit()
    data = ExternalAppEdit(name="New", external_url=URL, logo="logo.png", revision=1)
    saved = await ExternalAppService.detail(user, app.id, data)
    assert saved["revision"] == 2 and saved["logo"] == "logo.png"
    with pytest.raises(AppStateConflictError):
        await ExternalAppService.detail(user, app.id, data)
    assert (await ExternalAppService.publish(user, app.id, 2))["pending"]
    with pytest.raises(AppStateConflictError):
        await ExternalAppService.publish(user, app.id, 2)
    payload = {
        "kind": "external",
        "app_id": app.id,
        "tenant_id": user.tenant_id,
        "revision": 2,
        "release_id": approval.submit_external.await_args.args[-1],
        "external_url": URL,
    }
    await AppPublishScenarioHandler().on_rejected(45, payload, None)
    async with app_db() as session:
        link = await session.get(ExternalAppLink, app.id)
        assert link.published_url == "http://old" and not link.pending_release_id
    approval.submit_external.return_value = None
    assert not (await ExternalAppService.publish(user, app.id, 2))["pending"]
    assert (await AppPublishScenarioHandler().on_approved(45, payload))["status"] == "obsolete"
    await ExternalAppService.change_state(user, app.id, "stop")
    assert (await ExternalAppService.change_state(user, app.id, "resume"))["state"] == "online"
    async with app_db() as session:
        assert (await session.get(ExternalAppLink, app.id)).published_url == URL


async def test_external_http_lifecycle(app_db, app_owner, tenant_scope, monkeypatch):
    """Real routes, SQLite transactions and action requirements. Stub external identity, approval and projection."""
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from httpx import ASGITransport, AsyncClient

    from bisheng.app_publish.domain.services import publish_approval_service
    from bisheng.app_runtime.api.endpoints.external_apps import router
    from bisheng.app_runtime.domain.services import app_authorization_service, app_provision_service
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.errcode.base import BaseErrorCode
    from test.e2e.helpers.api import assert_resp_200, assert_resp_error

    user = app_owner.payload
    tenant_scope(user.tenant_id)
    actor = Mock(tenant_id=user.tenant_id)
    auth = service.AppAuthorizationService
    monkeypatch.setattr(auth, "resolve_actor", AsyncMock(return_value=actor))
    actions = AsyncMock(return_value=True)
    monkeypatch.setattr(app_authorization_service, "check_business_action", actions)
    monkeypatch.setattr(service, "check_business_action", actions)
    adapter = AsyncMock()
    monkeypatch.setattr(app_provision_service, "get_f048_resource_adapter", AsyncMock(return_value=adapter))
    monkeypatch.setattr(service, "get_f048_resource_adapter", AsyncMock(return_value=adapter))
    monkeypatch.setattr(service.UserLinkDao, "touch_user_link", Mock())
    monkeypatch.setattr(service.AppStateService, "_audit", AsyncMock())
    gate = AsyncMock()
    gate.scenario_repository.get_scenario_by_code.return_value = Mock(enabled=True)
    gate.request_or_pass.return_value = Mock(decision="pass", task_ids=[], outbox_id=81, instance_id=59)
    monkeypatch.setattr(publish_approval_service, "_build_publish_approval_gate", lambda: (gate, None))
    monkeypatch.setattr(publish_approval_service, "_primary_department_id", AsyncMock(return_value=None))
    monkeypatch.setattr(publish_approval_service, "dispatch", Mock())

    api = FastAPI()
    api.include_router(router, prefix="/api/v1")
    api.dependency_overrides[UserPayload.get_login_user] = lambda: user
    api.dependency_overrides[UserPayload.get_app_creator_user] = lambda: user

    @api.exception_handler(BaseErrorCode)
    async def business_error(request, exc):
        return JSONResponse(exc.return_resp_instance().model_dump())

    async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test/api/v1/") as client:
        fields = {"name": "e2e-f016-portal", "external_url": URL}
        created = assert_resp_200(await client.post("external-apps", json=fields))
        adapter.authorize_created.assert_awaited_once()
        path = f"external-apps/{created['id']}"
        entry = f"workstation/{path}/open"
        assert_resp_error(await client.post(entry), 16144)
        detail = assert_resp_200(await client.get(path))
        assert detail["external_url"] == URL
        data = assert_resp_200(await client.patch(path, json={**fields, "revision": 1, "logo": "avatar.png"}))
        assert_resp_error(await client.post(path + "/publish", json={"revision": 1}), 16102)
        assert_resp_200(await client.post(path + "/publish", json={"revision": data["revision"]}))
        assert gate.request_or_pass.await_args.args[0].payload_snapshot["external_url"] == URL
        response = await client.post(entry)
        assert response.headers["cache-control"] == "no-store"
        assert assert_resp_200(response) == {"url": URL}
        assert actions.await_args.kwargs["action"] == "visible"
        assert_resp_error(await client.delete(path), 16104)
        assert_resp_200(await client.post(path + "/stop"))
        assert_resp_error(await client.post(entry), 16144)
        assert_resp_200(await client.delete(path))
        adapter.project_delete.assert_awaited_once()
        assert_resp_error(await client.get(path), 16101)
