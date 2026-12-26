"""The ledger, lots, holds and member limits with a real database."""

import asyncio
import json
import random
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from conftest import DatabaseUrls, run_as
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead import worker
from prooflead.credits import service
from prooflead.credits.changes import run_due
from prooflead.credits.models import Source
from prooflead.credits.service import (
    MemberLimit,
    NotEnough,
    balance,
    charge,
    give_back,
    grant,
    hold,
    release,
    set_limit,
)
from prooflead.db import AccessContext, Database, Role, StaffRole
from prooflead.errors import ApiError
from prooflead.rates.models import DEFAULT_CARD, PartialRateCard

FREE = 25  # The free credits of the first rate version.
MEMBER = AccessContext("user-1", "a", Role.member, None, False)
OWNER = AccessContext("owner-1", "a", Role.owner, None, False)
FINANCE = AccessContext("staff-1", None, None, StaffRole.finance, True)
ROWS = text(
    "SELECT kind, credits, balance_after FROM core.credit_ledger WHERE account_id = 'a' ORDER BY id"
)
SUMS = text(
    "SELECT (SELECT coalesce(sum(credits), 0) FROM core.credit_ledger WHERE account_id = 'a'),"
    " (SELECT coalesce(sum(remaining), 0) FROM core.credit_lots WHERE account_id = 'a'),"
    " (SELECT coalesce(sum(credits - used), 0) FROM core.credit_holds"
    "   WHERE account_id = 'a' AND released_at IS NULL)"
)


class Clock:
    """The time of the ledger in a test."""

    def __init__(self) -> None:
        self.now = datetime(2027, 1, 10, 12, tzinfo=UTC)

    async def __call__(self, session: AsyncSession) -> datetime:
        return self.now

    def after(self, **delta: float) -> datetime:
        return self.now + timedelta(**delta)

    def move(self, **delta: float) -> None:
        self.now = self.after(**delta)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    one = Clock()
    monkeypatch.setattr(service, "clock", one)
    return one


