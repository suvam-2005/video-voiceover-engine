"""Phase 4: voicings, app settings

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "voicings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("voice", sa.Text, nullable=False),
        sa.Column("form", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="running"),
        sa.Column("error", sa.Text),
        sa.Column("segments", postgresql.JSONB),
        sa.Column("wav_path", sa.Text),
        sa.Column("mp3_path", sa.Text),
        sa.Column("duration_s", sa.Float),
        sa.Column("has_red_flags", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("cost_usd", sa.Float),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("form IN ('spoken','spoken_roman')", name="voicings_form_valid"),
        sa.CheckConstraint("status IN ('running','done','failed')", name="voicings_status_valid"),
    )
    op.create_index("ix_voicings_job_id", "voicings", ["job_id"])
    op.create_table(
        "app_settings",
        sa.Column("key", sa.Text, primary_key=True),
        sa.Column("value", sa.Text, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("app_settings")
    op.drop_index("ix_voicings_job_id", table_name="voicings")
    op.drop_table("voicings")
