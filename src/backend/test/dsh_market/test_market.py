import hashlib
import io
import json
import stat
import zipfile
from contextlib import contextmanager

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from bisheng.common.errcode.base import BaseErrorCode
from bisheng.core.database.model_discovery import discover_sqlmodel_module_names
from bisheng.dsh_market.api.auth import MarketActor, market_actor, market_admin
from bisheng.dsh_market.api.endpoints import router
from bisheng.dsh_market.domain.bundle import BundleError, validate_bundle
from bisheng.dsh_market.domain.models import MarketVersion
from bisheng.dsh_market.domain.repository import ConflictError, MarketRepository
from bisheng.dsh_market.domain.service import MarketService
from bisheng.dsh_market.infrastructure import get_market_service


def bundle(version="1.0.0", dependencies=None, extra=None):
    package = {
        "name": "company-demo",
        "version": version,
        "type": "module",
        "main": "index.js",
        "dependencies": dependencies or {},
    }
    contents = {
        "node_modules/company-demo/package.json": json.dumps(package).encode(),
        "node_modules/company-demo/index.js": b"export function apply(ctx) { return undefined }",
    }
    manifest = {
        "schema_version": 1,
        "plugin": {
            "name": "company-demo",
            "version": version,
            "display_name": "Company Demo",
            "description": "Internal reporting",
            "publisher": "Company",
            "license": "MIT",
            "desktop_min": "0.1.1",
            "permissions": [],
            "services": [],
            "changelog": "First release",
        },
        "targets": {"darwin-arm64": {name: hashlib.sha256(data).hexdigest() for name, data in contents.items()}},
    }
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        for name, data in contents.items():
            archive.writestr("bundles/darwin-arm64/" + name, data)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return stream.getvalue()


class MemoryStorage:
    def __init__(self):
        self.objects = {}

    def put(self, tenant, digest, data):
        self.objects[tenant, digest] = data

    def get(self, tenant, digest):
        return self.objects[tenant, digest]


def _user_table():
    """F007: the market views look up publisher names in ``user``."""
    from bisheng.user.domain.models.user import User

    return User.__table__


@pytest.fixture
def service():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(
        engine,
        tables=[table for name, table in SQLModel.metadata.tables.items() if name.startswith("dsh_market_")]
        + [_user_table()],
    )

    @contextmanager
    def sessions():
        with Session(engine) as session:
            yield session

    return MarketService(MarketRepository(sessions), MemoryStorage())


def published(service, tenant=2, version="1.0.0"):
    job = service.import_bundle(tenant, 20, bundle(version))
    plugin = service.repository.list(tenant)["data"][0]
    assert job["status"] == "completed"
    assert plugin["current_version_id"] == job["version_id"]
    return plugin


def test_offline_bundle_and_dependency_closure():
    assert validate_bundle(bundle())["plugin"]["name"] == "company-demo"
    with pytest.raises(BundleError, match="Missing bundled dependency"):
        validate_bundle(bundle(dependencies={"left-pad": "1.3.0"}))


def test_market_tables_are_discovered_by_online_schema_bootstrap():
    assert "bisheng.dsh_market.domain.models" in discover_sqlmodel_module_names()


def test_large_manifest_catalog_keeps_order_and_current_employee_version(service):
    plugin = published(service, version="1.0.0")
    latest = service.import_bundle(2, 20, bundle(version="1.1.0"))
    with service.repository.sessions() as db:
        versions = db.exec(select(MarketVersion)).all()
        expected = [v.id for v in sorted(versions, key=lambda v: (-v.created_at.timestamp(), v.id))]
        for version in versions:
            version.manifest = {
                **version.manifest,
                "targets": {"darwin-arm64": {f"node_modules/dep/file-{i}.js": "a" * 64 for i in range(14000)}},
            }
            db.add(version)
        db.commit()
        engine = db.get_bind()

    def require_scalar_sort(_conn, _cursor, statement, _parameters, _context, _many):
        sql = statement.lower()
        if "dsh_market_version" in sql and "order by" in sql:
            assert "dsh_market_version.manifest" not in sql, "Large JSON manifests exceed MySQL sort memory"

    event.listen(engine, "before_cursor_execute", require_scalar_sort)
    try:
        admin = service.repository.get(2, plugin["id"])
        assert [v["id"] for v in admin["versions"]] == expected
        employee = service.list_plugins(2, employee=True)["data"][0]
        assert [v["id"] for v in employee["versions"]] == [latest["version_id"]]
        assert employee["versions"][0]["manifest"]["targets"] == {"darwin-arm64": {}}
        assert service.repository.get(3, plugin["id"]) is None
    finally:
        event.remove(engine, "before_cursor_execute", require_scalar_sort)


