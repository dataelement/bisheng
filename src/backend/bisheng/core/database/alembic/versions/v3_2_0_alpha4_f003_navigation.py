"""One draft and published layout per tenant."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import table_exists
from bisheng.core.database.dialect_helpers import JsonType

revision = "v320a4_f003_navigation"
down_revision = "v320b2_f016_external_app"
branch_labels = None
depends_on = None

_TABLE = "tenant_navigation"


def upgrade():
    if table_exists(_TABLE):
        return
    op.create_table(
        _TABLE,
        sa.Column("tenant_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("published_revision", sa.Integer(), nullable=False),
        sa.Column("draft", JsonType()),
        sa.Column("published", JsonType()),
        sa.Column("update_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )


def downgrade():
    if table_exists(_TABLE):
        op.drop_table(_TABLE)
