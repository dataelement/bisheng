from unittest.mock import AsyncMock, Mock

import pytest

from bisheng.app_runtime.domain.models.external_app import ExternalAppLink
from bisheng.app_runtime.domain.schemas.external_app import ExternalAppInput
from bisheng.app_runtime.domain.services import external_app_service as service
from bisheng.app_runtime.domain.services.external_app_service import ExternalAppService
from bisheng.common.errcode.app_factory import AppEntryForbiddenError, AppEntryNotOnlineError, AppNotFoundError
from bisheng.database.models.app import App

URL = "http://192.168.1.8:8080/report?a=1#today"


@pytest.mark.parametrize(
    "url",
    [URL, "https://example.test/@team?q=a@b#@item", "https://[2001:db8::1]/", "https://测试.example/你好?a=%20#test"],
)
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
        "https://demo@example.test/portal",
        "https://:demo@example.test/portal",
        "https://demo%40team@example.test/",
        "https://demo:sample@example.test/",
        "javascript:alert(1)",
        "http://host:65536",
        "http://bad host",
        "https://host\n",
    ],
)
def test_invalid(url):
    with pytest.raises(ValueError):
        ExternalAppInput(name="Test", external_url=url)


async def test_entry_ignores_legacy_approval(app_db, app_owner, tenant_scope, monkeypatch):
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
    from bisheng.app_publish.domain.services.app_publish_scenario_handler import AppPublishScenarioHandler

    payload["kind"] = "external"
    assert await AppPublishScenarioHandler().on_approved(42, payload) == {"status": "obsolete"}
    assert await ExternalAppService.resolve_entry(app_owner, app.id) == {"url": "https://old.example"}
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
    assert service.UserLinkDao.touch_user_link.call_count == 1


async def test_legacy_credentials_block_open_and_republish(app_db, app_owner, tenant_scope, monkeypatch):
    from bisheng.common.errcode.app_factory import AppStateConflictError

    user = app_owner.payload
    tenant_scope(user.tenant_id)
    monkeypatch.setattr(service, "_authorize", AsyncMock())
    monkeypatch.setattr(service, "check_business_action", AsyncMock(return_value=True))
    touch = Mock()
    monkeypatch.setattr(service.UserLinkDao, "touch_user_link", touch)
    app = App(
        name="Portal",
        kind="external",
        slug="portal",
        owner_user_id=user.user_id,
        tenant_id=user.tenant_id,
        state="online",
    )
    url = "https://demo@example.test/portal"
    async with app_db() as session:
        session.add_all(
            [app, ExternalAppLink(app_id=app.id, tenant_id=user.tenant_id, draft_url=url, published_url=url)]
        )
        await session.commit()
    with pytest.raises(AppEntryNotOnlineError):
        await ExternalAppService.resolve_entry(user, app.id)
    touch.assert_not_called()
    async with app_db() as session:
        row = await session.get(App, app.id)
        row.state = "stopped"
        await session.commit()
    with pytest.raises(AppStateConflictError):
        await ExternalAppService.change_state(user, app.id, "resume")
    async with app_db() as session:
        assert (await session.get(App, app.id)).state == "stopped"


async def test_online_edits_take_effect_and_retire_old_requests(app_db, app_owner, tenant_scope, monkeypatch):
    from bisheng.app_runtime.domain.schemas.external_app import ExternalAppEdit
    from bisheng.approval.domain.services.approval_center_service import ApprovalCenterService
    from bisheng.common.errcode.app_factory import AppStateConflictError

    user = app_owner.payload
    tenant_scope(user.tenant_id)
    monkeypatch.setattr(service, "_authorize", AsyncMock())
    monkeypatch.setattr(service.AppStateService, "_audit", AsyncMock())
    cancel = AsyncMock()
    monkeypatch.setattr(ApprovalCenterService, "cancel_instance_by_business", cancel)
    app = App(
        name="Site", kind="external", slug="site", owner_user_id=user.user_id, tenant_id=user.tenant_id, state="online"
    )
    async with app_db() as session:
        session.add_all(
            [
                app,
                ExternalAppLink(
                    app_id=app.id,
                    tenant_id=user.tenant_id,
                    draft_url="http://old",
                    published_url="http://old",
                    pending_release_id="legacy",
                    approval_instance_id=45,
                ),
            ]
        )
        await session.commit()
    data = ExternalAppEdit(name="New", external_url=URL, logo="logo.png", revision=1)
    saved = await ExternalAppService.detail(user, app.id, data)
    assert saved["revision"] == 2 and saved["logo"] == "logo.png"
    with pytest.raises(AppStateConflictError):
        await ExternalAppService.detail(user, app.id, data)
    cancel.assert_awaited_once_with(instance_id=45, reason="external_app_updated")
    async with app_db() as session:
        link = await session.get(ExternalAppLink, app.id)
        assert link.published_url == URL and not link.pending_release_id and not link.approval_instance_id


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
    gate = Mock(side_effect=AssertionError("External apps never enter approval"))
    monkeypatch.setattr(publish_approval_service, "_build_publish_approval_gate", gate)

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
        assert_resp_200(await client.patch(path, json={**fields, "revision": 1, "logo": "avatar.png"}))
        assert_resp_error(await client.post(path + "/publish", json={"revision": 1}), 16102)
        result = assert_resp_200(await client.post(path + "/publish", json={}))
        assert result["state"] == "online" and "pending" not in result
        assert actions.await_args.kwargs["action"] == "publish"
        response = await client.post(entry)
        assert response.headers["cache-control"] == "no-store"
        assert assert_resp_200(response) == {"url": URL}
        assert actions.await_args.kwargs["action"] == "visible"
        actions.side_effect = lambda *args, **kwargs: kwargs["action"] != "publish"
        change = {**fields, "external_url": "https://changed.example/", "revision": result["revision"]}
        assert_resp_error(await client.patch(path, json=change), 19000)
        assert assert_resp_200(await client.post(entry)) == {"url": URL}
        actions.side_effect = None
        assert_resp_200(await client.patch(path, json=change))
        assert assert_resp_200(await client.post(entry)) == {"url": change["external_url"]}
        assert_resp_error(await client.delete(path), 16104)
        assert_resp_200(await client.post(path + "/stop"))
        assert_resp_error(await client.post(entry), 16144)
        stopped = assert_resp_200(await client.get(path))
        new_url = "https://reports.example/new"
        assert_resp_200(
            await client.patch(path, json={**fields, "external_url": new_url, "revision": stopped["revision"]})
        )
        assert_resp_error(await client.post(entry), 16144)
        assert_resp_200(await client.post(path + "/publish", json={}))
        assert assert_resp_200(await client.post(entry)) == {"url": new_url}
        assert_resp_200(await client.post(path + "/stop"))
        gate.assert_not_called()
        assert_resp_200(await client.delete(path))
        adapter.project_delete.assert_awaited_once()
        assert_resp_error(await client.get(path), 16101)
