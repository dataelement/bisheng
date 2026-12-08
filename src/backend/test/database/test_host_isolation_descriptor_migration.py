"""Upgrade an existing host report without rewriting its status or evidence."""

from importlib import import_module

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from bisheng.app_runtime.domain.models.runtime_host_isolation import RuntimeHostIsolationReport


def test_upgrade_preserves_legacy_report_and_persists_current_addresses():
    migration = import_module("bisheng.core.database.alembic.versions.v3_1_0_host_isolation_descriptor")
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(
                sa.text("CREATE TABLE runtime_host_isolation_report (id VARCHAR(64) PRIMARY KEY, status VARCHAR(16))")
            )
            connection.execute(sa.text("INSERT INTO runtime_host_isolation_report VALUES ('legacy', 'valid')"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                migration.upgrade()
                columns = sa.inspect(connection).get_columns("runtime_host_isolation_report")
                assert [c["name"] for c in columns].count("descriptor") == 1
                assert next(c for c in columns if c["name"] == "descriptor")["nullable"] is True
                assert connection.execute(
                    sa.text("SELECT id, status, descriptor FROM runtime_host_isolation_report")
                ).one() == ("legacy", "valid", None)

                table = RuntimeHostIsolationReport.__table__
                current = {"networks": [{"proxy_ip": "172.30.0.8", "ingress": [{"ip": "172.30.0.7"}]}]}
                connection.execute(table.update().where(table.c.id == "legacy").values(descriptor=current))
                assert connection.execute(sa.select(table.c.descriptor)).scalar_one() == current

                migration.downgrade()
                migration.downgrade()
                assert connection.execute(sa.text("SELECT * FROM runtime_host_isolation_report")).one() == (
                    "legacy",
                    "valid",
                )
    finally:
        engine.dispose()


def test_upgrade_accepts_current_model_schema_created_on_fresh_install():
    migration = import_module("bisheng.core.database.alembic.versions.v3_1_0_host_isolation_descriptor")
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            RuntimeHostIsolationReport.__table__.create(connection)
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                migration.upgrade()
            assert [c["name"] for c in sa.inspect(connection).get_columns("runtime_host_isolation_report")].count(
                "descriptor"
            ) == 1
    finally:
        engine.dispose()
