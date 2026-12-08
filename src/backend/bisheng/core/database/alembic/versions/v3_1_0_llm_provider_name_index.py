"""Align the legacy LLM provider name index with tenant-scoped uniqueness."""

from alembic import op

from bisheng.core.database.alembic_helpers.online import index_exists, unique_constraint_exists
from bisheng.core.database.dialect_helpers import get_indexes_for_column

revision = "v310_llm_provider_name_index"
down_revision = "v310_f005_model_tenant_pricing"
branch_labels = None
depends_on = None

_TABLE = "llm_server"
_NAME_INDEX = "ix_llm_server_name"
_TENANT_UNIQUE = "uk_llm_server_tenant_name"


def upgrade() -> None:
    conn = op.get_bind()
    indexes = get_indexes_for_column(conn, _TABLE, "name") or get_indexes_for_column(conn, _TABLE, "NAME")
    legacy = next(
        (
            index
            for index in indexes
            if index["name"].casefold() == _NAME_INDEX and index["unique"] and len(index["column_names"]) == 1
        ),
        None,
    )
    if legacy:
        # F020 retired UNIQUE(name) under the name "name", but older ORM-created databases used this name.
        tenant_unique = any(
            index["unique"] and [column.casefold() for column in index["column_names"]] == ["tenant_id", "name"]
            for index in indexes
        )
        if not tenant_unique and not unique_constraint_exists(_TABLE, _TENANT_UNIQUE):
            raise RuntimeError("Cannot remove the legacy provider name index without UNIQUE(tenant_id, name)")
        op.drop_index(legacy["name"], table_name=_TABLE)

    if not index_exists(_TABLE, _NAME_INDEX):
        op.create_index(_NAME_INDEX, _TABLE, ["name"], unique=False)


def downgrade() -> None:
    # The previous revision already expects tenant-scoped names, which can now repeat across tenants.
    pass
