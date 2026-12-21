from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect

from bisheng.core.database.alembic.versions import v320b1_dsh_quota_recovery as revision


def test_quota_upgrade_resumes_partial_schema_and_replays_complete_schema():
    expected = {
        "dsh_model_call": {"counts_toward_allowance", "quota_receipt_seq"},
        "dsh_tool_call": {"counts_toward_allowance", "quota_receipt_seq"},
        "dsh_monthly_usage": {"quota_used_tokens"},
        "dsh_personal_ledger_state": {"quota_receipt_head"},
    }
    with create_engine("sqlite://").begin() as conn:
        for table in expected:
            conn.exec_driver_sql(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO dsh_personal_ledger_state (id) VALUES (1)")
        with Operations.context(MigrationContext.configure(conn)) as operations:
            revision.upgrade()
            assert conn.exec_driver_sql("SELECT quota_receipt_head FROM dsh_personal_ledger_state").scalar_one() == 0
            conn.exec_driver_sql("INSERT INTO dsh_model_call (id, counts_toward_allowance) VALUES (1, 1)")
            revision.upgrade()
            operations.drop_column("dsh_model_call", "quota_receipt_seq")
            revision.upgrade()
            assert conn.exec_driver_sql("SELECT counts_toward_allowance FROM dsh_model_call").scalar_one() == 1
            for table, columns in expected.items():
                assert {c["name"] for c in inspect(conn).get_columns(table)} == {"id", *columns}
