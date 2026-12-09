"""Dialect-agnostic helpers for DaMeng + MySQL dual-database support."""

from __future__ import annotations

import json as _json

import sqlalchemy as sa
from sqlalchemy import CLOB, JSON, Text, inspect
from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import FunctionElement
from sqlalchemy.sql.schema import Computed
from sqlalchemy.sql.sqltypes import Boolean as _Boolean
from sqlalchemy.types import TypeDecorator


class PreciseDateTime(TypeDecorator):
    """Microsecond ordering on MySQL; retain the native temporal type on DM8."""

    impl = sa.DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "mysql":
            from sqlalchemy.dialects.mysql import DATETIME

            return dialect.type_descriptor(DATETIME(fsp=6))
        return dialect.type_descriptor(sa.DateTime())


# ---------------------------------------------------------------------------
# Boolean DDL override for DaMeng
# ---------------------------------------------------------------------------
# DaMeng (Oracle-compatible) does not support the SQL BOOLEAN type.
# Map it to SMALLINT (0/1).  SQLAlchemy's Boolean type still handles
# Python True/False ↔ 1/0 conversion transparently at the driver level.
#
# @compiles dispatch does not always intercept type-compiler paths in all
# dialect configurations.  Directly patch DmTypeCompiler as a reliable fallback.


@compiles(_Boolean, "dm")
def _compile_boolean_dm(element, compiler, **kw):
    return "SMALLINT"


def _patch_dm_ddl_compiler() -> None:
    """Fix autoincrement column generation in dmSQLAlchemy DDL compiler.

    dmSQLAlchemy's get_column_specification checks `column.autoincrement == True`
    but SQLModel / SQLAlchemy default for primary-key integer columns is the
    string 'auto', not the bool True.  'auto' == True is False in Python, so
    IDENTITY(1,1) is never emitted for SQLModel-defined primary keys.

    This patch wraps the method to normalise 'auto' → True before the check.
    """
    try:
        from dmSQLAlchemy.base import DMDDLCompiler  # type: ignore[import]
        from sqlalchemy import BigInteger, Integer, SmallInteger

        _orig = DMDDLCompiler.get_column_specification

        def _patched(self, column, **kw):
            # Temporarily promote 'auto' to True for integer PK columns so
            # dmSQLAlchemy's `== True` guard emits IDENTITY(1,1).
            promoted = False
            if (
                column.autoincrement == "auto"
                and column.primary_key
                and not column.foreign_keys  # FK columns are never autoincrement
                and isinstance(column.type, (Integer, SmallInteger, BigInteger))
            ):
                column.__dict__["autoincrement"] = True
                promoted = True
            try:
                return _orig(self, column, **kw)
            finally:
                if promoted:
                    column.__dict__["autoincrement"] = "auto"

        DMDDLCompiler.get_column_specification = _patched
    except (ImportError, AttributeError):
        pass


def _patch_dm_type_compiler() -> None:
    """Directly patch DaMeng's type compiler so BOOLEAN → SMALLINT.

    This is a belt-and-suspenders fix: @compiles above handles the standard
    path; this patch covers the case where dmSQLAlchemy's DmTypeCompiler has
    its own visit_boolean that bypasses @compiles dispatch.
    """
    try:
        from dmSQLAlchemy.base import DMTypeCompiler as DmTypeCompiler  # type: ignore[import]

        def _visit_boolean(self, type_, **kw):
            return "SMALLINT"

        def _visit_longtext(self, type_, **kw):
            return "CLOB"

        def _visit_json(self, type_, **kw):
            return "CLOB"

        def _visit_char(self, type_, **kw):
            # DaMeng CHAR pads stored values to the declared length and returns
            # the padded string to the application, unlike MySQL which strips on
            # retrieval.  Emitting VARCHAR avoids padding in new DDL.
            return f"VARCHAR({type_.length or 1})"

        DmTypeCompiler.visit_boolean = _visit_boolean
        DmTypeCompiler.visit_BOOLEAN = _visit_boolean
        # LONGTEXT / JSON are MySQL-specific; fall back to CLOB on DaMeng
        DmTypeCompiler.visit_LONGTEXT = _visit_longtext
        DmTypeCompiler.visit_JSON = _visit_json
        DmTypeCompiler.visit_json = _visit_json
        # CHAR pads to declared length on DaMeng — use VARCHAR in DDL instead
        DmTypeCompiler.visit_CHAR = _visit_char

        # Tell SQLAlchemy that DaMeng has no native JSON support so it
        # serialises Python dicts to JSON strings on the Python side.
        try:
            from dmSQLAlchemy.base import DMDialect  # type: ignore[import]

            DMDialect.supports_native_json = False
        except (ImportError, AttributeError):
            pass
    except ImportError:
        pass  # Not on a DaMeng-capable platform (e.g., macOS dev)