@pytest.fixture
async def many(database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    """More than one connection, so that tasks run at the same time."""
    one = Database(database_urls.app, pool_size=10, max_overflow=0)
    yield one
    await one.dispose()


@pytest.fixture
async def session(database: Database) -> AsyncIterator[AsyncSession]:
    """A staff session. An account session cannot add credits."""
    async with database.session(FINANCE) as one:
        yield one


async def ledger(session: AsyncSession) -> list[tuple[str, int, int]]:
    return [(row.kind, row.credits, row.balance_after) for row in await session.execute(ROWS)]


async def available(session: AsyncSession) -> int:
    return (await balance(session, "a")).available


# Grants and charges


async def test_a_new_account_gets_the_free_credits_one_time(many: Database) -> None:
    async def read() -> int:
        async with many.session(MEMBER) as session:
            return (await balance(session, "a")).total

    assert await asyncio.gather(*(read() for _ in range(5))) == [FREE] * 5
    async with many.session(MEMBER) as session:
        assert await ledger(session) == [("grant", FREE, FREE)]
        # It has no settings row, and that is not an error.
        assert await session.scalar(text("SELECT count(*) FROM core.account_settings")) == 0


async def test_a_charge_uses_the_earliest_end_first(session: AsyncSession, clock: Clock) -> None:
    late = await grant(session, "a", 10, Source.pack, "late", clock.after(days=20))
    soon = await grant(session, "a", 10, Source.plan, "soon", clock.after(days=2))

    await charge(session, "a", 15, "c1", "user-1")

    rows = await session.execute(text("SELECT id, remaining FROM core.credit_lots"))
    lots = {row.id: row.remaining for row in rows}
    assert (lots[soon], lots[late]) == (0, 5)
    # The free credits have no end, so they are the last.
    assert await balance(session, "a") == service.Balance(30, 0, 30, clock.after(days=20))


async def test_an_ended_lot_writes_an_expire_row(session: AsyncSession, clock: Clock) -> None:
    await grant(session, "a", 10, Source.plan, "g", clock.after(days=1))
    await charge(session, "a", 4, "c", "user-1")

    clock.move(days=1)

    assert await balance(session, "a") == service.Balance(FREE, 0, FREE, None)
    assert (await ledger(session))[-1] == ("expire", -6, FREE)


async def test_a_charge_above_the_available_credits_is_refused(session: AsyncSession) -> None:
    with pytest.raises(NotEnough) as error:
        await charge(session, "a", FREE + 1, "c", "user-1")
    assert (error.value.status, error.value.code) == (402, "not_enough_credits")

    await charge(session, "a", FREE, "c", "user-1")
    assert await available(session) == 0


@pytest.mark.parametrize("credits", [0, -1])
async def test_an_amount_below_one_is_refused(session: AsyncSession, credits: int) -> None:
    with pytest.raises(ValueError, match="credits"):
        await grant(session, "a", credits, Source.staff, "g", None)
    with pytest.raises(ValueError, match="credits"):
        await charge(session, "a", credits, "c", "user-1")
    with pytest.raises(ValueError, match="credits"):
        await hold(session, "a", credits, "h", "user-1")


async def test_a_grant_that_ended_is_refused(session: AsyncSession, clock: Clock) -> None:
    with pytest.raises(ApiError) as error:
        await grant(session, "a", 5, Source.pack, "g", clock.now)
    assert error.value.status == 422


# Keys


async def test_the_same_request_gives_the_same_answer(session: AsyncSession, clock: Clock) -> None:
    end = clock.after(days=1)
    first = await grant(session, "a", 10, Source.pack, "k", end)
    held = await hold(session, "a", 5, "k", "user-1")
    used = await charge(session, "a", 5, "k", "user-1", held)
    back = await give_back(session, used, 2, "k")
    before = await ledger(session)
    await release(session, held)
    # An answer must also be the same when the credits are gone.
    await charge(session, "a", await available(session), "rest", "user-1")

    assert await grant(session, "a", 10, Source.pack, "k", end) == first
    assert await hold(session, "a", 5, "k", "user-1") == held
    assert await charge(session, "a", 5, "k", "user-1", held) == used
    assert await give_back(session, used, 2, "k") == back
    assert len(await ledger(session)) == len(before) + 1


async def test_the_same_key_with_a_different_request_is_refused(session: AsyncSession) -> None:
    await grant(session, "a", 10, Source.pack, "k", None)
    held = await hold(session, "a", 5, "k", "user-1")
    used = await charge(session, "a", 5, "k", "user-1")
    await give_back(session, used, 1, "k")

    for again in (
        lambda: grant(session, "a", 11, Source.pack, "k", None),
        lambda: grant(session, "a", 10, Source.plan, "k", None),
        lambda: hold(session, "a", 6, "k", "user-1"),
        lambda: hold(session, "a", 5, "k", "user-2"),
        lambda: charge(session, "a", 6, "k", "user-1"),
        lambda: charge(session, "a", 5, "k", "user-1", held),
        lambda: give_back(session, used, 2, "k"),
    ):
        with pytest.raises(ApiError) as error:
            await again()
        assert (error.value.status, error.value.code) == (409, "key_reused")


async def test_two_accounts_can_use_the_same_key(database: Database) -> None:
    async with database.session(FINANCE) as session:
        first = await grant(session, "a", 10, Source.pack, "k", None)
    async with database.session(FINANCE) as session:
        assert await grant(session, "b", 99, Source.pack, "k", None) != first


# Holds


async def test_a_hold_keeps_credits_until_the_release(session: AsyncSession) -> None:
    held = await hold(session, "a", 20, "h", "user-1")
    assert await balance(session, "a") == service.Balance(FREE, 20, 5, None)
    with pytest.raises(NotEnough):
        await charge(session, "a", 6, "c", "user-1")
    with pytest.raises(NotEnough):
        await hold(session, "a", 6, "h2", "user-1")

    await charge(session, "a", 12, "part", "user-1", held)
    assert await balance(session, "a") == service.Balance(13, 8, 5, None)
    with pytest.raises(NotEnough):
        await charge(session, "a", 9, "more", "user-1", held)

    await release(session, held)
    await release(session, held)
    assert await balance(session, "a") == service.Balance(13, 0, 13, None)
    with pytest.raises(ApiError) as error:
        await charge(session, "a", 1, "late", "user-1", held)
    assert (error.value.status, error.value.code) == (409, "hold_closed")


async def test_a_charge_needs_the_hold_of_the_same_user(session: AsyncSession) -> None:
    held = await hold(session, "a", 5, "h", "user-1")

    for user, wrong in (("user-2", held), ("user-1", uuid.uuid4())):
        with pytest.raises(ApiError) as error:
            await charge(session, "a", 1, "c", user, wrong)
        assert error.value.status == 404
    with pytest.raises(ApiError):
        await release(session, uuid.uuid4())


async def test_a_lot_that_ends_during_a_hold_pays_only_for_that_hold(
    session: AsyncSession, clock: Clock
) -> None:
    await charge(session, "a", FREE, "free", "user-1")
    await grant(session, "a", 10, Source.plan, "soon", clock.after(hours=1))
    await grant(session, "a", 5, Source.pack, "late", clock.after(days=9))
    held = await hold(session, "a", 8, "h", "user-1")

    clock.move(hours=2)

    # The hold keeps 8 of the 10 credits. The other 2 end.
    assert await balance(session, "a") == service.Balance(13, 8, 5, clock.after(days=9, hours=-2))
    # A charge without the hold uses only the live lot.
    await charge(session, "a", 5, "other", "user-1")
    await charge(session, "a", 6, "part", "user-1", held)
    await release(session, held)
    assert await balance(session, "a") == service.Balance(0, 0, 0, None)
    assert [row[:2] for row in await ledger(session)][-4:] == [
        ("expire", -2),
        ("charge", -5),
        ("charge", -6),
        ("expire", -2),
    ]


async def test_a_new_hold_does_not_keep_an_ended_lot(session: AsyncSession, clock: Clock) -> None:
    await charge(session, "a", FREE, "free", "user-1")
    await grant(session, "a", 10, Source.plan, "soon", clock.after(hours=1))
    await grant(session, "a", 10, Source.pack, "late", None)
    first = await hold(session, "a", 10, "h1", "user-1")
    clock.move(hours=2)
    second = await hold(session, "a", 10, "h2", "user-1")

    await release(session, first)

    assert await balance(session, "a") == service.Balance(10, 10, 0, None)
    await charge(session, "a", 10, "c", "user-1", second)
    assert (await balance(session, "a")).total == 0


# Returns


async def test_a_return_is_never_more_than_the_charge(session: AsyncSession) -> None:
    used = await charge(session, "a", 10, "c", "user-1")
    await give_back(session, used, 6, "r1")

    with pytest.raises(ApiError) as error:
        await give_back(session, used, 5, "r2")
    assert (error.value.status, error.value.code) == (409, "return_too_large")
    await give_back(session, used, 4, "r3")
    assert await available(session) == FREE

    granted = await grant(session, "a", 10, Source.pack, "g", None)
    for wrong in (granted, 10**12):
        with pytest.raises(ApiError) as error:
            await give_back(session, wrong, 1, "r4")
        assert error.value.status == 404


async def test_a_return_keeps_the_end_of_the_lot_but_stays_usable(
    session: AsyncSession, clock: Clock
) -> None:
    await charge(session, "a", FREE, "free", "user-1")
    await grant(session, "a", 10, Source.pack, "g", clock.after(days=300))
    first = await charge(session, "a", 5, "c1", "user-1")
    await give_back(session, first, 5, "r1")
    assert (await balance(session, "a")).next_expiry == clock.after(days=300)

    clock.move(days=299)
    end = clock.after(days=service.RETURN_DAYS)
    await charge(session, "a", 5, "c2", "user-1")
    second = await charge(session, "a", 5, "c3", "user-1")
    await give_back(session, second, 5, "r2")
    assert await balance(session, "a") == service.Balance(5, 0, 5, end)


# Member limits


async def test_a_member_limit_counts_the_calendar_month_in_utc(
    session: AsyncSession, clock: Clock
) -> None:
    clock.now = datetime(2027, 1, 31, 23, 59, tzinfo=UTC)
    await grant(session, "a", 1000, Source.pack, "g", None)
    await set_limit(session, OWNER, "user-1", 10)
    await charge(session, "a", 4, "c1", "user-1")
    held = await hold(session, "a", 5, "h", "user-1")

    with pytest.raises(MemberLimit) as error:
        await charge(session, "a", 2, "c2", "user-1")
    assert (error.value.status, error.value.code) == (403, "member_limit")
    with pytest.raises(MemberLimit):
        await hold(session, "a", 2, "h2", "user-1")
    await charge(session, "a", 100, "other", "user-2")
    # The hold is in the count already.
    await charge(session, "a", 5, "c3", "user-1", held)
    await charge(session, "a", 1, "c4", "user-1")

    clock.now = datetime(2027, 2, 1, tzinfo=UTC)
    await charge(session, "a", 10, "c5", "user-1")
    with pytest.raises(MemberLimit):
        await charge(session, "a", 1, "c6", "user-1")
    await set_limit(session, OWNER, "user-1", None)
    await charge(session, "a", 100, "c7", "user-1")


# Many requests at the same time


async def test_the_last_credits_are_used_one_time(many: Database) -> None:
    """Two exports and 18 reveals want 10 credits each, and 60 credits are there."""
    async with many.session(FINANCE) as session:
        await grant(session, "a", 60 - FREE, Source.pack, "g", None)

    async def export(number: int) -> int:
        async with many.session(MEMBER) as session:
            held = await hold(session, "a", 10, f"export-{number}", "user-1")
        for part in range(2):
            async with many.session(MEMBER) as session:
                await charge(session, "a", 5, f"export-{number}-{part}", "user-1", held)
        async with many.session(MEMBER) as session:
            await release(session, held)
        return 10

    async def reveal(number: int) -> int:
        async with many.session(MEMBER) as session:
            await charge(session, "a", 10, f"reveal-{number}", "user-1")
        return 10

    work = [export(0), export(1), *(reveal(number) for number in range(18))]
    results = await asyncio.gather(*work, return_exceptions=True)

    assert sum(result for result in results if isinstance(result, int)) == 60
    assert {type(result) for result in results} == {int, NotEnough}
    async with many.session(MEMBER) as session:
        assert await balance(session, "a") == service.Balance(0, 0, 0, None)
        assert min(row[2] for row in await ledger(session)) == 0


async def test_one_key_at_the_same_time_charges_one_time(many: Database) -> None:
    async def once() -> int:
        async with many.session(MEMBER) as session:
            return await charge(session, "a", 5, "same", "user-1")

    assert len(set(await asyncio.gather(*(once() for _ in range(20))))) == 1
    async with many.session(MEMBER) as session:
        assert await available(session) == FREE - 5


async def test_random_operations_keep_the_ledger_correct(
    session: AsyncSession, clock: Clock
) -> None:
    pick = random.Random(7)  # noqa: S311 - not for security
    holds: dict[uuid.UUID, int] = {}
    charges: dict[int, int] = {}
    refused = 0
    for number in range(500):
        key, credits = f"k{number}", pick.randint(1, 40)
        before = await balance(session, "a")
        action = pick.choice(["grant", "charge", "hold", "use", "release", "return", "wait"])
        # What the action needs, and what is there for it.
        there = before.available
        try:
            if action == "grant":
                there = credits
                end = pick.choice([None, *(clock.after(hours=hours) for hours in (3, 9, 30))])
                await grant(session, "a", credits, Source.pack, key, end)
            elif action == "charge":
                charges[await charge(session, "a", credits, key, "user-1")] = credits
            elif action == "hold":
                holds[await hold(session, "a", credits, key, "user-1")] = credits
            elif action == "use" and holds:
                held_by = pick.choice(list(holds))
                there = holds[held_by]
                used = await charge(session, "a", credits, key, "user-1", held_by)
                charges[used] = credits
                holds[held_by] -= credits
            elif action == "return" and charges:
                returned = pick.choice(list(charges))
                there = charges[returned]
                await give_back(session, returned, credits, key)
                charges[returned] -= credits
            else:
                there = credits
                if action == "release" and holds:
                    closed = pick.choice(list(holds))
                    del holds[closed]
                    await release(session, closed)
                elif action == "wait":
                    clock.move(hours=pick.randint(1, 5))
            assert credits <= there
        except ApiError as error:
            assert error.code in ("not_enough_credits", "return_too_large")
            assert credits > there
            refused += 1
        after = await balance(session, "a")
        total, lots, held = (await session.execute(SUMS)).one()
        assert (after.total, after.total, after.held) == (total, lots, held)
        assert after.available == total - held >= 0
    assert 50 < refused < 300
    rows = await ledger(session)
    assert {row[0] for row in rows} == {"grant", "charge", "give_back", "expire"}
    assert min(row[2] for row in rows) >= 0


# The database


async def test_the_database_refuses_a_negative_balance(session: AsyncSession) -> None:
    await balance(session, "a")
    with pytest.raises(DBAPIError, match="balance_not_negative"):
        await session.execute(
            text(
                "INSERT INTO core.credit_ledger"
                " (account_id, kind, credits, balance_after, key, request_hash, user_id,"
                " created_at) VALUES ('a', 'charge', -26, 1000, 'k', '', 'user-1', now())"
            )
        )


async def test_the_database_refuses_a_return_above_the_charge(session: AsyncSession) -> None:
    used = await charge(session, "a", 5, "c", "user-1")
    with pytest.raises(DBAPIError, match="more than the charge"):
        await session.execute(
            text(
                "INSERT INTO core.credit_ledger"
                " (account_id, kind, credits, key, request_hash, charge_id, created_at)"
                " VALUES ('a', 'give_back', 6, 'k', '', :charge, now())"
            ),
            {"charge": used},
        )


@pytest.mark.parametrize("who", ["app", "owner", "superuser"])
async def test_no_one_can_change_a_ledger_row(
    database: Database, database_urls: DatabaseUrls, who: str
) -> None:
    async with database.session(MEMBER) as session:
        await balance(session, "a")
    for statement in (
        "UPDATE core.credit_ledger SET credits = 1",
        "DELETE FROM core.credit_ledger",
        "TRUNCATE core.credit_ledger CASCADE",
    ):
        with pytest.raises(DBAPIError, match=r"append-only|permission denied"):
            await run_as(getattr(database_urls, who), statement)


async def test_an_account_does_not_see_or_use_the_credits_of_another(database: Database) -> None:
    async with database.session(MEMBER) as session:
        await charge(session, "a", 5, "c", "user-1")
        held = await hold(session, "a", 5, "h", "user-1")
    other = AccessContext("user-9", "b", Role.owner, None, False)

    async with database.session(other) as session:
        assert await ledger(session) == []
        with pytest.raises(ApiError) as error:
            await release(session, held)
        assert error.value.status == 404
        assert await session.scalar(text("SELECT count(*) FROM core.credit_lots")) == 0
    with pytest.raises(DBAPIError, match="no right to change the credits"):
        async with database.session(other) as session:
            await grant(session, "a", 1000, Source.pack, "g", None)


# The worker


async def test_the_worker_ends_the_lots_of_all_accounts(database: Database, clock: Clock) -> None:
    names = [f"acc-{number:03}" for number in range(5)]
    for name in names:
        async with database.session(FINANCE) as session:
            await grant(session, name, 10, Source.plan, "g", clock.after(days=1))
    assert await run_due(database, group=2) == 0
    clock.move(days=2)

    assert await run_due(database, group=2) == 5
    assert await run_due(database, group=2) == 0

    count = text("SELECT count(*), sum(credits) FROM core.credit_ledger WHERE kind = 'expire'")
    async with database.session(FINANCE) as session:
        assert tuple((await session.execute(count)).one()) == (5, -50)


async def test_the_worker_continues_after_a_fault(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0
    third = asyncio.Event()

    async def fail(database: Database) -> int:
        nonlocal calls
        calls += 1
        if calls == 3:
            third.set()
        raise RuntimeError

    monkeypatch.setattr(worker, "run_due", fail)
    monkeypatch.setattr(worker, "CREDIT_SECONDS", 0)
    task = asyncio.create_task(worker.settle_credits(database))
    async with asyncio.timeout(5):
        await third.wait()
    task.cancel()


# The rights of an account session


async def test_an_account_session_can_reveal_and_export(database: Database, clock: Clock) -> None:
    async with database.session(FINANCE) as session:
        await grant(session, "a", 10, Source.plan, "g", clock.after(hours=1))
    async with database.session(MEMBER) as session:
        held = await hold(session, "a", 8, "h", "user-1")
        await charge(session, "a", 5, "c1", "user-1", held)
        await charge(session, "a", 1, "c2", "user-1")
    clock.move(hours=2)
    async with database.session(MEMBER) as session:
        await release(session, held)
        assert await balance(session, "a") == service.Balance(FREE, 0, FREE, None)
        # First the credit that the hold does not need, and then the rest of the hold.
        assert (await ledger(session))[-2:] == [
            ("expire", -1, FREE + 3),
            ("expire", -3, FREE),
        ]


_LEDGER = (
    "INSERT INTO core.credit_ledger"
    " (account_id, kind, source, credits, key, request_hash, charge_id, created_at) VALUES "
)


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        (_LEDGER + "('a', 'grant', 'pack', 9, 'k', '', NULL, now())", "row-level security"),
        (_LEDGER + "('a', 'grant', 'free', 9, 'k', '', NULL, now())", "row-level security"),
        (_LEDGER + "('a', 'grant', 'free', 9, 'free', '', NULL, now())", "unique constraint"),
        (_LEDGER + "('a', 'adjust', 'staff', -1, 'k', '', NULL, now())", "row-level security"),
        (_LEDGER + "('a', 'give_back', NULL, 1, 'k', '', :charge, now())", "row-level security"),
        ("UPDATE core.credit_lots SET remaining = credits", "permission denied"),
        ("INSERT INTO core.credit_lots SELECT * FROM core.credit_lots", "permission denied"),
        ("UPDATE core.credit_holds SET used = 0", "permission denied"),
        ("UPDATE core.credit_holds SET released_at = NULL", "closed"),
        (
            "INSERT INTO core.credit_holds"
            " (account_id, user_id, credits, key, request_hash, created_at)"
            " VALUES ('a', 'user-1', 21, 'k', '', now())",
            "not enough credits",
        ),
    ],
)
async def test_the_database_refuses_new_credits_from_an_account(
    database: Database, statement: str, message: str
) -> None:
    async with database.session(MEMBER) as session:
        used = await charge(session, "a", 5, "c", "user-1")
        await release(session, await hold(session, "a", 5, "h", "user-1"))
    with pytest.raises(DBAPIError, match=message):
        async with database.session(MEMBER) as session:
            values = {"charge": used} if ":charge" in statement else {}
            await session.execute(text(statement), values)


