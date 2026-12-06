"""Phase 3: project file check, supplement facts, ai_calls cost log

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("file_check", postgresql.JSONB))
    op.add_column("projects", sa.Column("supplement_facts", postgresql.JSONB))
    op.create_table(
        "ai_calls",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("jobs.id", ondelete="CASCADE")),
        sa.Column("version", sa.Integer),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("prompt_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer, nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float),
        sa.Column("generation_id", sa.Text),
        sa.Column("ms", sa.Integer, nullable=False, server_default="0"),
        sa.Column("ok", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_ai_calls_job_id", "ai_calls", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_ai_calls_job_id", table_name="ai_calls")
    op.drop_table("ai_calls")
    op.drop_column("projects", "supplement_facts")
    op.drop_column("projects", "file_check")
