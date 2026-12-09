"""Cloud workbench publish columns (v3.1.0 F005, cloud workbench plan v1.4 §4.3).

- ``app.kind``: ``app`` (default) or ``workbench`` — the cloud service of a cloud workbench.
- ``app_deployment.source``: which entrance received the package (``desktop`` / ``cli``).
- ``dsh_market_workbench``: ``source`` (``import`` / ``cloud``), ``app_id`` (bound hosted app),
  ``publisher_user_id``, ``disabled``, ``review_state`` (``approved`` / ``pending`` / ``rejected``),
  ``review_instance_id``.
- ``dsh_market_plugin``: ``publisher_user_id``, ``review_state``, ``review_instance_id``.

Every column carries a ``server_default`` so existing rows keep today's behaviour:
existing apps are plain hosted apps, existing deployments came from the CLI,
existing market items are administrator imports that are approved and enabled.
No data is moved here.

Revision ID: f005_cloud_workbench_publish_columns
Revises: f005_linsight_skill_auto_enabled (feat/3.1.0-alpha2 head)
Create Date: 2026-11-26
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.dialect_helpers import column_exists

revision: str = "f005_cloud_workbench_publish_columns"
down_revision: Union[str, Sequence[str], None] = "f005_linsight_skill_auto_enabled"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS: tuple[tuple[str, sa.Column], ...] = (
    (
        "app",
        sa.Column("kind", sa.String(16), nullable=False, server_default=sa.text("'app'"), comment="app | workbench"),
    ),
    (
        "app_deployment",
        sa.Column("source", sa.String(16), nullable=False, server_default=sa.text("'cli'"), comment="desktop | cli"),
    ),
    (
        "dsh_market_workbench",
        sa.Column(
            "source", sa.String(16), nullable=False, server_default=sa.text("'import'"), comment="import | cloud"
        ),
    ),
    (
        "dsh_market_workbench",
        sa.Column("app_id", sa.String(36), nullable=True, comment="Bound hosted app of a cloud workbench"),
    ),
    (
        "dsh_market_workbench",
        sa.Column("publisher_user_id", sa.Integer, nullable=True, comment="Publisher / importer; NULL = administrator"),
    ),
    ("dsh_market_workbench", sa.Column("disabled", sa.Boolean, nullable=False, server_default=sa.false())),
    (
        "dsh_market_workbench",
        sa.Column(
            "review_state",
            sa.String(16),
            nullable=False,
            server_default=sa.text("'approved'"),
            comment="approved | pending | rejected",
        ),
    ),
    ("dsh_market_workbench", sa.Column("review_instance_id", sa.Integer, nullable=True)),
    (
        "dsh_market_plugin",
        sa.Column("publisher_user_id", sa.Integer, nullable=True, comment="Importer; NULL = administrator"),
    ),
    (
        "dsh_market_plugin",
        sa.Column(
            "review_state",
            sa.String(16),
            nullable=False,
            server_default=sa.text("'approved'"),
            comment="approved | pending | rejected",
        ),
    ),
    ("dsh_market_plugin", sa.Column("review_instance_id", sa.Integer, nullable=True)),
)


def upgrade() -> None:
    conn = op.get_bind()
    for table, column in _COLUMNS:
        if not column_exists(conn, table, column.name):
            op.add_column(table, column.copy())


def downgrade() -> None:
    conn = op.get_bind()
    for table, column in reversed(_COLUMNS):
        if column_exists(conn, table, column.name):
            op.drop_column(table, column.name)
