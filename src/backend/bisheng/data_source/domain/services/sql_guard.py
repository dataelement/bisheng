"""Check model-written SQL and put row and column rules into it (F017 design §3).

The text the model wrote is kept. Only table names are replaced, each by a
subquery that already holds the allowed rows and columns. Anything that cannot
be proven safe is rejected.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from sqlglot import Dialect, exp

from bisheng_langchain.gpts.tools.sql_agent.read_only import _DIALECTS, is_read_only_query

ColumnKind = Literal["text", "number", "date", "datetime", "other"]

_COMPARISONS = {"eq": "=", "ne": "<>", "gt": ">", "ge": ">=", "lt": "<", "le": "<="}
_ORACLE_LIKE = frozenset({"oracle", "dm"})
_DUAL = frozenset({"mysql", "oracle", "dm"})
# Read as a plain column by some grammars, but answered by the server with its
# own account or schema. Never let one through as an alias either.
_SERVER_NAMES = frozenset(
    "user uid current_user session_user system_user current_role current_schema current_database "
    "current_catalog current_schemas current_userid sessiontimezone dbtimezone".split()
)

# Models type these after a Chinese alias, U+FF0C above all. Quoted text may hold any of them.
_QUOTED = re.compile(r"'(?:[^']|'')*'|\"[^\"]*\"|`[^`]*`")
_FULL_WIDTH = re.compile("[\uff0c\uff1b\uff08\uff09\u3002\uff1d\u2018\u2019\u201c\u201d]")


class SqlRejectedError(ValueError):
    """The reason is returned to the model, so it never names anything hidden."""


@dataclass(frozen=True, slots=True)
class ColumnView:
    name: str
    kind: ColumnKind = "text"
    masked: bool = False


@dataclass(frozen=True, slots=True)
class RowCondition:
    column: ColumnView
    operator: str
    values: tuple[Any, ...] = ()


@dataclass(frozen=True, slots=True)
class TableView:
    """One table as the effective identity may see it.

    ``conditions`` empty means every row; ``no_rows`` wins over it.
    """

    schema: str
    name: str
    columns: tuple[ColumnView, ...]
    conditions: tuple[RowCondition, ...] = ()
    match_any: bool = False
    no_rows: bool = False


def quote_name(name: str, db_type: str) -> str:
    if not name or re.search(r"[\x00-\x1f\\]", name):
        raise SqlRejectedError("数据源的字段或表名称包含不支持的字符。")
    mark = "`" if db_type == "mysql" else '"'
    return mark + name.replace(mark, mark * 2) + mark


def _literal(value: Any, kind: ColumnKind) -> str:
    """A literal that means the same under every server setting.

    User attributes end up here and some of them are user-editable. A backslash
    is an escape character on some servers and plain text on others, so it is
    refused instead of guessed at.
    """
    try:
        if kind == "number":
            number = Decimal(str(value))
            if not number.is_finite():
                raise ValueError(value)
            return format(number, "f")
        if kind == "date":
            return f"DATE '{date.fromisoformat(str(value)[:10]).isoformat()}'"
        if kind == "datetime":
            moment = datetime.fromisoformat(str(value))
            if moment.tzinfo is not None:
                raise ValueError(value)
            return f"TIMESTAMP '{moment.isoformat(sep=' ', timespec='seconds')}'"
    except (InvalidOperation, ValueError):
        raise SqlRejectedError("数据规则的取值与字段类型不一致，请联系数据源管理者。") from None
    text = str(value)
    if kind != "text" or re.search(r"[\x00-\x1f\x7f\\]", text):
        raise SqlRejectedError("数据规则的取值无法用于查询，请联系数据源管理者。")
    return "'" + text.replace("'", "''") + "'"


def _condition_sql(condition: RowCondition, db_type: str) -> str:
    column = quote_name(condition.column.name, db_type)
    operator = condition.operator
    if operator == "is_null":
        return f"{column} IS NULL"
    if operator == "not_null":
        return f"{column} IS NOT NULL"
    literals = [_literal(value, condition.column.kind) for value in condition.values]
    if operator in ("in", "not_in"):
        if not literals:
            return "1 = 0"
        return f"{column} {'NOT IN' if operator == 'not_in' else 'IN'} ({', '.join(literals)})"
    if operator not in _COMPARISONS or len(literals) != 1:
        raise SqlRejectedError("数据规则配置有误，请联系数据源管理者。")
    return f"{column} {_COMPARISONS[operator]} {literals[0]}"


def _column_sql(column: ColumnView, db_type: str) -> str:
    name = quote_name(column.name, db_type)
    if not column.masked:
        return name
    if column.kind != "text":
        return f"CASE WHEN {name} IS NULL THEN NULL ELSE 'xxx' END AS {name}"
    if db_type == "mysql":
        size = f"CHAR_LENGTH({name})"
        long = f"CONCAT(LEFT({name}, 3), 'xxxx', RIGHT({name}, 4))"
        short = f"CONCAT(LEFT({name}, 1), 'xxx')"
    else:
        size = f"LENGTH({name})"
        long = f"SUBSTR({name}, 1, 3) || 'xxxx' || SUBSTR({name}, LENGTH({name}) - 3, 4)"
        short = f"SUBSTR({name}, 1, 1) || 'xxx'"
    # Not asterisks: Markdown reads two groups of them in one answer as bold text.
    # A one-character value (such as a gender) would be shown whole.
    return (
        f"CASE WHEN {name} IS NULL THEN NULL WHEN {size} >= 11 THEN {long} "
        f"WHEN {size} > 1 THEN {short} ELSE 'xxx' END AS {name}"
    )


def view_sql(view: TableView, db_type: str) -> str:
    """The subquery that stands in for ``view``."""
    if not view.columns:
        raise SqlRejectedError("该表没有可查询的字段。")
    columns = ", ".join(_column_sql(column, db_type) for column in view.columns)
    sql = f"SELECT {columns} FROM {quote_name(view.schema, db_type)}.{quote_name(view.name, db_type)}"
    if view.no_rows:
        return f"{sql} WHERE 1 = 0"
    if view.conditions:
        joiner = " OR " if view.match_any else " AND "
        sql += " WHERE " + joiner.join(f"({_condition_sql(item, db_type)})" for item in view.conditions)
    return sql


def _parse(sql: str, db_type: str) -> exp.Expression:
    if not is_read_only_query(sql, db_type):
        found = _FULL_WIDTH.search(_QUOTED.sub("", sql))
        if found:
            raise SqlRejectedError(f"SQL 中有全角标点「{found.group()}」。请全部改为半角标点后重试，其他部分不用改。")
        raise SqlRejectedError("只支持单条只读 SELECT 查询，且只能使用常用函数。请换一种写法。")
    grammar = Dialect.get_or_raise(_DIALECTS[db_type])
    return grammar.parser().parse(grammar.tokenize(sql.rstrip().rstrip(";")), sql=sql)[0]


def _cte_scopes(tree: exp.Expression, tables: dict[str, list[TableView]]) -> list[exp.CTE]:
    """The CTEs of the statement, in order. Only one plain WITH at the top is supported.

    A nested or recursive WITH makes the same name mean a CTE in one place and a
    real table in another, which would let a closed table through.
    """
    withs = list(tree.find_all(exp.With))
    if not withs:
        return []
    if len(withs) > 1 or withs[0].parent is not tree or withs[0].args.get("recursive"):
        raise SqlRejectedError("WITH 只能写在语句开头，且不支持递归。请改写查询。")
    ctes = list(withs[0].expressions)
    names = [cte.alias_or_name.lower() for cte in ctes]
    if len(set(names)) != len(names) or set(names) & (set(tables) | {"dual"}):
        raise SqlRejectedError("WITH 中的名称不能重复，也不能与表名相同。请换一个名称。")
    return ctes


def _is_cte(table: exp.Table, ctes: list[exp.CTE]) -> bool:
    """Whether ``table`` names a CTE that is already defined where it is used."""
    owner = table.find_ancestor(exp.CTE)
    visible = ctes
    if owner is not None:
        visible = ctes[: next(i for i, cte in enumerate(ctes) if cte is owner)]
    return table.name.lower() in {cte.alias_or_name.lower() for cte in visible}


def _check_columns(tree: exp.Expression, views: Sequence[TableView], db_type: str) -> None:
    real = {column.name.lower() for view in views for column in view.columns}
    known = set(real)
    known.update(node.alias.lower() for node in tree.find_all(exp.Alias, exp.CTE) if node.alias)
    for alias in tree.find_all(exp.TableAlias):
        known.update(column.name.lower() for column in alias.args.get("columns") or ())
    known -= _SERVER_NAMES - real
    if db_type in _ORACLE_LIKE:
        known.add("rownum")
    for column in tree.find_all(exp.Column):
        if isinstance(column.this, exp.Star):
            continue
        if column.args.get("db") or column.args.get("catalog"):
            raise SqlRejectedError("字段名前只能写表名或表别名，不要写模式名。")
        if column.name.lower() not in known:
            # The model wrote this name itself, so echoing it reveals nothing.
            raise SqlRejectedError(f"字段 {column.name} 不存在或不可查询。请先查看表结构。")


def secure_sql(sql: str, views: Sequence[TableView], db_type: str) -> str:
    """Return ``sql`` with every table replaced by its rule subquery, or raise."""
    tree = _parse(sql, db_type)
    tables: dict[str, list[TableView]] = {}
    for view in views:
        tables.setdefault(view.name.lower(), []).append(view)
    ctes = _cte_scopes(tree, tables)

    used: list[TableView] = []
    edits: list[tuple[int, int, str]] = []
    for table in tree.find_all(exp.Table):
        identifier = table.this
        if table.db or table.catalog:
            raise SqlRejectedError("表名前不要写数据库名或模式名。")
        if not isinstance(identifier, exp.Identifier) or table.args.get("only"):
            raise SqlRejectedError("只能查询已提供的表。")
        if _is_cte(table, ctes):
            continue
        matches = tables.get(identifier.name.lower(), [])
        if len(matches) > 1:
            matches = [view for view in matches if view.name == identifier.name]
        if not matches:
            if identifier.name.lower() == "dual" and db_type in _DUAL:
                continue
            raise SqlRejectedError(f"表 {identifier.name} 不存在或不可查询。请先查找可用的表。")
        start, end = identifier.meta.get("start"), identifier.meta.get("end")
        if start is None or end is None or identifier.name not in sql[start : end + 1]:
            raise SqlRejectedError("无法确认查询中的表名位置。请简化写法。")
        used.append(matches[0])
        # Without an alias of its own the subquery keeps the name as written.
        alias = "" if table.alias else " " + sql[start : end + 1]
        edits.append((start, end, f"({view_sql(matches[0], db_type)}){alias}"))

    _check_columns(tree, used, db_type)
    for start, end, text in sorted(edits, reverse=True):
        sql = sql[:start] + text + sql[end + 1 :]
    return sql.rstrip().rstrip(";")
