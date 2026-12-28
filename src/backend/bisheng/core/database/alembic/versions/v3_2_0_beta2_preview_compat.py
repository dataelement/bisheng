"""Retain the migration identity used by the previously deployed preview line.

Some preview databases recorded ``v320_preview_beta2_join`` as their current
Alembic revision. Keeping that revision in the beta2 graph lets those
databases start and advance normally without editing ``alembic_version`` by
hand. Fresh databases simply pass through this no-op compatibility node.
"""

revision = "v320_preview_beta2_join"
down_revision = "f020_chat_id_charset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
