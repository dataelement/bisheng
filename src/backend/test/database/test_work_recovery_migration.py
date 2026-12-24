from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from bisheng.core.database.alembic.versions import v3_2_0_f001_work_recovery as migration


def test_work_recovery_upgrade_resumes_and_preserves_existing_rows():
    with create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("CREATE TABLE dsh_work_version (tenant_id INTEGER, state TEXT, created_at INTEGER)")
        conn.exec_driver_sql("INSERT INTO dsh_work_version VALUES (1, 'garbage', 42)")
        conn.exec_driver_sql("CREATE TABLE dsh_work_file (tenant_id INTEGER, state TEXT, expires_at INTEGER)")
        conn.exec_driver_sql("CREATE TABLE dsh_work_task (tenant_id INTEGER, state TEXT, version_id TEXT)")
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
            assert conn.exec_driver_sql("SELECT delete_after, delete_attempts FROM dsh_work_version").one() == (0, 0)
            for table, index, columns in migration._INDEXES:
                assert inspect(conn).get_indexes(table)[0]["name"] == index
                assert inspect(conn).get_indexes(table)[0]["column_names"] == columns
            migration.downgrade()
            assert conn.exec_driver_sql("SELECT * FROM dsh_work_version").one() == (1, "garbage", 42)
