"""Execute ranked typed-ID SQL against SQLite, not an emulated query result."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from sqlalchemy import Column, MetaData, Table, event
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from bisheng.core.context.tenant import strict_tenant_filter, tenant_execution_scope
from bisheng.database.models import flow as module
from bisheng.database.models.app import App
from bisheng.database.models.assistant import Assistant
from bisheng.database.models.flow import Flow, FlowDao
from bisheng.database.models.session import MessageSession


async def test_ranked_visible_sql_keeps_tenant_state_types_and_cursor(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    metadata = MetaData()
    # Only columns read by this DAO are needed; no external application schema.
    fields = {
        Flow: "id name description flow_type logo user_id status create_time update_time is_delete creation_state tenant_id",
        Assistant: "id name desc logo user_id status create_time update_time is_delete tenant_id",
        App: "id kind name description logo owner_user_id state create_time update_time tenant_id",
        MessageSession: "flow_id flow_type create_time user_id is_delete tenant_id",
    }
    tables = {
        model: Table(
            model.__tablename__,
            metadata,
            *[Column(name, model.__table__.c[name].type.copy()) for name in names.split()],
        )
        for model, names in fields.items()
    }
    base = datetime(2026, 11, 30)
    workflows = [
        {
            "id": f"{i:03}",
            "name": str(i),
            "flow_type": 10,
            "user_id": 7,
            "status": 2,
            "create_time": base,
            "update_time": base - timedelta(minutes=i),
            "is_delete": 0,
            "creation_state": "READY",
            "tenant_id": 3,
        }
        for i in range(1, 1001)
    ]
    workflows.extend(
        [
            {**workflows[0], "id": "foreign", "tenant_id": 4},
            {**workflows[0], "id": "root", "tenant_id": 1},
            {**workflows[0], "id": "not-ready", "creation_state": "PREPARING"},
        ]
    )
    assistants = [
        {
            "id": rid,
            "name": rid,
            "user_id": 7,
            "tenant_id": 3,
            "status": 2,
            "is_delete": 0,
            "create_time": base,
            "update_time": base,
        }
        for rid in ["shared", "010"]
    ]
    hosted = [
        {
            "id": rid,
            "name": rid,
            "kind": "app",
            "owner_user_id": 7,
            "tenant_id": 3,
            "state": state,
            "create_time": base,
            "update_time": base - timedelta(minutes=1),
        }
        for rid, state in [("hosted", "stopped"), ("draft", "draft"), ("deleted", "deleted")]
    ]
    async with engine.begin() as connection:
        await connection.run_sync(metadata.create_all)
        await connection.execute(tables[Flow].insert(), workflows)
        await connection.execute(tables[Assistant].insert(), assistants)
        await connection.execute(tables[App].insert(), hosted)
        await connection.execute(
            tables[MessageSession].insert(),
            [
                {
                    "flow_id": "016",
                    "flow_type": 10,
                    "user_id": 7,
                    "tenant_id": 3,
                    "is_delete": 0,
                    "create_time": base + timedelta(days=1),
                },
            ],
        )

    queries = []
    event.listen(
        engine.sync_engine, "before_cursor_execute", lambda conn, cursor, statement, *args: queries.append(statement)
    )

    @asynccontextmanager
    async def session():
        async with AsyncSession(engine) as db:
            yield db

    monkeypatch.setattr(module, "get_async_db_session", session)
    filters = {
        "status": 2,
        "limit": 2,
        "ranking_user_id": 7,
        "status_exempt_flow_types": {35},
        "app_state_in": {"online", "stopped"},
        "app_type_ids": {
            10: ["010", "012", "016", "foreign", "root", "not-ready"],
            5: ["shared"],
            35: ["hosted", "draft", "deleted"],
        },
    }
    try:
        with tenant_execution_scope(3), strict_tenant_filter():
            cursor = None
            pages = []
            for expected_more in [True, True, False]:
                rows, more = await FlowDao.aget_all_apps(**filters, cursor=cursor)
                assert more is expected_more
                pages.extend((r["flow_type"], r["id"]) for r in rows)
                last = rows[-1]
                cursor = [last["_used_rank"], last["_sort_time"], last["id"]]
            assert pages == [(10, "016"), (5, "shared"), (35, "hosted"), (10, "010"), (10, "012")]
            assert len(queries) == 3
            empty, more = await FlowDao.aget_all_apps(**{**filters, "app_type_ids": {}})
            assert empty == [] and more is False
    finally:
        await engine.dispose()
