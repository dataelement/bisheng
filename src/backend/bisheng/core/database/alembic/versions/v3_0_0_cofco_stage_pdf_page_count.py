"""Store the PDF page count with the upload stage through approval.

Revision ID: cofco_stage_pdf_page_count
Revises: f090_space_recycle
"""

import sqlalchemy as sa
from alembic import op

from bisheng.core.database.alembic_helpers.online import column_exists

revision = "cofco_stage_pdf_page_count"
down_revision = "f090_space_recycle"
branch_labels = None
depends_on = None

_TABLE = "knowledge_space_upload_stage"
_COLUMN = "pdf_page_count"


def upgrade() -> None:
    # Fresh environments already have this column from SQLModel create_all.
    if not column_exists(_TABLE, _COLUMN):
        op.add_column(_TABLE, sa.Column(_COLUMN, sa.Integer(), nullable=True))


def downgrade() -> None:
    if column_exists(_TABLE, _COLUMN):
        op.drop_column(_TABLE, _COLUMN)
