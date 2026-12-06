"""API: which Hinglish form to voice

Revision ID: 0011
Revises: 0010
"""
import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("hinglish_form", sa.Text))


def downgrade() -> None:
    op.drop_column("jobs", "hinglish_form")
