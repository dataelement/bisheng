"""HTTP contract over an isolated catalog and private object store."""

from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
import yaml
from fastapi import FastAPI, HTTPException

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.dsh.api.dependencies import desktop_principal, get_settings
from bisheng.dsh.api.endpoints import updates
from bisheng.dsh.domain.services import updates as service

ADMIN = "/dsh/admin/updates"
FEED = "/dsh/updates/feed/windows/x64"
DOWNLOAD = "/dsh/updates/latest/windows/x64/download"


@pytest.fixture
async def api(monkeypatch):
    rows = {}
    objects = {}

    async def read(self):
        return rows.get(self.key)

    @asynccontextmanager
    async def locked(self, initial):
        item = SimpleNamespace(value=rows.get(self.key, initial))
        yield item
        rows[self.key] = item.value

    def extract(file, dest, edition):
        assert edition == "standard"
        version = file.read().decode()
        (dest / "setup.exe").write_bytes(version.encode())
        (dest / "latest.yml").write_bytes(b"manifest")
        return {
            "version": version,
            "platform": "windows",
            "arch": "x64",
            "installer": "setup.exe",
            "upgrade": "setup.exe",
            "manifest": "latest.yml",
            "note": "original",
            "blockmap": None,
        }

    class Storage:
        def __init__(self, **kwargs):
            pass

        def upload(self, prefix, directory, names):
            for name in names:
                objects[prefix + name] = (directory / name).read_bytes()
            return {name: {"size": len(objects[prefix + name]), "sha512": "test"} for name in names}

        def remove(self, prefix, files):
            for name in files:
                del objects[prefix + name]

        def verify(self, key, metadata, destination=None):
            if len(objects[key]) != metadata["size"]:
                raise OSError()
            if destination:
                destination.write_bytes(objects[key])

    monkeypatch.setenv("BISHENG_UPDATE_EDITION", "standard")
    monkeypatch.setattr(service.DshSettingsRepository, "read", read)
    monkeypatch.setattr(service.DshSettingsRepository, "locked", locked)
    monkeypatch.setattr(service, "extract_release", extract)
    monkeypatch.setattr(service, "UpdateStorage", Storage)
    app = FastAPI()
    for router in (updates.browser, updates.admin, updates.desktop):
        app.include_router(router)
    user = SimpleNamespace(tenant_id=7)
    app.dependency_overrides[updates.managed_tenant] = lambda: user.tenant_id
    app.dependency_overrides[get_settings] = lambda: None
    app.dependency_overrides[UserPayload.get_admin_user] = lambda: user
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user
    app.dependency_overrides[desktop_principal] = lambda: user
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://local.test") as client:
        yield client, user, objects, app


async def upload(client, version):
    return await client.post(
        ADMIN + "/releases", files={"file": ("bundle.zip", version.encode())}, data={"note": "edited"}
    )


async def revision(client):
    return (await client.get(ADMIN)).json()["data"]["revision"]


async def publish(client, release_id, previous=None, expected=None):
    expected = await revision(client) if expected is None else expected
    return await client.post(
        f"{ADMIN}/releases/{release_id}/publish", json={"previous_id": previous, "revision": expected}
    )


@pytest.mark.parametrize("edition", ["standard", "custom"])
@pytest.mark.parametrize("legacy", [None, "https://example.org/old-download"])
async def test_browser_config_before_first_source_selection(api, monkeypatch, edition, legacy):
    from bisheng.dsh.api.endpoints import settings
    from bisheng.dsh.domain.schemas.settings import DshManagementSettings

    client, user, _, app = api
    monkeypatch.setenv("BISHENG_UPDATE_EDITION", edition)
    current = DshManagementSettings(download_url=legacy) if legacy else DshManagementSettings()

    class CurrentSettings:
        async def read(self):
            return current

    app.include_router(settings.router)
    app.dependency_overrides[settings.settings_service] = CurrentSettings
    app.dependency_overrides[settings.browser_tenant] = lambda: user.tenant_id
    response = await client.get("/dsh/browser-config")
    assert response.status_code == 200
    assert response.json()["data"]["download_url"] == (current.download_url if edition == "standard" else None)


