from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect


def test_tool_type_usage_mode_upgrade_is_idempotent_and_downgrade_drops_columns():
    revision = import_module("bisheng.core.database.alembic.versions.v3_2_0b1_tool_type_usage_mode")
    assert revision.down_revision == "f006_merge_main_privacy_heads"
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE t_gpts_tools_type (id INTEGER PRIMARY KEY, name VARCHAR(64))")
        connection.exec_driver_sql("INSERT INTO t_gpts_tools_type VALUES (1, 'old')")
        with Operations.context(MigrationContext.configure(connection)):
            revision.upgrade()
            revision.upgrade()
            assert connection.exec_driver_sql("SELECT default_checked, auto_enabled FROM t_gpts_tools_type").one() == (
                0,
                0,
            )
            revision.downgrade()
            revision.downgrade()
        columns = {column["name"] for column in inspect(connection).get_columns("t_gpts_tools_type")}
        assert columns == {"id", "name"}
