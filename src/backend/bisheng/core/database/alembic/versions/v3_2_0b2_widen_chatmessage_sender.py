"""Widen ``chatmessage.sender`` to the model's 255 characters.

The model declares no length, so a new database gets VARCHAR(255). Databases
upgraded from old releases can still hold VARCHAR(32). The workbench stores the
model display name in this column. A longer name made the insert fail with
"Data too long", so the whole answer was lost after a page refresh.

The column keeps its character set, collation, nullability, default and comment.

Revision ID: widen_chatmessage_sender
Revises: v320_preview_beta2_join
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

from bisheng.core.database.alembic_helpers.online import column_exists, table_exists

revision = "widen_chatmessage_sender"
down_revision = "v320_preview_beta2_join"
branch_labels = None
depends_on = None

_TABLE = "chatmessage"
_COLUMN = "sender"
_LENGTH = 255


def upgrade() -> None:
    if not table_exists(_TABLE) or not column_exists(_TABLE, _COLUMN):
        return
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    # DM8 can store and return identifiers in uppercase.
    table = next(name for name in inspector.get_table_names() if name.lower() == _TABLE)
    column = next(c for c in inspector.get_columns(table) if c["name"].lower() == _COLUMN)
    current = column["type"]
    length = getattr(current, "length", None)
    if length is None or length >= _LENGTH:
        return
    if conn.dialect.name == "mysql":
        target = mysql.VARCHAR(
            _LENGTH, charset=getattr(current, "charset", None), collation=getattr(current, "collation", None)
        )
    else:
        target = sa.String(_LENGTH)
    op.alter_column(
        _TABLE,
        _COLUMN,
        existing_type=current,
        type_=target,
        existing_nullable=column["nullable"],
        existing_server_default=sa.text(column["default"]) if column.get("default") else None,
        existing_comment=column.get("comment"),
    )


def downgrade() -> None:
    # Narrowing the column would truncate names stored since the upgrade.
    pass
