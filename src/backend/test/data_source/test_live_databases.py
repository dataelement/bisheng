"""The bypass cases on real servers (spec AC-36).

Set F017_LIVE_DATABASES to a JSON object: {"mysql": {"host": ..., "port": ..., ...}, ...}.
A type that is not listed is skipped.
"""

import dataclasses
import json
import os
import time

import pytest

from bisheng.data_source.domain.services.sql_guard import RowCondition, SqlRejectedError, secure_sql
from bisheng.data_source.infrastructure.connectors import ConnectionInfo, Connector, ConnectorError
from test.data_source.bypass_cases import ALLOWED, REJECTED, VIEWS

LIVE = json.loads(os.environ.get("F017_LIVE_DATABASES") or "{}")
pytestmark = pytest.mark.skipif(not LIVE, reason="F017_LIVE_DATABASES is not set")


@pytest.fixture(scope="module", params=sorted(LIVE) or ["none"])
def live(request):
    """The connector and the views under the names this server stores."""
    connector = Connector(ConnectionInfo(db_type=request.param, **LIVE[request.param]))
    structure = connector.structure()
    stored = {table["name"].lower(): table for table in structure["tables"]}
    views = []
    for view in VIEWS:
        table = stored[view.name]
        names = {column["name"].lower(): column for column in table["columns"]}

        def rename(column, names=names):
            return dataclasses.replace(column, name=names[column.name]["name"], kind=names[column.name]["kind"])

        views.append(
            dataclasses.replace(
                view,
                schema=structure["schema"],
                name=table["name"],
                columns=tuple(rename(column) for column in view.columns),
                conditions=tuple(
                    RowCondition(rename(item.column), item.operator, item.values) for item in view.conditions
                ),
            )
        )
    return connector, views


@pytest.mark.parametrize("sql,expected", ALLOWED)
def test_allowed(live, sql, expected):
    connector, views = live
    result = connector.run(secure_sql(sql, views, connector.info.db_type), 100)
    assert [tuple(int(v) if not isinstance(v, str) else v for v in row) for row in result.rows] == expected


def test_rejected(live):
    connector, views = live
    for sql in REJECTED:
        with pytest.raises(SqlRejectedError):
            secure_sql(sql, views, connector.info.db_type)


def test_percent_and_colon_are_plain_text(live):
    connector, views = live
    sql = "select count(*) from orders where region like '%东' and region <> ':x %s'"
    assert int(connector.run(secure_sql(sql, views, connector.info.db_type), 10).rows[0][0]) == 2


def test_write_is_refused_by_the_transaction(live):
    connector, _ = live
    with pytest.raises(ConnectorError):
        connector.run("INSERT INTO products (id, name) VALUES (9, 'x')", 1)


def test_rows_are_cut_and_time_is_bounded(live):
    connector, views = live
    result = connector.run(secure_sql("select id from orders", views, connector.info.db_type), 1)
    assert (len(result.rows), result.truncated) == (1, True)
    slow = Connector(connector.info, timeout=2)
    joins = " cross join ".join(f"orders t{i}" for i in range(40))
    started = time.monotonic()
    with pytest.raises(ConnectorError) as error:
        slow.run(secure_sql(f"select count(*) from {joins}", views, connector.info.db_type), 1)
    assert error.value.reason == "timeout" and time.monotonic() - started < 10


def test_wrong_password_is_classified(live):
    connector, _ = live
    info = dataclasses.replace(connector.info, password="wrong-password")
    with pytest.raises(ConnectorError) as error:
        Connector(info).run("select 1", 1)
    assert error.value.reason == "auth_failed"
    assert "wrong-password" not in repr(info)
