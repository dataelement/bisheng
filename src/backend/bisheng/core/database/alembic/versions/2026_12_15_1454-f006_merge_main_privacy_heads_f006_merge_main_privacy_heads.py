"""f006_merge_main_privacy_heads

Revision ID: f006_merge_main_privacy_heads
Revises: v320_dev_credential_session_ref, v320b1_skill_recommended
Create Date: 2026-12-15 14:54:03.151196

"""

from collections.abc import Sequence
from typing import Union

# revision identifiers, used by Alembic.
revision: str = "f006_merge_main_privacy_heads"
down_revision: Union[str, Sequence[str], None] = ("v320_dev_credential_session_ref", "v320b1_skill_recommended")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    pass


def downgrade() -> None:
    """Downgrade schema."""
    pass
