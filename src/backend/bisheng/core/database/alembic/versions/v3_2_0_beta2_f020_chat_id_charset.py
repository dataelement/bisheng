"""Match MySQL chat ID comparison semantics to the owning session's column.

An implicit conversion of the indexed message column disables its lookup index.
Inherit the session column's deployment-specific utf8mb4 collation. Do not change
table defaults, other columns or DM8. Existing wider character sets are never
narrowed, including on an application rollback.
"""

import re

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

from bisheng.core.database.alembic_helpers.online import column_exists

revision = "f020_chat_id_charset"
down_revision = "f017_data_source_selection"
branch_labels = None
depends_on = None


def upgrade():
    conn = op.get_bind()
    if conn.dialect.name != "mysql":
        return
    if not all(column_exists(table, "chat_id") for table in ("chatmessage", "message_session")):
        return
    columns = conn.execute(
        sa.text("""
        SELECT TABLE_NAME, CHARACTER_SET_NAME, COLLATION_NAME
        FROM information_schema.columns WHERE table_schema=DATABASE()
        AND table_name IN ('chatmessage','message_session') AND column_name='chat_id'
    """)
    )
    specs = {table: (charset, collation) for table, charset, collation in columns}
    charset, target = specs["message_session"]
    if charset != "utf8mb4" or specs["chatmessage"] == (charset, target):
        return
    if not re.fullmatch(r"utf8mb4_[a-zA-Z0-9_]+", target):
        raise ValueError("Unexpected session chat_id collation")
    column = next(c for c in sa.inspect(conn).get_columns("chatmessage") if c["name"] == "chat_id")
    if not isinstance(column["type"], sa.VARCHAR):
        raise ValueError("Unexpected chatmessage.chat_id type")
    op.alter_column(
        "chatmessage",
        "chat_id",
        existing_type=column["type"],
        type_=mysql.VARCHAR(column["type"].length, charset=charset, collation=target),
        existing_nullable=column["nullable"],
        existing_server_default=column.get("default"),
        existing_comment=column.get("comment"),
    )


def downgrade():
    # Old application versions accept utf8mb4. Narrowing to utf8mb3 can destroy data.
    pass
