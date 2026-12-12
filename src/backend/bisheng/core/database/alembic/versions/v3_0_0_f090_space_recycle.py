"""Add durable lifecycle and per-file index state for knowledge space recycle."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import table_exists
from bisheng.core.database.dialect_helpers import JsonType

revision = "f090_space_recycle"
down_revision = "f279_pat_write_switch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not table_exists("knowledge_space_recycle_entry"):
        op.create_table(
            "knowledge_space_recycle_entry",
            sa.Column("id", sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.Integer, nullable=False),
            sa.Column("space_id", sa.Integer, nullable=False),
            sa.Column("resource_id", sa.Integer, nullable=False),
            sa.Column("file_type", sa.Integer, nullable=False),
            sa.Column("file_name", sa.String(512), nullable=False),
            sa.Column("file_size", sa.BigInteger, nullable=False),
            sa.Column("original_parent_id", sa.Integer),
            sa.Column("original_path", sa.Text),
            sa.Column("deleter_id", sa.Integer, nullable=False),
            sa.Column("deleter_name", sa.String(255), nullable=False),
            sa.Column("operation_key", sa.String(96), nullable=False),
            sa.Column("state", sa.String(24), nullable=False),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("trashed_at", sa.DateTime),
            sa.Column("expire_at", sa.DateTime),
            sa.Column("operation_at", sa.DateTime),
            sa.Column("operation_source", sa.String(12), nullable=False),
            sa.Column("requested_by", sa.Integer),
            sa.Column("requested_by_name", sa.String(255)),
            sa.Column("audit_identity", JsonType),
            sa.Column("restore_request_id", sa.Integer),
            sa.Column("next_attempt_at", sa.DateTime),
            sa.Column("error_message", sa.String(512)),
            sa.UniqueConstraint("tenant_id", "operation_key", name="uq_ks_recycle_operation"),
        )
        op.create_index("idx_ks_recycle_space", "knowledge_space_recycle_entry",
                        ["tenant_id", "space_id", "trashed_at", "id"])
        op.create_index("idx_ks_recycle_expire", "knowledge_space_recycle_entry",
                        ["tenant_id", "state", "expire_at", "id"])
    if not table_exists("knowledge_space_recycle_member"):
        op.create_table(
            "knowledge_space_recycle_member",
            sa.Column("tenant_id", sa.Integer, primary_key=True, autoincrement=False),
            sa.Column("resource_id", sa.Integer, primary_key=True, autoincrement=False),
            sa.Column("space_id", sa.Integer, nullable=False),
            sa.Column("entry_id", sa.BigInteger, nullable=False),
            sa.Column("file_type", sa.Integer, nullable=False),
        )
        op.create_index("idx_ks_recycle_member_entry", "knowledge_space_recycle_member", ["tenant_id", "entry_id"])
        op.create_index("idx_ks_recycle_member_space", "knowledge_space_recycle_member",
                        ["tenant_id", "space_id", "resource_id"])
    if not table_exists("knowledge_space_recycle_index_state"):
        op.create_table(
            "knowledge_space_recycle_index_state",
            sa.Column("tenant_id", sa.Integer, primary_key=True, autoincrement=False),
            sa.Column("resource_id", sa.Integer, primary_key=True, autoincrement=False),
            sa.Column("space_id", sa.Integer, nullable=False),
            sa.Column("version", sa.BigInteger, nullable=False),
            sa.Column("applied_version", sa.BigInteger, nullable=False),
            sa.Column("desired_hidden", sa.Boolean, nullable=False),
            sa.Column("inflight_version", sa.BigInteger),
            sa.Column("inflight_since", sa.DateTime),
            sa.Column("inflight_hidden", sa.Boolean),
            sa.Column("inflight_count", sa.Integer),
        )
        op.create_index("idx_ks_recycle_index_space", "knowledge_space_recycle_index_state",
                        ["tenant_id", "space_id", "resource_id"])


def downgrade() -> None:
    for table in ("knowledge_space_recycle_index_state", "knowledge_space_recycle_member",
                  "knowledge_space_recycle_entry"):
        if table_exists(table):
            op.drop_table(table)
