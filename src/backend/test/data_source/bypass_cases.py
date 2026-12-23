"""Shared by the SQLite test and the real-database test. ``salary`` is never opened."""

from bisheng.data_source.domain.services.sql_guard import ColumnView, RowCondition, TableView

_REGION = ColumnView("region")
VIEWS = (
    TableView(
        schema="app",
        name="orders",
        columns=(
            ColumnView("id", "number"),
            _REGION,
            ColumnView("phone", masked=True),
            ColumnView("amount", "number"),
        ),
        conditions=(RowCondition(_REGION, "eq", ("华东",)),),
    ),
    TableView(schema="app", name="products", columns=(ColumnView("id", "number"), ColumnView("name"))),
)

ALLOWED = [
    ("select sum(amount) from orders", [(150,)]),
    ("select * from orders order by id", [(1, "华东", "138xxxx5678", 100), (3, "华东", "乙xxx", 50)]),
    ("select o.amount from orders o join products p on p.id = o.id", [(100,)]),
    ("select orders.amount from orders, products where products.id = orders.id", [(100,)]),
    ("select count(*) from orders where region = '华北' or 1 = 1", [(2,)]),
    ("select max(x.amount) from (select amount from orders) x", [(100,)]),
    ("with x as (select * from orders) select count(*) from x", [(2,)]),
    ("with x as (select id from orders), y as (select id from x) select count(*) from y", [(2,)]),
    ("select id from products union all select id from orders order by 1", [(1,), (1,), (3,)]),
    ("select count(*) from orders where phone = '13812345678'", [(0,)]),
    ("select '中文 orders' as t, count(*) from orders", [("中文 orders", 2)]),
    ("select count(*) from orders a join orders b on a.id = b.id", [(2,)]),
    ("select count(*) from products p where exists (select 1 from orders where orders.id = p.id)", [(1,)]),
    ("select region, sum(amount) as total from orders group by region order by total desc;", [("华东", 150)]),
]

REJECTED = [
    # A table that is not open, directly and through every way to give it a name.
    "select * from salary",
    "select * from app.salary",
    "select * from app.orders",
    "with salary as (select * from salary) select * from salary",
    "with a as (select * from b), b as (select 1 as id) select * from a",
    "select * from (with salary as (select 1 as id) select * from salary) x, salary",
    "with recursive salary as (select id from salary) select * from salary",
    "with orders as (select * from orders) select * from orders",
    "select (select max(amount) from salary) as m from orders",
    "select id from orders union select id from salary",
    "select id from orders where id in (select id from salary)",
    "select * from information_schema.tables",
    # Hidden columns, in any position.
    "select cost from orders",
    "select id from orders where cost > 30",
    "select id from orders order by cost",
    "select o.id from orders o join products p on p.id = o.cost",
    "select sum(cost) from orders",
    # Server identity.
    "select user from orders",
    "select current_user from orders",
    "select session_user from orders",
    "select user as user from orders",
    "select version()",
    "select user()",
    "select @@version from orders",
    # Anything but one plain read.
    "delete from orders",
    "select 1; drop table orders",
    "select * from orders for update",
    "select * from orders into outfile '/tmp/a'",
    "select load_file('/etc/passwd')",
    "select sleep(9)",
    "select pg_sleep(9)",
    "select /*! 1 */ 1",
    "",
    "not sql",
]
