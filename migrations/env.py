"""Alembic environment. The URL comes from Settings, never from a checked-in file.

Postgres-only migrations: RLS has no SQLite equivalent, so the environment refuses
to run against anything else rather than silently skipping the tenancy step."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from tender_intel.config import get_settings
from tender_intel.db import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    url = get_settings().database_url
    if not url.startswith("postgresql"):
        raise RuntimeError(f"migrations require PostgreSQL, got {url.split(':')[0]}")
    return url


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
