"""The email check. Reacher is a stub, and the time comes from the test."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from conftest import DatabaseUrls, run_as, scalars
from pydantic import ValidationError
from sqlalchemy import text

from prooflead.checks import email
from prooflead.checks.email import Check, EmailChecks, NoEmailCheck, Reacher, Status, Wait
from prooflead.config import Settings
from prooflead.crypto import ContactCipher
from prooflead.db import Database

NOW = datetime(2026, 12, 26, 12, tzinfo=UTC)
CIPHER = ContactCipher({1: bytes(range(32))}, bytes(32))
ASHA = "Asha.Rao@acme.example"
GREY = "transient: 450 4.7.1 <asha.rao@acme.example>: Greylisting in action, come back later"


def reply(reachable: str, **smtp: object) -> httpx2.Response:
    return httpx2.Response(
        200, json={"input": "x", "is_reachable": reachable, "smtp": smtp, "misc": {}, "mx": {}}
    )


def greylisted() -> httpx2.Response:
    return reply("unknown", error={"type": "AsyncSmtpError", "message": GREY})


class Stub:
    """The answers of Reacher: one for each address, or the same one for all."""

    def __init__(self) -> None:
        self.now = NOW
        self.requests: list[httpx2.Request] = []
        self.answers: dict[str, httpx2.Response | Exception] = {}
        self.answer: httpx2.Response | Exception = reply("safe")
        self.gate = asyncio.Event()  # A call gets its answer only when this is set.
        self.gate.set()
        self.sleeps = 0
        self.open: dict[str, int] = {}
        self.most: dict[str, int] = {}

    def clock(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps += 1
        self.now += timedelta(seconds=seconds)
        await asyncio.sleep(0.001)

    def add(self, **time: float) -> None:
        self.now += timedelta(**time)

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        address = json.loads(request.content)["to_email"]
        domain = address.partition("@")[2].lower()
        self.open[domain] = self.open.get(domain, 0) + 1
        self.most[domain] = max(self.most.get(domain, 0), self.open[domain])
        await self.gate.wait()
        self.open[domain] -= 1
        found = self.answers.get(address, self.answer)
        if isinstance(found, Exception):
            raise found
        return httpx2.Response(found.status_code, content=found.content)


Make = Callable[..., EmailChecks]


@pytest.fixture
def stub() -> Stub:
    return Stub()


@pytest.fixture
async def make(database_urls: DatabaseUrls, stub: Stub) -> AsyncIterator[Make]:
    await run_as(
        database_urls.superuser,
        "TRUNCATE core.email_checks, core.mail_slots",
        "UPDATE core.check_service SET failures = 0, openings = 0, open_until = NULL,"
        " day = '2000-01-01', used = 0",
    )
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(stub))
    databases = []

    def one(**options: Any) -> EmailChecks:
        databases.append(Database(database_urls.app))
        reacher = Reacher(http, "https://reacher.example/", "secret-key")
        return EmailChecks(
            databases[-1], CIPHER, reacher, clock=stub.clock, sleep=stub.sleep, **options
        )

    yield one
    await http.aclose()
    for database in databases:
        await database.dispose()


@pytest.mark.parametrize(
    ("word", "status"),
    [
        ("safe", Status.deliverable),
        ("risky", Status.risky),
        ("invalid", Status.undeliverable),
        ("unknown", Status.unknown),
    ],
)
async def test_the_status_of_each_answer(make: Make, stub: Stub, word: str, status: Status) -> None:
    stub.answer = reply(word)
    assert await make().check(ASHA) == status
    assert len(stub.requests) == 1


async def test_only_the_address_goes_to_reacher(make: Make, stub: Stub) -> None:
    await make().check(f" {ASHA} ")
    [request] = stub.requests
    assert (request.method, str(request.url)) == (
        "POST",
        "https://reacher.example/v1/check_email",
    )
    assert json.loads(request.content) == {"to_email": ASHA}
    assert request.headers["x-reacher-secret"] == "secret-key"


async def test_a_result_is_good_for_30_days(make: Make, stub: Stub) -> None:
    checks = make()
    first = await checks.check_all([ASHA])
    assert first == {ASHA: Check(Status.deliverable, NOW)}
    assert first[ASHA].final
    stub.answer = reply("invalid")
    stub.add(days=29, hours=23)
    # The case of the letters does not count.
    assert await checks.check_all([ASHA.lower()]) == {ASHA.lower(): Check(Status.deliverable, NOW)}
    assert len(stub.requests) == 1
    stub.add(hours=2)
    assert await checks.check(ASHA) == Status.undeliverable
    assert len(stub.requests) == 2


async def test_an_unknown_result_is_good_for_one_day(make: Make, stub: Stub) -> None:
    checks = make()
    stub.answer = reply("unknown")
    await checks.check(ASHA)
    stub.add(hours=23)
    await checks.check(ASHA)
    assert len(stub.requests) == 1
    stub.add(hours=2)
    stub.answer = reply("safe")
    assert await checks.check(ASHA) == Status.deliverable


async def test_the_stored_results_need_no_call(make: Make, stub: Stub) -> None:
    checks = make()
    await checks.check(ASHA)
    found = await checks.stored([ASHA, "new@acme.example"])
    assert found == {ASHA: Check(Status.deliverable, NOW)}
    assert len(stub.requests) == 1


async def test_a_catch_all_domain(make: Make, stub: Stub) -> None:
    stub.answer = reply("risky", is_catch_all=True)
    checks = make()
    found = await checks.check_all([ASHA])
    assert found[ASHA] == Check(Status.risky, NOW, catch_all=True)
    assert await checks.stored([ASHA]) == found


async def test_the_database_has_only_hashes(
    make: Make, stub: Stub, database_urls: DatabaseUrls
) -> None:
    stub.answers["ravi@beta.example"] = greylisted()
    await make().check_all([ASHA, "ravi@beta.example"])
    for table in ("email_checks", "mail_slots", "check_service", "jobs"):
        rows = await scalars(
            database_urls.superuser,
            text(f"SELECT coalesce(string_agg(t::text, ' '), '') FROM core.{table} t"),  # noqa: S608
        )
        assert not any(word in str(rows).lower() for word in ("asha", "acme", "ravi", "beta"))
    assert await scalars(
        database_urls.superuser, text("SELECT digest FROM core.email_checks ORDER BY status DESC")
    ) == [CIPHER.digest("email", "ravi@beta.example"), CIPHER.digest("email", ASHA.lower())]


@pytest.mark.parametrize("bad", ["", "no-at", "a@", "@b.example", "a@localhost", "a b@c.example"])
async def test_a_bad_address_makes_no_call(make: Make, stub: Stub, bad: str) -> None:
    assert await make().check(bad) == Status.undeliverable
    assert stub.requests == []


# F3-E05


@pytest.mark.parametrize(
    "fault",
    [
        httpx2.Response(500, json={"error": "internal"}),
        httpx2.Response(400, json={"error": "bad"}),
        httpx2.Response(200, text="no json"),
        httpx2.Response(200, json=["no object"]),
        httpx2.Response(200, json={"is_reachable": "perhaps"}),
        httpx2.Response(200, json={"is_reachable": ["safe"]}),
        httpx2.ReadTimeout("too slow"),
    ],
)
async def test_a_fault_of_one_address_gives_two_retries_and_then_unknown(
    make: Make, stub: Stub, fault: httpx2.Response | Exception
) -> None:
    checks = make()
    stub.answer = fault
    assert await checks.check_all([ASHA]) == {ASHA: Check(Status.unknown, NOW)}
    assert len(stub.requests) == 3
    stub.answer = reply("safe")
    assert await checks.check("ravi@beta.example") == Status.deliverable


async def test_a_retry_can_work(make: Make, stub: Stub) -> None:
    checks = make()
    stub.answer = httpx2.Response(500)
    real = stub.__call__

    async def one_fault(request: httpx2.Request) -> httpx2.Response:
        response = await real(request)
        stub.answer = reply("safe")
        return response

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(one_fault)) as http:
        checks = EmailChecks(
            checks.database, CIPHER, Reacher(http, "https://reacher.example"), clock=stub.clock
        )
        assert await checks.check(ASHA) == Status.deliverable
    assert len(stub.requests) == 2
    assert "x-reacher-secret" not in stub.requests[0].headers


# F3-E04

OUTAGES: list[httpx2.Response | Exception] = [
    httpx2.ConnectError("no answer"),
    httpx2.Response(503),
    httpx2.Response(429, json={"error": "Rate limit per minute exceeded"}),
    httpx2.Response(401),
    httpx2.Response(404),
]


@pytest.mark.parametrize("fault", OUTAGES)
async def test_an_outage_is_not_a_result(
    make: Make, stub: Stub, fault: httpx2.Response | Exception
) -> None:
    checks = make()
    stub.answer = fault
    [found] = (await checks.check_all([ASHA])).values()
    assert (found.status, found.wait, found.final) == (Status.unknown, Wait.outage, False)
    assert found.retry_at == NOW + timedelta(minutes=1)
    assert len(stub.requests) == 1
    assert await checks.stored([ASHA]) == {}
    stub.answer = reply("safe")
    assert await checks.check(ASHA) == Status.deliverable


async def test_the_circuit_breaker(make: Make, stub: Stub) -> None:
    checks, other = make(), make()
    stub.answer = httpx2.ConnectError("no answer")
    many = [f"p{n}@c{n}.example" for n in range(40)]
    found = await checks.check_all(many)
    assert {check.wait for check in found.values()} == {Wait.outage}
    # Calls that already run can fail after the breaker opens.
    assert 5 <= len(stub.requests) <= 5 + email.AT_ONCE
    # A different process sees the open breaker, and makes no call.
    before = len(stub.requests)
    [blocked] = (await other.check_all([ASHA])).values()
    assert (blocked.wait, blocked.retry_at) == (Wait.outage, NOW + timedelta(minutes=1))
    assert len(stub.requests) == before
    # After the wait, only one call tests the service. The next wait is longer.
    stub.add(seconds=61)
    found = await checks.check_all(many)
    assert len(stub.requests) == before + 1
    assert max(c.retry_at for c in found.values() if c.retry_at) == stub.now + timedelta(minutes=2)
    # The service works again.
    stub.add(seconds=121)
    stub.answer = reply("safe")
    assert await other.check(ASHA) == Status.deliverable
    assert {c.status for c in (await checks.check_all(many)).values()} == {Status.deliverable}


async def test_the_longest_wait_of_the_breaker_is_one_hour(make: Make, stub: Stub) -> None:
    checks = make()
    stub.answer = httpx2.ConnectError("no answer")
    for _ in range(20):
        [found] = (await checks.check_all([ASHA])).values()
        assert found.retry_at is not None
        assert stub.now < found.retry_at <= stub.now + timedelta(hours=1)
        stub.now = found.retry_at + timedelta(seconds=1)


async def test_a_good_answer_resets_the_count(make: Make, stub: Stub) -> None:
    checks = make()
    for number in range(10):
        stub.answer = httpx2.ConnectError("no answer")
        await checks.check(f"bad{number}@acme.example")
        stub.answer = reply("safe")
        assert await checks.check(f"good{number}@acme.example") == Status.deliverable


# F3-E06


async def test_greylisting_waits_15_minutes_and_tries_3_times(make: Make, stub: Stub) -> None:
    checks = make()
    stub.answer = greylisted()
    for calls in range(1, 4):
        [found] = (await checks.check_all([ASHA])).values()
        assert found == Check(
            Status.unknown, stub.now, stub.now + timedelta(minutes=15), Wait.greylisted
        )
        # A call before the time asks nobody.
        stub.add(minutes=14)
        assert (await checks.check_all([ASHA]))[ASHA] == found
        assert len(stub.requests) == calls
        stub.add(minutes=2)
    [last] = (await checks.check_all([ASHA])).values()
    assert last == Check(Status.unknown, stub.now)
    assert len(stub.requests) == 4


async def test_a_greylisted_address_can_get_a_result(make: Make, stub: Stub) -> None:
    checks = make()
    stub.answer = greylisted()
    await checks.check(ASHA)
    stub.add(minutes=16)
    stub.answer = reply("safe")
    assert (await checks.check_all([ASHA]))[ASHA] == Check(Status.deliverable, stub.now)


# F3-E08


async def test_the_daily_budget(make: Make, stub: Stub, caplog: pytest.LogCaptureFixture) -> None:
    first, second = make(daily=3), make(daily=3)
    many = [f"p{n}@c{n}.example" for n in range(5)]
    found = await first.check_all(many)
    waiting = [check for check in found.values() if check.wait]
    assert [(c.wait, c.retry_at) for c in waiting] == [
        (Wait.budget, datetime(2026, 12, 27, tzinfo=UTC))
    ] * 2
    # The budget is for all processes. A stored result is free.
    assert (await second.check_all([ASHA]))[ASHA].wait == Wait.budget
    assert len(stub.requests) == 3
    assert [r.message for r in caplog.records if r.levelno >= logging.ERROR].count(
        "the daily budget of email checks is used"
    ) == 2  # one time for each process
    stub.add(hours=12)
    assert {c.status for c in (await first.check_all(many)).values()} == {Status.deliverable}
    assert len(stub.requests) == 5


async def test_a_retry_uses_the_budget(make: Make, stub: Stub) -> None:
    stub.answer = httpx2.Response(500)
    [found] = (await make(daily=2).check_all([ASHA])).values()
    assert found.wait == Wait.budget
    assert len(stub.requests) == 2


# The mail domains


async def test_one_domain_gets_2_checks_at_a_time(make: Make, stub: Stub) -> None:
    stub.gate.clear()
    first, second = make(), make()
    left = [f"left{n}@acme.example" for n in range(8)]
    right = [f"right{n}@ACME.example" for n in range(8)]
    work = asyncio.gather(first.check_all(left), second.check_all(right))
    async with asyncio.timeout(20):
        # The other tasks of the two processes find no free slot some times.
        while stub.sleeps < 10 and len(stub.requests) < 3:  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    assert stub.open == {"acme.example": 2}
    stub.gate.set()
    found = await work
    assert {c.status for part in found for c in part.values()} == {Status.deliverable}
    assert stub.most == {"acme.example": 2}
    assert len(stub.requests) == 16


async def test_a_busy_domain_does_not_wait_forever(
    make: Make, stub: Stub, database_urls: DatabaseUrls
) -> None:
    digest = CIPHER.digest("mail_domain", "acme.example").hex()
    later = (NOW + timedelta(minutes=30)).isoformat()
    await run_as(
        database_urls.superuser,
        "INSERT INTO core.mail_slots (domain, slot, holder, until)"  # noqa: S608
        f" SELECT '\\x{digest}', n, gen_random_uuid(), '{later}' FROM generate_series(1, 2) n",
    )
    checks = make()
    found = await checks.check_all([ASHA, "ravi@beta.example"], seconds=60)
    assert (found[ASHA].wait, found[ASHA].final) == (Wait.busy, False)
    assert found["ravi@beta.example"].status == Status.deliverable
    # The process that had the slots stopped.
    stub.now = NOW + timedelta(minutes=31)
    assert await checks.check(ASHA) == Status.deliverable


async def test_the_same_address_gets_one_check(make: Make, stub: Stub) -> None:
    checks = make()
    found = await checks.check_all([ASHA, ASHA, ASHA.lower(), ASHA.upper()])
    assert found.keys() == {ASHA, ASHA.lower(), ASHA.upper()}
    assert len(stub.requests) == 1


async def test_no_address_is_no_work(make: Make, stub: Stub) -> None:
    assert await make().check_all([]) == {}


async def test_no_log_and_no_error_has_an_address(
    make: Make, stub: Stub, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="prooflead")
    checks = make()
    stub.answers = {ASHA: httpx2.ConnectError(f"cannot send {ASHA}")}
    stub.answer = httpx2.Response(500, json={"error": "ravi@beta.example"})
    await checks.check_all([ASHA, "ravi@beta.example", "third@c.example"])
    logged = " ".join(str(vars(record)) for record in caplog.records)
    assert caplog.records
    assert not any(word in logged.lower() for word in ("asha", "ravi", "acme", "beta"))
    assert "secret-key" not in repr(checks.reacher)


# Settings


async def test_without_a_url_the_result_is_unknown_at_once(
    make_settings: Callable[..., Settings], database: Database
) -> None:
    async with httpx2.AsyncClient() as http:
        checks = email.email_check(make_settings(), database, CIPHER, http)
        assert isinstance(checks, NoEmailCheck)
        assert await checks.check(ASHA) == Status.unknown
        assert await checks.check_all([ASHA]) == {ASHA: Check(Status.unknown)}
        assert (await checks.check_all([ASHA]))[ASHA].final
        ready = make_settings(reacher_url="https://reacher.example", reacher_key="k")
        assert isinstance(email.email_check(ready, database, CIPHER, http), EmailChecks)


@pytest.mark.parametrize("url", ["reacher", "ftp://reacher.example", "http://", "file:///etc"])
def test_a_bad_url_stops_the_start(make_settings: Callable[..., Settings], url: str) -> None:
    with pytest.raises(ValidationError, match="PL_REACHER_URL"):
        make_settings(reacher_url=url)


def test_a_key_needs_a_url(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(ValidationError, match="PL_REACHER_URL") as raised:
        make_settings(reacher_key="secret-key")
    assert "secret-key" not in str(raised.value)


def test_no_status_says_verified() -> None:
    from prooflead.checks.mx import Provider
    from prooflead.checks.phone import LineType

    words = [str(word) for kind in (Status, Wait, Provider, LineType) for word in kind]
    assert not any("verif" in word.lower() for word in words)
