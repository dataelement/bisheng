"""F005: an approved cloud workbench release becomes an enterprise workbench owned by its publisher."""

from unittest.mock import AsyncMock

import pytest

from bisheng.app_publish.domain.services import package_service
from bisheng.dsh_market.domain import cloud_workbench_publish as module
from bisheng.dsh_market.domain import permission as market_permission
from test.dsh_market.test_workbench import MemoryStorage, archive


def _user_table():
    """F007: the market views look up publisher names in ``user``."""
    from bisheng.user.domain.models.user import User

    return User.__table__


@pytest.fixture
def service():
    """The in-memory market plus the ``app`` table a cloud workbench's view reads (F005)."""
    from contextlib import contextmanager

    from sqlalchemy.pool import StaticPool
    from sqlmodel import Session, SQLModel, create_engine

    from bisheng.database.models.app import App
    from bisheng.dsh_market.domain.workbench_repository import WorkbenchRepository
    from bisheng.dsh_market.domain.workbench_service import WorkbenchService

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(
        engine,
        tables=[table for name, table in SQLModel.metadata.tables.items() if name.startswith("dsh_market_")]
        + [_user_table()]
        + [App.__table__],
    )

    @contextmanager
    def sessions():
        with Session(engine) as session:
            yield session

    with Session(engine) as session:
        session.add(App(id="app-1", slug="bidread", name="招投标解读", owner_user_id=30, tenant_id=2, state="online"))
        session.commit()
    return WorkbenchService(WorkbenchRepository(sessions), MemoryStorage())


@pytest.fixture
def publish(service, monkeypatch):
    packages = {}
    monkeypatch.setattr(package_service, "fetch_package", AsyncMock(side_effect=lambda key: packages.get(key)))
    monkeypatch.setattr(module, "get_workbench_service", lambda: service)
    registered = AsyncMock(return_value=None)
    monkeypatch.setattr(market_permission, "ensure_owned_registered", registered)

    async def run(
        version="1.0.0", app_id="app-1", version_id="v-1", publisher=30, display_name="招投标解读", data=None
    ):
        packages[module.workbench_package_key(app_id, version_id)] = data or archive(version=version)
        return await module.register_release(
            tenant_id=2, app_id=app_id, version_id=version_id, publisher_user_id=publisher, display_name=display_name
        )

    run.registered = registered
    return run


async def test_release_registers_a_cloud_workbench_owned_by_the_publisher(service, publish):
    record = await publish()
    assert record["source"] == "cloud" and record["app_id"] == "app-1" and record["publisher_user_id"] == 30
    assert record["disabled"] is False and record["review_state"] == "approved"
    assert record["display_name"] == "招投标解读"
    publish.registered.assert_awaited_once()
    kwargs = publish.registered.await_args.kwargs
    assert kwargs == {"tenant_id": 2, "resource_id": record["id"], "owner_user_id": 30}
    assert publish.registered.await_args.args == (market_permission.WORKBENCH_RESOURCE_TYPE,)
    listed = service.repository.list(2)["data"]
    assert [row["id"] for row in listed] == [record["id"]]
    assert listed[0]["source"] == "cloud" and listed[0]["publisher_user_id"] == 30
    assert listed[0]["cloud"] == {
        "app_id": "app-1",
        "slug": "bidread",
        "state": "online",
        "current_version_id": listed[0]["cloud"]["current_version_id"],
    }
    assert "current_version_id" in listed[0]["cloud"]  # F009: the Desktop's base version for an update
    assert listed[0]["disabled"] is False
    assert service.repository.cloud_binding(2, "app-1")["id"] == record["id"]


async def test_a_new_release_adds_a_version_to_the_same_record(service, publish):
    first = await publish(version="1.0.0", version_id="v-1")
    second = await publish(version="1.1.0", version_id="v-2")
    assert second["id"] == first["id"] and second["current_version_id"] != first["current_version_id"]
    assert service.repository.get(2, first["id"])["current_version"]["version"] == "1.1.0"


async def test_a_lower_version_is_refused(service, publish):
    await publish(version="1.1.0", version_id="v-1")
    with pytest.raises(module.CloudWorkbenchRegistrationError):
        await publish(version="1.0.0", version_id="v-2")


async def test_an_administrator_import_with_the_same_package_name_is_a_conflict(service, publish):
    imported = service.import_bundle(2, 20, archive(version="0.9.0"))
    assert imported["status"] == "completed"
    with pytest.raises(module.CloudWorkbenchRegistrationError):
        await publish(version="1.0.0", version_id="v-1")


async def test_a_missing_package_is_reported(service, monkeypatch):
    monkeypatch.setattr(package_service, "fetch_package", AsyncMock(return_value=None))
    with pytest.raises(module.CloudWorkbenchRegistrationError):
        await module.register_release(tenant_id=2, app_id="a", version_id="v", publisher_user_id=1, display_name="x")