@pytest.mark.parametrize(
    "path", ["../escape", "/escape", "bundles/darwin-arm64/../escape", "C:/escape", "foo\\bar", "extra.txt"]
)
def test_rejects_unsafe_or_unlisted_files(path):
    with pytest.raises(BundleError):
        validate_bundle(bundle(extra={path: b"bad"}))


def test_rejects_symlinks():
    stream = io.BytesIO(bundle())
    with zipfile.ZipFile(stream, "a") as archive:
        info = zipfile.ZipInfo("link")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "/etc/passwd")
    with pytest.raises(BundleError):
        validate_bundle(stream.getvalue())


def test_idempotent_import_and_same_version_overwrite(service):
    data = bundle()
    first = service.import_bundle(2, 20, data)
    assert service.import_bundle(2, 20, data)["id"] == first["id"]
    modified = data + b"different container bytes"
    other = service.import_bundle(2, 20, modified)
    assert other["status"] == "completed"
    assert other["version_id"] == first["version_id"]
    assert service.repository.list(2)["total"] == 1
    assert len(service.repository.list(2)["data"][0]["versions"]) == 1
    plugin = service.repository.list(2)["data"][0]
    assert service.download(2, plugin["id"], first["version_id"])[0] == modified


def test_tenant_isolation_on_list_detail_download_and_mutation(service):
    plugin = published(service)
    assert service.repository.list(3)["total"] == 0
    assert service.repository.get(3, plugin["id"]) is None
    assert service.repository.audits(3, plugin["id"]) == []
    with pytest.raises(LookupError):
        service.download(3, plugin["id"], plugin["current_version_id"])
    with pytest.raises(LookupError):
        service.change(3, 30, plugin["id"], plugin["revision"], "disable")


def test_new_import_publishes_atomically_and_stale_changes_fail(service):
    plugin = published(service)
    old = plugin["current_version_id"]
    job = service.import_bundle(2, 20, bundle("1.1.0"))
    current = service.repository.get(2, plugin["id"])
    with pytest.raises(ConflictError):
        service.change(2, 20, plugin["id"], plugin["revision"], "publish", job["version_id"])
    assert current["current_version_id"] == job["version_id"]
    assert current["current_version_id"] != old
    new_version = next(v for v in current["versions"] if v["id"] == job["version_id"])
    service.storage.objects[2, new_version["digest"]] = b"corrupt"
    with pytest.raises(BundleError):
        service.change(2, 20, plugin["id"], current["revision"], "publish", job["version_id"])
    assert service.repository.get(2, plugin["id"])["current_version_id"] == job["version_id"]


def test_unpublish_usage_and_plugin_wide_disable(service):
    plugin = published(service)
    version = plugin["current_version_id"]
    plugin = service.change(2, 20, plugin["id"], plugin["revision"], "unpublish")
    assert service.repository.list(2, employee=True)["total"] == 0
    assert not service.repository.policies(2)[0]["disabled"]
    assert service.repository.policies(2)[0]["versions"][0]["id"] == version
    with pytest.raises(LookupError):
        service.download(2, plugin["id"], version)
    plugin = service.change(2, 20, plugin["id"], plugin["revision"], "disable")
    assert service.repository.policies(2)[0]["disabled"]
    plugin = service.change(2, 20, plugin["id"], plugin["revision"], "publish", version)
    assert not plugin["disabled"]
    assert len(service.download(2, plugin["id"], version)[0]) > 0


def test_search_and_publication_status(service):
    published(service)
    service.import_bundle(2, 20, bundle("1.1.0"))
    assert service.repository.list(2, "company", status="published")["total"] == 1
    assert service.repository.list(2, status="unpublished")["total"] == 0
    assert service.repository.list(2, "REPORTING", employee=True)["total"] == 1
    assert service.repository.list(2, "%")["total"] == 0


def test_recover_persisted_validation_task(service):
    data = bundle()
    digest = hashlib.sha256(data).hexdigest()
    service.storage.put(2, digest, data)
    task = service.repository.create_import(2, 20, digest)
    replacement_worker = MarketService(service.repository, service.storage)
    assert replacement_worker.validate_import(2, task["id"])["status"] == "completed"
    plugin = service.repository.list(2, employee=True)["data"][0]
    assert replacement_worker.validate_import(2, task["id"])["status"] == "completed"
    assert service.repository.get(2, plugin["id"])["revision"] == plugin["revision"]


