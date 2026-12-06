"""Change 1: API jobs, uploads, idempotency keys, webhook deliveries

Revision ID: 0008
Revises: 0007
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

STATES = "'uploaded','awaiting_inputs','generating','review','ready_to_merge','merging','done','failed','queued','cancelled'"
OLD = "'uploaded','awaiting_inputs','generating','review','ready_to_merge','merging','done','failed'"
JOB_COLUMNS = [
    sa.Column("source", sa.Text, nullable=False, server_default="console"),
    sa.Column("api_client", sa.Text),
    sa.Column("client_reference", sa.Text),
    sa.Column("request", postgresql.JSONB),
    sa.Column("callback_url", sa.Text),
    sa.Column("voice_override", sa.Text),
    sa.Column("keep_original_audio", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Column("instruction", sa.Text),
    sa.Column("cancel_requested", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("queue_position", sa.Integer),
    sa.Column("queued_at", sa.DateTime(timezone=True)),
    sa.Column("finished_at", sa.DateTime(timezone=True)),
    sa.Column("error_code", sa.Text),
    sa.Column("warnings", postgresql.JSONB),
]


def upgrade() -> None:
    op.drop_constraint("jobs_state_valid", "jobs", type_="check")
    op.create_check_constraint("jobs_state_valid", "jobs", f"state IN ({STATES})")
    for col in JOB_COLUMNS:
        op.add_column("jobs", col)
    op.create_index("ix_jobs_source_state", "jobs", ["source", "state"])
    op.add_column("projects", sa.Column("hidden", sa.Boolean, nullable=False, server_default=sa.false()))
    op.create_table(
        "uploads",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("api_client", sa.Text, nullable=False),
        sa.Column("path", sa.Text, nullable=False),
        sa.Column("original_filename", sa.Text),
        sa.Column("size_bytes", sa.BigInteger, nullable=False),
        sa.Column("used_by_job", postgresql.UUID(as_uuid=True)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "idempotency_keys",
        sa.Column("api_client", sa.Text, primary_key=True),
        sa.Column("key", sa.Text, primary_key=True),
        sa.Column("request_hash", sa.Text, nullable=False),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("job_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.Text, nullable=False),
        sa.Column("version", sa.Integer),
        sa.Column("attempt", sa.Integer, nullable=False),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("status_code", sa.Integer),
        sa.Column("ok", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("error", sa.Text),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_webhook_deliveries_job_id", "webhook_deliveries", ["job_id"])


def downgrade() -> None:
    op.drop_index("ix_webhook_deliveries_job_id", table_name="webhook_deliveries")
    op.drop_table("webhook_deliveries")
    op.drop_table("idempotency_keys")
    op.drop_table("uploads")
    op.drop_column("projects", "hidden")
    op.drop_index("ix_jobs_source_state", table_name="jobs")
    for col in reversed(JOB_COLUMNS):
        op.drop_column("jobs", col.name)
    op.execute("UPDATE jobs SET state = 'failed' WHERE state IN ('queued','cancelled')")
    op.drop_constraint("jobs_state_valid", "jobs", type_="check")
    op.create_check_constraint("jobs_state_valid", "jobs", f"state IN ({OLD})")
