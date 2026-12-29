"""Add enterprise workbench Star and employee artifact counters."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import column_exists, get_check_constraint

revision = "v320b2_f021_workbench_stats"
down_revision = "widen_chatmessage_sender"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("star_count", "download_count"):
        if not column_exists("dsh_market_workbench", name):
            op.add_column(
                "dsh_market_workbench",
                sa.Column(name, sa.Integer(), nullable=False, server_default=sa.text("0")),
            )
    if get_check_constraint("dsh_market_workbench", "ck_dsh_workbench_star_count") is None:
        op.create_check_constraint("ck_dsh_workbench_star_count", "dsh_market_workbench", "star_count >= 0")
    if get_check_constraint("dsh_market_workbench", "ck_dsh_workbench_download_count") is None:
        op.create_check_constraint("ck_dsh_workbench_download_count", "dsh_market_workbench", "download_count >= 0")


def downgrade():
    for name in ("ck_dsh_workbench_download_count", "ck_dsh_workbench_star_count"):
        if get_check_constraint("dsh_market_workbench", name) is not None:
            op.drop_constraint(name, "dsh_market_workbench", type_="check")
    for name in ("download_count", "star_count"):
        if column_exists("dsh_market_workbench", name):
            op.drop_column("dsh_market_workbench", name)