async def test_the_database_keeps_the_credits_of_a_hold(session: AsyncSession) -> None:
    await hold(session, "a", 20, "h", "user-1")
    with pytest.raises(DBAPIError, match="held"):
        await session.execute(
            text(
                "INSERT INTO core.credit_ledger"
                " (account_id, kind, credits, key, request_hash, user_id, created_at)"
                " VALUES ('a', 'charge', -6, 'k', '', 'user-1', now())"
            )
        )


# The free credits


async def set_rates(session: AsyncSession, credits: int, plan: int | None = None) -> None:
    card = DEFAULT_CARD.model_copy(
        update={
            "free_plan_credits": credits,
            "plans": {} if plan is None else {"free": PartialRateCard(free_plan_credits=plan)},
        }
    )
    await session.execute(
        text(
            "INSERT INTO core.rate_versions (card, created_by, reason)"
            " VALUES (CAST(:card AS jsonb), 'staff-1', 'A test row')"
        ),
        {"card": json.dumps(card.stored())},
    )


async def test_an_account_that_starts_with_no_free_credits_gets_none_later(
    session: AsyncSession,
) -> None:
    await set_rates(session, 0)
    assert (await balance(session, "a")).total == 0
    await set_rates(session, 30)
    assert (await balance(session, "a")).total == 0
    assert (await balance(session, "b")).total == 30


