import asyncio

import pytest
from conftest import DatabaseUrls, run_as
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from prooflead.audit import ChainResult, record, verify_chain
from prooflead.db import AccessContext, Database, StaffRole

STAFF = AccessContext("staff-1", None, None, StaffRole.operations, True)


async def add(database: Database, target: str, **values: object) -> int:
    async with database.session(STAFF) as session:
        arguments: dict[str, object] = {"before": None, "after": {"label": "New"}} | values
        return await record(session, STAFF, "field.update", target, **arguments)  # type: ignore[arg-type]


async def check(database: Database) -> ChainResult:
    async with database.session(STAFF) as session:
        return await verify_chain(session)


async def test_record_stores_the_row(database: Database) -> None:
    row_id = await add(database, "field:title", before={"label": "Old"}, reason="Clearer name")

    async with database.session(STAFF) as session:
        row = (await session.execute(text("SELECT * FROM core.audit_log"))).one()

    assert row.id == row_id
    assert (row.actor_id, row.staff_role) == ("staff-1", "operations")
    assert (row.action, row.target) == ("field.update", "field:title")
    assert (row.before, row.after) == ({"label": "Old"}, {"label": "New"})
    assert row.reason == "Clearer name"
    assert row.at.tzinfo is not None
    assert len(row.hash) == 32


async def test_an_empty_log_is_a_valid_chain(database: Database) -> None:
    assert await check(database) == ChainResult(ok=True, first_bad_id=None)


async def test_values_that_the_database_rewrites_stay_valid(database: Database) -> None:
    # jsonb changes the form of these numbers and the order of the keys.
    await add(database, "t", after={"b": 1e20, "a": [1.50, -0.0, "é"], "c": None})
    await add(database, "t", after=None)

    assert await check(database) == ChainResult(ok=True, first_bad_id=None)


async def test_concurrent_records_make_one_chain(database_urls: DatabaseUrls) -> None:
    database = Database(database_urls.app, pool_size=20, max_overflow=0)
    try:
        ids = await asyncio.gather(*(add(database, f"field:{n}") for n in range(20)))

        assert sorted(ids) == list(range(1, 21))
        assert await check(database) == ChainResult(ok=True, first_bad_id=None)
    finally:
        await database.dispose()


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE core.audit_log SET target = 'other' WHERE id = 2",
        """UPDATE core.audit_log SET after = '{"label": "Other"}' WHERE id = 2""",
        "UPDATE core.audit_log SET at = at - interval '1 day' WHERE id = 2",
        "DELETE FROM core.audit_log WHERE id = 1",
    ],
)
async def test_verify_finds_a_changed_row(
    database: Database, database_urls: DatabaseUrls, change: str
) -> None:
    for n in range(3):
        await add(database, f"field:{n}")

    await run_as(database_urls.superuser, "SET session_replication_role = replica", change)

    assert await check(database) == ChainResult(ok=False, first_bad_id=2)


@pytest.mark.parametrize("role", ["app", "owner"])
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE core.audit_log SET target = 'other'",
        "DELETE FROM core.audit_log",
        "TRUNCATE core.audit_log",
    ],
)
async def test_the_log_refuses_changes(
    database: Database, database_urls: DatabaseUrls, role: str, statement: str
) -> None:
    await add(database, "field:title")

    refusal = "permission denied" if role == "app" else "audit_log is append-only"
    with pytest.raises(DBAPIError, match=refusal):
        await run_as(getattr(database_urls, role), statement)

    assert await check(database) == ChainResult(ok=True, first_bad_id=None)


async def test_a_rollback_removes_the_audit_row(database: Database) -> None:
    with pytest.raises(RuntimeError):
        async with database.session(STAFF) as session:
            await record(session, STAFF, "field.update", "field:title", None, None)
            raise RuntimeError("the business change failed")

    async with database.session(STAFF) as session:
        assert await session.scalar(text("SELECT count(*) FROM core.audit_log")) == 0
