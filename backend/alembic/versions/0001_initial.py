"""Initial schema: projects, jobs, script_versions, job_events, voice_rates

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("knowledge_md", sa.Text),
        _ts("created_at"),
    )

    op.create_table(
        "jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="SET NULL")),
        sa.Column("video_path", sa.Text, nullable=False),
        sa.Column("original_filename", sa.Text),
        sa.Column("size_bytes", sa.BigInteger),
        sa.Column("duration_s", sa.Float),
        sa.Column("width", sa.Integer),
        sa.Column("height", sa.Integer),
        sa.Column("has_audio", sa.Boolean),
        sa.Column("icp", sa.Text),
        sa.Column("language", sa.Text),
        sa.Column("answers", postgresql.JSONB),
        sa.Column("scenes", postgresql.JSONB),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("error", sa.Text),
        _ts("created_at"),
        _ts("updated_at"),
        sa.CheckConstraint(
            "state IN ('uploaded','awaiting_inputs','generating','review','merging','done','failed')",
            name="jobs_state_valid",
        ),
    )

    op.create_table(
        "script_versions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("instruction", sa.Text),
        sa.Column("script", postgresql.JSONB),
        sa.Column("wav_path", sa.Text),
        sa.Column("mp3_path", sa.Text),
        _ts("created_at"),
        sa.UniqueConstraint("job_id", "version", name="script_versions_job_version"),
    )
    op.create_index("ix_script_versions_job_id", "script_versions", ["job_id"])

    op.create_table(
        "job_events",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("detail", sa.Text),
        sa.Column("percent", sa.Integer),
        _ts("created_at"),
        sa.CheckConstraint("status IN ('started','done','failed')", name="job_events_status_valid"),
    )
    op.create_index("ix_job_events_job_id", "job_events", ["job_id"])

    op.create_table(
        "voice_rates",
        sa.Column("language", sa.Text, primary_key=True),
        sa.Column("voice", sa.Text, primary_key=True),
        sa.Column("avg_words_per_s", sa.Float, nullable=False),
        sa.Column("samples", sa.Integer, nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_table("voice_rates")
    op.drop_index("ix_job_events_job_id", table_name="job_events")
    op.drop_table("job_events")
    op.drop_index("ix_script_versions_job_id", table_name="script_versions")
    op.drop_table("script_versions")
    op.drop_table("jobs")
    op.drop_table("projects")
