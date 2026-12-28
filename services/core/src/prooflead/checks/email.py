"""The status of an email address, from a Reacher server (POST /v1/check_email).

`check_all` never waits for a long time. An address with a `retry_at` time has no final status, and
the caller can ask again after that time. All limits are in PostgreSQL, so they are for all
processes together: 2 calls at a time for one mail domain, the circuit breaker and the daily budget.
The tables have only keyed hashes. No log and no error has an address.
"""

import asyncio
import logging
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from typing import Any, Protocol

import httpx2
from sqlalchemy import text

from prooflead.config import Settings
from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.imports.normalise import host_name
from prooflead.jobs import WORKER

log = logging.getLogger("prooflead.checks")

GOOD_FOR = timedelta(days=30)
# A later check can give a result, so an unknown status does not stay for 30 days.
UNKNOWN_FOR = timedelta(days=1)
CALL_SECONDS = 60
CALLS = 3  # One call and two retries for a fault of one address.
AT_ONCE = 10  # Calls of one process.
DOMAIN_SLOTS = 2
SLOT_WAIT_SECONDS = 1
SLOT_LEASE = timedelta(seconds=CALLS * CALL_SECONDS + 30)
GREYLIST_WAIT = timedelta(minutes=15)
GREYLIST_RETRIES = 3
FAILURES = 5  # The breaker opens after this number of faults without a good answer.
LONGEST_OPEN_SECONDS = 3600
DAILY_BUDGET = 20_000


class Status(StrEnum):
    """The words that a customer sees."""

    deliverable = "Deliverable"
    risky = "Risky"
    undeliverable = "Undeliverable"
    unknown = "Unknown"


class Wait(StrEnum):
    """Why an address has no final status."""

    greylisted = "greylisted"
    outage = "outage"
    budget = "budget"
    busy = "busy"


@dataclass(frozen=True)
class Check:
    status: Status
    checked_at: datetime | None = None
    retry_at: datetime | None = None
    wait: Wait | None = None
    catch_all: bool = False

    @property
    def final(self) -> bool:
        return self.retry_at is None


class EmailCheck(Protocol):
    async def check(self, address: str) -> Status: ...

    async def check_all(
        self, addresses: Iterable[str], seconds: float = 600
    ) -> dict[str, Check]: ...


class NoEmailCheck:
    """There is no Reacher server."""

    async def check(self, address: str) -> Status:
        return Status.unknown

    async def check_all(self, addresses: Iterable[str], seconds: float = 600) -> dict[str, Check]:
        return {address: Check(Status.unknown) for address in addresses}


# The adapter


class ServiceDown(Exception):
    """Reacher does not answer, refuses our key or has too much work."""


class AddressFault(Exception):
    """Reacher gives an error for this address."""

    def __init__(self, kind: str, counts: bool = True) -> None:
        super().__init__(kind)
        # An error 400 shows that the service works.
        self.counts = counts


@dataclass(frozen=True)
class Answer:
    status: Status
    catch_all: bool = False
    greylisted: bool = False


_STATUS = {
    "safe": Status.deliverable,
    "risky": Status.risky,
    "invalid": Status.undeliverable,
    "unknown": Status.unknown,
}
_GREY_WORDS = ("greylist", "graylist", "grey-list", "gray-list", "postgrey")


def _greylisted(smtp: dict[str, Any]) -> bool:
    """True if the mail server says "not now". Reacher gives the SMTP reply as an error text."""
    error = smtp.get("error")
    message = str(error.get("message", "")).lower() if isinstance(error, dict) else ""
    return "transient: 4" in message or any(word in message for word in _GREY_WORDS)


