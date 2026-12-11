"""Alembic runs as the schema owner (MIGRATION_DATABASE_URL); the API and workers use a separate, non-owner role
so PostgreSQL row-level security applies to them."""

import os

from alembic import context
from sqlalchemy import create_engine

from app.config import normalise_db_url
from app.db import Base
import app.models  # noqa: F401  (registers the tables)

url = normalise_db_url(os.environ.get("MIGRATION_DATABASE_URL") or os.environ["DATABASE_URL"])


def run() -> None:
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run()
