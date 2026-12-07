"""Remove historical global group-name uniqueness after verifying tenant uniqueness."""

from alembic import op

from bisheng.core.database.alembic_helpers.online import table_exists
from bisheng.core.database.dialect_helpers import get_indexes_for_column, get_unique_constraints_for_column

revision = "v310_group_name_index"
down_revision = "v310_llm_provider_name_index"
branch_labels = None
depends_on = None

_TABLE = "group"


def _indexes(conn):
    return get_indexes_for_column(conn, _TABLE, "group_name") or get_indexes_for_column(conn, _TABLE, "GROUP_NAME")


def _columns(item):
    return {column.casefold() for column in item.get("column_names", []) if column}


def upgrade() -> None:
    if not table_exists(_TABLE):
        return
    conn = op.get_bind()
    constraints = get_unique_constraints_for_column(conn, _TABLE, "group_name")
    unique_indexes = [index for index in _indexes(conn) if index["unique"]]
    if not any(_columns(item) == {"tenant_id", "group_name"} for item in [*constraints, *unique_indexes]):
        raise RuntimeError("Cannot remove global group-name uniqueness without UNIQUE(tenant_id, group_name)")

    # F003 only removed ix_group_group_name; older installs also used other constraint names.
    for constraint in constraints:
        if _columns(constraint) == {"group_name"}:
            op.drop_constraint(constraint["name"], _TABLE, type_="unique")
    # Refresh after dropping constraints: their backing indexes must not be dropped twice.
    for index in _indexes(conn):
        if index["unique"] and _columns(index) == {"group_name"}:
            op.drop_index(index["name"], table_name=_TABLE)


def downgrade() -> None:
    # The preceding schema already promises tenant-scoped names; global uniqueness would reject valid rows.
    pass
