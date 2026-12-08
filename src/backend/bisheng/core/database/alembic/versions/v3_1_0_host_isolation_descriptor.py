"""Keep the host-verified current isolation addresses across backend processes."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import column_exists, table_exists
from bisheng.core.database.dialect_helpers import JsonType

revision = "v310_host_isolation_descriptor"
down_revision = "v310_f025_merge_catalog_release"
branch_labels = None
depends_on = None


def upgrade():
    if table_exists("runtime_host_isolation_report") and not column_exists(
        "runtime_host_isolation_report", "descriptor"
    ):
        op.add_column("runtime_host_isolation_report", sa.Column("descriptor", JsonType(), nullable=True))


def downgrade():
    if table_exists("runtime_host_isolation_report") and column_exists("runtime_host_isolation_report", "descriptor"):
        op.drop_column("runtime_host_isolation_report", "descriptor")