def _patch_dm_char_stripping() -> None:
    """Patch SQLAlchemy CHAR.result_processor to strip trailing spaces on DaMeng.

    DaMeng (Oracle-compatible) returns CHAR columns right-padded to the column
    length, while MySQL silently strips on retrieval.  This patch makes DaMeng
    behave consistently with MySQL for all existing CHAR columns without
    requiring model changes.
    """
    from sqlalchemy.types import CHAR as _CHAR  # local import avoids circular refs

    _orig_result_processor = _CHAR.result_processor

    def _patched_result_processor(self, dialect, coltype):
        if dialect.name == "dm":

            def _strip(value):
                return value.rstrip() if value is not None else value

            return _strip
        return _orig_result_processor(self, dialect, coltype)

    _CHAR.result_processor = _patched_result_processor


_patch_dm_ddl_compiler()
_patch_dm_type_compiler()
_patch_dm_char_stripping()


# ---------------------------------------------------------------------------
# Computed column DDL override for DaMeng
# ---------------------------------------------------------------------------


@compiles(Computed, "dm")
def _compile_computed_dm(element, compiler, **kw):
    """On DaMeng, suppress GENERATED ALWAYS AS — the column becomes a plain
    integer whose value is maintained by a BEFORE INSERT OR UPDATE trigger
    created at application startup (_ensure_dm_computed_triggers in connection.py).
    """
    return ""


class _UpdateTimeServerDefault(FunctionElement):
    """Compile-time dialect-aware server_default for update_time columns.

    MySQL  → CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    DaMeng → CURRENT_TIMESTAMP  (triggers created at startup handle ON UPDATE)
    Others → CURRENT_TIMESTAMP

    Usage in model definitions::

        sa_column=Column(DateTime, nullable=False,
                         server_default=UPDATE_TIME_SERVER_DEFAULT)
    """

    inherit_cache = True
    name = "update_time_server_default"


@compiles(_UpdateTimeServerDefault)
def _compile_update_time_default(element, compiler, **kw):
    return "CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"


@compiles(_UpdateTimeServerDefault, "dm")
def _compile_update_time_default_dm(element, compiler, **kw):
    return "CURRENT_TIMESTAMP"


@compiles(_UpdateTimeServerDefault, "sqlite")
def _compile_update_time_default_sqlite(element, compiler, **kw):
    return "CURRENT_TIMESTAMP"


# Singleton — import and use directly in sa_column definitions
UPDATE_TIME_SERVER_DEFAULT = _UpdateTimeServerDefault()


def is_update_time_server_default(server_default) -> bool:
    """True if a column's ``server_default`` is the shared update_time default.

    Takes a ``Column.server_default`` (a ``DefaultClause`` wrapping the marker,
    or the marker itself) so callers can ask the question without reaching for
    the private class: the schema-drift check and its migration both need to
    know which tables promised ON UPDATE semantics.
    """
    if server_default is None:
        return False
    return isinstance(getattr(server_default, "arg", server_default), _UpdateTimeServerDefault)


