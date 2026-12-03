"""F005: a child tenant's own copy of a Root-shared model's price."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import table_exists
from bisheng.core.database.dialect_helpers import UPDATE_TIME_SERVER_DEFAULT, JsonType, update_time_server_default

revision = "v310_f005_model_tenant_pricing"
down_revision = "v310_host_isolation_descriptor"
branch_labels = None
depends_on = None


def upgrade():
    if table_exists("llm_model_tenant_pricing"):
        return
    conn = op.get_bind()
    update_default = UPDATE_TIME_SERVER_DEFAULT if conn.dialect.name == "sqlite" else update_time_server_default(conn)
    op.create_table(
        "llm_model_tenant_pricing",
        sa.Column("id", sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True, autoincrement=True),
        sa.Column("tenant_id", sa.BigInteger(), nullable=False),
        sa.Column("model_id", sa.BigInteger(), nullable=False),
        sa.Column("pricing", JsonType(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=False),
        sa.Column("create_time", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("update_time", sa.DateTime(), nullable=False, server_default=update_default),
        sa.UniqueConstraint("tenant_id", "model_id", name="uq_llm_model_tenant_pricing"),
    )
    op.create_index("ix_llm_model_tenant_pricing_tenant_id", "llm_model_tenant_pricing", ["tenant_id"])


def downgrade():
    if table_exists("llm_model_tenant_pricing"):
        op.drop_table("llm_model_tenant_pricing")
