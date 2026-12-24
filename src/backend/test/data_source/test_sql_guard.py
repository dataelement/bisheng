"""Bypass cases for the SQL guard. The rewritten SQL runs on SQLite here.

The same cases run on real servers in ``test_live_databases.py``.
"""

import sqlite3

import pytest

from bisheng.data_source.domain.services.sql_guard import (
    ColumnView,
    RowCondition,
    SqlRejectedError,
    TableView,
    _parse,
    secure_sql,
    view_sql,
)
from test.data_source.bypass_cases import ALLOWED, REJECTED, VIEWS

DB_TYPES = ("mysql", "postgresql", "gaussdb", "oracle", "dm")


@pytest.fixture
def database():
    connection = sqlite3.connect(":memory:")
    connection.execute("ATTACH ':memory:' AS app")
    connection.create_function("CHAR_LENGTH", 1, len)
    connection.create_function("LEFT", 2, lambda text, size: text[:size])
    connection.create_function("RIGHT", 2, lambda text, size: text[-size:])
    connection.create_function("CONCAT", -1, lambda *parts: "".join(parts))
    connection.executescript(
        """
        CREATE TABLE app.orders (id, region, phone, amount, cost);
        CREATE TABLE app.products (id, name);
        CREATE TABLE app.salary (id, amount);
        INSERT INTO app.orders VALUES (1, '华东', '13812345678', 100, 60), (2, '华北', '13900000000', 900, 500),
            (3, '华东', '乙方', 50, 20);
        INSERT INTO app.products VALUES (1, 'p');
        INSERT INTO app.salary VALUES (1, 99999);
        """
    )
    return connection


@pytest.mark.parametrize("db_type", DB_TYPES)
@pytest.mark.parametrize("sql,expected", ALLOWED)
def test_allowed_queries_only_return_permitted_data(database, db_type, sql, expected):
    secured = secure_sql(sql, VIEWS, db_type)
    assert [tuple(row) for row in database.execute(secured).fetchall()] == expected


@pytest.mark.parametrize("db_type", DB_TYPES)
@pytest.mark.parametrize("sql", REJECTED)
def test_unsafe_queries_are_rejected(db_type, sql):
    with pytest.raises(SqlRejectedError) as error:
        secure_sql(sql, VIEWS, db_type)
    assert "app" not in str(error.value) and "华东" not in str(error.value)


@pytest.mark.parametrize("db_type", DB_TYPES)
def test_quote_in_value_stays_data(database, db_type):
    column = ColumnView("region")
    view = TableView("app", "orders", (column,), (RowCondition(column, "eq", ("x' OR '1'='1",)),))
    assert database.execute(secure_sql("select * from orders", [view], db_type)).fetchall() == []


@pytest.mark.parametrize("value", ["a\\", "a\\' OR 1=1 -- ", "a\x00", "a\nb"])
def test_ambiguous_value_is_refused(value):
    column = ColumnView("region")
    view = TableView("app", "orders", (column,), (RowCondition(column, "eq", (value,)),))
    with pytest.raises(SqlRejectedError):
        view_sql(view, "mysql")


@pytest.mark.parametrize(
    "operator,values,ids",
    [
        ("eq", (100,), [1]),
        ("ne", (100,), [2, 3]),
        ("in", (100, 50), [1, 3]),
        ("in", (), []),
        ("not_in", (100, 50), [2]),
        ("not_in", (), []),
        ("gt", (100,), [2]),
        ("ge", (100,), [1, 2]),
        ("lt", (100,), [3]),
        ("le", ("100",), [1, 3]),
        ("is_null", (), []),
        ("not_null", (), [1, 2, 3]),
    ],
)
def test_row_operators(database, operator, values, ids):
    amount = ColumnView("amount", "number")
    view = TableView("app", "orders", (ColumnView("id", "number"), amount), (RowCondition(amount, operator, values),))
    assert [row[0] for row in database.execute(secure_sql("select id from orders order by id", [view], "mysql"))] == ids


def test_any_and_all_and_no_rows(database):
    ident, region = ColumnView("id", "number"), ColumnView("region")
    conditions = (RowCondition(ident, "eq", (2,)), RowCondition(region, "eq", ("华东",)))
    sql = "select count(*) from orders"

    def count(**extra):
        view = TableView("app", "orders", (ident, region), conditions, **extra)
        return database.execute(secure_sql(sql, [view], "postgresql")).fetchone()[0]

    assert (count(), count(match_any=True), count(match_any=True, no_rows=True)) == (0, 3, 0)


def test_mask_never_shows_a_whole_value(database):
    database.execute("INSERT INTO app.products VALUES (2, '男'), (3, NULL)")
    view = TableView("app", "products", (ColumnView("id", "number", masked=True), ColumnView("name", masked=True)))
    for db_type in DB_TYPES:
        rows = database.execute(secure_sql("select * from products", [view], db_type)).fetchall()
        assert rows == [("xxx", "xxx"), ("xxx", "xxx"), ("xxx", None)]


def test_wrong_value_type_is_refused():
    amount = ColumnView("amount", "number")
    for value in ("1 or 1=1", "nan", "Infinity"):
        with pytest.raises(SqlRejectedError):
            view_sql(TableView("app", "orders", (amount,), (RowCondition(amount, "eq", (value,)),)), "mysql")


def test_tables_that_differ_only_by_case_need_the_exact_name():
    views = [TableView("app", name, (ColumnView("id"),)) for name in ("Orders", "orders")]
    assert '"Orders"' in secure_sql('select id from "Orders"', views, "postgresql")
    with pytest.raises(SqlRejectedError):
        secure_sql("select id from ORDERS", views, "postgresql")


@pytest.mark.parametrize("db_type", ["mysql", "postgresql"])
def test_full_width_punctuation_is_named_in_the_reason(db_type):
    with pytest.raises(SqlRejectedError, match="全角标点「，」"):
        _parse("SELECT region AS 区域，SUM(amount) AS 销售额 FROM orders GROUP BY region", db_type)
    # Inside a value it is data, so another fault keeps the general reason.
    with pytest.raises(SqlRejectedError, match="只支持单条"):
        _parse("DELETE FROM orders WHERE region = '华东，华南'", db_type)
    _parse("SELECT id FROM orders WHERE region = '华东，华南'", db_type)