class JsonType(TypeDecorator):
    """Stores Python dicts/lists as JSON.

    MySQL: delegates to native JSON type (full ORM transparency).
    DaMeng: stores as CLOB with explicit Python-side serialize/deserialize.
    Others (SQLite, etc.): stores as TEXT with explicit serialize/deserialize.
    """

    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "mysql":
            return dialect.type_descriptor(JSON())
        if dialect.name == "dm":
            return dialect.type_descriptor(CLOB())
        return dialect.type_descriptor(Text())

    def process_bind_param(self, value, dialect):
        if dialect.name == "mysql":
            return value  # native JSON handles serialization
        if value is not None:
            return _json.dumps(value, ensure_ascii=False)
        return value

    def process_result_value(self, value, dialect):
        if dialect.name == "mysql":
            return value  # native JSON handles deserialization
        if value is not None:
            return _json.loads(value)
        return value


def json_array_contains(column, value: str, dialect_name: str):
    """Return a SQLAlchemy WHERE expression: does JSON array column contain value?

    value must be the JSON-encoded element:
      - integer 5  → pass '5'
      - string 'x' → pass '"x"' (with JSON quotes)

    MySQL: uses func.json_contains (native, index-friendly).
    DaMeng/others: uses LIKE against the CLOB text serialized by JsonType.
    """
    if dialect_name == "mysql":
        return sa.func.json_contains(column, value)

    text_col = sa.cast(column, Text())
    v = str(value)
    if v.startswith('"') and v.endswith('"'):
        # JSON-quoted string — quoted form is unique enough for LIKE
        return text_col.like(f"%{v}%")
    # Integer — match at JSON array element boundaries
    # JsonType serializes with Python default separator ", "
    return sa.or_(
        text_col == f"[{v}]",
        text_col.like(f"[{v}, %"),
        text_col.like(f"%, {v}]"),
        text_col.like(f"%, {v}, %"),
    )


def json_object_field_equals(column, key: str, value: str, dialect_name: str):
    """Return expression: does the top-level string field ``key`` of a JSON
    object column equal ``value``?

    MySQL: ``JSON_UNQUOTE(JSON_EXTRACT(col, '$.key')) = value``.
    DaMeng/others: LIKE against the text serialised by ``JsonType`` —
    ``json.dumps`` writes ``"key": "value"`` with the default ``": "``
    separator, so the quoted pair is unambiguous inside the document.

    ``key`` must be a plain identifier (no quotes / path syntax); ``value`` is
    matched as a JSON string, so numeric fields must be stored as strings.
    """
    if dialect_name == "mysql":
        return sa.func.json_unquote(sa.func.json_extract(column, f"$.{key}")) == value
    return sa.cast(column, Text()).like(f'%"{key}": "{value}"%')


def json_search_exists(column, value: str, dialect_name: str):
    """Return expression: does JSON column contain value anywhere (JSON_SEARCH equivalent)?

    MySQL: json_search(...).isnot(None).
    DaMeng/others: LIKE on the CLOB text.
    """
    if dialect_name == "mysql":
        return sa.func.json_search(column, "all", value).isnot(None)
    return sa.cast(column, Text()).like(f"%{value}%")


class StrJoinKey(FunctionElement):
    """Cast a numeric key to text for joining against a VARCHAR key column.

    MySQL renders ``CAST(x AS CHAR) COLLATE utf8mb4_unicode_ci``. The explicit
    collation is not cosmetic: a bare ``CAST(... AS CHAR)`` carries
    ``collation_connection`` (``utf8mb4_0900_ai_ci`` on a stock MySQL 8), while
    the VARCHAR column it is compared against carries its table collation
    (``utf8mb4_unicode_ci`` for BiSheng's schema). Two IMPLICIT collations that
    differ make MySQL raise ``1267 Illegal mix of collations`` instead of
    running the join. An EXPLICIT collation on one side wins over the other
    side's IMPLICIT one, so this compiles cleanly whatever the table collation
    is — and the keys being compared are digit strings, which every utf8mb4
    collation orders identically.

    DaMeng / others: a plain CAST — they do not carry per-column collations
    that can clash, and ``COLLATE utf8mb4_unicode_ci`` is not valid there.

    Usage::

        kid_str = StrJoinKey(col(Knowledge.id))
        query.outerjoin(Member, kid_str == Member.business_id)
    """

    inherit_cache = True
    name = "str_join_key"
    type = sa.String()


