"""External website drafts and published targets."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.dialect_helpers import table_exists

revision = "v320b2_f016_external_app"
down_revision = "v320_merge_alpha2_main"
branch_labels = None
depends_on = None


def upgrade():
    # create_all runs before Alembic and has normally created the table and its index already.
    if table_exists(op.get_bind(), "external_app_link"):
        return
    op.create_table(
        "external_app_link",
        sa.Column("app_id", sa.String(64), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("draft_url", sa.Text(), nullable=False),
        sa.Column("published_url", sa.Text()),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("pending_release_id", sa.String(36)),
        sa.Column("approval_instance_id", sa.Integer()),
    )
    op.create_index("ix_external_app_link_tenant_id", "external_app_link", ["tenant_id"])


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM app WHERE kind = 'external'")).first():
        raise RuntimeError("Back up and migrate external applications before downgrading")
    op.drop_table("external_app_link")
