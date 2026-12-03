"""Employee import approval (v3.1.0 F008, cloud workbench plan v1.4 §4.6 item 5).

``dsh_market_plugin.review_reason`` / ``dsh_market_workbench.review_reason``: why an
employee's import was rejected, shown to the importer in the management table. The
state itself (``review_state`` / ``review_instance_id``) arrived with F005.

Revision ID: f008_market_import_review
Revises: f006_dev_credential_subject
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.dialect_helpers import column_exists

revision: str = "f008_market_import_review"
down_revision: Union[str, Sequence[str], None] = "f006_dev_credential_subject"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = ("dsh_market_plugin", "dsh_market_workbench")


def upgrade() -> None:
    conn = op.get_bind()
    for table in _TABLES:
        if not column_exists(conn, table, "review_reason"):
            op.add_column(table, sa.Column("review_reason", sa.String(512), nullable=True, comment="Rejection reason"))


def downgrade() -> None:
    conn = op.get_bind()
    for table in reversed(_TABLES):
        if column_exists(conn, table, "review_reason"):
            op.drop_column(table, "review_reason")