@compiles(StrJoinKey)
def _compile_str_join_key(element, compiler, **kw):
    (inner,) = element.clauses
    return compiler.process(sa.cast(inner, sa.String()), **kw)


@compiles(StrJoinKey, "mysql")
def _compile_str_join_key_mysql(element, compiler, **kw):
    (inner,) = element.clauses
    return f"{compiler.process(sa.cast(inner, sa.String()), **kw)} COLLATE utf8mb4_unicode_ci"


def get_dialect_name(conn_or_engine) -> str:
    """Return the SQLAlchemy dialect name: 'mysql' | 'dm' | 'sqlite' | 'postgresql'."""
    if hasattr(conn_or_engine, "dialect"):
        return conn_or_engine.dialect.name
    return conn_or_engine.name


class LargeText(TypeDecorator):
    """Maps to LONGTEXT on MySQL, CLOB on DaMeng, TEXT on all others."""

    impl = Text
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "mysql":
            return dialect.type_descriptor(LONGTEXT())
        if dialect.name == "dm":
            return dialect.type_descriptor(CLOB())
        return dialect.type_descriptor(Text())


def _reflect(conn, method: str, table_name: str) -> list:
    """Reflect table metadata, tolerating DaMeng identifier-case quirks.

    DaMeng (Oracle-compatible) stores unquoted identifiers as UPPERCASE, and
    dmSQLAlchemy's Inspector is case-sensitive about the name it is handed:
    reflecting a lowercase name can raise or return nothing for an
    UPPERCASE-stored table (and the reverse for reserved-word tables created
    quoted in lower-case). Try the name as given, then its upper- and
    lower-case variants, returning the first call that succeeds without
    raising. This mirrors the defensive pattern in
    ``connection.py::_ensure_dm_triggers`` and prevents a reflection failure
    from being silently misread as "object does not exist" — the bug that let
    idempotent migration guards (e.g. ``column_exists``) wrongly re-run DDL on
    an already-migrated DaMeng schema.
    """
    last_result: list = []
    last_error: Exception | None = None
    succeeded = False
    for candidate in dict.fromkeys((table_name, table_name.upper(), table_name.lower())):
        try:
            result = getattr(inspect(conn), method)(candidate)
        except Exception as exc:
            last_error = exc
            continue
        succeeded = True
        if result:
            return result
        last_result = result
    if not succeeded and last_error is not None:
        raise last_error
    return last_result


_DM_COLUMN_METADATA_SQL = sa.text(
    """
    SELECT COLUMN_NAME, DATA_TYPE, DATA_LENGTH, CHAR_LENGTH, NULLABLE
    FROM SYS.ALL_TAB_COLUMNS
    WHERE UPPER(OWNER) = UPPER(SYS_CONTEXT('USERENV', 'CURRENT_SCHEMA'))
      AND UPPER(TABLE_NAME) = UPPER(:table_name)
      AND UPPER(COLUMN_NAME) = UPPER(:column_name)
    """
)


