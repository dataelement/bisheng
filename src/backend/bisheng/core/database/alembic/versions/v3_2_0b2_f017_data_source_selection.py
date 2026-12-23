"""Add assistant.data_source_config and linsight_session_version.data_source_id (F017).

Both are nullable: an assistant or a run saved before this column has no data
source selected. The five data_source tables are new and come from create_all.

Revision ID: f017_data_source_selection
Revises: v320b2_f016_external_app
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.dialect_helpers import JsonType, column_exists

revision: str = "f017_data_source_selection"
down_revision: Union[str, Sequence[str], None] = "v320b2_f016_external_app"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _columns():
    return (
        ("assistant", sa.Column("data_source_config", JsonType, nullable=True, comment="F017: selected data source")),
        ("linsight_session_version", sa.Column("data_source_id", sa.String(32), nullable=True)),
    )


def upgrade() -> None:
    conn = op.get_bind()
    for table, column in _columns():
        if not column_exists(conn, table, column.name):
            op.add_column(table, column)


def downgrade() -> None:
    # Only the selection is lost; older code never reads these columns.
    conn = op.get_bind()
    for table, column in _columns():
        if column_exists(conn, table, column.name):
            op.drop_column(table, column.name)
