"""F006: usage mode columns on tool groups."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.dialect_helpers import column_exists

revision: str = "v320b1_tool_type_usage_mode"
down_revision: Union[str, Sequence[str], None] = "f006_merge_main_privacy_heads"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "t_gpts_tools_type"
_COLUMNS = {
    "default_checked": "Usage mode: on by default",
    "auto_enabled": "Usage mode: always on",
}


def upgrade() -> None:
    conn = op.get_bind()
    for column, comment in _COLUMNS.items():
        if not column_exists(conn, _TABLE, column):
            op.add_column(
                _TABLE,
                sa.Column(column, sa.Integer, nullable=False, server_default=sa.text("0"), comment=comment),
            )


def downgrade() -> None:
    conn = op.get_bind()
    for column in _COLUMNS:
        if column_exists(conn, _TABLE, column):
            op.drop_column(_TABLE, column)
