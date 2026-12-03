"""异常文件自动删除: 豁免列与上线前异常记录快照."""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.dialect_helpers import column_exists, table_exists

revision = "f125_abnormal_auto_delete"
down_revision = "f124_filelib_sync_run_log_error_text"
branch_labels = None
depends_on = None

_TABLE = "knowledgefile"
_COLUMN = "abnormal_auto_delete_exempt"


def upgrade() -> None:
    connection = op.get_bind()
    if not table_exists(connection, _TABLE):
        return
    if not column_exists(connection, _TABLE, _COLUMN):
        op.add_column(
            _TABLE,
            sa.Column(_COLUMN, sa.Boolean(), nullable=False, server_default=sa.text("0")),
        )
    # Freeze the abnormal population as of this migration. Historical rows stay
    # exempt forever; only terminal transitions after go-live can be auto-deleted.
    # update_time has ON UPDATE CURRENT_TIMESTAMP; explicitly assigning the
    # current value keeps the historical failure time intact on fresh upgrades.
    op.execute(
        sa.text(
            "UPDATE knowledgefile "
            "SET abnormal_auto_delete_exempt = 1, update_time = update_time "
            "WHERE status IN (3, 6, 7)"
        )
    )


def downgrade() -> None:
    connection = op.get_bind()
    if table_exists(connection, _TABLE) and column_exists(connection, _TABLE, _COLUMN):
        op.drop_column(_TABLE, _COLUMN)
