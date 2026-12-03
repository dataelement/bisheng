"""异常文件自动删除: 原子认领列, 防止并发重复回收."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.dialect_helpers import column_exists, table_exists

revision = "f126_abnormal_auto_delete_claim"
down_revision = "f125_abnormal_auto_delete"
branch_labels = None
depends_on = None

_TABLE = "knowledgefile"
_COLUMN = "abnormal_auto_delete_claimed_at"


def upgrade() -> None:
    connection = op.get_bind()
    if table_exists(connection, _TABLE) and not column_exists(connection, _TABLE, _COLUMN):
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.DateTime(), nullable=True))


def downgrade() -> None:
    connection = op.get_bind()
    if table_exists(connection, _TABLE) and column_exists(connection, _TABLE, _COLUMN):
        op.drop_column(_TABLE, _COLUMN)
