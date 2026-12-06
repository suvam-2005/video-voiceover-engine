"""Add projects.facts (raw question-form answers)

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("facts", postgresql.JSONB))


def downgrade() -> None:
    op.drop_column("projects", "facts")