async def test_on_approved_registers_only_cloud_workbench_releases(monkeypatch):
    from bisheng.app_publish.domain.services import app_publish_scenario_handler as handler_module
    from bisheng.app_publish.domain.services.publish_online_service import STATUS_APP_DELETED, PublishOnlineService

    online = AsyncMock(return_value={"status": "online", "app_id": "app-1", "version_id": "v-1"})
    monkeypatch.setattr(PublishOnlineService, "bring_online", online)
    registered = AsyncMock(return_value={"id": "w"})
    monkeypatch.setattr(module, "register_release", registered)
    handler = handler_module.AppPublishScenarioHandler()
    payload = {"app_id": "app-1", "version_id": "v-1", "tenant_id": 2, "owner_user_id": 30, "app_name": "招投标解读"}

    assert (await handler.on_approved(7, payload))["status"] == "online"
    registered.assert_not_awaited()

    assert (await handler.on_approved(7, {**payload, "kind": "workbench"}))["status"] == "online"
    registered.assert_awaited_once_with(
        tenant_id=2, app_id="app-1", version_id="v-1", publisher_user_id=30, display_name="招投标解读"
    )

    online.return_value = {"status": STATUS_APP_DELETED, "app_id": "app-1"}
    await handler.on_approved(7, {**payload, "kind": "workbench"})
    assert registered.await_count == 1

    # F009: a registration failure is written to the deployment the Desktop polls, then re-raised.
    from contextlib import asynccontextmanager

    online.return_value = {"status": "online", "app_id": "app-1", "version_id": "v-1"}
    registered.side_effect = module.CloudWorkbenchRegistrationError(
        "WB-08: The package name dsh-x belongs to another cloud workbench"
    )
    failed = AsyncMock(return_value=True)
    monkeypatch.setattr(
        handler_module.AppDeploymentDao
        if hasattr(handler_module, "AppDeploymentDao")
        else __import__(
            "bisheng.app_publish.domain.models.app_deployment", fromlist=["AppDeploymentDao"]
        ).AppDeploymentDao,
        "aset_failed",
        failed,
    )
    session = AsyncMock()

    @asynccontextmanager
    async def fake_session():
        yield session

    monkeypatch.setattr("bisheng.core.database.get_async_db_session", fake_session)
    with pytest.raises(module.CloudWorkbenchRegistrationError):
        await handler.on_approved(7, {**payload, "kind": "workbench", "deployment_id": "d-1"})
    failed.assert_awaited_once()
    assert failed.await_args.args[1] == "d-1" and failed.await_args.kwargs["stage"] == "workbench_registration"
    assert "WB-08" in failed.await_args.kwargs["failure"]["message"]
    failed.reset_mock()
    with pytest.raises(module.CloudWorkbenchRegistrationError):
        await handler.on_approved(7, {**payload, "kind": "workbench"})  # no deployment id: nothing to write
    failed.assert_not_awaited()


async def test_the_management_list_filters_by_source_and_names_the_publisher(service, publish):
    import json

    record = await publish()
    other = {
        "name": "dsh-other-workbench",
        "version": "0.12.7",
        "repository": "git+https://github.com/example/dsh-other-workbench.git",
        "main": "./desktop.js",
        "exports": {".": "./desktop.js", "./client": "./client.js"},
        "dsh": {
            "bundle": {"patch": "./cordis.patch.yml"},
            "client": {"platform": "web", "inject": ["dsh-desktop-workbenches"]},
        },
    }
    extra = {
        "package/package.json": json.dumps(other).encode(),
        "package/cordis.patch.yml": b"- insert:\n    - id: other-workbench\n      name: dsh-other-workbench\n",
    }
    assert service.import_bundle(2, 20, archive(version="0.12.7", extra=extra))["status"] == "completed"
    everything = service.repository.list(2)["data"]
    assert {row["source"] for row in everything} == {"cloud", "import"}
    cloud = service.repository.list(2, source="cloud")["data"]
    assert [row["id"] for row in cloud] == [record["id"]]
    assert all(row["source"] == "import" for row in service.repository.list(2, source="import")["data"])
    # The publisher's name is looked up in ``user``; an unknown id and an administrator import answer None.
    assert cloud[0]["publisher_user_id"] == 30 and cloud[0]["publisher_name"] is None
    assert [row["id"] for row in service.repository.admin_candidates(2, "cloud")] == [record["id"]]


