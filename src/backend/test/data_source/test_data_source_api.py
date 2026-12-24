"""Management API of F017 on SQLite. The customer database and F048 are replaced, everything between is real."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel import SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.common.dependencies.user_deps import UserPayload
from bisheng.common.errcode.base import BaseErrorCode
from bisheng.common.errcode.http_error import UnAuthorizedError
from bisheng.data_source.api.endpoints import data_source as endpoint
from bisheng.data_source.domain.models import data_source as models
from bisheng.data_source.domain.repositories import data_source as repository
from bisheng.data_source.domain.services import data_source_service as module
from bisheng.data_source.domain.services import gate
from bisheng.data_source.domain.services.app_binding import replace_usage
from bisheng.data_source.domain.services.identity import PersonFacts
from bisheng.data_source.infrastructure.connectors import ConnectorError, QueryResult

ROOT = "/api/v1/data-sources"
FORM = {
    "name": "sales", "db_type": "mysql", "host": "db.test", "port": 3306, "database_name": "app",
    "username": "reader", "password": "s3cret-pw",
}  # fmt: skip


def column(name, kind="text"):
    return {"name": name, "type": kind.upper(), "kind": kind, "comment": f"{name} comment"}


class FakeDatabase:
    def __init__(self):
        self.tables = {"orders": [column("id", "number"), column("region")], "salary": [column("id", "number")]}
        self.comments = {}
        self.error, self.write, self.used, self.ran = None, False, [], []

    def connector(self, source, password=None):
        self.used.append((source.host, password))
        return self

    def ping(self):
        if self.error:
            raise ConnectorError(self.error)

    def can_write(self):
        return self.write

    def structure(self):
        self.ping()
        return {
            "schema": "app",
            "tables": [{"name": k, "comment": self.comments.get(k, ""), "columns": v} for k, v in self.tables.items()],
        }

    def run(self, sql, max_rows):
        self.ran.append((sql, max_rows))
        return QueryResult(["id", "region"], [(1, "东")], False)


@pytest.fixture
async def web(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    tables = [
        getattr(models, name).__table__
        for name in ("DataSource", "DataSourceTable", "DataSourceRule", "DataSourceUsage", "DataSourceQueryLog")
    ]
    for table in tables:
        for item in table.columns:
            # MySQL's ON UPDATE clause is not SQLite syntax.
            if item.name == "update_time" and item.server_default is not None:
                monkeypatch.setattr(item, "server_default", table.columns["create_time"].server_default)
    async with engine.begin() as connection:
        await connection.run_sync(lambda sync: SQLModel.metadata.create_all(sync, tables=tables))
    monkeypatch.setattr(repository, "get_async_db_session", lambda: AsyncSession(engine, expire_on_commit=False))

    web = SimpleNamespace(db=FakeDatabase(), grants={}, menu=True)
    web.user = SimpleNamespace(user_id=7, user_name="seven", is_admin=lambda: False)

    async def allowed(user, *, resource_type, resource_ids, actions):
        assert resource_type == "data_source"
        return {item: frozenset(web.grants.get((user.user_id, item), set()) & set(actions)) for item in resource_ids}

    async def check(user, *, resource_type, resource_id, action):
        return action in web.grants.get((user.user_id, resource_id), set())

    monkeypatch.setattr(module, "batch_check_business_actions", allowed)
    monkeypatch.setattr(module, "check_business_action", check)
    monkeypatch.setattr(module, "connector_for", web.db.connector)
    monkeypatch.setattr(gate, "connector_for", web.db.connector)

    async def can_use(self, user_id, source, identity):
        return "visible" in web.grants.get((user_id, source.id), set())

    monkeypatch.setattr(gate.PlatformGate, "can_use", can_use)
    monkeypatch.setattr(gate.PlatformGate, "load_person", AsyncMock(side_effect=lambda uid: PersonFacts(user_id=uid)))
    monkeypatch.setattr(module, "subject_names", AsyncMock(return_value={("user", 7): "seven", ("user", 8): "eight"}))

    class Adapter:
        fail = False

        async def authorize_created(self, *, resource_id, actor):
            if self.fail:
                raise RuntimeError("projection failed")
            web.grants[(7, resource_id)] = {"visible", "manage_permission", "delete"}

        async def resolve_permission_target(self, *, resource_id, actor, action):
            return resource_id

        project_delete = AsyncMock()
        cleanup_deleted = AsyncMock()

    web.adapter = Adapter()
    monkeypatch.setattr(
        "bisheng.permission.application.access.get_f048_resource_adapter", AsyncMock(return_value=web.adapter)
    )
    monkeypatch.setattr("bisheng.permission.application.identity.resolve_permission_actor", AsyncMock())

    async def menu(user_id, key):
        assert key == "create_data_source"
        if not web.menu:
            raise UnAuthorizedError.http_exception()

    monkeypatch.setattr(UserPayload, "assert_effective_web_menu_contains", menu)
    app = FastAPI()
    app.include_router(endpoint.router, prefix="/api/v1")
    app.dependency_overrides[UserPayload.get_login_user] = lambda: web.user

    @app.exception_handler(BaseErrorCode)
    async def error(request, exc):
        return JSONResponse(exc.return_resp_instance().model_dump(mode="json"))

    async with AsyncClient(transport=ASGITransport(app), base_url="http://test") as client:

        async def call(method, path="", code=200, **json):
            response = await client.request(method, ROOT + path, **({"json": json} if json else {}))
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status_code"] == code, body
            assert "s3cret-pw" not in response.text and "password" not in response.text.lower().replace(
                "enter the password again", ""
            )
            return body["data"]

        web.call, web.client = call, client
        yield web
    await engine.dispose()


async def opened(web):
    source = await web.call("POST", **FORM)
    tables = {item["name"]: item for item in await web.call("GET", f"/{source['id']}/tables")}
    await web.call("PUT", f"/{source['id']}/open-tables", table_ids=[tables["orders"]["id"]])
    return source["id"], tables["orders"]["id"]


def as_other(web):
    web.user = SimpleNamespace(user_id=8, user_name="eight", is_admin=lambda: False)


RULE = {"name": "all", "body": {"subjects": [{"type": "everyone"}], "columns": {"id": "visible"}}}


async def test_create_lists_tables_and_opens_none(web):
    source = await web.call("POST", **FORM)
    assert source["can_manage"] and source["can_delete"] and source["schema_name"] == "app"
    tables = await web.call("GET", f"/{source['id']}/tables")
    assert [(item["name"], item["is_open"]) for item in tables] == [("orders", False), ("salary", False)]
    assert tables[0]["columns"][0]["description"] == "id comment"


async def test_creation_needs_the_menu_permission(web):
    web.menu = False
    for path in ("", "/test"):
        assert (await web.client.post(ROOT + path, json=FORM)).status_code == 403
    assert web.db.used == []


async def test_types_that_were_not_verified_are_refused(web):
    offered = await web.call("GET", "/types")
    for db_type in {"oracle", "gaussdb", "dm"} - set(offered):
        await web.call("POST", code=28307, **{**FORM, "db_type": db_type})


async def test_failed_owner_grant_leaves_nothing_behind(web):
    web.adapter.fail = True
    with pytest.raises(RuntimeError):
        await web.client.post(ROOT, json=FORM)
    assert await repository.DataSourceRepository().list_sources() == []


async def test_connection_test_reports_reason_and_write_access(web):
    web.db.write = True
    assert (await web.call("POST", "/test", **FORM))["can_write"] is True
    web.db.write = None
    assert (await web.call("POST", "/test", **FORM))["can_write"] is None
    web.db.error = "auth_failed"
    await web.call("POST", "/test", code=28302, **FORM)


async def test_password_is_kept_only_while_the_target_stays(web):
    source = await web.call("POST", **FORM)
    path, form = f"/{source['id']}", {**FORM, "password": None}
    assert (await web.call("PUT", path, **{**form, "name": "renamed"}))["name"] == "renamed"
    for change in ({"host": "evil.test"}, {"port": 1}, {"database_name": "x"}, {"username": "root"}):
        await web.call("PUT", path, code=28303, **{**form, **change})
        await web.call("POST", "/test", code=28303, **{**form, **change, "data_source_id": source["id"]})
    await web.call("PUT", path, **{**FORM, "host": "new.test"})
    assert "evil.test" not in [host for host, _ in web.db.used]


async def test_use_level_sees_only_the_basics(web):
    source_id, _ = await opened(web)
    web.grants[(8, source_id)] = {"visible"}
    as_other(web)
    (item,) = await web.call("GET")
    assert set(item) == {"id", "name", "description", "db_type", "enabled", "can_manage", "can_delete"}
    for method, path, body in (
        ("GET", "/tables", {}), ("POST", "/sync", {}), ("PUT", "", FORM), ("DELETE", "", {}),
        ("GET", "/query-logs", {}), ("GET", "/query-logs/askers", {}), ("GET", "/usages", {}), ("PUT", "/status", {"enabled": False}),
        ("POST", "/preview", {"user_id": 7, "table_id": "x"}), ("PUT", "/open-tables", {"table_ids": []}),
        ("GET", "/tables/x/rules", {}), ("PUT", "/tables/x/rules", {"rules": []}), ("PUT", "/tables/x", {"label": "a"}),
    ):  # fmt: skip
        await web.call(method, f"/{source_id}{path}", code=28301, **body)
    await web.call("POST", "/test", code=28301, **{**FORM, "data_source_id": source_id})


async def test_manager_sees_how_much_each_source_is_used(web):
    source_id, _ = await opened(web)
    other = (await web.call("POST", **{**FORM, "name": "other"}))["id"]
    async with repository.get_async_db_session() as session:
        await replace_usage(session, "workflow", "w1", [source_id])
        await replace_usage(session, "assistant", "a1", [source_id])
        await session.commit()
    counts = {item["id"]: (item["open_table_count"], item["usage_count"]) for item in await web.call("GET")}
    assert counts == {source_id: (1, 2), other: (0, 0)}


async def test_query_log_filters(web):
    source_id, _ = await opened(web)

    def log(source=source_id, kind="user", who=7, status="success", day=1):
        return models.DataSourceQueryLog(
            data_source_id=source, asker_type=kind, asker_id=who, status=status, create_time=datetime(2026, 12, day)
        )

    await repository.DataSourceRepository().save(
        log(), log(who=8, status="failed", day=2), log(who=8, day=3), log(kind="guest", who=None, day=4),
        log(kind="service_account", who=8, status="rejected", day=5), log(source="another", who=9),
    )  # fmt: skip

    async def total(query):
        return (await web.call("GET", f"/{source_id}/query-logs?{query}"))["total"]

    assert await total("") == 5
    assert await total("status=failed") == 1
    # A person and a service account can have the same id.
    assert await total("asker_type=user&asker_id=8") == 2
    assert await total("asker_type=guest") == 1
    assert await total("start_time=2026-12-02T00:00:00&end_time=2026-12-03T23:59:59") == 2
    assert await total("status=success&asker_type=user&asker_id=8") == 1
    assert await web.call("GET", f"/{source_id}/query-logs/askers") == [
        {"type": "user", "id": 8, "name": "eight"},
        {"type": "user", "id": 7, "name": "seven"},
        {"type": "guest", "id": None, "name": ""},
        {"type": "service_account", "id": 8, "name": ""},
    ]


async def test_no_grant_means_not_listed(web):
    source_id, _ = await opened(web)
    as_other(web)
    assert await web.call("GET") == [] and await web.call("GET", "/selectable") == []
    await web.call("GET", f"/{source_id}", code=28301)


async def test_first_opening_gives_the_creator_a_rule_once(web):
    source_id, table_id = await opened(web)
    (rule,) = await web.call("GET", f"/{source_id}/tables/{table_id}/rules")
    assert rule["body"]["subjects"][0]["id"] == 7 and rule["body"]["columns"] == {"id": "visible", "region": "visible"}
    await web.call("PUT", f"/{source_id}/tables/{table_id}/rules", rules=[])
    await web.call("PUT", f"/{source_id}/open-tables", table_ids=[])
    await web.call("PUT", f"/{source_id}/open-tables", table_ids=[table_id])
    assert await web.call("GET", f"/{source_id}/tables/{table_id}/rules") == []


async def test_sync_keeps_descriptions_and_hides_new_columns(web):
    source_id, table_id = await opened(web)
    await web.call(
        "PUT", f"/{source_id}/tables/{table_id}", label="订单", columns=[{"name": "region", "label": "大区"}]
    )
    web.db.tables = {"orders": [column("region"), column("cost", "number")]}
    tables = {item["name"]: item for item in await web.call("POST", f"/{source_id}/sync")}
    columns = {item["name"]: item for item in tables["orders"]["columns"]}
    assert tables["orders"]["label"] == "订单" and columns["region"]["label"] == "大区"
    assert columns["cost"]["is_new"] and columns["id"]["missing"] and tables["salary"]["missing"]
    (rule,) = await web.call("GET", f"/{source_id}/tables/{table_id}/rules")
    assert "cost" not in rule["body"]["columns"]
    result = await web.call("POST", f"/{source_id}/preview", user_id=7, table_id=table_id)
    assert [item["name"] for item in result["columns"]] == ["region"]


async def test_sync_fills_only_empty_descriptions_from_comments(web):
    web.db.tables = {"orders": [{**column("id"), "comment": ""}, column("region")], "salary": [column("id")]}
    web.db.comments = {"salary": "x" * 3000}
    source_id, table_id = await opened(web)

    async def sync():
        tables = {item["name"]: item for item in await web.call("POST", f"/{source_id}/sync")}
        orders = tables["orders"]
        return orders["description"], [item["description"] for item in orders["columns"]], tables["salary"]

    description, columns, salary = await sync()
    assert (description, columns) == ("", ["", "region comment"])
    # A long comment must still fit the form, or the table could no longer be saved.
    await web.call("PUT", f"/{source_id}/tables/{salary['id']}", description=salary["description"])

    web.db.comments["orders"] = "all orders"
    web.db.tables["orders"] = [column("id"), {**column("region"), "comment": "changed"}]
    assert (await sync())[:2] == ("all orders", ["id comment", "region comment"])

    await web.call("PUT", f"/{source_id}/tables/{table_id}", description="mine")
    web.db.comments["orders"] = "changed"
    assert (await sync())[0] == "mine"


async def test_rules_are_saved_in_order_and_checked(web):
    source_id, table_id = await opened(web)
    path = f"/{source_id}/tables/{table_id}/rules"
    first = {**RULE, "name": "first"}
    saved = await web.call("PUT", path, rules=[first, {**RULE, "name": "second"}])
    assert [item["name"] for item in saved] == ["first", "second"]
    again = await web.call("PUT", path, rules=list(reversed(saved)))
    assert [item["id"] for item in again] == [saved[1]["id"], saved[0]["id"]]

    def rule(**body):
        return {"name": "x", "body": {**RULE["body"], **body}}

    def where(name, *values):
        return rule(all_rows=False, conditions=[{"column": name, "operator": "eq", "values": list(values)}])

    for bad in (where("nope", 1), where("id", "not a number"), rule(columns={"nope": "visible"})):
        await web.call("PUT", path, code=28304, rules=[bad])
    assert len(await web.call("GET", path)) == 2


async def test_rule_ids_of_another_table_are_not_taken_over(web):
    source_id, table_id = await opened(web)
    tables = {item["name"]: item["id"] for item in await web.call("GET", f"/{source_id}/tables")}
    (own,) = await web.call("GET", f"/{source_id}/tables/{table_id}/rules")
    (saved,) = await web.call("PUT", f"/{source_id}/tables/{tables['salary']}/rules", rules=[{**RULE, "id": own["id"]}])
    assert saved["id"] != own["id"]
    assert len(await web.call("GET", f"/{source_id}/tables/{table_id}/rules")) == 1


async def test_preview_runs_as_the_other_person_and_is_logged(web):
    source_id, table_id = await opened(web)
    path = f"/{source_id}/preview"
    assert (await web.call("POST", path, user_id=8, table_id=table_id))["visible"] is False
    web.grants[(8, source_id)] = {"visible"}
    assert (await web.call("POST", path, user_id=8, table_id=table_id))["message"] == "该用户不能查看这张表。"
    await web.call("PUT", f"/{source_id}/tables/{table_id}/rules", rules=[RULE])
    result = await web.call("POST", path, user_id=8, table_id=table_id)
    assert result["visible"] and result["columns"] == [{"name": "id", "masked": False}]
    assert web.db.ran[-1][1] == module.PREVIEW_ROWS
    logs = await web.call("GET", f"/{source_id}/query-logs")
    assert logs["total"] == 1
    assert (logs["data"][0]["asker_name"], logs["data"][0]["effective_user_name"]) == ("seven", "eight")
    assert logs["data"][0]["rules"] == [{"table": "orders", "name": "all"}]


async def test_disabled_source_cannot_be_selected(web):
    source_id, _ = await opened(web)
    assert [item["id"] for item in await web.call("GET", "/selectable")] == [source_id]
    assert [item["name"] for item in await web.call("GET", f"/{source_id}/my-tables")] == ["orders"]
    await web.call("PUT", f"/{source_id}/status", enabled=False)
    assert await web.call("GET", "/selectable") == []
    await web.call("GET", f"/{source_id}/my-tables", code=28305)


async def test_usage_rewrite_touches_only_what_changed(web):
    async def rewrite(*ids):
        async with repository.get_async_db_session() as session:
            await replace_usage(session, "workflow", "w1", ids)
            await session.commit()
        repo = repository.DataSourceRepository()
        return {item: [row.id for row in await repo.list_usages(item)] for item in ("s1", "s2", "s3")}

    first = await rewrite("s1", "s2")
    second = await rewrite("s2", "s3")
    assert second["s1"] == [] and second["s2"] == first["s2"] and len(second["s3"]) == 1
    assert await rewrite("s2", "s3") == second
    assert not any((await rewrite()).values())


async def test_delete_removes_everything_but_the_log(web):
    source_id, table_id = await opened(web)
    await web.call("POST", f"/{source_id}/preview", user_id=7, table_id=table_id)
    repo = repository.DataSourceRepository()
    async with repository.get_async_db_session() as session:
        await replace_usage(session, "workflow", "w1", [source_id, source_id])
        await session.commit()
    assert await web.call("GET", f"/{source_id}/usages") == {"total": 1}
    await web.call("DELETE", f"/{source_id}")
    assert await web.call("GET") == []
    for rows in (repo.list_tables, repo.list_rules, repo.list_usages):
        assert not await rows(source_id)
    assert (await repo.page_logs(source_id, 1, 10))[1] == 1
    web.adapter.cleanup_deleted.assert_awaited()


def test_platform_addresses_cover_every_shape():
    found = list(
        gate._endpoints(
            [
                "mysql+pymysql://u:p@mysql:3306/bisheng", "redis://:p@redis:6379/1", None,
                {"host": "milvus", "port": "19530"}, "http://es1:9200,http://es2:9200",
                {"mode": "sentinel", "sentinel_hosts": [["s1", 26379]], "startup_nodes": [{"host": "n1", "port": 7000}]},
            ]
        )
    )  # fmt: skip
    for item in (("mysql", 3306), ("redis", 6379), ("milvus", 19530), ("es1", 9200), ("es2", 9200), ("n1", 7000)):
        assert item in found
    assert ("s1", 26379) in found
