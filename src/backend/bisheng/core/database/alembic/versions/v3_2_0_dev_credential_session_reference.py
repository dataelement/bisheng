"""Persist the issuing authority of a development credential's Desktop session."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import column_exists
from bisheng.core.database.dialect_helpers import JsonType

revision = "v320_dev_credential_session_ref"
down_revision = "v320_merge_cloud_workbench"
branch_labels = None
depends_on = None


def upgrade():
    if not column_exists("dev_credential_subject", "session_reference"):
        op.add_column("dev_credential_subject", sa.Column("session_reference", JsonType(), nullable=True))


def downgrade():
    if column_exists("dev_credential_subject", "session_reference"):
        op.drop_column("dev_credential_subject", "session_reference")
