"""Upgrade existing development subjects without changing their legacy authority."""

from importlib import import_module

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


def test_session_reference_upgrade_is_repeatable_and_preserves_existing_subjects():
    migration = import_module("bisheng.core.database.alembic.versions.v3_2_0_dev_credential_session_reference")
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE dev_credential_subject (id INTEGER PRIMARY KEY, slug VARCHAR(64))"))
            connection.execute(text("INSERT INTO dev_credential_subject (id, slug) VALUES (1, 'notes')"))
            with Operations.context(MigrationContext.configure(connection)):
                migration.upgrade()
                migration.upgrade()
                column = next(
                    c
                    for c in inspect(connection).get_columns("dev_credential_subject")
                    if c["name"] == "session_reference"
                )
                assert column["nullable"] is True
                assert connection.execute(text("SELECT slug, session_reference FROM dev_credential_subject")).one() == (
                    "notes",
                    None,
                )
                migration.downgrade()
                migration.downgrade()
                assert connection.execute(text("SELECT slug FROM dev_credential_subject")).scalar_one() == "notes"
    finally:
        engine.dispose()
