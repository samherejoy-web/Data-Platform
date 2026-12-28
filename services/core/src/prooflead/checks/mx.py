"""The email provider of a company domain, from its MX records.

`core.mail_domains` has one row for each company domain. A trigger on core.companies makes the row,
and it copies the stored provider into each company that a load writes. `refresh` asks the DNS and
then writes the companies again. Their change goes to the search index through the index queue.
"""

import asyncio
import logging
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from enum import StrEnum

import dns.asyncresolver
import dns.exception
import dns.resolver
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from prooflead.db import Database
from prooflead.imports.normalise import host_name
from prooflead.jobs import WORKER

log = logging.getLogger("prooflead.checks")

GOOD_FOR = timedelta(days=30)
RETRY_AFTER = timedelta(hours=1)
LOOKUP_SECONDS = 5
LOOKUPS_AT_ONCE = 20


class Provider(StrEnum):
    """The names that a customer sees. A gateway can hide the real provider."""

    google = "Google Workspace"
    microsoft = "Microsoft 365"
    zoho = "Zoho"
    yahoo = "Yahoo"
    proton = "Proton"
    rediffmail = "Rediffmail Pro"
    amazon = "Amazon WorkMail"
    proofpoint = "Proofpoint"
    mimecast = "Mimecast"
    barracuda = "Barracuda"
    other = "Other"
    none = "None"  # The domain has no mail server.
    unknown = "Unknown"  # The DNS gave no result. This is never stored.


GATEWAYS = frozenset({Provider.proofpoint, Provider.mimecast, Provider.barracuda})

# The end of the name of a mail server.
_ENDS = {
    Provider.google: "google.com googlemail.com",
    Provider.microsoft: "mail.protection.outlook.com mx.microsoft"
    " mail.protection.partner.outlook.cn mail.protection.office365.us",
    Provider.zoho: "zoho.com zoho.in zoho.eu zoho.com.au zoho.jp zoho.sa zoho.uk zoho.com.cn"
    " zohocloud.ca zohomail.com",
    Provider.yahoo: "yahoodns.net yahoo.com",
    Provider.proton: "protonmail.ch",
    Provider.rediffmail: "rediffmailpro.com",
    Provider.proofpoint: "pphosted.com ppe-hosted.com gpphosted.com",
    Provider.mimecast: "mimecast.com mimecast.co.za mimecast-offshore.com",
    Provider.barracuda: "barracudanetworks.com",
}
_PROVIDERS = {end: provider for provider, ends in _ENDS.items() for end in ends.split()}
_AMAZON = re.compile(r"inbound-smtp\.[a-z0-9-]+\.amazonaws\.com")


def _of_host(host: str) -> Provider:
    if _AMAZON.fullmatch(host):
        return Provider.amazon
    labels = host.split(".")
    ends = (".".join(labels[start:]) for start in range(len(labels)))
    return next((_PROVIDERS[end] for end in ends if end in _PROVIDERS), Provider.other)


def provider_of(servers: Iterable[tuple[int, str]]) -> Provider:
    """The provider of the first server with a known name. Each server has its preference."""
    found = [(level, host.lower().rstrip(".")) for level, host in servers]
    # The name "." says that the domain accepts no mail (RFC 7505).
    known = [(level, _of_host(host)) for level, host in found if host]
    if not known:
        return Provider.none
    named = [
        (level, provider not in GATEWAYS, provider)
        for level, provider in known
        if provider != Provider.other
    ]
    return min(named)[2] if named else Provider.other


_CLAIM = text(
    "UPDATE core.mail_domains SET next_check_at = :retry WHERE domain IN ("
    " SELECT domain FROM core.mail_domains WHERE next_check_at <= :now"
    " ORDER BY next_check_at LIMIT :limit FOR UPDATE SKIP LOCKED) RETURNING domain"
)
_STORE = text(
    "INSERT INTO core.mail_domains AS m (domain, provider, gateway, checked_at, next_check_at,"
    " applied) VALUES (:domain, :provider, :gateway, :now, :next, false)"
    " ON CONFLICT (domain) DO UPDATE SET provider = excluded.provider, gateway = excluded.gateway,"
    " checked_at = excluded.checked_at, next_check_at = excluded.next_check_at,"
    " applied = m.applied AND m.provider IS NOT DISTINCT FROM excluded.provider"
)
# The lock of the loads (imports/load.py). A load that runs now can write a company with the old
# provider, and this transaction cannot see that company before the load commits.
_LOAD_LOCK = text("SELECT pg_advisory_xact_lock(7266003)")


