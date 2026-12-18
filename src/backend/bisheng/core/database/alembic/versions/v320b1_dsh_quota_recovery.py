"""Separate personal deductions and persist the DSH receipt frontier."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import column_exists

revision = "v320b1_dsh_quota_recovery"
down_revision = "v320b1_tool_type_usage_mode"
branch_labels = None
depends_on = None


def _add_missing_column(table: str, column: sa.Column):
    if not column_exists(table, column.name):
        op.add_column(table, column)


def upgrade():
    for table in ("dsh_model_call", "dsh_tool_call"):
        _add_missing_column(table, sa.Column("counts_toward_allowance", sa.Boolean(), nullable=True))
        _add_missing_column(table, sa.Column("quota_receipt_seq", sa.BigInteger(), nullable=True))
    _add_missing_column("dsh_monthly_usage", sa.Column("quota_used_tokens", sa.BigInteger(), nullable=True))
    _add_missing_column(
        "dsh_personal_ledger_state",
        sa.Column("quota_receipt_head", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
    )


def downgrade():
    op.drop_column("dsh_personal_ledger_state", "quota_receipt_head")
    op.drop_column("dsh_monthly_usage", "quota_used_tokens")
    for table in ("dsh_tool_call", "dsh_model_call"):
        op.drop_column(table, "quota_receipt_seq")
        op.drop_column(table, "counts_toward_allowance")
