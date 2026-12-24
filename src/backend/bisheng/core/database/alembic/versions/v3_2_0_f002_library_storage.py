"""Deduplicate chat bytes by the private object's opaque identity."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import column_exists, index_exists, table_exists

revision = "f002_library_storage"
down_revision = "f001_work_recovery"
branch_labels = None
depends_on = None

_TABLE = "library_chat_item"


def upgrade() -> None:
    if table_exists(_TABLE):
        if not column_exists(_TABLE, "storage_key"):
            op.add_column(_TABLE, sa.Column("storage_key", sa.String(64), nullable=True))
        if not index_exists(_TABLE, "ix_lib_usage"):
            op.create_index("ix_lib_usage", _TABLE, ["tenant_id", "user_id", "storage_key"])


def downgrade() -> None:
    if table_exists(_TABLE):
        if index_exists(_TABLE, "ix_lib_usage"):
            op.drop_index("ix_lib_usage", table_name=_TABLE)
        if column_exists(_TABLE, "storage_key"):
            op.drop_column(_TABLE, "storage_key")
