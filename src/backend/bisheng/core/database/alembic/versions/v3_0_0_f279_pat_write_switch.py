"""279.5.2: tenant switch that lets the MCP personal-token slot carry knowledge:write.

Existing rows receive the server default ``0`` (off): the upgrade never changes
what any token can do on its own.
"""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import column_exists

revision = "f279_pat_write_switch"
down_revision = "f076_subject_id_search_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not column_exists("open_api_tenant_setting", "pat_write_enabled"):
        op.add_column(
            "open_api_tenant_setting",
            sa.Column(
                "pat_write_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("0"),
            ),
        )


def downgrade() -> None:
    if column_exists("open_api_tenant_setting", "pat_write_enabled"):
        op.drop_column("open_api_tenant_setting", "pat_write_enabled")