def _dm_column_metadata(conn, table_name: str, column_name: str) -> dict | None:
    """Read one current-schema DM8 column without privileged system tables.

    dmSQLAlchemy 2.0.12 joins ``SYS.SYSCOLUMNS`` while implementing
    ``Inspector.get_columns()``. Normal application accounts cannot select
    that global catalog table. ``SYS.ALL_TAB_COLUMNS`` is already scoped to
    objects visible to the current account and provides all metadata needed by
    BiSheng's migration guards.
    """
    row = (
        conn.execute(
            _DM_COLUMN_METADATA_SQL,
            {"table_name": table_name, "column_name": column_name},
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    return {str(key).lower(): value for key, value in row.items()}


def table_exists(conn, table_name: str) -> bool:
    last_error: Exception | None = None
    succeeded = False
    for candidate in dict.fromkeys((table_name, table_name.upper(), table_name.lower())):
        try:
            if inspect(conn).has_table(candidate):
                return True
            succeeded = True
        except Exception as exc:
            last_error = exc
            continue
    if not succeeded and last_error is not None:
        raise last_error
    return False


def column_exists(conn, table_name: str, column_name: str) -> bool:
    if get_dialect_name(conn) == "dm":
        return _dm_column_metadata(conn, table_name, column_name) is not None
    cols = [c["name"].lower() for c in _reflect(conn, "get_columns", table_name)]
    return column_name.lower() in cols


def index_exists(conn, table_name: str, index_name: str) -> bool:
    names = [i["name"].lower() for i in _reflect(conn, "get_indexes", table_name)]
    return index_name.lower() in names


def get_column_type(conn, table_name: str, column_name: str) -> str | None:
    """Return the SQLAlchemy type class name in lowercase, e.g. 'longtext', 'clob', 'varchar'."""
    if get_dialect_name(conn) == "dm":
        column = _dm_column_metadata(conn, table_name, column_name)
        return str(column["data_type"]).lower() if column is not None else None
    for c in _reflect(conn, "get_columns", table_name):
        if c["name"].lower() == column_name.lower():
            return type(c["type"]).__name__.lower()
    return None


def is_column_nullable(conn, table_name: str, column_name: str) -> bool:
    if get_dialect_name(conn) == "dm":
        column = _dm_column_metadata(conn, table_name, column_name)
        return column is not None and str(column["nullable"]).upper() == "Y"
    for c in _reflect(conn, "get_columns", table_name):
        if c["name"].lower() == column_name.lower():
            return bool(c.get("nullable", False))
    return False


def constraint_exists(conn, table_name: str, constraint_name: str) -> bool:
    uqs = _reflect(conn, "get_unique_constraints", table_name)
    return any(c["name"] == constraint_name for c in uqs)


def get_indexes_for_column(conn, table_name: str, column_name: str) -> list[dict]:
    """Return all indexes on table_name that include column_name."""
    return [i for i in _reflect(conn, "get_indexes", table_name) if column_name in i.get("column_names", [])]


def get_unique_constraints_for_column(conn, table_name: str, column_name: str) -> list[dict]:
    """Return UNIQUE constraints containing a column, including DM8 case folding."""
    return [
        item
        for item in _reflect(conn, "get_unique_constraints", table_name)
        if column_name.casefold() in {column.casefold() for column in item.get("column_names", []) if column}
    ]


def name_sort_clauses(dialect_name: str, col: str = "name") -> list:
    """Return ORDER BY text clauses for locale-aware name sorting.

    Sorts English names before CJK, then applies locale-aware collation.
    MySQL uses REGEXP + CONVERT(... USING gbk); DM8 uses REGEXP_LIKE + NLSSORT.
    """
    from sqlalchemy import text as _text

    if dialect_name == "dm":
        return [
            _text(f"CASE WHEN REGEXP_LIKE({col}, '^[a-zA-Z]') THEN 0 ELSE 1 END"),
            _text(f"NLSSORT({col}, 'NLS_SORT=SCHINESE_PINYIN_M') ASC"),
        ]
    return [
        _text(f'CASE WHEN {col} REGEXP "^[a-zA-Z]" THEN 0 ELSE 1 END'),
        _text(f"CONVERT({col} USING gbk) ASC"),
    ]


def get_version_num_length(conn) -> int | None:
    """Return the character length of alembic_version.version_num, or None."""
    if get_dialect_name(conn) == "dm":
        column = _dm_column_metadata(conn, "alembic_version", "version_num")
        if column is None:
            return None
        length = column.get("char_length") or column.get("data_length")
        return int(length) if length is not None else None
    for c in _reflect(conn, "get_columns", "alembic_version"):
        if c["name"].lower() == "version_num":
            return getattr(c["type"], "length", None)
    return None


def update_time_server_default(conn) -> sa.sql.expression.TextClause:
    """Return appropriate server_default for update_time columns.

    MySQL: CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP (native auto-update).
    DaMeng: CURRENT_TIMESTAMP only — triggers handle the ON UPDATE behaviour.
    """
    if get_dialect_name(conn) == "dm":
        return sa.text("CURRENT_TIMESTAMP")
    return sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP")
