"""Historical global uniqueness must not prevent equal group names in different tenants."""

from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from bisheng.core.database import dialect_helpers

MIGRATION = "bisheng.core.database.alembic.versions.v3_1_0_group_name_index"


@pytest.mark.parametrize("legacy_name", ["group_name", "ix_group_group_name", "custom_group_name_unique", None])
@pytest.mark.parametrize("tenant_unique_index", [False, True])
def test_upgrade_preserves_groups_and_enforces_only_tenant_name_uniqueness(legacy_name, tenant_unique_index):
    migration = import_module(MIGRATION)
    metadata = sa.MetaData()
    groups = sa.Table(
        "group",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("tenant_id", sa.Integer, nullable=False),
        sa.Column("group_name", sa.String(128), nullable=False),
    )
    if tenant_unique_index:
        sa.Index("uk_tenant_group_name", groups.c.tenant_id, groups.c.group_name, unique=True)
    else:
        groups.append_constraint(sa.UniqueConstraint("tenant_id", "group_name", name="uk_tenant_group_name"))
    sa.Index("ix_group_name_lookup", groups.c.group_name)
    if legacy_name:
        sa.Index(legacy_name, groups.c.group_name, unique=True)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        metadata.create_all(connection)
        insert = groups.insert().values(group_name="11")
        connection.execute(insert.values(id=10, tenant_id=1))
        if legacy_name:
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(insert.values(id=20, tenant_id=60))

        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()
            migration.downgrade()

        connection.execute(insert.values(id=20, tenant_id=60))
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(insert.values(id=30, tenant_id=60))
        assert connection.execute(sa.select(groups).order_by(groups.c.id)).all() == [(10, 1, "11"), (20, 60, "11")]
        indexes = sa.inspect(connection).get_indexes("group")
        assert any(index["name"] == "ix_group_name_lookup" and not index["unique"] for index in indexes)
        assert not any(index["unique"] and index["column_names"] == ["group_name"] for index in indexes)


@pytest.mark.parametrize("uppercase", [False, True])
def test_unique_constraint_backing_indexes_are_reflected_again_before_index_cleanup(monkeypatch, uppercase):
    """MySQL and DM8 may expose a single UNIQUE through both reflection APIs."""
    migration = import_module(MIGRATION)
    name = str.upper if uppercase else str.lower
    constraints = [
        {"name": name("group_name"), "column_names": [name("group_name")]},
        {"name": name("uk_tenant_group_name"), "column_names": [name("tenant_id"), name("group_name")]},
    ]
    backing = {"name": name("sys_backing_index"), "column_names": [name("group_name")], "unique": True}
    independent = {"name": name("other_legacy_index"), "column_names": [name("group_name")], "unique": True}
    tenant = {**constraints[1], "unique": True}
    indexes = Mock(side_effect=[[backing, independent, tenant], [independent, tenant]])
    operations = SimpleNamespace(get_bind=Mock(), drop_constraint=Mock(), drop_index=Mock())
    monkeypatch.setattr(migration, "op", operations)
    monkeypatch.setattr(migration, "table_exists", lambda table: True)
    monkeypatch.setattr(migration, "get_unique_constraints_for_column", lambda *args: constraints)
    monkeypatch.setattr(migration, "_indexes", indexes)

    migration.upgrade()

    operations.drop_constraint.assert_called_once_with(name("group_name"), "group", type_="unique")
    operations.drop_index.assert_called_once_with(name("other_legacy_index"), table_name="group")
    assert indexes.call_count == 2


def test_upgrade_refuses_to_remove_global_protection_if_tenant_unique_is_missing():
    migration = import_module(MIGRATION)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text('CREATE TABLE "group" (id INTEGER, tenant_id INTEGER, group_name VARCHAR(128))'))
        connection.execute(sa.text('CREATE UNIQUE INDEX group_name ON "group" (group_name)'))
        with Operations.context(MigrationContext.configure(connection)):
            with pytest.raises(RuntimeError, match="without UNIQUE"):
                migration.upgrade()
        assert sa.inspect(connection).get_indexes("group")[0]["unique"]


def test_constraint_reflection_matches_uppercase_dm8_columns(monkeypatch):
    inspector = Mock()
    expected = {"name": "SYS_UNIQUE", "column_names": ["GROUP_NAME"]}
    inspector.get_unique_constraints.return_value = [expected, {"name": "OTHER", "column_names": ["ID"]}]
    monkeypatch.setattr(dialect_helpers, "inspect", Mock(return_value=inspector))
    assert dialect_helpers.get_unique_constraints_for_column(Mock(), "group", "group_name") == [expected]
