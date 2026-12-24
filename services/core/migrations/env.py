"""Runs the migrations as pl_owner."""

import asyncio
import os

from alembic import context
from sqlalchemy import Connection, NullPool, text
from sqlalchemy.ext.asyncio import create_async_engine


def _migrate(connection: Connection) -> None:
    context.configure(connection=connection, version_table_schema="core")
    with context.begin_transaction():
        # The version table is in this schema, so it must exist first.
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS core"))
        context.run_migrations()


async def _run(url: str) -> None:
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(_migrate)
        await connection.commit()
    await engine.dispose()


# The tests set the URL in the configuration.
asyncio.run(_run(context.config.attributes.get("url") or os.environ["PL_MIGRATION_DATABASE_URL"]))