def test_api_contract_and_admin_boundary(service):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    @app.exception_handler(BaseErrorCode)
    async def error_handler(request, error):
        return JSONResponse(error.to_dict())

    app.dependency_overrides[get_market_service] = lambda: service
    app.dependency_overrides[market_actor] = lambda: MarketActor(2, 20)
    client = TestClient(app)
    assert client.get("/api/v1/dsh/market/admin/plugins").json()["status_code"] == 26204
    app.dependency_overrides[market_admin] = lambda: MarketActor(2, 20, admin=True)
    result = client.post(
        "/api/v1/dsh/market/admin/imports", files={"file": ("plugin.zip", bundle(), "application/zip")}
    )
    assert result.json()["data"]["status"] == "completed"
    assert client.get("/api/v1/dsh/market/catalog").json()["data"]["total"] == 1
    row = client.get("/api/v1/dsh/market/admin/plugins").json()["data"]["data"][0]
    response = client.get(f"/api/v1/dsh/market/plugins/{row['id']}/versions/{row['current_version_id']}/artifact")
    assert response.headers["content-type"] == "application/zip"
    assert hashlib.sha256(response.content).hexdigest() == row["versions"][0]["digest"]
    app.dependency_overrides[market_actor] = lambda: MarketActor(3, 30)
    assert client.get("/api/v1/dsh/market/catalog").json()["data"]["total"] == 0


def test_install_policy_is_tenant_scoped_and_exposed_to_desktop(service):
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    @app.exception_handler(BaseErrorCode)
    async def error_handler(request, error):
        return JSONResponse(error.to_dict())

    app.dependency_overrides[get_market_service] = lambda: service
    app.dependency_overrides[market_actor] = lambda: MarketActor(2, 20)
    client = TestClient(app)
    url = "/api/v1/dsh/market/admin/install-policy"
    assert client.get(url).json()["status_code"] == 26204
    response = client.get("/api/v1/dsh/market/capabilities")
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["data"]["allow_third_party_plugins"] is False

    app.dependency_overrides[market_admin] = lambda: MarketActor(2, 20, admin=True)
    assert client.get(url).json()["data"]["allow_third_party_workbenches"] is False
    changed = client.patch(url, json={"field": "allow_third_party_plugins", "allowed": True}).json()["data"]
    assert changed == {
        "tenant_id": 2,
        "allow_third_party_plugins": True,
        "allow_third_party_workbenches": False,
    }
    client.patch(url, json={"field": "allow_third_party_workbenches", "allowed": True})
    caps = client.get("/api/v1/dsh/market/capabilities").json()["data"]
    assert caps["allow_third_party_plugins"] is True
    assert caps["allow_third_party_workbenches"] is True
    assert client.patch(url, json={"field": "unknown", "allowed": False}).status_code == 422

    app.dependency_overrides[market_actor] = lambda: MarketActor(3, 30)
    app.dependency_overrides[market_admin] = lambda: MarketActor(3, 30, admin=True)
    assert client.get(url).json()["data"]["allow_third_party_plugins"] is False
    assert client.get("/api/v1/dsh/market/capabilities").json()["data"]["allow_third_party_workbenches"] is False


def test_reimport_restores_legacy_unpublished_and_preserves_present_version(service):
    plugin = published(service)
    service.change(2, 20, plugin["id"], plugin["revision"], "unpublish")
    service.import_bundle(2, 20, bundle())
    assert service.repository.get(2, plugin["id"])["current_version_id"] == plugin["current_version_id"]
    newer = published(service, version="1.1.0")
    service.import_bundle(2, 20, bundle())
    assert service.repository.get(2, plugin["id"])["current_version_id"] == newer["current_version_id"]


def test_invalid_update_preserves_published_version_and_import_records_distribution(service):
    plugin = published(service)
    result = service.import_bundle(2, 20, bundle("1.1.0", dependencies={"missing-lib": "1.0.0"}))
    assert result["status"] == "failed"
    assert service.repository.get(2, plugin["id"]) == plugin
    audit = service.repository.audits(2, plugin["id"])[0]
    assert audit["action"] == "import"
    assert audit["before"]["current_version_id"] is None
    assert audit["after"]["current_version_id"] == plugin["current_version_id"]
    assert "audit" not in service.detail(2, plugin["id"])


def test_legacy_disabled_plugins_use_unpublished_state_and_remain_revoked(service):
    plugin = published(service)
    off = service.change(2, 20, plugin["id"], plugin["revision"], "disable")
    assert off["status"] == "unpublished"
    assert service.repository.list(2, status="unpublished")["total"] == 1
    assert service.repository.policies(2)[0]["disabled"]