async def test_release_visibility_and_atomic_conflicts(api):
    client, user, objects, _app = api
    assert (await client.get(ADMIN)).json()["data"]["source"] is None
    assert await service.UpdateService().browser(7) == {}
    await client.put(ADMIN, json={"source": "local", "auto_check": False, "revision": "0"})
    settings = await client.get("/dsh/update-settings?platform=windows&arch=x64&version=1.0.0")
    assert settings.json()["data"]["feed_path"] == FEED.replace("/dsh", "api/v1/dsh") + "/"
    first = (await upload(client, "1.0.1")).json()["data"]["id"]
    assert (await client.get(DOWNLOAD)).status_code == 404
    assert (await client.get(FEED + "/versions.json")).json() == {"versions": []}
    assert (await publish(client, first)).status_code == 200
    assert await service.UpdateService().browser() == {"download_url": None}
    assert await service.UpdateService().browser(8) == {}
    assert (await service.UpdateService().browser(7))["update_targets"] == [{"platform": "windows", "arch": "x64"}]
    assert (await client.get(DOWNLOAD)).content == b"1.0.1"
    assert (await upload(client, "1.0.1")).status_code == 409
    assert (await upload(client, "1.0.0")).status_code == 409
    second = (await upload(client, "1.0.2")).json()["data"]["id"]
    assert (await publish(client, second)).status_code == 409
    key = f"7/standard/{second}/setup.exe"
    objects[key] = b"corrupt"
    assert (await publish(client, second, first)).status_code == 503
    assert (await client.get(DOWNLOAD)).content == b"1.0.1"
    objects[key] = b"1.0.2"
    assert (await publish(client, second, first)).status_code == 200
    assert (await client.get(DOWNLOAD)).content == b"1.0.2"
    assert (await client.delete(f"{ADMIN}/releases/{first}")).status_code == 404
    latest = await client.get(FEED + "/latest/latest.yml")
    assert latest.headers["cache-control"] == "no-store"
    manifest = yaml.safe_load(latest.content)
    assert manifest["files"][0]["url"] == "../archive/1.0.2/setup.exe"
    assert manifest["releaseNotes"] == "edited"
    old = FEED + "/archive/1.0.1/setup.exe"
    assert (await client.get(old)).content == b"1.0.1"
    assert (await client.get(FEED + "/archive/1.0.1/not-found")).status_code == 404
    user.tenant_id = 8
    assert (await client.get(old)).status_code == 404
    assert (await client.get(DOWNLOAD)).status_code == 404
    assert (await client.get(ADMIN)).json()["data"]["releases"] == []
    user.tenant_id = 7
    await client.put(ADMIN, json={"source": "official", "auto_check": False, "revision": await revision(client)})
    assert (await client.get(old)).status_code == 404
    assert (await client.get(DOWNLOAD)).status_code == 404
    assert len((await client.get(ADMIN)).json()["data"]["releases"]) == 2


async def test_auth_and_draft_delete(api):
    client, _user, objects, app = api
    draft = (await upload(client, "1.0.1")).json()["data"]["id"]
    assert (await client.delete(f"{ADMIN}/releases/{draft}")).status_code == 200
    assert not objects

    def forbidden():
        raise HTTPException(403)

    def anonymous():
        raise HTTPException(401)

    app.dependency_overrides[updates.managed_tenant] = forbidden
    app.dependency_overrides[UserPayload.get_login_user] = anonymous
    app.dependency_overrides[desktop_principal] = anonymous
    assert (await upload(client, "1.0.1")).status_code == 403
    assert (await client.get(DOWNLOAD)).status_code == 401
    assert (await client.get(FEED + "/versions.json")).status_code == 401
    assert not objects


