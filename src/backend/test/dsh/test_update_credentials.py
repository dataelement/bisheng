"""Desktop update requests own their bearer even when a browser is signed in."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bisheng.dsh.api.endpoints import updates
from bisheng.utils.http_middleware import CustomMiddleware, owns_dsh_credential
from test.dsh.test_default_model_auth import cookie
from test.dsh.test_platform_consumers import client, legacy_login
from test.dsh.test_platform_consumers import desktop as desktop

ROOT = "/api/v1/dsh"
FEED = ROOT + "/updates/feed/windows/x64"
PATHS = (
    ROOT + "/update-settings?platform=windows&arch=x64&version=1.0.0",
    FEED + "/latest/latest.yml",
    FEED + "/versions.json",
    FEED + "/archive/1.0.1/latest.yml",
)


@pytest.mark.parametrize("kind", ["platform", "legacy"])
async def test_update_bearer_owns_tenant_even_with_another_browser_session(desktop, kind):
    app = desktop.app
    app.state.platform_auth_service = desktop.platform
    app.add_middleware(CustomMiddleware)
    for router in (updates.desktop, updates.admin, updates.browser):
        app.include_router(router, prefix="/api/v1")
    release = SimpleNamespace(status="published", version="1.0.1", manifest="latest.yml", feed=lambda *a, **kw: {})
    catalog = SimpleNamespace(source="local", auto_check=True, revision="1", available=lambda *_: [release])
    read = AsyncMock(return_value=catalog)
    app.dependency_overrides[updates.UpdateService] = lambda: SimpleNamespace(edition="standard", read=read)
    issued = (
        await desktop.platform.issue(7, 9, "bisheng-desktop") if kind == "platform" else await legacy_login(desktop)
    )
    browser = await desktop.platform.issue(8, 10, "bisheng-web")
    cookies = cookie(browser)
    bearer = {"Authorization": "Bearer " + issued["access_token"]}
    async with client(app) as http:
        for path in PATHS:
            for headers in (bearer, {**cookies, **bearer}):
                assert (await http.get(path, headers=headers)).status_code == 200
                read.assert_awaited_once_with("9")
                read.reset_mock()
            for headers in (
                {},
                cookies,
                {**cookies, "Authorization": "Bearer invalid"},
                {"Authorization": "Bearer " + browser["access_token"]},
                [("Authorization", bearer["Authorization"]), ("Authorization", "Bearer invalid")],
            ):
                assert (await http.get(path, headers=headers)).status_code == 401
                read.assert_not_awaited()
        for path in (ROOT + "/admin/updates", ROOT + "/updates/latest/windows/x64/download"):
            assert (await http.get(path, headers={**cookies, **bearer})).status_code == 400
            read.assert_not_awaited()


def test_update_credential_boundary_is_exact():
    for url in PATHS:
        path = url.partition("?")[0]
        assert owns_dsh_credential("GET", path)
        assert not owns_dsh_credential("POST", path)
        assert not owns_dsh_credential("GET", path + "/other")
    for path in (
        FEED + "/versionsXjson",
        FEED + "/archive/file",
        ROOT + "/admin/updates",
        ROOT + "/updates/latest/windows/x64/download",
    ):
        assert not owns_dsh_credential("GET", path)
