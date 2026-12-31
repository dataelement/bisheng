"""F003 navigation scope, publishing and employee projection."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.errcode.workstation import (
    NavigationAppUnavailableError,
    NavigationConflictError,
    NavigationInvalidError,
)
from bisheng.core.context.tenant import tenant_execution_scope
from bisheng.database.models.app import App
from bisheng.database.models.tenant import Tenant
from bisheng.workstation.domain.models.navigation import Navigation
from bisheng.workstation.domain.repositories import navigation as repo
from bisheng.workstation.domain.schemas.navigation import Draft, Version
from bisheng.workstation.domain.services import navigation as nav


@pytest.fixture
async def store(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        for table in (Navigation.__table__, App.__table__, Tenant.__table__):
            await conn.run_sync(table.create)

    @asynccontextmanager
    async def session():
        async with AsyncSession(engine, expire_on_commit=False) as db:
            yield db

    monkeypatch.setattr(repo, "get_async_db_session", session)
    monkeypatch.setattr(
        nav.WorkStationService, "_aresolve_tenant_config", AsyncMock(return_value=(None, False, 1, False))
    )
    yield session
    await engine.dispose()


def actor(tid):
    return SimpleNamespace(tenant_id=tid, user_id=31, _role_policy=SimpleNamespace(home_tenant_id=tid))


async def change(tid, action, state, entries=None):
    with tenant_execution_scope(tid):
        body = (
            Version(revision=state["revision"])
            if entries is None
            else Draft(revision=state["revision"], entries=entries)
        )
        return await nav.admin(actor(tid), action, body)


async def read(tid):
    with tenant_execution_scope(tid):
        return await nav.admin(actor(tid))


async def test_preview_uses_existing_names_without_persisting_them(store, monkeypatch):
    resolver = AsyncMock(
        return_value=('{"menu_display_name":" 文档 ","appCenterMenuDisplayName":"业务"}', True, 1, False)
    )
    monkeypatch.setattr(nav.WorkStationService, "_aresolve_tenant_config", resolver)
    view = await read(2)
    assert [row.get("name") for row in view["published"][:3]] == ["文档", "文档", "业务"]
    assert not any("name" in row for row in nav._layout(Navigation(tenant_id=2), None))


async def test_existing_initial_revision_can_save_first_draft(store):
    async with store() as session:
        session.add(Navigation(tenant_id=2))
        await session.commit()
    view = await read(2)
    saved = await change(2, "draft", view, view["published"])
    assert saved["draft"] == view["published"]
    assert saved["revision"] != view["revision"]


async def test_reinherit_preview_excludes_hq_apps_and_checks_hq_version(store):
    async with store() as session:
        session.add(Tenant(id=2, tenant_code="east", tenant_name="East"))
        session.add(
            Navigation(
                tenant_id=1,
                published=[
                    {"kind": "builtin", "id": "apps", "label": "Hub", "group": "sidebar", "icon": ""},
                    {"kind": "external", "id": "private", "group": "sidebar", "icon": "", "label": ""},
                ],
            )
        )
        session.add(Navigation(tenant_id=2, published=[]))
        await session.commit()
    view = await read(2)
    assert view["tenant_name"] == "East"
    assert [item["label"] for item in view["inherit_preview"]] == ["Hub"]
    async with store() as session:
        root = (await session.exec(repo.select(Navigation).where(Navigation.tenant_id == 1))).one()
        root.published_revision += 1
        await session.commit()
    with pytest.raises(NavigationConflictError):
        await change(2, "inherit", view)


async def test_publish_inherit_and_stale_requests(store):
    root, child = await read(1), await read(2)
    assert child["inherited"] and root["revision"] != child["revision"]
    with pytest.raises(NavigationConflictError):
        await change(2, "draft", root, root["published"])
    entries = root["published"]
    entries[0]["label"] = "资料"
    draft = await change(1, "draft", root, entries)
    assert draft["draft"][0]["label"] == "资料" and draft["published"][0]["label"] == ""
    assert (await read(2))["revision"] == child["revision"]
    await change(1, "publish", draft)
    with pytest.raises(NavigationConflictError):
        await change(2, "draft", child, entries)
    inherited = await read(2)
    assert inherited["published"][0]["label"] == "资料"
    local = await change(2, "draft", inherited, entries)
    independent = await change(2, "publish", local)
    assert not independent["inherited"]
    with pytest.raises(NavigationConflictError):
        await change(2, "publish", local)
    assert (await change(2, "inherit", independent))["inherited"]
    with pytest.raises(NavigationInvalidError):
        await change(1, "inherit", await read(1))


async def test_apps_are_tenant_local_and_revalidated(store):
    async with store() as session:
        for i, kind in enumerate(("app", "external", "workbench")):
            session.add(
                App(id=str(i), tenant_id=1, slug=f"order-{i}", kind=kind, name="采购", state="online", owner_user_id=31)
            )
        await session.commit()
    root = await read(1)
    assert (await repo.catalog(1, "", "", 1, 20))["total"] == 2
    assert (await repo.catalog(2, "", "", 1, 20))["total"] == 0
    entries = root["published"] + [{"id": "0", "kind": "hosted", "group": "sidebar"}]
    with pytest.raises(NavigationAppUnavailableError):
        await change(2, "draft", await read(2), entries)
    draft = await change(1, "draft", root, entries)
    async with store() as session:
        obj = await session.get(App, "0")
        obj.state = "stopped"
        await session.commit()
    with pytest.raises(NavigationAppUnavailableError):
        await change(1, "publish", draft)
    assert (await read(1))["draft"][-1]["online"] is False


async def test_stopped_draft_apps_can_be_removed_one_at_a_time_without_losing_other_changes(store):
    async with store() as session:
        for key, kind in (("a", "app"), ("b", "external")):
            session.add(
                App(id=key, tenant_id=1, slug=f"order-{key}", kind=kind, name=key, state="online", owner_user_id=31)
            )
        await session.commit()
    state = await read(1)
    base = state["published"]
    base[0]["label"] = "资料"
    a = {"id": "a", "kind": "hosted", "group": "sidebar"}
    b = {"id": "b", "kind": "external", "group": "sidebar"}
    draft = await change(1, "draft", state, [*base, a, b])

    async with store() as session:
        for key in ("a", "b"):
            app = await session.get(App, key)
            app.state = "stopped"
        await session.commit()

    remaining = await change(1, "draft", draft, [*base, b])
    assert remaining["draft"][-1]["online"] is False
    with pytest.raises(NavigationAppUnavailableError):
        await change(1, "publish", remaining)
    with pytest.raises(NavigationAppUnavailableError):
        await change(1, "draft", remaining, [*base, a, b])
    repaired = await change(1, "draft", remaining, base)
    published = await change(1, "publish", repaired)
    assert published["published"] == base
    assert published["draft"] is None


async def test_employee_projection_excludes_hidden_and_denied_apps(monkeypatch):
    checker = AsyncMock(return_value={"a": True, "b": False})
    monkeypatch.setattr(nav, "batch_check_business_visible", checker)
    rows = [
        {"id": "apps", "group": "hidden", "kind": "builtin"},
        {"id": "square", "group": "more", "kind": "builtin"},
        {"id": "capabilities", "group": "sidebar", "kind": "builtin"},
    ]
    for key in ("a", "b"):
        rows.append({"id": key, "kind": "hosted", "group": "sidebar", "label": "", "icon": ""})
    apps = {k: SimpleNamespace(id=k, state="online", kind="app", name=k, logo=None, slug="orders") for k in ("a", "b")}
    result = await nav.employee_entries(actor(2), rows, apps, {"capabilities"}, True)
    assert [(x["id"], x["access"]) for x in result] == [
        ("square", "apply"),
        ("capabilities", "granted"),
        ("a", "granted"),
    ]
    assert result[-1]["slug"] == "orders" and result[-1]["label"] == "a"


def test_all_management_routes_require_tenant_admin():
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.request_scope import RequestScope, endpoint_scope
    from bisheng.workstation.api.endpoints.navigation import router

    assert len(router.routes) == 7
    for route in router.routes:
        if route.path == "/navigation":
            assert endpoint_scope(route.endpoint) == RequestScope.IDENTITY
            expected = UserPayload.get_login_user
        else:
            assert route.path.startswith("/navigation/admin")
            expected = UserPayload.get_tenant_admin_user
        assert expected in [dep.call for dep in route.dependant.dependencies]


async def test_tenant_dependency_denies_editor_and_foreign_admin(monkeypatch):
    from bisheng.common import permission_identity
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.errcode.llm_tenant import LLMModelSharedReadonlyError
    from bisheng.utils import http_middleware

    editor = actor(2)
    monkeypatch.setattr(UserPayload, "get_login_user", AsyncMock(return_value=editor))
    monkeypatch.setattr(http_middleware, "_check_is_global_super", AsyncMock(return_value=False))
    monkeypatch.setattr(permission_identity, "check_tenant_admin", AsyncMock(side_effect=lambda uid, tid: tid == 2))
    with tenant_execution_scope(2):
        assert await UserPayload.get_tenant_admin_user(None) is editor
    for tid in (1, 3):
        with tenant_execution_scope(tid), pytest.raises(LLMModelSharedReadonlyError):
            await UserPayload.get_tenant_admin_user(None)
    monkeypatch.setattr(http_middleware, "_check_is_global_super", AsyncMock(return_value=True))
    with tenant_execution_scope(3):
        assert await UserPayload.get_tenant_admin_user(None) is editor


async def test_offline_draft_and_employee_visibility(store, monkeypatch):
    async with store() as session:
        session.add(
            App(id="a1", tenant_id=1, slug="orders", kind="external", name="订单跟踪", state="online", owner_user_id=31)
        )
        await session.commit()
    assert (await repo.catalog(1, "订单", "external", 1, 10))["total"] == 1
    state = await read(1)
    data = state["published"]
    data[0]["group"] = "hidden"
    data.append({"id": "a1", "kind": "external", "group": "more"})
    with pytest.raises(NavigationInvalidError):
        await change(1, "draft", state, data + data[:1])
    draft = await change(1, "draft", state, data)
    user = actor(1)
    user._role_policy.user_id = user.user_id
    monkeypatch.setattr(nav.UserDao, "aget_user", AsyncMock(return_value=user))
    monkeypatch.setattr(nav.LoginUser, "get_roles_web_menu", AsyncMock(return_value=([], ["knowledge_space"])))
    monkeypatch.setattr(nav.LoginUser, "compute_menu_approval_modes", AsyncMock(return_value=(False, False)))
    monkeypatch.setattr(nav, "batch_check_business_visible", AsyncMock(return_value={"a1": True}))
    monkeypatch.setattr(nav.DepartmentDao, "aget_user_admin_departments", AsyncMock(return_value=[]))
    before = await nav.employee(user)
    assert [x["id"] for x in before["entries"]] == ["knowledge_space"]
    await change(1, "publish", draft)
    with tenant_execution_scope(2):
        after = await nav.employee(user)
    assert after["tenant_id"] == 1 and after["web_menu"] == ["knowledge_space"]
    assert after["entries"] == [
        {"id": "a1", "kind": "external", "group": "more", "icon": "", "label": "订单跟踪", "access": "granted"}
    ]
    assert all(x["kind"] == "builtin" for x in (await read(2))["published"])
    monkeypatch.setattr(nav, "batch_check_business_visible", AsyncMock(return_value={}))
    assert (await nav.employee(user))["entries"] == []


@pytest.mark.parametrize(
    "field,value", [("id", "/evil"), ("icon", "javascript:abc"), ("label", "a" * 11), ("url", "https://test.invalid")]
)
def test_reject_untrusted_layout_inputs(field, value):
    from pydantic import ValidationError

    row = {"id": "a1", "kind": "external", "group": "more"}
    row[field] = value
    with pytest.raises(ValidationError):
        Draft(revision="1", entries=[row])


def test_upgrade_is_idempotent_and_sqlite_downgrade_isolated():
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, inspect

    from bisheng.core.database.alembic.versions import v3_2_0_alpha4_f003_navigation as migration

    engine = create_engine("sqlite://")
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        migration.upgrade()
        migration.upgrade()
        schema = inspect(connection)
        assert schema.get_pk_constraint("tenant_navigation")["constrained_columns"] == ["tenant_id"]
        assert {c["name"] for c in schema.get_columns("tenant_navigation")} == set(Navigation.__table__.columns.keys())
        migration.downgrade()
        assert not inspect(connection).has_table("tenant_navigation")
    engine.dispose()


async def test_http_contract_and_cross_tenant_revision_rejected(store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse
    from httpx import ASGITransport, AsyncClient

    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.errcode.base import BaseErrorCode
    from bisheng.workstation.api.endpoints.navigation import router

    app = FastAPI()
    app.include_router(router, prefix="/api/v1/workstation")
    user = actor(2)
    user._role_policy.user_id = user.user_id
    app.dependency_overrides[UserPayload.get_tenant_admin_user] = lambda: user
    app.dependency_overrides[UserPayload.get_login_user] = lambda: user

    @app.exception_handler(BaseErrorCode)
    async def handle_error(request, exc):
        return JSONResponse(exc.return_resp_instance().model_dump())

    monkeypatch.setattr(nav.UserDao, "aget_user", AsyncMock(return_value=user))
    monkeypatch.setattr(nav.LoginUser, "get_roles_web_menu", AsyncMock(return_value=([], ["apps"])))
    monkeypatch.setattr(nav.LoginUser, "compute_menu_approval_modes", AsyncMock(return_value=(True, False)))
    monkeypatch.setattr(nav.DepartmentDao, "aget_user_admin_departments", AsyncMock(return_value=[]))
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test/api/v1/workstation/navigation/"
    ) as client:
        with tenant_execution_scope(2):
            state = (await client.get("admin")).json()["data"]
            state["published"][0]["group"] = "hidden"
            body = {"revision": state["revision"], "entries": state["published"]}
            assert (await client.put("admin/draft", json={**body, "tenant_id": 3})).status_code == 422
            change = (await client.put("admin/draft", json=body)).json()
            assert change["status_code"] == 200
            version = {"revision": change["data"]["revision"]}
            employee = await client.get("http://test/api/v1/workstation/navigation")
            assert "no-store" in employee.headers["cache-control"]
            assert employee.json()["data"]["entries"][0]["access"] == "apply"
        with tenant_execution_scope(3):
            foreign = await client.post("admin/publish", json=version)
            assert foreign.json()["status_code"] == 12080
            assert (await client.get("admin")).json()["data"]["draft"] is None
        with tenant_execution_scope(2):
            assert (await client.post("admin/publish", json=version)).json()["status_code"] == 200
            data = (await client.get("http://test/api/v1/workstation/navigation")).json()["data"]
            assert "knowledge_space" not in [e["id"] for e in data["entries"]]
            assert next(e for e in data["entries"] if e["id"] == "apps")["access"] == "granted"
