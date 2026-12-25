import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from alembic import command
from conftest import DatabaseUrls, alembic_config, run_as, scalars
from sqlalchemy import Executable, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncResult

from prooflead.audit import ChainResult, record, verify_chain
from prooflead.db import AccessContext, Database, Role, StaffRole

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
    assert await check(database) == ChainResult(ok=True, first_bad_id=None, checked=0)


async def test_values_that_the_database_rewrites_stay_valid(database: Database) -> None:
    # jsonb changes the form of these numbers and the order of the keys.
    await add(database, "t", after={"b": 1e20, "a": [1.50, -0.0, "é"], "c": None})
    await add(database, "t", after=None)

    assert await check(database) == ChainResult(ok=True, first_bad_id=None, checked=2)


async def test_concurrent_records_make_one_chain(database_urls: DatabaseUrls) -> None:
    database = Database(database_urls.app, pool_size=20, max_overflow=0)
    try:
        ids = await asyncio.gather(*(add(database, f"field:{n}") for n in range(20)))

        assert sorted(ids) == list(range(1, 21))
        assert await check(database) == ChainResult(ok=True, first_bad_id=None, checked=20)
    finally:
        await database.dispose()


@pytest.mark.parametrize(
    ("change", "checked"),
    [
        ("UPDATE core.audit_log SET target = 'other' WHERE id = 2", 2),
        ("""UPDATE core.audit_log SET after = '{"label": "Other"}' WHERE id = 2""", 2),
        ("UPDATE core.audit_log SET at = at - interval '1 day' WHERE id = 2", 2),
        ("DELETE FROM core.audit_log WHERE id = 1", 1),
    ],
)
async def test_verify_finds_a_changed_row(
    database: Database, database_urls: DatabaseUrls, change: str, checked: int
) -> None:
    for n in range(3):
        await add(database, f"field:{n}")

    await run_as(database_urls.superuser, "SET session_replication_role = replica", change)

    assert await check(database) == ChainResult(ok=False, first_bad_id=2, checked=checked)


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

    assert await check(database) == ChainResult(ok=True, first_bad_id=None, checked=1)


async def test_a_rollback_removes_the_audit_row(database: Database) -> None:
    with pytest.raises(RuntimeError):
        async with database.session(STAFF) as session:
            await record(session, STAFF, "field.update", "field:title", None, None)
            raise RuntimeError("the business change failed")

    async with database.session(STAFF) as session:
        assert await session.scalar(text("SELECT count(*) FROM core.audit_log")) == 0


USER = AccessContext("user-1", "a", Role.owner, None, False)
VISITOR = AccessContext("", None, None, None, False)
STAFF_WITHOUT_MFA = AccessContext("staff-1", None, None, StaffRole.superadmin, False)
NOT_STAFF = [USER, VISITOR, STAFF_WITHOUT_MFA]
COUNT = text("SELECT count(*) FROM core.audit_log")


@pytest.mark.parametrize("ctx", NOT_STAFF, ids=["user", "visitor", "staff-without-mfa"])
async def test_only_a_staff_session_reads_rows(database: Database, ctx: AccessContext) -> None:
    await add(database, "field:title")

    async with database.session(ctx) as session:
        assert await session.scalar(COUNT) == 0
    async with database.session(STAFF) as session:
        assert await session.scalar(COUNT) == 1


@pytest.mark.parametrize("ctx", NOT_STAFF, ids=["user", "visitor", "staff-without-mfa"])
async def test_each_session_can_record(database: Database, ctx: AccessContext) -> None:
    await add(database, "field:first")

    async with database.session(ctx) as session:
        assert await record(session, ctx, "view.share", "view:1", None, None) == 2
        assert await record(session, ctx, "view.share", "view:2", None, None) == 3

    assert await check(database) == ChainResult(ok=True, first_bad_id=None, checked=3)


@pytest.mark.parametrize(
    ("change", "bad"),
    [
        ("UPDATE core.audit_log SET target = 'other' WHERE id = 2", 2),
        ("UPDATE core.audit_log SET hash = sha256('x') WHERE id = 2", 2),
        ("DELETE FROM core.audit_log WHERE id = 2", 2),
        ("DELETE FROM core.audit_log WHERE id = 3", 4),
    ],
)
async def test_a_later_part_finds_a_change_at_its_start(
    own_database: DatabaseUrls, change: str, bad: int
) -> None:
    database = Database(own_database.app)
    try:
        for n in range(4):
            await add(database, f"field:{n}")
        async with database.session(STAFF) as session:
            first = await verify_chain(session, limit=2)
        assert first == ChainResult(ok=True, first_bad_id=None, checked=2, next_after=2)

        await run_as(own_database.superuser, "SET session_replication_role = replica", change)

        async with database.session(STAFF) as session:
            second = await verify_chain(session, after=2, limit=2)
        assert (second.ok, second.first_bad_id) == (False, bad)
    finally:
        await database.dispose()


