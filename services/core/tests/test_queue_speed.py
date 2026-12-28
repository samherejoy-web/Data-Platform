"""The triggers that fill the index queue must stay fast for a large statement."""

import pytest
from conftest import DatabaseUrls, clear_records
from sqlalchemy import text

from prooflead.db import Database
from prooflead.imports.load import WORKER

ROWS = 4000


@pytest.mark.parametrize("table", ["people", "companies"])
async def test_a_large_update_does_not_compare_each_row_with_each_row(
    database_urls: DatabaseUrls, table: str
) -> None:
    await clear_records(database_urls)
    database = Database(database_urls.app)
    change = f'UPDATE core.{table} SET attributes = \'{{"note": "new"}}\''  # noqa: S608
    try:
        async with database.session(WORKER) as session:
            await session.execute(
                text(
                    f"INSERT INTO core.{table} (id, status, attributes)"  # noqa: S608
                    " SELECT gen_random_uuid(), 'active', '{}' FROM generate_series(1, :rows)"
                ),
                {"rows": ROWS},
            )
            # The database keeps a plan that it made for one row.
            one = f" WHERE id = (SELECT min(id::text)::uuid FROM core.{table})"  # noqa: S608
            for _ in range(6):
                await session.execute(text(change + one))
            await session.execute(text("DELETE FROM core.index_queue"))
            # The change of 4,000 rows needs less than one second. All pairs need more than 20.
            await session.execute(text("SET LOCAL statement_timeout = '8s'"))
            await session.execute(text(change))
            queued = await session.scalar(
                text("SELECT count(DISTINCT record_id) FROM core.index_queue")
            )
            # One row had the new value already.
            assert queued == ROWS - 1
            await session.rollback()
    finally:
        await database.dispose()