@pytest.mark.parametrize("legacy_key", [None, "retired-unused-market-key"])
@pytest.mark.parametrize("desktop", [False, True])
def test_market_sync_uses_online_identity_without_signing_key(service, monkeypatch, legacy_key, desktop):
    if legacy_key is None:
        monkeypatch.delenv("BISHENG_DSH_MARKET_SIGNING_KEY", raising=False)
    else:
        monkeypatch.setenv("BISHENG_DSH_MARKET_SIGNING_KEY", legacy_key)
    plugin = published(service)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[market_actor] = lambda: MarketActor(2, 20, desktop=desktop)
    app.dependency_overrides[get_market_service] = lambda: service
    with TestClient(app) as client:
        response = client.get("/api/v1/dsh/market/capabilities")
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        capability = response.json()["data"]
        assert capability["enabled"] is True and capability["contract_version"] == 2
        assert capability["tenant_id"] == "2"
        assert capability["allow_third_party_plugins"] is False
        assert capability["allow_third_party_workbenches"] is False
        assert "public_key" not in capability and "lease_seconds" not in capability
        catalog = client.get("/api/v1/dsh/market/catalog")
        assert catalog.headers["cache-control"] == "no-store"
        assert catalog.json()["data"]["total"] == 1
        result = client.post("/api/v1/dsh/market/sync", json={"device_id": "device-1", "plugins": []})
        assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
        snapshot = result.json()["data"]
        assert snapshot["tenant_id"] == "2" and snapshot["user_id"] == "20"
        assert snapshot["device_id"] == "device-1" and isinstance(snapshot["synced_at"], int)
        assert snapshot["policies"][0]["plugin_id"] == plugin["id"]
        assert "signature" not in snapshot and "payload" not in snapshot
        assert "expires_at" not in snapshot and "issued_at" not in snapshot

        app.dependency_overrides[market_actor] = lambda: MarketActor(3, 30, desktop=desktop)
        other = client.post("/api/v1/dsh/market/sync", json={"device_id": "device-1", "plugins": []}).json()["data"]
        assert other["tenant_id"] == "3" and other["user_id"] == "30"
        assert other["policies"] == []