@pytest.mark.parametrize("row_id", [-1, 0])
async def test_the_check_finds_a_row_before_the_first(
    own_database: DatabaseUrls, row_id: int
) -> None:
    database = Database(own_database.app)
    try:
        await add(database, "field:title")
        # The application can add rows, so the database accepts this one.
        copy = f"""INSERT INTO core.audit_log SELECT (r).* FROM (
            SELECT jsonb_populate_record(a, '{{"id": {row_id}}}') AS r FROM core.audit_log a) x"""  # noqa: S608
        await run_as(own_database.superuser, copy)

        assert await check(database) == ChainResult(ok=False, first_bad_id=row_id, checked=1)
    finally:
        await database.dispose()


async def test_the_last_part_ends_the_check(database: Database) -> None:
    for n in range(2):
        await add(database, f"field:{n}")

    async with database.session(STAFF) as session:
        # A full part that reaches the last row needs no further part.
        assert (await verify_chain(session, limit=2)).next_after is None
        assert await verify_chain(session, after=2) == ChainResult(True, None, 0)
        with pytest.raises(LookupError):
            await verify_chain(session, after=3)


async def test_the_check_refuses_a_session_without_staff_rights(database: Database) -> None:
    await add(database, "field:title")

    # Such a session sees no rows, so the check does not reach the last row.
    async with database.session(USER) as session:
        for after in (0, 1):
            with pytest.raises(PermissionError):
                await verify_chain(session, after)


@pytest.fixture
def own_database(make_database: Callable[[], DatabaseUrls]) -> DatabaseUrls:
    """A database that a test can change. The other tests do not see it."""
    urls = make_database()
    command.upgrade(alembic_config(urls.owner), "head")
    return urls


@pytest.mark.parametrize("visible", ["id < 3", "false"])
async def test_the_check_refuses_a_policy_that_hides_the_last_rows(
    own_database: DatabaseUrls, visible: str
) -> None:
    database = Database(own_database.app)
    try:
        for n in range(3):
            await add(database, f"field:{n}")
        policy = f"ALTER POLICY staff_read ON core.audit_log USING ({visible})"
        await run_as(own_database.owner, policy)

        with pytest.raises(PermissionError):
            await check(database)
    finally:
        await database.dispose()


async def test_a_row_that_arrives_during_the_check_is_no_error(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = Database(database_urls.app, pool_size=2, max_overflow=0)
    try:
        await add(database, "field:first")
        async with database.session(STAFF) as session:
            stream = session.stream

            async def stream_then_write(
                statement: Executable, parameters: dict[str, Any]
            ) -> AsyncResult[Any]:
                result = await stream(statement, parameters)
                await add(database, "field:second")
                return result

            monkeypatch.setattr(session, "stream", stream_then_write)

            assert await verify_chain(session) == ChainResult(ok=True, first_bad_id=None, checked=1)
    finally:
        await database.dispose()


async def test_the_check_does_not_stop_writers(database_urls: DatabaseUrls) -> None:
    database = Database(database_urls.app, pool_size=2, max_overflow=0)
    try:
        await add(database, "field:first")
        async with asyncio.timeout(5):
            # The transaction of the check stays open while another session writes.
            async with database.session(STAFF) as session:
                assert (await verify_chain(session)).checked == 1
                assert await add(database, "field:second") == 2
            # A writer that did not commit holds the lock. The check does not wait for it.
            async with database.session(STAFF) as session:
                await record(session, STAFF, "field.update", "field:third", None, None)
                assert (await check(database)).checked == 2
    finally:
        await database.dispose()


async def test_the_function_for_the_last_row_is_narrow(database_urls: DatabaseUrls) -> None:
    query = text(
        "SELECT concat_ws('|', pg_get_function_result(oid), prosecdef, proconfig,"
        " has_function_privilege('pl_app', oid, 'EXECUTE'),"
        " EXISTS (SELECT FROM aclexplode(proacl) WHERE grantee = 0))"
        " FROM pg_proc WHERE oid = 'core.audit_last()'::regprocedure"
    )

    assert await scalars(database_urls.superuser, query) == [
        'TABLE(id bigint, hash bytea)|t|{"search_path=pg_catalog, pg_temp"}|t|f'
    ]
