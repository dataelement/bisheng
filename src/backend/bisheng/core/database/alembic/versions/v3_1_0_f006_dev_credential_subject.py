"""Local-development credential subject (v3.1.0 F006, cloud workbench plan v1.4 §4.5).

- New table ``dev_credential_subject``: an employee's Desktop session + project slug +
  resolved capability declaration, the integer subject behind a ``bs-dev-`` credential.
- ``api_credential.subject_kind`` CHECK widened to admit ``dev_credential`` (the same
  shape as ``v3_0_0_f055_credential_hosted_app_subject``: ``create_all`` never alters an
  existing table, so every upgraded database still carries the three-value form).

No data is moved. Downgrading requires every ``dev_credential`` credential revoked first;
the migration refuses rather than deleting credentials on its own.

Revision ID: f006_dev_credential_subject
Revises: f005_cloud_workbench_publish_columns
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.dialect_helpers import JsonType, table_exists

revision: str = "f006_dev_credential_subject"
down_revision: Union[str, Sequence[str], None] = "f005_cloud_workbench_publish_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "dev_credential_subject"
_CREDENTIAL_TABLE = "api_credential"
_CHECK = "ck_api_credential_subject_kind"
_OLD = "subject_kind IN ('service_account', 'natural_person', 'hosted_app')"
_NEW = "subject_kind IN ('service_account', 'natural_person', 'hosted_app', 'dev_credential')"


def _sqlite() -> bool:
    return op.get_bind().dialect.name == "sqlite"


def upgrade() -> None:
    conn = op.get_bind()
    if not table_exists(conn, _TABLE):
        op.create_table(
            _TABLE,
            sa.Column("id", sa.BigInteger().with_variant(sa.Integer, "sqlite"), primary_key=True, autoincrement=True),
            sa.Column("tenant_id", sa.Integer, nullable=False, comment="Tenant the employee asked in"),
            sa.Column("user_id", sa.BigInteger, nullable=False, comment="The employee (natural person)"),
            sa.Column("dsh_session_id", sa.String(36), nullable=False, comment="Desktop session bound to"),
            sa.Column("slug", sa.String(64), nullable=False, comment="Project slug from bisheng-app.yaml"),
            sa.Column("declaration", JsonType, nullable=False, comment="Resolved capability declaration"),
            sa.Column("create_time", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("update_time", sa.DateTime, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index(
            "idx_dev_credential_subject_key", _TABLE, ["tenant_id", "user_id", "dsh_session_id", "slug"], unique=True
        )
    if _sqlite() or not table_exists(conn, _CREDENTIAL_TABLE):
        return
    with op.batch_alter_table(_CREDENTIAL_TABLE) as batch:
        batch.drop_constraint(_CHECK, type_="check")
        batch.create_check_constraint(_CHECK, _NEW)


def downgrade() -> None:
    conn = op.get_bind()
    if not _sqlite() and table_exists(conn, _CREDENTIAL_TABLE):
        remaining = conn.exec_driver_sql(
            f"SELECT COUNT(*) FROM {_CREDENTIAL_TABLE} WHERE subject_kind = 'dev_credential'"
        ).scalar()
        if remaining:
            raise RuntimeError(
                f"{remaining} local-development credential(s) still exist; revoke them before downgrading "
                "(a migration must not delete credentials on its own)"
            )
        with op.batch_alter_table(_CREDENTIAL_TABLE) as batch:
            batch.drop_constraint(_CHECK, type_="check")
            batch.create_check_constraint(_CHECK, _OLD)
    if table_exists(conn, _TABLE):
        op.drop_index("idx_dev_credential_subject_key", table_name=_TABLE)
        op.drop_table(_TABLE)
