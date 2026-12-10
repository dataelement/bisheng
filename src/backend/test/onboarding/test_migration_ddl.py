"""F001 T003: onboarding/selfcheck tables and ``user.system_purpose``.

The revision is DDL-only (alembic/AGENTS.md §5). The initial guide state is written on
first read by the DAO (decision 10), see test_onboarding_initial_state.py.
"""

from importlib import import_module

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect
from sqlalchemy.dialects.mysql import dialect as mysql_dialect
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.schema import CreateIndex, CreateTable

from bisheng.onboarding.domain.models.onboarding_state import OnboardingState
from bisheng.selfcheck.domain.models.result import SelfcheckResult
from bisheng.selfcheck.domain.models.run import SelfcheckRun
from bisheng.user.domain.models.user import User

migration = import_module("bisheng.core.database.alembic.versions.v3_2_0b1_f001_onboarding_selfcheck")

NEW_TABLES = ("onboarding_state", "selfcheck_run", "selfcheck_result")


def _legacy_schema(connection) -> None:
    """The pre-3.2 tables the revision touches or reads, reduced to the columns it needs."""
    connection.exec_driver_sql("CREATE TABLE user (user_id INTEGER PRIMARY KEY, user_name VARCHAR(128))")
    connection.exec_driver_sql("CREATE TABLE llm_server (id INTEGER PRIMARY KEY, name VARCHAR(255))")
    connection.exec_driver_sql("CREATE TABLE flow (id VARCHAR(32) PRIMARY KEY, name VARCHAR(255))")
    connection.exec_driver_sql("CREATE TABLE assistant (id VARCHAR(32) PRIMARY KEY, name VARCHAR(255))")


def _upgrade(connection, times: int = 1) -> None:
    with Operations.context(MigrationContext.configure(connection)):
        for _ in range(times):
            migration.upgrade()


def _states(connection) -> list[str]:
    return connection.exec_driver_sql("SELECT status FROM onboarding_state").scalars().all()


def test_revision_is_chained_to_the_previous_head():
    assert migration.revision == "v320b1_f001_onboarding_selfcheck"
    assert migration.down_revision == "v310_group_name_index"


def test_upgrade_creates_tables_and_column_without_writing_rows():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        _legacy_schema(connection)
        connection.exec_driver_sql("INSERT INTO llm_server (id, name) VALUES (1, 'openai')")
        _upgrade(connection)
        assert _states(connection) == []
        tables = set(inspect(connection).get_table_names())
        assert set(NEW_TABLES) <= tables
        assert "system_purpose" in {c["name"] for c in inspect(connection).get_columns("user")}


def test_upgrade_is_idempotent():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        _legacy_schema(connection)
        _upgrade(connection, times=2)
        assert _states(connection) == []


def test_downgrade_removes_tables_and_column():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        _legacy_schema(connection)
        _upgrade(connection)
        with Operations.context(MigrationContext.configure(connection)):
            migration.downgrade()
            migration.downgrade()  # idempotent
        tables = set(inspect(connection).get_table_names())
        assert tables.isdisjoint(NEW_TABLES)
        assert "system_purpose" not in {c["name"] for c in inspect(connection).get_columns("user")}


def _dialects():
    dm = DefaultDialect()
    dm.name = "dm"
    yield pytest.param(mysql_dialect(), id="mysql")
    # dmPython/dmSQLAlchemy is not installed on macOS: compile the dm branch of the
    # shared helpers with the generic compiler, and the real dialect when present.
    yield pytest.param(dm, id="dm-generic")
    try:
        from dmSQLAlchemy.dmpython import DMDialect_dmPython  # type: ignore[import]

        yield pytest.param(DMDialect_dmPython(), id="dm")
    except ImportError:
        pass


@pytest.mark.parametrize("dialect", list(_dialects()))
def test_ddl_compiles_for_production_dialects(dialect):
    metadata = sa.MetaData()
    update_default = migration.update_default_for(dialect.name)
    migration_tables = [sa.Table(name, metadata, *columns) for name, columns in migration.table_columns(update_default)]
    model_tables = [model.__table__ for model in (OnboardingState, SelfcheckRun, SelfcheckResult)]
    for table in [*migration_tables, *model_tables]:
        ddl = str(CreateTable(table).compile(dialect=dialect)).upper()
        for index in table.indexes:
            str(CreateIndex(index).compile(dialect=dialect))
        assert "CREATE TABLE" in ddl
        if "update_time" in table.c:
            assert ("ON UPDATE" in ddl) == (dialect.name == "mysql")
        if dialect.name == "dm":
            assert " JSON" not in ddl and "COLLATE" not in ddl
    column = sa.Table("user", sa.MetaData(), migration.system_purpose_column())
    assert "SYSTEM_PURPOSE" in str(CreateTable(column).compile(dialect=dialect)).upper()
    assert User.__table__.c.system_purpose.nullable


def test_migration_and_models_declare_the_same_columns():
    by_name = dict(migration.table_columns(sa.text("CURRENT_TIMESTAMP")))
    for model in (OnboardingState, SelfcheckRun, SelfcheckResult):
        assert {c.name for c in by_name[model.__tablename__]} == set(model.__table__.c.keys())