def test_storage_refuses_public_and_verifies_exact_bytes(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from minio.error import S3Error

    from bisheng.dsh.infrastructure import update_storage

    client = Mock()
    storage = SimpleNamespace(bucket="public", tmp_bucket="tmp", minio_client_sync=client)
    monkeypatch.setattr(update_storage, "get_minio_storage_sync", lambda: storage)
    monkeypatch.setenv("BISHENG_UPDATE_BUCKET", "public")
    with pytest.raises(RuntimeError):
        update_storage.UpdateStorage()
    monkeypatch.setenv("BISHENG_UPDATE_BUCKET", "private")
    client.get_bucket_policy.return_value = '{"Statement":[]}'
    with pytest.raises(RuntimeError):
        update_storage.UpdateStorage()
    client.get_bucket_policy.side_effect = S3Error(None, "NoSuchBucketPolicy", "", "", "", "")
    private = update_storage.UpdateStorage()
    client.make_bucket.assert_not_called()
    (tmp_path / "setup.exe").write_bytes(b"sample")
    metadata = private.upload("7/standard/test/", tmp_path, {"setup.exe"})["setup.exe"]
    client.get_object.return_value.stream.return_value = [b"sa", b"mple"]
    private.verify("7/standard/test/setup.exe", metadata, tmp_path / "copy")
    assert (tmp_path / "copy").read_bytes() == b"sample"
    client.get_object.return_value.stream.return_value = [b"tamper"]
    with pytest.raises(OSError):
        private.verify("7/standard/test/setup.exe", metadata)
    assert client.get_object.return_value.close.call_count == 2


async def test_admission_does_not_accept_tenant_header_or_browser_for_native_feed(api, monkeypatch):
    from unittest.mock import AsyncMock

    from bisheng.admin.application import request_admission
    from bisheng.dsh.api.router import router

    _, user, _, original = api
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.include_router(router)
    app.dependency_overrides.update(original.dependency_overrides)
    del app.dependency_overrides[updates.managed_tenant]
    request_admission.install_request_admission(app)
    from bisheng.admin.domain.services import tenant_scope

    monkeypatch.setattr(tenant_scope, "settings", SimpleNamespace(multi_tenant=SimpleNamespace(enabled=True)))

    async def status(tenant):
        return "active" if tenant in (7, 8) else None

    monkeypatch.setattr(tenant_scope.TenantScopeRepository, "status", status)

    def no_desktop_session():
        raise HTTPException(401)

    auth = AsyncMock(side_effect=HTTPException(401))
    monkeypatch.setattr(request_admission, "authenticate_browser", auth)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://local.test") as client:
        assert (await client.get(DOWNLOAD)).status_code == 401
        assert (await client.get(ADMIN)).status_code == 401
        auth.side_effect = None
        user.user_id = 99
        user.is_global_super = False
        auth.return_value = user
        assert (
            await client.put(ADMIN, json={"source": "local", "auto_check": False, "revision": "0"})
        ).status_code == 403
        assert (await upload(client, "1.0.1")).status_code == 403
        assert (await client.get(ADMIN, headers={"X-Management-Tenant": "8"})).status_code == 409
        user.is_global_super = True
        assert (await client.get(ADMIN)).status_code == 400
        assert (await client.get(ADMIN, headers={"X-Management-Tenant": "9"})).status_code == 400
        client.headers["X-Management-Tenant"] = "8"
        assert (await client.get(ADMIN + "?tenant_id=7")).status_code == 409
        assert (
            await client.put(ADMIN, json={"source": "local", "auto_check": True, "revision": "0"})
        ).status_code == 200
        draft = (await upload(client, "1.0.1")).json()["data"]["id"]
        rev_b = await revision(client)
        client.headers["X-Management-Tenant"] = "7"
        state = (await client.get(ADMIN)).json()["data"]
        assert state["source"] is None and not state["auto_check"] and state["releases"] == []
        assert (await client.delete(f"{ADMIN}/releases/{draft}")).status_code == 404
        assert (
            await client.put(ADMIN, json={"source": "official", "auto_check": False, "revision": "0"})
        ).status_code == 200
        client.headers["X-Management-Tenant"] = "8"
        assert await revision(client) == rev_b
        assert (await publish(client, draft)).status_code == 200
        # The managing admin remains an employee of 7 even while administering 8.
        settings = "/dsh/update-settings?platform=windows&arch=x64&version=1.0.0"
        assert (await client.get(settings)).json()["data"]["source"] == "official"
        assert (await client.get(DOWNLOAD)).status_code == 404
        user.is_global_super = False
        user.tenant_id = 8
        client.headers["X-Management-Tenant"] = "7"
        policy = (await client.get(settings)).json()["data"]
        assert policy["source"] == "local" and policy["auto_check"] and policy["revision"] == rev_b
        assert (await client.get(DOWNLOAD)).content == b"1.0.1"
        app.dependency_overrides[desktop_principal] = no_desktop_session
        assert (await client.get(FEED + "/versions.json")).status_code == 401


async def test_stale_admin_cannot_overwrite_policy_or_publish(api, monkeypatch):
    client, _, _, _ = api

    async def save(source, expected, auto=False):
        return await client.put(ADMIN, json={"source": source, "revision": expected, "auto_check": auto})

    assert (await save("official", "0")).status_code == 200
    public = await revision(client)
    assert (await save("local", public)).status_code == 200
    private = await revision(client)
    assert (await save("official", public, True)).status_code == 409
    assert (await save("local", private, True)).status_code == 200
    assert (await save("local", private)).status_code == 409
    state = (await client.get(ADMIN)).json()["data"]
    assert state["source"] == "local" and state["auto_check"] is True
    draft = (await upload(client, "1.0.1")).json()["data"]["id"]
    assert (await publish(client, draft, expected=private)).status_code == 409
    original = service.storage_call

    async def switch_while_verifying(fn, *args):
        result = await original(fn, *args)
        assert (await save("official", state["revision"])).status_code == 200
        return result

    monkeypatch.setattr(service, "storage_call", switch_while_verifying)
    assert (await publish(client, draft)).status_code == 409
    assert (await publish(client, draft)).status_code == 409
    assert (await client.get(ADMIN)).json()["data"]["releases"][0]["status"] == "draft"
