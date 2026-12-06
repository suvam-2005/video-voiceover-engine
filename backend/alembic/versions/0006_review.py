"""Phase 5: ready_to_merge state, chosen voicing, line-regenerate links

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

STATES = "'uploaded','awaiting_inputs','generating','review','ready_to_merge','merging','done','failed'"
OLD_STATES = "'uploaded','awaiting_inputs','generating','review','merging','done','failed'"


def upgrade() -> None:
    op.drop_constraint("jobs_state_valid", "jobs", type_="check")
    op.create_check_constraint("jobs_state_valid", "jobs", f"state IN ({STATES})")
    op.add_column("jobs", sa.Column("chosen_voicing_id", sa.Integer, sa.ForeignKey("voicings.id", ondelete="SET NULL")))
    op.add_column("jobs", sa.Column("red_flags_acknowledged", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("voicings", sa.Column("based_on_id", sa.Integer, sa.ForeignKey("voicings.id", ondelete="SET NULL")))
    op.add_column("voicings", sa.Column("note", sa.Text))


def downgrade() -> None:
    op.drop_column("voicings", "note")
    op.drop_column("voicings", "based_on_id")
    op.drop_column("jobs", "red_flags_acknowledged")
    op.drop_column("jobs", "chosen_voicing_id")
    op.execute("UPDATE jobs SET state = 'review' WHERE state = 'ready_to_merge'")
    op.drop_constraint("jobs_state_valid", "jobs", type_="check")
    op.create_check_constraint("jobs_state_valid", "jobs", f"state IN ({OLD_STATES})")
