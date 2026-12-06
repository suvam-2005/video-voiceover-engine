"""API: preview mode (stop at preview_ready until approve)

Revision ID: 0012
Revises: 0011
"""
import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

OLD = "'uploaded','awaiting_inputs','generating','review','ready_to_merge','merging','done','failed','queued','cancelled'"
STATES = OLD + ",'preview_ready'"


def upgrade() -> None:
    op.add_column("jobs", sa.Column("mode", sa.Text))
    op.drop_constraint("jobs_state_valid", "jobs", type_="check")
    op.create_check_constraint("jobs_state_valid", "jobs", f"state IN ({STATES})")


def downgrade() -> None:
    op.execute("UPDATE jobs SET state = 'cancelled' WHERE state = 'preview_ready'")
    op.drop_constraint("jobs_state_valid", "jobs", type_="check")
    op.create_check_constraint("jobs_state_valid", "jobs", f"state IN ({OLD})")
    op.drop_column("jobs", "mode")
