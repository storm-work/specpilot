"""Alembic environment. Migrations are plain SQL (op.execute); no ORM models.

The database URL comes from the Alembic config (`sqlalchemy.url`, set by `specpilot migrate`
and by tests) and falls back to DATABASE_URL from settings.
"""

from alembic import context
from sqlalchemy import create_engine, pool

from specpilot.store.db import sqlalchemy_url


def run_migrations_online() -> None:
    url = context.config.get_main_option("sqlalchemy.url") or sqlalchemy_url()
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        # Look for alembic_version only in the schema the tables will be created in (the first
        # on the search path). Otherwise a test schema "finds" public.alembic_version through
        # the search path, skips every migration, and unqualified names hit public tables.
        schema = connection.exec_driver_sql("SELECT current_schema()").scalar()
        # That query auto-began a transaction; end it, or Alembic joins it and never commits.
        connection.commit()
        context.configure(connection=connection, target_metadata=None, version_table_schema=schema)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) mode is not used in this project.")
run_migrations_online()
