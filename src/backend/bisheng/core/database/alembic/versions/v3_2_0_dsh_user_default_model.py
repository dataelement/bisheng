"""Employee default model for new conversations (one row per tenant and user)."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import table_exists
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, update_time_server_default

revision = "v320_dsh_user_default_model"
down_revision = "v320_dev_credential_session_ref"
branch_labels = None
depends_on = None


def upgrade():
    if table_exists("dsh_user_default_model"):
        return
    conn = op.get_bind()
    update_default = UPDATE_TIME_SERVER_DEFAULT if conn.dialect.name == "sqlite" else update_time_server_default(conn)
    op.create_table(
        "dsh_user_default_model",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("mode", sa.String(16), nullable=True),
        sa.Column("model_id", sa.BigInteger(), nullable=True),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("update_time", sa.DateTime(), nullable=False, server_default=update_default),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_dsh_user_default_model"),
    )
    op.create_index("ix_dsh_user_default_model_tenant_id", "dsh_user_default_model", ["tenant_id"])


def downgrade():
    if table_exists("dsh_user_default_model"):
        op.drop_table("dsh_user_default_model")