def test_admin_scope_requires_role_and_active_tenant(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    from starlette.requests import Request

    from bisheng.common import permission_identity
    from bisheng.common.errcode.dsh_market import MarketPermissionError
    from bisheng.dsh_market import infrastructure

    active = AsyncMock(return_value=True)
    checker = AsyncMock(return_value=True)
    monkeypatch.setattr(infrastructure, "tenant_is_active", active)
    monkeypatch.setattr(permission_identity, "check_tenant_admin", checker)
    request = Request({"type": "http", "headers": [(b"x-dsh-market-tenant", b"3")]})
    with pytest.raises(MarketPermissionError):
        asyncio.run(market_admin(request, MarketActor(2, 20)))
    active.assert_not_called()
    with pytest.raises(MarketPermissionError):
        asyncio.run(market_admin(request, MarketActor(1, 10, True)))
    from bisheng.core.context.tenant import (
        get_is_management_api,
        get_visible_tenant_ids,
        set_admin_scope_tenant_id,
        set_is_management_api,
    )

    async def own_tenant():
        set_admin_scope_tenant_id(3)
        set_is_management_api(True)
        own = Request({"type": "http", "headers": []})
        own.state.market_management_tenant = 3
        result = await market_admin(own, MarketActor(1, 10, True))
        assert not get_is_management_api()
        assert get_visible_tenant_ids() == frozenset({1})
        return result

    assert asyncio.run(own_tenant()).tenant_id == 1
    active.assert_awaited_once_with(1)
    active.return_value = False
    with pytest.raises(MarketPermissionError):
        asyncio.run(own_tenant())


def test_admin_scope_opens_to_plugin_workbench_menu_holders_without_policy_rights(monkeypatch):
    """F002: the "plugin_workbench" menu manages the market; install policy stays with administrators."""
    import asyncio
    from unittest.mock import AsyncMock

    from starlette.requests import Request

    from bisheng.common import permission_identity
    from bisheng.common.errcode.dsh_market import MarketPermissionError
    from bisheng.dsh_market import infrastructure
    from bisheng.dsh_market.api import auth as market_auth
    from bisheng.dsh_market.api.auth import market_tenant_admin

    monkeypatch.setattr(infrastructure, "tenant_is_active", AsyncMock(return_value=True))
    monkeypatch.setattr(permission_identity, "check_tenant_admin", AsyncMock(return_value=False))
    holds_menu = AsyncMock(return_value=True)
    monkeypatch.setattr(market_auth, "_holds_plugin_workbench_menu", holds_menu)
    request = Request({"type": "http", "headers": []})

    manager = asyncio.run(market_admin(request, MarketActor(2, 20)))
    assert manager.admin is False and manager.tenant_id == 2
    holds_menu.assert_awaited_once_with(20)
    with pytest.raises(MarketPermissionError):
        asyncio.run(market_tenant_admin(manager))

    holds_menu.return_value = False
    with pytest.raises(MarketPermissionError):
        asyncio.run(market_admin(request, MarketActor(2, 21)))

    monkeypatch.setattr(permission_identity, "check_tenant_admin", AsyncMock(return_value=True))
    admin = asyncio.run(market_admin(request, MarketActor(2, 22)))
    assert admin.admin is True
    assert asyncio.run(market_tenant_admin(admin)) is admin


def test_install_policy_and_context_expose_admin_only_editing(service):
    from bisheng.dsh_market.api.auth import market_tenant_admin

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")

    @app.exception_handler(BaseErrorCode)
    async def error_handler(request, error):
        return JSONResponse(error.to_dict())

    app.dependency_overrides[get_market_service] = lambda: service
    app.dependency_overrides[market_admin] = lambda: MarketActor(2, 20, admin=False)
    client = TestClient(app)
    assert client.get("/api/v1/dsh/market/admin/context").json()["data"] == {
        "tenant_id": 2,
        "install_policy_editable": False,
        "is_admin": False,
    }
    url = "/api/v1/dsh/market/admin/install-policy"
    assert client.get(url).json()["status_code"] == 26204
    assert (
        client.patch(url, json={"field": "allow_third_party_plugins", "allowed": True}).json()["status_code"] == 26204
    )
    assert client.get("/api/v1/dsh/market/capabilities", headers={}).status_code in (200, 401, 403)

    app.dependency_overrides[market_admin] = lambda: MarketActor(2, 20, admin=True)
    assert client.get("/api/v1/dsh/market/admin/context").json()["data"]["install_policy_editable"] is True
    assert client.get(url).json()["data"]["allow_third_party_plugins"] is False
    assert market_tenant_admin  # dependency resolves through the overridden market_admin


def test_market_transition_audit_records_old_and_new_distribution(service):
    plugin = published(service)
    service.change(2, 20, plugin["id"], plugin["revision"], "disable")
    audit = service.repository.audits(2, plugin["id"])[0]
    assert audit["before"] == {"current_version_id": plugin["current_version_id"], "disabled": False, "deleted": False}
    assert audit["after"] == {"current_version_id": None, "disabled": True, "deleted": False}
    assert audit["result"] == "succeeded"


def test_delete_hides_catalog_detail_and_download_but_retains_installed_policy(service):
    plugin = published(service)
    version = plugin["current_version_id"]
    service.change(2, 20, plugin["id"], plugin["revision"], "delete")
    assert service.list_plugins(2)["total"] == 0
    assert service.list_plugins(2, employee=True)["total"] == 0
    with pytest.raises(LookupError):
        service.detail(2, plugin["id"])
    with pytest.raises(LookupError):
        service.download(2, plugin["id"], version)
    with pytest.raises(LookupError):
        service.change(2, 20, plugin["id"], plugin["revision"] + 1, "publish", version)
    policy = service.repository.policies(2)[0]
    assert policy["current_version_id"] is None
    assert not policy["disabled"]
    assert policy["versions"][0]["id"] == version
    assert service.repository.audits(2, plugin["id"])[0]["action"] == "delete"


def test_delete_requires_current_revision_and_own_tenant(service):
    plugin = published(service)
    with pytest.raises(LookupError):
        service.change(3, 30, plugin["id"], plugin["revision"], "delete")
    with pytest.raises(ConflictError):
        service.change(2, 20, plugin["id"], plugin["revision"] - 1, "delete")
    assert service.detail(2, plugin["id"])["current_version_id"] == plugin["current_version_id"]


def test_deleted_plugin_can_be_reimported_with_same_bundle_or_new_version(service):
    data = bundle()
    first = service.import_bundle(2, 20, data)
    plugin = service.list_plugins(2)["data"][0]
    service.change(2, 20, plugin["id"], plugin["revision"], "delete")
    assert service.import_bundle(2, 21, data)["status"] == "completed"
    restored = service.detail(2, plugin["id"])
    assert restored["current_version_id"] == first["version_id"]
    assert len(restored["versions"]) == 1
    service.change(2, 20, plugin["id"], restored["revision"], "delete")
    invalid = service.import_bundle(2, 20, bundle("1.1.0", dependencies={"missing": "1.0.0"}))
    assert invalid["status"] == "failed"
    assert service.list_plugins(2)["total"] == 0
    new = service.import_bundle(2, 20, bundle("1.1.0"))
    assert service.detail(2, plugin["id"])["current_version_id"] == new["version_id"]


def test_delete_api_and_download_race(service):
    plugin = published(service)
    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[get_market_service] = lambda: service
    app.dependency_overrides[market_admin] = lambda: MarketActor(2, 20, admin=True)
    client = TestClient(app)
    result = client.delete(f"/api/v1/dsh/market/admin/plugins/{plugin['id']}", params={"revision": plugin["revision"]})
    assert result.json()["data"] == {"id": plugin["id"], "deleted": True}
    assert client.get("/api/v1/dsh/market/admin/plugins").json()["data"]["total"] == 0
    restored = published(service)
    get = service.storage.get

    def delete_during_read(tenant, digest):
        data = get(tenant, digest)
        service.change(tenant, 20, restored["id"], restored["revision"], "delete")
        return data

    service.storage.get = delete_during_read
    with pytest.raises(ConflictError):
        service.download(2, restored["id"], restored["current_version_id"])


def test_deleted_column_migration_upgrades_old_rows_and_replays():
    import runpy
    from pathlib import Path

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import text

    migration = runpy.run_path(
        str(Path(__file__).parents[2] / "bisheng/core/database/alembic/versions/v3_0_0_f064_enterprise_market.py")
    )
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE dsh_market_plugin (id VARCHAR(32) PRIMARY KEY)"))
        connection.execute(text("INSERT INTO dsh_market_plugin (id) VALUES ('existing')"))
        with Operations.context(MigrationContext.configure(connection)):
            migration["upgrade"]()
            migration["upgrade"]()
        assert connection.execute(text("SELECT id, deleted FROM dsh_market_plugin")).one() == ("existing", 0)


def test_preview_is_read_only_and_lower_versions_are_rejected(service):
    data = bundle("1.10.0")
    preview = service.preview_bundle(2, data)
    assert preview["current_version"] is None and preview["allowed"]
    assert service.imports(2) == []
    assert service.repository.list(2)["total"] == 0
    assert service.import_bundle(2, 20, data)["status"] == "completed"
    older = bundle("1.2.0")
    assert service.preview_bundle(2, older)["reason"] == "lower_version"
    result = service.import_bundle(2, 20, older)
    assert result["status"] == "failed"
    assert service.preview_bundle(2, bundle("1.11.0"))["allowed"]
    assert service.import_bundle(2, 20, bundle("1.11.0"))["status"] == "completed"
    assert service.import_bundle(2, 20, data)["status"] == "failed"
    assert service.preview_bundle(3, older)["allowed"]


def test_preview_rechecks_version_after_other_import(service):
    assert service.preview_bundle(2, bundle("1.1.0"))["allowed"]
    service.import_bundle(2, 20, bundle("2.0.0"))
    assert service.import_bundle(2, 20, bundle("1.1.0"))["status"] == "failed"


def test_market_upload_limit_is_512_mib():
    from bisheng.dsh_market.domain.bundle import MAX_UPLOAD_BYTES

    assert MAX_UPLOAD_BYTES == 512 * 1024 * 1024


@pytest.mark.parametrize("kind", ["zip", "tgz"])
def test_community_import_preview_and_artifact_round_trip(service, kind):
    from test.dsh_market.test_community_bundle import package_archive

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[market_actor] = lambda: MarketActor(2, 20, desktop=True)
    app.dependency_overrides[market_admin] = lambda: MarketActor(2, 20, admin=True)
    app.dependency_overrides[get_market_service] = lambda: service
    data = package_archive(kind)
    upload = {"file": ("plugin." + kind, data)}
    with TestClient(app) as client:
        preview = client.post("/api/v1/dsh/market/admin/imports/preview", files=upload).json()["data"]
        assert preview["allowed"] and preview["incoming_version"] == "1.2.0-beta.1"
        result = client.post("/api/v1/dsh/market/admin/imports", files=upload).json()["data"]
        assert result["status"] == "completed"
        plugin = client.get("/api/v1/dsh/market/catalog").json()["data"]["data"][0]
        url = f"/api/v1/dsh/market/plugins/{plugin['id']}/versions/{result['version_id']}/artifact"
        artifact = client.get(url)
        assert artifact.content == data
        assert artifact.headers["etag"] == '"' + hashlib.sha256(data).hexdigest() + '"'
        assert artifact.headers["content-type"] == ("application/gzip" if kind == "tgz" else "application/zip")
        assert artifact.headers["cache-control"] == "no-store"
        release = package_archive(kind, {"version": "1.2.0"})
        upgraded = client.post("/api/v1/dsh/market/admin/imports", files={"file": ("release." + kind, release)})
        assert upgraded.json()["data"]["status"] == "completed"
        older = client.post("/api/v1/dsh/market/admin/imports/preview", files=upload).json()["data"]
        assert not older["allowed"] and older["reason"] == "lower_version"


@pytest.mark.parametrize("kind", ["zip", "tgz"])
def test_same_version_overwrite_api_story_updates_bytes_metadata_and_sync(service, kind):
    from test.dsh_market.test_community_bundle import package_archive

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    app.dependency_overrides[market_actor] = lambda: MarketActor(2, 20, desktop=True)
    app.dependency_overrides[market_admin] = lambda: MarketActor(2, 20, admin=True)
    app.dependency_overrides[get_market_service] = lambda: service

    @app.exception_handler(BaseErrorCode)
    async def error_handler(request, error):
        return JSONResponse(error.to_dict())

    base = "/api/v1/dsh/market"
    original = package_archive(kind, {"displayName": "Original", "description": "Original description"})
    replacement = package_archive(
        kind,
        {"displayName": "Replacement", "description": "Replacement description", "os": ["linux"], "cpu": ["x64"]},
        extra={"index.js": b"export function apply() { return 'replacement'; }"},
    )
    original_digest, replacement_digest = (hashlib.sha256(data).hexdigest() for data in (original, replacement))
    with TestClient(app) as client:

        def upload(path, data):
            response = client.post(base + path, files={"file": ("plugin." + kind, data)})
            assert response.status_code == 200
            return response.json()["data"]

        first = upload("/admin/imports", original)
        plugin = client.get(base + "/admin/plugins").json()["data"]["data"][0]
        detail_url = base + "/admin/plugins/" + plugin["id"]
        artifact_url = base + "/plugins/" + plugin["id"] + "/versions/" + first["version_id"] + "/artifact"
        try:
            preview = upload("/admin/imports/preview", replacement)
            assert preview["allowed"] and preview["overwrite"] and not preview["duplicate"]
            changed = upload("/admin/imports", replacement)
            assert changed["status"] == "completed" and changed["version_id"] == first["version_id"]
            current = client.get(detail_url).json()["data"]
            assert current["revision"] == plugin["revision"] + 1
            assert current["updated_at"] > plugin["updated_at"]
            assert current["display_name"] == "Replacement"
            assert current["description"] == "Replacement description"
            assert len(current["versions"]) == 1
            version = current["versions"][0]
            assert version["digest"] == replacement_digest and version["size"] == len(replacement)
            assert version["manifest"]["plugin"]["display_name"] == "Replacement"
            assert set(version["manifest"]["targets"]) == {"linux-x64"}
            artifact = client.get(artifact_url)
            assert artifact.content == replacement
            assert artifact.headers["etag"] == '"' + replacement_digest + '"'
            policy = client.post(base + "/sync", json={"device_id": "overwrite-story", "plugins": []}).json()["data"][
                "policies"
            ][0]
            assert policy["revision"] == current["revision"]
            assert policy["versions"] == [{"id": first["version_id"], "digest": replacement_digest}]
            audit = service.repository.audits(2, plugin["id"])[0]
            assert audit["before"]["digest"] == original_digest
            assert audit["after"]["digest"] == replacement_digest
            assert audit["revision"] == current["revision"] and audit["actor_id"] == 20

            duplicate = upload("/admin/imports/preview", replacement)
            assert duplicate["allowed"] and duplicate["duplicate"] and not duplicate["overwrite"]
            assert upload("/admin/imports", replacement)["id"] == changed["id"]
            assert client.get(detail_url).json()["data"] == current
            assert len(service.repository.audits(2, plugin["id"])) == 2

            restored = upload("/admin/imports", original)
            assert restored["status"] == "completed" and restored["id"] == first["id"]
            restored_detail = client.get(detail_url).json()["data"]
            assert restored_detail["revision"] == current["revision"] + 1
            assert restored_detail["display_name"] == "Original"
            assert restored_detail["versions"][0]["digest"] == original_digest
            artifact = client.get(artifact_url)
            assert artifact.content == original and artifact.headers["etag"] == '"' + original_digest + '"'
            audit = service.repository.audits(2, plugin["id"])[0]
            assert audit["before"]["digest"] == replacement_digest and audit["after"]["digest"] == original_digest

            tenant_original = service.detail(2, plugin["id"])
            app.dependency_overrides[market_actor] = lambda: MarketActor(3, 30, desktop=True)
            app.dependency_overrides[market_admin] = lambda: MarketActor(3, 30, admin=True)
            assert client.get(artifact_url).json()["status_code"] != 200
            assert not upload("/admin/imports/preview", replacement)["overwrite"]
            assert upload("/admin/imports", replacement)["status"] == "completed"
            assert service.detail(2, plugin["id"]) == tenant_original
        finally:
            # Delete via real routes even if a story assertion fails; the DB/storage are test-local.
            for tenant in (2, 3):
                app.dependency_overrides[market_admin] = lambda tenant=tenant: MarketActor(tenant, 20, admin=True)
                for row in service.list_plugins(tenant)["data"]:
                    response = client.delete(base + "/admin/plugins/" + row["id"], params={"revision": row["revision"]})
                    assert response.json()["data"]["deleted"]


@pytest.mark.parametrize("action", ["disable", "delete", "unpublish"])
@pytest.mark.parametrize("changed_bytes", [False, True])
def test_same_version_import_restores_inactive_plugin(service, action, changed_bytes):
    original = bundle()
    first = service.import_bundle(2, 20, original)
    plugin = service.list_plugins(2)["data"][0]
    service.change(2, 20, plugin["id"], plugin["revision"], action)
    data = original + b"replacement" if changed_bytes else original
    restored = service.import_bundle(2, 21, data)
    assert restored["status"] == "completed" and restored["version_id"] == first["version_id"]
    current = service.detail(2, plugin["id"])
    assert current["status"] == "published" and not current["disabled"]
    assert current["revision"] == plugin["revision"] + 2
    assert service.download(2, plugin["id"], first["version_id"])[0] == data


def test_same_version_overwrite_rejects_stale_download_and_publish(service, monkeypatch):
    data = bundle()
    task = service.import_bundle(2, 20, data)
    plugin = service.list_plugins(2)["data"][0]
    get = service.storage.get

    def overwrite_during_read(tenant, digest):
        result = get(tenant, digest)
        monkeypatch.setattr(service.storage, "get", get)
        assert service.import_bundle(tenant, 21, data + b"replacement")["status"] == "completed"
        return result

    monkeypatch.setattr(service.storage, "get", overwrite_during_read)
    with pytest.raises(ConflictError):
        service.download(2, plugin["id"], task["version_id"])
    assert service.detail(2, plugin["id"])["current_version_id"] == task["version_id"]

    current = service.detail(2, plugin["id"])

    # Restore A while publish validates B; revision must reject the stale publish.
    def restore_during_read(tenant, digest):
        result = get(tenant, digest)
        monkeypatch.setattr(service.storage, "get", get)
        service.import_bundle(tenant, 22, data)
        return result

    monkeypatch.setattr(service.storage, "get", restore_during_read)
    with pytest.raises(ConflictError):
        service.change(2, 20, plugin["id"], current["revision"], "publish", task["version_id"])


def test_overwrite_validation_and_lower_version_fail_without_mutation(service):
    data = bundle("2.0.0")
    task = service.import_bundle(2, 20, data)
    plugin = service.list_plugins(2)["data"][0]
    invalid = bundle("2.0.0", dependencies={"missing": "1.0.0"})
    assert service.import_bundle(2, 20, invalid)["status"] == "failed"
    assert service.detail(2, plugin["id"]) == plugin
    lower = bundle("1.0.0") + b"different bytes"
    assert service.preview_bundle(2, lower)["reason"] == "lower_version"
    assert not service.preview_bundle(2, lower)["overwrite"]
    assert service.import_bundle(2, 20, lower)["status"] == "failed"
    assert service.detail(2, plugin["id"]) == plugin
    assert service.download(2, plugin["id"], task["version_id"])[0] == data
    assert len(service.repository.audits(2, plugin["id"])) == 1


def test_same_version_overwrite_rolls_back_when_audit_fails(service):
    data = bundle()
    task = service.import_bundle(2, 20, data)
    plugin = service.list_plugins(2)["data"][0]
    engine = next(service.repository.sessions().gen).get_bind()

    def fail_audit_write(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO dsh_market_audit"):
            raise RuntimeError("audit storage unavailable")

    event.listen(engine, "before_cursor_execute", fail_audit_write)
    try:
        with pytest.raises(RuntimeError, match="audit storage unavailable"):
            service.import_bundle(2, 21, data + b"replacement")
    finally:
        event.remove(engine, "before_cursor_execute", fail_audit_write)
    assert service.detail(2, plugin["id"]) == plugin
    assert service.download(2, plugin["id"], task["version_id"])[0] == data
    assert len(service.repository.audits(2, plugin["id"])) == 1


def test_concurrent_duplicate_import_rechecks_digest_after_insert_conflict(service, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    original = bundle()
    replacement = original + b"replacement"
    commit = Session.commit
    inject_conflict = True

    def commit_after_concurrent_overwrite(db):
        nonlocal inject_conflict
        if not inject_conflict:
            return commit(db)
        inject_conflict = False
        db.rollback()
        # Another request wins task creation, completes A, then imports B before
        # this request observes the duplicate-key error for its original A task.
        assert service.import_bundle(2, 20, original)["status"] == "completed"
        assert service.import_bundle(2, 21, replacement)["status"] == "completed"
        raise IntegrityError("duplicate import digest", {}, RuntimeError("duplicate key"))

    monkeypatch.setattr(Session, "commit", commit_after_concurrent_overwrite)
    task = service.import_bundle(2, 22, original)
    assert task["status"] == "completed" and task["actor_id"] == 22
    plugin = service.list_plugins(2)["data"][0]
    assert service.download(2, plugin["id"], task["version_id"])[0] == original
    audit = service.repository.audits(2, plugin["id"])[0]
    assert audit["actor_id"] == 22
    assert audit["before"]["digest"] == hashlib.sha256(replacement).hexdigest()
    assert audit["after"]["digest"] == hashlib.sha256(original).hexdigest()
