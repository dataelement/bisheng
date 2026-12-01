"""F027: knowledge_upload_approval — staging ledger for viewer upload approval.

The table only carries approval-time intermediate state: staged object keys
under ``approval-staging/`` and per-file execution progress. No ``knowledgefile``
row depends on it, so dropping it loses no business data — a pending batch
simply stops being replayable.

Fresh installs get the table from the SQLModel bootstrap
(``create_missing_model_tables``); this revision covers upgrades where the
table is absent and is idempotent when it already exists.
"""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import index_exists, table_exists
from bisheng.core.database.dialect_helpers import JsonType, LargeText

revision = "v310b1_f027_upload_approval"
down_revision = "f026_instance_upload_secret"
branch_labels = None
depends_on = None

TABLE = "knowledge_upload_approval"

INDEXES = (
    ("ix_kup_space_status", ["tenant_id", "space_id", "status"]),
    ("ix_kup_status_time", ["tenant_id", "status", "create_time"]),
    ("ix_kup_applicant_status", ["tenant_id", "applicant_user_id", "status"]),
)


def upgrade() -> None:
    if not table_exists(TABLE):
        op.create_table(
            TABLE,
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.Integer(), nullable=False),
            sa.Column("space_id", sa.Integer(), nullable=False),
            sa.Column("parent_id", sa.Integer(), nullable=True, comment="target folder; NULL means the space root"),
            sa.Column("applicant_user_id", sa.Integer(), nullable=False),
            sa.Column("applicant_user_name", sa.String(128), nullable=False),
            sa.Column(
                "batch_key",
                sa.String(64),
                nullable=False,
                comment="client-generated; a retry of the same selection reuses it",
            ),
            sa.Column("instance_id", sa.BigInteger(), nullable=True, comment="approval_instance.id, set on submit"),
            sa.Column(
                "status",
                sa.String(24),
                nullable=False,
                server_default=sa.text("'draft'"),
                comment="draft/pending/exception/executing/executed/failed/rejected/withdrawn/cancelled/discarded",
            ),
            sa.Column("file_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("total_bytes", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
            sa.Column(
                "file_manifest",
                JsonType(),
                nullable=False,
                comment="[{index,name,size,sha256,relative_path,staged_object,state,file_id}]",
            ),
            sa.Column("error_summary", LargeText(), nullable=True),
            # No server default: the model fills both from ``default_factory``,
            # and the bootstrap path (``create_missing_model_tables``) produces
            # exactly this shape. Diverging here would mean two install paths
            # end up with two different tables.
            sa.Column("create_time", sa.DateTime(), nullable=False),
            sa.Column("update_time", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("tenant_id", "applicant_user_id", "batch_key", name="uk_kup_batch_key"),
            sa.UniqueConstraint("instance_id", name="uk_kup_instance"),
            mysql_charset="utf8mb4",
            mysql_collate="utf8mb4_unicode_ci",
        )

    for name, columns in INDEXES:
        if not index_exists(TABLE, name):
            op.create_index(name, TABLE, columns)


def downgrade() -> None:
    if not table_exists(TABLE):
        return
    for name, _ in INDEXES:
        if index_exists(TABLE, name):
            op.drop_index(name, table_name=TABLE)
    op.drop_table(TABLE)