async def test_package_name_conflict_is_asked_before_approval(service, publish):
    """F009: the same answer the registration gives, available at submit time."""
    assert await module.package_name_conflict(tenant_id=2, app_id="app-1", package_name="dsh-example-workbench") is None
    await publish()  # app-1 now owns the package name
    assert await module.package_name_conflict(tenant_id=2, app_id="app-1", package_name="dsh-example-workbench") is None
    assert await module.package_name_conflict(tenant_id=2, app_id="app-2", package_name="dsh-example-workbench") == (
        "WB-08: The package name dsh-example-workbench belongs to another cloud workbench"
    )
    assert await module.package_name_conflict(tenant_id=2, app_id=None, package_name="dsh-example-workbench") == (
        "WB-08: The package name dsh-example-workbench belongs to another cloud workbench"
    )
    assert await module.package_name_conflict(tenant_id=3, app_id="app-9", package_name="dsh-example-workbench") is None
    # The identity key (package.json repository) is the second identity: a copied project that
    # renamed the package but kept the repository still collides; the owner itself may not change either.
    listed = service.repository.list(2)["data"][0]
    identity = (
        f"github:{listed['workbench_key']}"
        if listed["identity_kind"] == "repository"
        else f"legacy:{listed['legacy_id']}"
    )
    assert await module.package_name_conflict(
        tenant_id=2, app_id="app-2", package_name="dsh-renamed", identity_key=identity
    ) == (f"WB-09: The repository identity {identity} already belongs to the workbench dsh-example-workbench")
    assert (
        await module.package_name_conflict(
            tenant_id=2, app_id="app-1", package_name="dsh-example-workbench", identity_key=identity
        )
        is None
    )
    assert await module.package_name_conflict(
        tenant_id=2, app_id="app-1", package_name="dsh-example-workbench", identity_key="github:other/repo"
    ) == ("WB-09: This cloud workbench's repository identity cannot change")
    assert await module.package_name_conflict(
        tenant_id=2, app_id="app-1", package_name="dsh-renamed", identity_key=identity
    ) == ("WB-08: This cloud workbench is registered as dsh-example-workbench; the package name cannot change")
    assert (
        await module.package_name_conflict(
            tenant_id=2, app_id="app-2", package_name="dsh-renamed", identity_key="github:other/repo"
        )
        is None
    )


def _package_without_repository(name="dsh-team-notes", version="1.0.0"):
    """What the client's development guide produces: no ``repository`` and no legacy manifest."""
    import json

    package = {
        "name": name,
        "version": version,
        "description": "团队便签",
        "main": "./desktop.js",
        "exports": {".": "./desktop.js", "./client": "./client.js"},
        "dsh": {
            "bundle": {"patch": "./cordis.patch.yml"},
            "client": {"platform": "web", "inject": ["dsh-desktop-workbenches"]},
        },
    }
    return archive(
        version=version,
        extra={
            "package/package.json": json.dumps(package).encode(),
            "package/cordis.patch.yml": f"- insert:\n    - id: team-notes\n      name: {name}\n".encode(),
        },
    )


async def test_a_cloud_workbench_without_repository_is_identified_by_its_package_name(service, publish):
    """F009: the client's development guide forbids placeholder repositories, so a cloud workbench made
    there carries none; its npm package name is its identity (as in the client). Administrator imports
    keep requiring a repository or a legacy manifest."""
    from bisheng.dsh_market.domain.workbench_bundle import WorkbenchBundleError, validate_workbench_bundle

    data = _package_without_repository()
    with pytest.raises(WorkbenchBundleError, match="WB-09: Repository or legacy ID is required"):
        validate_workbench_bundle(data)
    manifest = validate_workbench_bundle(data, allow_package_identity=True)
    assert manifest["identity_kind"] == "package" and manifest["identity_key"] == "package:dsh-team-notes"
    assert manifest["workbench_key"] is None and manifest["legacy_id"] is None
    assert manifest["warnings"] == ["runtime_not_verified"]
    with pytest.raises(WorkbenchBundleError, match="WB-09"):
        service.import_bundle(2, 20, data)
    record = await publish(data=data, display_name="团队便签")
    assert record["source"] == "cloud" and record["package_name"] == "dsh-team-notes"
    listed = service.repository.list(2, source="cloud")["data"]
    assert [(row["identity_kind"], row["workbench_key"], row["legacy_id"]) for row in listed] == [
        ("package", None, None)
    ]
    # A second release of the same package updates the same workbench; another app may not take the name.
    second = await publish(data=_package_without_repository(version="1.1.0"), version_id="v-2", display_name="团队便签")
    assert second["id"] == record["id"]
    assert service.repository.get(2, record["id"])["current_version"]["version"] == "1.1.0"
    assert (
        await module.package_name_conflict(
            tenant_id=2, app_id="app-2", package_name="dsh-team-notes", identity_key="package:dsh-team-notes"
        )
        == "WB-08: The package name dsh-team-notes belongs to another cloud workbench"
    )