class Reacher:
    def __init__(self, http: httpx2.AsyncClient, url: str, key: str = "") -> None:
        self._http = http
        self._url = f"{url.rstrip('/')}/v1/check_email"
        self._headers = {"x-reacher-secret": key} if key else {}

    async def ask(self, address: str) -> Answer:
        try:
            # The time limit of the client starts again with each part of an answer.
            async with asyncio.timeout(CALL_SECONDS):
                response = await self._http.post(
                    self._url,
                    json={"to_email": address},
                    headers=self._headers,
                    timeout=CALL_SECONDS,
                )
        except (httpx2.ReadTimeout, TimeoutError):
            raise AddressFault("timeout") from None
        except httpx2.HTTPError as error:
            raise ServiceDown(type(error).__name__) from None
        code = response.status_code
        if code == 400:
            raise AddressFault("400", counts=False)
        if code == 500:
            raise AddressFault("500")
        if code != 200:
            raise ServiceDown(str(code))
        try:
            body = response.json()
            status = _STATUS[body["is_reachable"]]
        except (ValueError, KeyError, TypeError):
            raise AddressFault("answer") from None
        smtp = body.get("smtp")
        smtp = smtp if isinstance(smtp, dict) else {}
        return Answer(
            status,
            catch_all=smtp.get("is_catch_all") is True,
            greylisted=status == Status.unknown and _greylisted(smtp),
        )


# The service

