"""Merge cloud workbench and 3.2.0-alpha1 migration histories.

Revision ID: v320_merge_cloud_workbench
Revises: f008_market_import_review, v310_group_name_index
"""

revision = "v320_merge_cloud_workbench"
down_revision = ("f008_market_import_review", "v310_group_name_index")
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
