"""Phase 6: merged outputs, files-removed marker

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "outputs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("voicing_id", sa.Integer, sa.ForeignKey("voicings.id", ondelete="SET NULL")),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("voice", sa.Text, nullable=False),
        sa.Column("form", sa.Text, nullable=False),
        sa.Column("keep_original_audio", sa.Boolean, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="running"),
        sa.Column("video_mode", sa.Text),  # copy | reencode
        sa.Column("note", sa.Text),  # what the merge did, in plain words
        sa.Column("file_base", sa.Text, nullable=False),
        sa.Column("path", sa.Text),
        sa.Column("duration_s", sa.Float),
        sa.Column("size_bytes", sa.BigInteger),
        sa.Column("error", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('running','done','failed')", name="outputs_status_valid"),
    )
    op.create_index("ix_outputs_job_id", "outputs", ["job_id"])
    op.add_column("jobs", sa.Column("files_removed_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("jobs", "files_removed_at")
    op.drop_index("ix_outputs_job_id", table_name="outputs")
    op.drop_table("outputs")