_STORED = text(
    "SELECT digest, status, catch_all, checked_at, retry_at, retries FROM core.email_checks"
    " WHERE digest = ANY(CAST(:digests AS bytea[]))"
)
_SAVE = text(
    "INSERT INTO core.email_checks (digest, status, catch_all, checked_at, retry_at, retries)"
    " VALUES (:digest, :status, :catch_all, :now, :retry_at, :retries)"
    " ON CONFLICT (digest) DO UPDATE SET status = excluded.status,"
    " catch_all = excluded.catch_all, checked_at = excluded.checked_at,"
    " retry_at = excluded.retry_at, retries = excluded.retries"
)
_TAKE = text(
    "INSERT INTO core.mail_slots AS s (domain, slot, holder, until)"
    " VALUES (:domain, :slot, :holder, :until)"
    " ON CONFLICT (domain, slot) DO UPDATE SET holder = excluded.holder, until = excluded.until"
    " WHERE s.until <= :now RETURNING slot"
)
_GIVE_BACK = text(
    "DELETE FROM core.mail_slots WHERE domain = :domain AND slot = :slot AND holder = :holder"
)
# After the wait of the breaker, one call tests the service. The others wait for its result.
_START = text(
    "UPDATE core.check_service SET day = :day,"
    " used = CASE WHEN day = :day THEN used ELSE 0 END + 1,"
    " open_until = CASE WHEN open_until IS NOT NULL"
    "  THEN CAST(:test_until AS timestamptz) END"
    " WHERE (open_until IS NULL OR open_until <= :now) AND (day <> :day OR used < :budget)"
    " RETURNING open_until IS NOT NULL"
)
_FAILED = text(
    "UPDATE core.check_service SET failures = failures + 1,"
    " openings = openings + CASE WHEN {opens} THEN 1 ELSE 0 END,"
    " open_until = CASE WHEN {opens} THEN CAST(:now AS timestamptz)"
    "  + make_interval(secs => least(60 * 2 ^ least(openings, 10), :longest))"
    "  ELSE open_until END"
    " RETURNING open_until, openings".replace(
        "{opens}", "(:test OR (open_until IS NULL AND failures + 1 >= :limit))"
    )
)
_WORKED = text(
    "UPDATE core.check_service SET failures = 0, openings = 0, open_until = NULL"
    " WHERE failures > 0 OR open_until IS NOT NULL"
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


class EmailChecks:
    def __init__(
        self,
        database: Database,
        cipher: ContactCipher,
        reacher: Reacher,
        clock: Callable[[], datetime] = _utc_now,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        daily: int = DAILY_BUDGET,
        kind: str = "email",
    ) -> None:
        """Results of a different `kind` have other hashes, so no record finds them."""
        self.database = database
        self.reacher = reacher
        self._cipher = cipher
        self._clock = clock
        self._sleep = sleep
        self._daily = daily
        self._kind = kind
        self._room = asyncio.Semaphore(AT_ONCE)
        self._warned: date | None = None

    async def check(self, address: str) -> Status:
        return (await self.check_all([address]))[address].status

    async def stored(self, addresses: Iterable[str]) -> dict[str, Check]:
        """The results that are not too old, without a call."""
        wanted = {address: self._digest(address) for address in addresses}
        found = await self._read(list(set(wanted.values())))
        return {address: found[digest] for address, digest in wanted.items() if digest in found}

    async def check_all(self, addresses: Iterable[str], seconds: float = 600) -> dict[str, Check]:
        """One result for each address. No new call starts after `seconds`."""
        end = self._clock() + timedelta(seconds=seconds)
        spellings: dict[bytes, list[str]] = defaultdict(list)
        for address in dict.fromkeys(addresses):
            spellings[self._digest(address)].append(address)
        found = await self._read(list(spellings))
        waiting: dict[str, list[tuple[bytes, str]]] = defaultdict(list)
        for digest, (address, *_) in spellings.items():
            if digest in found:
                continue
            local, _, host = address.strip().rpartition("@")
            domain = host_name(host)
            if domain is None or not local or any(char.isspace() for char in local):
                found[digest] = Check(Status.undeliverable, self._clock())
            else:
                waiting[domain].append((digest, address.strip()))

        async def work(domain: bytes, left: list[tuple[bytes, str]]) -> None:
            while left:
                digest, address = left.pop(0)
                found[digest] = await self._in_a_slot(domain, digest, address, end)

        async with asyncio.TaskGroup() as group:
            for domain, left in waiting.items():
                for _ in range(min(DOMAIN_SLOTS, len(left))):
                    group.create_task(work(self._cipher.digest("mail_domain", domain), left))
        return {address: found[digest] for digest, same in spellings.items() for address in same}

    def _digest(self, address: str) -> bytes:
        # The match key of a record has the same form (imports/normalise.py).
        return self._cipher.digest(self._kind, address.strip().lower())

    async def forget(self, addresses: Iterable[str]) -> None:
        """Removes the results of these addresses."""
        async with self.database.session(WORKER) as session:
            await session.execute(
                text("DELETE FROM core.email_checks WHERE digest = ANY(CAST(:digests AS bytea[]))"),
                {"digests": [self._digest(address) for address in addresses]},
            )

    async def _rows(self, digests: Sequence[bytes]) -> dict[bytes, Any]:
        async with self.database.session(WORKER) as session:
            rows = await session.execute(_STORED, {"digests": digests})
            return {row.digest: row for row in rows}

    def _usable(self, row: Any) -> Check | None:
        now, status = self._clock(), Status(row.status)
        if row.retry_at is not None:
            if now >= row.retry_at:
                return None
            return Check(status, row.checked_at, row.retry_at, Wait.greylisted)
        if row.checked_at <= now - (UNKNOWN_FOR if status == Status.unknown else GOOD_FOR):
            return None
        return Check(status, row.checked_at, catch_all=row.catch_all)

    async def _read(self, digests: Sequence[bytes]) -> dict[bytes, Check]:
        rows = await self._rows(digests) if digests else {}
        found = {digest: self._usable(row) for digest, row in rows.items()}
        return {digest: check for digest, check in found.items() if check is not None}

    async def _in_a_slot(self, domain: bytes, digest: bytes, address: str, end: datetime) -> Check:
        while (now := self._clock()) < end:
            async with self._room, self._slot(domain) as mine:
                if mine:
                    return await self._one(digest, address)
            await self._sleep(SLOT_WAIT_SECONDS)
        return Check(Status.unknown, None, now + timedelta(minutes=1), Wait.busy)

    @asynccontextmanager
    async def _slot(self, domain: bytes) -> AsyncIterator[bool]:
        holder, now, taken = uuid.uuid4(), self._clock(), None
        for slot in range(1, DOMAIN_SLOTS + 1):
            values = {"domain": domain, "slot": slot, "holder": holder}
            async with self.database.session(WORKER) as session:
                taken = await session.scalar(
                    _TAKE, values | {"now": now, "until": now + SLOT_LEASE}
                )
            if taken is not None:
                break
        try:
            yield taken is not None
        finally:
            if taken is not None:
                async with self.database.session(WORKER) as session:
                    await session.execute(
                        _GIVE_BACK, {"domain": domain, "slot": taken, "holder": holder}
                    )

    async def _one(self, digest: bytes, address: str) -> Check:
        # A different process can have the result by now.
        row = (await self._rows([digest])).get(digest)
        if row is not None and (known := self._usable(row)) is not None:
            return known
        for _ in range(CALLS):
            test = await self._start()
            if isinstance(test, Check):
                return test
            try:
                answer = await self.reacher.ask(address)
            except ServiceDown as error:
                log.warning("email check failed", extra={"error": str(error)})
                until = await self._failed(test)
                return self._outage(until or self._clock() + timedelta(minutes=1))
            except AddressFault as error:
                log.warning("email check gave an error", extra={"error": str(error)})
                if not error.counts:
                    await self._worked()
                elif until := await self._failed(test):
                    return self._outage(until)
                continue
            await self._worked()
            retries = row.retries if row is not None and row.retry_at is not None else 0
            if answer.greylisted and retries < GREYLIST_RETRIES:
                return await self._save(digest, answer, retries + 1)
            return await self._save(digest, answer)
        return await self._save(digest, Answer(Status.unknown))

    @staticmethod
    def _outage(until: datetime) -> Check:
        return Check(Status.unknown, None, until, Wait.outage)

    async def _save(self, digest: bytes, answer: Answer, retries: int = 0) -> Check:
        now = self._clock()
        retry_at = now + GREYLIST_WAIT if retries else None
        async with self.database.session(WORKER) as session:
            await session.execute(
                _SAVE,
                {
                    "digest": digest,
                    "status": str(answer.status),
                    "catch_all": answer.catch_all,
                    "now": now,
                    "retry_at": retry_at,
                    "retries": retries,
                },
            )
        wait = Wait.greylisted if retries else None
        return Check(answer.status, now, retry_at, wait, answer.catch_all)

    async def _start(self) -> bool | Check:
        """Counts one call. True: this call tests the service after an outage."""
        now = self._clock()
        today = now.astimezone(UTC).date()
        async with self.database.session(WORKER) as session:
            test = await session.scalar(
                _START,
                {
                    "now": now,
                    "day": today,
                    "budget": self._daily,
                    "test_until": now + timedelta(seconds=CALL_SECONDS + 30),
                },
            )
            if test is not None:
                return bool(test)
            until = await session.scalar(text("SELECT open_until FROM core.check_service"))
        if until is not None and until > now:
            return self._outage(until)
        if self._warned != today:
            self._warned = today
            log.error("the daily budget of email checks is used", extra={"budget": self._daily})
        tomorrow = datetime.combine(today + timedelta(days=1), time(), UTC)
        return Check(Status.unknown, None, tomorrow, Wait.budget)

    async def _failed(self, test: bool) -> datetime | None:
        """Counts one fault. The result is the end of the wait if the breaker is open."""
        now = self._clock()
        values = {"now": now, "test": test, "limit": FAILURES, "longest": LONGEST_OPEN_SECONDS}
        async with self.database.session(WORKER) as session:
            row = (await session.execute(_FAILED, values)).one()
        until: datetime | None = row.open_until
        if until is not None:
            log.error("email checks stopped for a time", extra={"openings": row.openings})
        return until

    async def _worked(self) -> None:
        async with self.database.session(WORKER) as session:
            await session.execute(_WORKED)


def email_check(
    settings: Settings, database: Database, cipher: ContactCipher, http: httpx2.AsyncClient
) -> EmailCheck:
    """The check for these settings. Make `http` with trust_env=False."""
    if not settings.reacher_url:
        return NoEmailCheck()
    key = settings.reacher_key.get_secret_value()
    return EmailChecks(database, cipher, Reacher(http, settings.reacher_url, key))
