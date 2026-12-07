from importlib import import_module

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


@pytest.mark.parametrize("legacy_unique", [True, False])
def test_provider_names_are_unique_only_within_a_tenant(legacy_unique):
    migration = import_module("bisheng.core.database.alembic.versions.v3_1_0_llm_provider_name_index")
    metadata = sa.MetaData()
    providers = sa.Table(
        "llm_server",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("tenant_id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.UniqueConstraint("tenant_id", "name", name="uk_llm_server_tenant_name"),
    )
    sa.Index("ix_llm_server_name", providers.c.name, unique=legacy_unique)
    engine = sa.create_engine("sqlite://")
    provider_name = "阿里云百炼 1"
    with engine.begin() as connection:
        metadata.create_all(connection)
        insert = providers.insert().values(name=provider_name)
        connection.execute(insert.values(tenant_id=25))
        if legacy_unique:
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(insert.values(tenant_id=1))

        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            migration.upgrade()

        connection.execute(insert.values(tenant_id=1))
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(insert.values(tenant_id=1))

        indexes = {index["name"]: index for index in sa.inspect(connection).get_indexes("llm_server")}
        assert not indexes["ix_llm_server_name"]["unique"]
        assert connection.execute(sa.select(providers.c.tenant_id).order_by(providers.c.tenant_id)).scalars().all() == [
            1,
            25,
        ]
