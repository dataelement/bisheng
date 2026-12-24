"""merge alpha2 and main

Revision ID: v320_merge_alpha2_main
Revises: v320b1_dsh_quota_recovery, v320_dsh_user_default_model
Create Date: 2026-12-21 11:42:40.552179

"""

from collections.abc import Sequence
from typing import Union

# revision identifiers, used by Alembic.
revision: str = "v320_merge_alpha2_main"
down_revision: Union[str, Sequence[str], None] = ("v320b1_dsh_quota_recovery", "v320_dsh_user_default_model")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
