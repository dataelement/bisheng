"""Add linsight_session_version.knowledge_space_tag_filters (F002).

Deep research now honours the tag the user pinned on a knowledge space, so the
submitted ``{space_id: tag_id}`` selection is kept on the session version for
the worker (first run, continue and resume all read it). Nullable: versions
created before this column carry no pinned tag.

Revision ID: f002_session_version_tag_filters
Revises: v320b1_f001_onboarding_selfcheck
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.dialect_helpers import JsonType, column_exists

revision: str = "f002_session_version_tag_filters"
down_revision: Union[str, Sequence[str], None] = "v320b1_f001_onboarding_selfcheck"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "linsight_session_version"
_COLUMN = "knowledge_space_tag_filters"


def upgrade() -> None:
    conn = op.get_bind()
    if not column_exists(conn, _TABLE, _COLUMN):
        op.add_column(
            _TABLE,
            sa.Column(_COLUMN, JsonType, nullable=True, comment="Pinned tag per knowledge space {space_id: tag_id}"),
        )


def downgrade() -> None:
    # Only the pinned tags are lost; older code never reads this column.
    conn = op.get_bind()
    if column_exists(conn, _TABLE, _COLUMN):
        op.drop_column(_TABLE, _COLUMN)
