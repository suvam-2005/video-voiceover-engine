"""Pronunciation becomes a project setting (any project, file untouched)

Moves the old question-form answer out of projects.facts into the new
column and re-writes those form-made files without it.

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

projects = sa.table(
    "projects",
    sa.column("id"),
    sa.column("facts", JSONB),
    sa.column("knowledge_md", sa.Text),
    sa.column("pronunciation", sa.Text),
)


def upgrade() -> None:
    from app.pipeline.knowledge import render_knowledge_md

    op.add_column("projects", sa.Column("pronunciation", sa.Text))
    conn = op.get_bind()
    rows = conn.execute(sa.select(projects.c.id, projects.c.facts).where(projects.c.facts.is_not(None))).all()
    for pid, facts in rows:
        if "pronunciation" not in facts:
            continue
        value = facts.pop("pronunciation")
        conn.execute(
            projects.update()
            .where(projects.c.id == pid)
            .values(pronunciation=value, facts=facts, knowledge_md=render_knowledge_md(facts))
        )


def downgrade() -> None:
    op.drop_column("projects", "pronunciation")
