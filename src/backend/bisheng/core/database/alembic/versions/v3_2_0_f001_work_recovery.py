"""Bounded, retryable cleanup for immutable Work objects."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import column_exists, index_exists, table_exists

revision = "f001_work_recovery"
down_revision = "v320_merge_alpha2_main"
branch_labels = None
depends_on = None

_VERSION = "dsh_work_version"
_INDEXES = (
    (_VERSION, "ix_wv_retry", ["tenant_id", "state", "delete_after", "created_at"]),
    ("dsh_work_file", "ix_wf_expiry", ["tenant_id", "state", "expires_at"]),
    ("dsh_work_task", "ix_wt_version", ["tenant_id", "version_id", "state"]),
)


def upgrade() -> None:
    if table_exists(_VERSION):
        for name, kind in (("delete_after", sa.BigInteger), ("delete_attempts", sa.Integer)):
            if not column_exists(_VERSION, name):
                op.add_column(_VERSION, sa.Column(name, kind(), nullable=False, server_default="0"))
    for table, index, columns in _INDEXES:
        if table_exists(table) and not index_exists(table, index):
            op.create_index(index, table, columns)


def downgrade() -> None:
    for table, index, _ in reversed(_INDEXES):
        if table_exists(table) and index_exists(table, index):
            op.drop_index(index, table_name=table)
    if table_exists(_VERSION):
        for name in ("delete_attempts", "delete_after"):
            if column_exists(_VERSION, name):
                op.drop_column(_VERSION, name)
