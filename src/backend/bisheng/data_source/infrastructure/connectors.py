"""Connections to customer databases: open, read the structure, run one query.

No permission logic lives here. Callers pass SQL that ``sql_guard`` has secured.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import create_engine, inspect, types
from sqlalchemy.engine import Connection, Engine, Inspector
from sqlalchemy.engine.url import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from bisheng.data_source.domain.services.sql_guard import ColumnKind

CONNECT_TIMEOUT_SECONDS = 10

_DRIVERS = {
    "mysql": "mysql+pymysql",
    "postgresql": "postgresql+psycopg2",
    "gaussdb": "opengauss+psycopg2",
    "oracle": "oracle+oracledb",
    "dm": "dm+dmPython",
}
_POSTGRES_LIKE = frozenset({"postgresql", "gaussdb"})


class ConnectorError(Exception):
    """``reason`` is one of a fixed set, so no server text reaches a user or the model."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ConnectionInfo:
    db_type: str
    host: str
    port: int
    database: str
    username: str
    password: str = field(repr=False)
    schema: str = ""


@dataclass(frozen=True, slots=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    truncated: bool
    source_name: str = ""


def check_address(host: str, port: int, blocked: Iterable[tuple[str, int]] = ()) -> str:
    """Resolve ``host`` once and return the address to connect to.

    The caller connects to the returned address, so a name cannot resolve to an
    allowed address here and to another one a moment later. Company networks are
    allowed: that is where business databases live.
    """
    try:
        found = {row[4][0] for row in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError) as exc:
        raise ConnectorError("unreachable") from exc
    denied = set()
    for blocked_host, blocked_port in blocked:
        try:
            rows = socket.getaddrinfo(blocked_host, blocked_port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError):
            continue  # A platform service this process cannot resolve must not stop every query.
        denied.update((row[4][0], blocked_port) for row in rows)
    for address in found:
        ip = ipaddress.ip_address(address.partition("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or (address, port) in denied:
            raise ConnectorError("address_not_allowed")
    return sorted(found)[0]


def _engine(info: ConnectionInfo, address: str, timeout: int) -> Engine:
    query: dict[str, str] = {}
    database: str | None = info.database
    connect_args: dict[str, Any] = {}
    if info.db_type == "mysql":
        query = {"charset": "utf8mb4"}
        connect_args = {"connect_timeout": CONNECT_TIMEOUT_SECONDS, "read_timeout": timeout + 5}
    elif info.db_type in _POSTGRES_LIKE:
        connect_args = {"connect_timeout": CONNECT_TIMEOUT_SECONDS}
    elif info.db_type == "oracle":
        query, database = {"service_name": info.database}, None
        connect_args = {"tcp_connect_timeout": CONNECT_TIMEOUT_SECONDS}
    elif info.db_type == "dm":
        query, database = {"schema": info.database}, None
    else:
        raise ConnectorError("unsupported_type")
    url = URL.create(
        _DRIVERS[info.db_type],
        username=info.username,
        password=info.password,
        host=address,
        port=info.port,
        database=database,
        query=query,
    )
    return create_engine(url, poolclass=NullPool, connect_args=connect_args, hide_parameters=True)


def _reason(exc: BaseException) -> str:
    text = str(getattr(exc, "orig", None) or exc).lower()
    if "authentication mechanisms are supported" in text:
        return "auth_unsupported"  # openGauss with its default sha256 login (libpq cannot speak it).
    if any(
        mark in text
        for mark in (
            "access denied",
            "authentication",
            "invalid username/password",
            "ora-01017",
            "-2501",
            "用户名或密码",
        )
    ):
        return "auth_failed"
    if any(
        mark in text
        for mark in ("timeout", "timed out", "maximum statement execution", "dpy-4024", "ora-03156", "超时")
    ):
        return "timeout"
    if any(mark in text for mark in ("connect", "refused", "unreachable", "dpy-6005", "网络")):
        return "unreachable"
    return "query_failed"


def _comment(inspector: Inspector, name: str, schema: str) -> str:
    try:
        return inspector.get_table_comment(name, schema=schema)["text"] or ""
    except NotImplementedError:  # the dialect cannot read comments
        return ""


class Connector:
    """One short-lived connection per call; nothing is pooled (design decision 6)."""

    def __init__(self, info: ConnectionInfo, *, blocked: Iterable[tuple[str, int]] = (), timeout: int = 30):
        self.info = info
        self.timeout = timeout
        self._blocked = tuple(blocked)

    def _open(self) -> tuple[Engine, Connection]:
        address = check_address(self.info.host, self.info.port, self._blocked)
        engine = _engine(self.info, address, self.timeout)
        try:
            return engine, engine.connect()
        except (SQLAlchemyError, OSError) as exc:
            engine.dispose()
            raise ConnectorError(_reason(exc)) from exc

    def _limit(self, connection: Connection) -> None:
        """Make the transaction read-only and bound its run time on the server."""
        milliseconds = self.timeout * 1000
        db_type = self.info.db_type
        if db_type == "mysql":
            connection.exec_driver_sql(f"SET SESSION max_execution_time = {milliseconds}")
            connection.exec_driver_sql("SET SESSION TRANSACTION READ ONLY")
            # The setting applies to the next transaction, not to the open one.
            connection.rollback()
        elif db_type in _POSTGRES_LIKE:
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")
            connection.exec_driver_sql(f"SET LOCAL statement_timeout = {milliseconds}")
        else:
            if db_type == "oracle":
                connection.connection.driver_connection.call_timeout = milliseconds
            connection.exec_driver_sql("SET TRANSACTION READ ONLY")

    def schema(self, connection: Connection) -> str:
        if self.info.db_type in ("mysql", "dm"):
            return self.info.database
        return self.info.schema or inspect(connection).default_schema_name

    def ping(self) -> None:
        engine, connection = self._open()
        connection.close()
        engine.dispose()

    def run(self, sql: str, max_rows: int) -> QueryResult:
        engine, connection = self._open()
        try:
            self._limit(connection)
            # no_parameters: the driver must not read % in the SQL as a placeholder.
            result = connection.execution_options(no_parameters=True, stream_results=True).exec_driver_sql(sql)
            rows = [tuple(row) for row in result.fetchmany(max_rows + 1)]
            columns = list(result.keys())
            # PyMySQL reads the rest of an unfinished result when it is collected,
            # which fails noisily on the socket dropped below.
            pending = getattr(result.cursor, "_result", None)
            if hasattr(pending, "unbuffered_active"):
                pending.unbuffered_active = False
            return QueryResult(columns, rows[:max_rows], len(rows) > max_rows)
        except (SQLAlchemyError, OSError) as exc:
            raise ConnectorError(_reason(exc)) from exc
        finally:
            # Drop the socket instead of closing the cursor: some drivers read
            # every remaining row before they close one.
            connection.invalidate()
            connection.close()
            engine.dispose()

    def structure(self) -> dict[str, Any]:
        """Schema name and every table and view the account can read."""
        engine, connection = self._open()
        try:
            schema = self.schema(connection)
            inspector = inspect(connection)
            names = [*inspector.get_table_names(schema=schema), *inspector.get_view_names(schema=schema)]
            tables = []
            for name in names:
                columns = [
                    {
                        "name": str(column["name"]),
                        "type": str(column["type"]),
                        "kind": column_kind(column["type"]),
                        "comment": column.get("comment") or "",
                    }
                    for column in inspector.get_columns(name, schema=schema)
                ]
                tables.append({"name": str(name), "comment": _comment(inspector, name, schema), "columns": columns})
            return {"schema": schema, "tables": tables}
        except (SQLAlchemyError, OSError) as exc:
            raise ConnectorError(_reason(exc)) from exc
        finally:
            connection.close()
            engine.dispose()

    def can_write(self) -> bool | None:
        """Whether the account can change data; None when that cannot be told (AC-04)."""
        statement = {
            "mysql": "SHOW GRANTS",
            "postgresql": _POSTGRES_WRITE,
            "gaussdb": _POSTGRES_WRITE,
            "oracle": _ORACLE_WRITE,
        }.get(self.info.db_type)
        if statement is None:
            return None
        try:
            rows = self.run(statement, 1000).rows
        except ConnectorError:
            return None
        if self.info.db_type != "mysql":
            return bool(rows and rows[0][0])
        return any(_MYSQL_WRITE.search(str(row[0]).partition(" ON ")[0]) for row in rows)


_MYSQL_WRITE = re.compile(r"\b(ALL PRIVILEGES|INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRIGGER|EXECUTE|SUPER)\b", re.I)
_POSTGRES_WRITE = (
    "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE c.relkind IN ('r', 'v', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema') "
    "AND n.nspname NOT LIKE 'pg\\_%' AND has_schema_privilege(n.oid, 'USAGE') "
    "AND (has_table_privilege(c.oid, 'INSERT') OR has_table_privilege(c.oid, 'UPDATE') "
    "OR has_table_privilege(c.oid, 'DELETE'))"
)
# An account can always write to its own tables.
_ORACLE_WRITE = (
    "SELECT (SELECT count(*) FROM session_privs WHERE privilege LIKE 'INSERT ANY%' OR privilege LIKE 'UPDATE ANY%' "
    "OR privilege LIKE 'DELETE ANY%' OR privilege = 'CREATE TABLE') + (SELECT count(*) FROM user_tables) + "
    "(SELECT count(*) FROM user_tab_privs WHERE privilege IN ('INSERT', 'UPDATE', 'DELETE') "
    "AND owner <> 'SYS' AND grantee <> 'PUBLIC') FROM dual"
)


def column_kind(column_type: types.TypeEngine) -> ColumnKind:
    if isinstance(column_type, types.DateTime):
        return "datetime"
    if isinstance(column_type, types.Date):
        return "date"
    if isinstance(column_type, (types.Integer, types.Numeric)):
        return "number"
    if isinstance(column_type, types.String) and "LOB" not in type(column_type).__name__.upper():
        return "text"
    return "other"