async def test_the_free_plan_can_have_its_own_free_credits(session: AsyncSession) -> None:
    await set_rates(session, 30, plan=7)
    assert (await balance(session, "a")).total == 7


async def test_a_return_uses_the_earliest_end(session: AsyncSession, clock: Clock) -> None:
    await grant(session, "a", 9, Source.pack, "g1", clock.after(days=60))
    await grant(session, "a", 9, Source.pack, "g2", clock.after(days=90))
    # The third lot has the free credits, and it has no end.
    used = await charge(session, "a", 19, "c", "user-1")
    await give_back(session, used, 19, "r")
    assert await balance(session, "a") == service.Balance(43, 0, 43, clock.after(days=60))


# Faults


async def test_a_locked_account_gives_a_clear_error(many: Database, clock: Clock) -> None:
    for name in ("a", "b", "c"):
        async with many.session(FINANCE) as session:
            await grant(session, name, 10, Source.plan, "g", clock.after(days=1))
    clock.move(days=2)
    async with many.session(FINANCE) as holder:
        await holder.execute(
            text("SELECT pg_advisory_xact_lock(hashtext('credits'), hashtext('b'))")
        )

        async def read() -> None:
            async with many.session(FINANCE) as session:
                await balance(session, "b")

        # The worker does the other accounts in the same time.
        error, ended = await asyncio.gather(read(), run_due(many), return_exceptions=True)
    assert isinstance(error, ApiError)
    assert (error.status, error.code) == (503, "credits_busy")
    assert ended == 2
    assert await run_due(many) == 1


async def test_one_bad_account_does_not_stop_the_others(
    database: Database, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a", "b", "c"):
        async with database.session(FINANCE) as session:
            await grant(session, name, 10, Source.plan, "g", clock.after(days=1))
    clock.move(days=2)
    real = service._end_lots

    async def end(session: AsyncSession, account: str, now: datetime) -> int:
        ended = await real(session, account, now)
        if account == "b":
            raise RuntimeError
        return ended

    monkeypatch.setattr(service, "_end_lots", end)
    assert await run_due(database) == 2
    rows = text("SELECT account_id FROM core.credit_ledger WHERE kind = 'expire' ORDER BY id")
    async with database.session(FINANCE) as session:
        assert (await session.scalars(rows)).all() == ["a", "c"]
