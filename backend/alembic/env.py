from alembic import context
from sqlalchemy import create_engine

from app.config import settings
from app.models import Base

# Migrations run with the sync psycopg driver; the app itself uses asyncpg.
SYNC_URL = settings.database_url.replace("+asyncpg", "+psycopg")


def run_migrations_online() -> None:
    engine = create_engine(SYNC_URL)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