def _utc_now() -> datetime:
    return datetime.now(UTC)


class MailProviders:
    def __init__(
        self,
        database: Database,
        resolver: dns.asyncresolver.Resolver,
        clock: Callable[[], datetime] = _utc_now,
        seconds: float = LOOKUP_SECONDS,
    ) -> None:
        self._database = database
        self._resolver = resolver
        self._clock = clock
        self._seconds = seconds

    async def provider(self, domain: str) -> Provider:
        """The stored provider, or a new look-up if the stored one is older than 30 days."""
        return await self._find(domain, keep=True)

    async def peek(self, domain: str) -> Provider:
        """The same answer, but a new result is not stored."""
        return await self._find(domain, keep=False)

    async def _find(self, domain: str, keep: bool) -> Provider:
        name = host_name(domain)
        if name is None:
            return Provider.unknown
        async with self._database.session(WORKER) as session:
            query = text("SELECT provider, checked_at FROM core.mail_domains WHERE domain = :name")
            row = (await session.execute(query, {"name": name})).one_or_none()
        old = Provider(row.provider) if row and row.provider else Provider.unknown
        if old != Provider.unknown and row and row.checked_at > self._clock() - GOOD_FOR:
            return old
        found = await self._look_up(name)
        if found == Provider.unknown:
            return old
        if keep:
            await self._store(name, found)
        return found

    async def refresh(self, limit: int = 100) -> int:
        """Looks up the next domains. The result is the number of domains."""
        now = self._clock()
        async with self._database.session(WORKER) as session:
            # The new time is also a claim, so no other worker takes these domains.
            values = {"now": now, "retry": now + RETRY_AFTER, "limit": limit}
            domains = list(await session.scalars(_CLAIM, values))
        room = asyncio.Semaphore(LOOKUPS_AT_ONCE)

        async def one(domain: str) -> bool:
            # The domain comes from a file, so it can be any text.
            name = host_name(domain)
            async with room:
                found = await self._look_up(name) if name else Provider.unknown
            if found == Provider.unknown:
                return False
            await self._store(domain, found)
            return True

        done = await asyncio.gather(*(one(domain) for domain in domains))
        if missing := done.count(False):
            log.warning("mail domains without a result", extra={"count": missing})
        await self._apply()
        return len(domains)

    async def _look_up(self, name: str) -> Provider:
        try:
            # The resolver has the same limit, but it checks the time only between its steps.
            async with asyncio.timeout(self._seconds + 1):
                # The last dot stops a search in the local domains of this server.
                answer = await self._resolver.resolve(
                    f"{name}.", "MX", lifetime=self._seconds, search=False
                )
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return Provider.none
        except (dns.exception.DNSException, OSError, TimeoutError):
            return Provider.unknown
        return provider_of((item.preference, item.exchange.to_text()) for item in answer)

    async def _store(self, domain: str, found: Provider) -> None:
        now = self._clock()
        try:
            async with self._database.session(WORKER) as session:
                # A dry run of an import can keep a new domain locked for some minutes.
                await session.execute(text("SET LOCAL lock_timeout = '2s'"))
                await session.execute(
                    _STORE,
                    {
                        "domain": domain,
                        "provider": str(found),
                        "gateway": found in GATEWAYS,
                        "now": now,
                        "next": now + GOOD_FOR,
                    },
                )
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != "55P03":  # lock_not_available
                raise
            log.warning("mail domain not stored")

    async def _apply(self, limit: int = 100) -> None:
        """Copies the changed providers to the companies."""
        async with self._database.session(WORKER) as session:
            query = text("SELECT 1 FROM core.mail_domains WHERE NOT applied LIMIT 1")
            if await session.scalar(query) is None:
                return
        while True:
            async with self._database.session(WORKER) as session:
                await session.execute(_LOAD_LOCK)
                domains = list(
                    await session.scalars(
                        text(
                            "UPDATE core.mail_domains SET applied = true WHERE domain IN"
                            " (SELECT domain FROM core.mail_domains WHERE NOT applied"
                            " LIMIT :limit FOR UPDATE) RETURNING domain"
                        ),
                        {"limit": limit},
                    )
                )
                # The trigger of the table sets the provider.
                await session.execute(
                    text(
                        "UPDATE core.companies SET domain = domain"
                        " WHERE domain = ANY(CAST(:domains AS text[])) AND status = 'active'"
                    ),
                    {"domains": domains},
                )
            if len(domains) < limit:
                return
