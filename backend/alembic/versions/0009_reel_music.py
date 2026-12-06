"""Change 2: reel style and background music

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("style", sa.Text, nullable=False, server_default="synced"))
    op.add_column("jobs", sa.Column("music_request", postgresql.JSONB))
    op.add_column("voicings", sa.Column("style", sa.Text, nullable=False, server_default="synced"))
    op.add_column("voicings", sa.Column("music", postgresql.JSONB))


def downgrade() -> None:
    op.drop_column("voicings", "music")
    op.drop_column("voicings", "style")
    op.drop_column("jobs", "music_request")
    op.drop_column("jobs", "style")
