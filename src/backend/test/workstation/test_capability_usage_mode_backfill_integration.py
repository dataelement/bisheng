"""F006 (T110): the usage-mode migration and backfill on a real MySQL.

Opt-in: ``F006_TEST_MYSQL_URL`` must name an empty, disposable ``f006_*`` database on
localhost, for example ``mysql+pymysql://root@127.0.0.1:33306/f006_it``. The tests
create and drop their own tables. DM8 is covered by the central regression run.
"""

from __future__ import annotations

import json
import os
from importlib import import_module

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from bisheng.workstation.domain.services import capability_usage_mode_backfill as backfill

from .test_capability_usage_mode_backfill import (
    CHILD,
    GROUPS,
    IDS,
    ROOT,
    TABLES,
    _config,
    _group,
    _Locks,
    _marker,
    _records,
    _user,
    seed_database,
)

pytestmark = pytest.mark.skipif(not os.getenv("F006_TEST_MYSQL_URL"), reason="requires a disposable local MySQL")


def _url():
    url = make_url(os.environ["F006_TEST_MYSQL_URL"])
    assert url.host in {"127.0.0.1", "localhost"} and url.database.startswith("f006_")
    return url


@pytest.fixture
def mysql_sync():
    engine = create_engine(_url())
    with engine.connect() as connection:
        assert not inspect(connection).get_table_names(), "needs an empty disposable database"
    yield engine
    with engine.begin() as connection:
        for name in inspect(connection).get_table_names():
            connection.exec_driver_sql(f"DROP TABLE `{name}`")
    engine.dispose()


@pytest.fixture
async def mysql_db(mysql_sync, monkeypatch):
    async_engine = create_async_engine(_url().set(drivername="mysql+aiomysql"))
    for model in TABLES:
        model.__table__.create(mysql_sync)
    yield seed_database(mysql_sync, async_engine, monkeypatch)
    await async_engine.dispose()


def test_the_column_migration_is_idempotent_on_mysql(mysql_sync):
    revision = import_module("bisheng.core.database.alembic.versions.v3_2_0b1_tool_type_usage_mode")
    with mysql_sync.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE t_gpts_tools_type (id INT PRIMARY KEY, name VARCHAR(64))")
        connection.exec_driver_sql("INSERT INTO t_gpts_tools_type VALUES (1, 'old')")
        with Operations.context(MigrationContext.configure(connection)):
            revision.upgrade()
            revision.upgrade()
        row = connection.execute(text("SELECT default_checked, auto_enabled FROM t_gpts_tools_type")).one()
        assert tuple(row) == (0, 0)
        columns = {column["name"]: column for column in inspect(connection).get_columns("t_gpts_tools_type")}
        assert not columns["default_checked"]["nullable"] and not columns["auto_enabled"]["nullable"]
        with Operations.context(MigrationContext.configure(connection)):
            revision.downgrade()
            revision.downgrade()
        assert {column["name"] for column in inspect(connection).get_columns("t_gpts_tools_type")} == {"id", "name"}


async def test_a_full_run_migrates_every_tenant_once_and_verify_passes(mysql_db, monkeypatch, capsys):
    from scripts import backfill_capability_usage_modes as script

    db = mysql_db
    # Root: state 4; the child inherits it.
    _config(
        db,
        ROOT,
        {
            "tools": [
                _group(ROOT, "api", children=["api1"]),
                _group(ROOT, "code", auto=True, children=["code"]),
                _group(ROOT, "tyc", default=True, children=["tyc1"]),
            ]
        },
    )
    _user(db, 1)
    _user(db, 2, tenant=CHILD)

    result = await backfill.abackfill(apply=True, lock_factory=_Locks())

    assert result["pending"] == []
    assert [row["state"] for row in result["rows"]] == ["done", "done"]
    assert _marker(db, ROOT)["phase"] == _marker(db, CHILD)["phase"] == "done"
    with db.sync.connect() as connection:
        modes = dict(
            connection.execute(text("SELECT id, default_checked * 1 + auto_enabled * 2 FROM t_gpts_tools_type")).all()
        )
    assert modes[GROUPS[ROOT]["code"]] == modes[GROUPS[CHILD]["code"]] == 2
    assert modes[GROUPS[ROOT]["tyc"]] == modes[GROUPS[CHILD]["tyc"]] == 1
    records = _records(db)
    assert records[f"user-tool-availability:{ROOT}:1:{IDS[ROOT]['api1']}"] == "true"
    # The root's own API tool has no copy in the child: it follows the root's list only (AC-13).
    assert not any(key.startswith(f"user-tool-availability:{CHILD}:") for key in records)

    before = dict(records)
    again = await backfill.abackfill(apply=True, lock_factory=_Locks())
    assert [row["state"] for row in again["rows"]] == ["already_done", "already_done"]
    assert _records(db) == before

    assert await script.run(script.parse_args(["--verify"])) == 0
    assert json.loads(capsys.readouterr().out)["pending"] == []
