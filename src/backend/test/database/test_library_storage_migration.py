from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from bisheng.core.database.alembic.versions import v3_2_0_f002_library_storage as migration


def test_chat_storage_upgrade_is_repeatable_without_replacing_originals():
    with create_engine("sqlite://").begin() as conn:
        conn.exec_driver_sql("CREATE TABLE library_chat_item (tenant_id INTEGER, user_id INTEGER, identity_key TEXT)")
        conn.exec_driver_sql("INSERT INTO library_chat_item VALUES (1, 7, 'original')")
        with Operations.context(MigrationContext.configure(conn)):
            migration.upgrade()
            migration.upgrade()
            assert inspect(conn).get_indexes("library_chat_item")[0]["column_names"] == [
                "tenant_id",
                "user_id",
                "storage_key",
            ]
            assert conn.exec_driver_sql("SELECT storage_key FROM library_chat_item").scalar_one() is None
            migration.downgrade()
            assert conn.exec_driver_sql("SELECT * FROM library_chat_item").one() == (1, 7, "original")
