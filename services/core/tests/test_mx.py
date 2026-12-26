"""The email provider of a company domain. The DNS server is a stub on this machine."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import cast

import dns.asyncresolver
import dns.flags
import dns.message
import dns.rcode
import dns.rrset
import pytest
import test_index
import test_load
from conftest import DatabaseUrls, run_as
from sqlalchemy import text
from test_index import Index
from test_load import ASHA, Kit

from prooflead.checks.mx import GATEWAYS, MailProviders, Provider, provider_of
from prooflead.db import Database
from prooflead.fields.models import Entity
from prooflead.fields.seed import starting_fields
from prooflead.jobs import WORKER
from prooflead.search.filters import can_filter
from prooflead.worker import find_providers

kit = test_load.kit  # The fixtures.
index = test_index.index

NOW = datetime(2026, 12, 26, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("aspmx.l.google.com", "Google Workspace"),
        ("ASPMX2.GoogleMail.com.", "Google Workspace"),
        ("smtp.google.com", "Google Workspace"),
        ("acme-example.mail.protection.outlook.com", "Microsoft 365"),
        ("acme-example.a-v1.mx.microsoft", "Microsoft 365"),
        ("mx.zoho.com", "Zoho"),
        ("mx2.zoho.in", "Zoho"),
        ("mx.zoho.com.au", "Zoho"),
        ("mta5.am0.yahoodns.net", "Yahoo"),
        ("mx1.biz.mail.yahoo.com", "Yahoo"),
        ("mail.protonmail.ch", "Proton"),
        ("mail.rediffmailpro.com", "Rediffmail Pro"),
        ("inbound-smtp.us-east-1.amazonaws.com", "Amazon WorkMail"),
        ("mxa-001.pphosted.com", "Proofpoint"),
        ("mx1-us1.ppe-hosted.com", "Proofpoint"),
        ("eu-smtp-inbound-1.mimecast.com", "Mimecast"),
        ("za-smtp-inbound-1.mimecast.co.za", "Mimecast"),
        ("je-smtp-inbound-1.mimecast-offshore.com", "Mimecast"),
        ("d123.ess.barracudanetworks.com", "Barracuda"),
        ("mail.acme.example", "Other"),
        # The end of the name must be a full label.
        ("notgoogle.com", "Other"),
        ("google.com.evil.example", "Other"),
        ("s3.us-east-1.amazonaws.com", "Other"),
    ],
)
def test_the_name_of_a_mail_server_gives_the_provider(host: str, expected: str) -> None:
    assert provider_of([(10, host)]) == expected


def test_the_first_server_decides() -> None:
    google, gateway = "aspmx.l.google.com", "mxa-1.pphosted.com"
    assert provider_of([(20, gateway), (10, google)]) == Provider.google
    assert provider_of([(10, google), (5, gateway)]) == Provider.proofpoint
    # At the same level, the gateway wins, in each order.
    assert provider_of([(10, google), (10, gateway)]) == Provider.proofpoint
    assert provider_of([(10, "a.acme.example"), (20, google)]) == Provider.google


def test_no_server_and_the_null_server() -> None:
    assert provider_of([]) == Provider.none
    assert provider_of([(0, ".")]) == Provider.none
    assert GATEWAYS == {Provider.proofpoint, Provider.mimecast, Provider.barracuda}


class StubDns(asyncio.DatagramProtocol):
    """Answers MX questions. `records` has the hosts, or a fault, for each domain."""

    def __init__(self) -> None:
        self.records: dict[str, list[tuple[int, str]] | str] = {}
        self.asked: list[str] = []

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        assert isinstance(transport, asyncio.DatagramTransport)
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        query = dns.message.from_wire(data)
        question = query.question[0]
        domain = question.name.to_text().rstrip(".")
        self.asked.append(domain)
        found = self.records.get(domain, "NXDOMAIN")
        if found == "silent":
            return
        answer = dns.message.make_response(query)
        answer.flags |= dns.flags.RA
        if isinstance(found, str):
            answer.set_rcode(dns.rcode.from_text(found))
        elif found:
            lines = [f"{level} {host.rstrip('.')}." for level, host in found]
            answer.answer.append(dns.rrset.from_text(question.name, 300, "IN", "MX", *lines))
        self.transport.sendto(answer.to_wire(), addr)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def add(self, **time: float) -> None:
        self.now += timedelta(**time)


@pytest.fixture
async def stub() -> AsyncIterator[StubDns]:
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.create_datagram_endpoint(StubDns, local_addr=("127.0.0.1", 0))
    yield protocol
    transport.close()


@pytest.fixture
def clock() -> Clock:
    return Clock()


Make = Callable[[Database], MailProviders]


@pytest.fixture
def make(stub: StubDns, clock: Clock) -> Make:
    resolver = dns.asyncresolver.Resolver(configure=False)
    resolver.nameservers = ["127.0.0.1"]
    resolver.port = stub.transport.get_extra_info("sockname")[1]
    return lambda database: MailProviders(database, resolver, clock=clock, seconds=0.3)


@pytest.fixture
async def checks(database: Database, database_urls: DatabaseUrls, make: Make) -> MailProviders:
    await run_as(database_urls.superuser, "TRUNCATE core.mail_domains")
    return make(database)


async def test_the_result_is_good_for_30_days(
    checks: MailProviders, stub: StubDns, clock: Clock
) -> None:
    stub.records["acme.example"] = [(10, "mx.zoho.in")]
    assert await checks.provider("Acme.Example.") == Provider.zoho
    stub.records["acme.example"] = [(1, "smtp.google.com")]
    clock.add(days=29, hours=23)
    assert await checks.provider("acme.example") == Provider.zoho
    assert stub.asked == ["acme.example"]
    clock.add(hours=2)
    assert await checks.provider("acme.example") == Provider.google


async def test_no_mail_server_gives_none(checks: MailProviders, stub: StubDns) -> None:
    stub.records["empty.example"] = []
    assert await checks.provider("empty.example") == Provider.none
    assert await checks.provider("missing.example") == Provider.none


@pytest.mark.parametrize("fault", ["SERVFAIL", "REFUSED", "silent"])
async def test_a_fault_of_the_dns_is_not_a_result(
    checks: MailProviders, stub: StubDns, fault: str, clock: Clock
) -> None:
    stub.records["acme.example"] = fault
    started = time.monotonic()
    assert await checks.provider("acme.example") == Provider.unknown
    assert time.monotonic() - started < 2
    stub.records["acme.example"] = [(10, "mx.zoho.in")]
    assert await checks.provider("acme.example") == Provider.zoho
    # The old result is better than no result.
    clock.add(days=31)
    stub.records["acme.example"] = fault
    assert await checks.provider("acme.example") == Provider.zoho


@pytest.mark.parametrize(
    "domain",
    ["", ".", "localhost", "127.0.0.1", "a b.example", "x" * 64 + ".example", "a..example",
     "acme.example/path", "acme.example\n", "\\000.example", "a." * 130 + "example"],
)  # fmt: skip
async def test_a_bad_domain_makes_no_question(
    checks: MailProviders, stub: StubDns, domain: str
) -> None:
    assert await checks.provider(domain) == Provider.unknown
    assert stub.asked == []


async def test_the_worker_fills_the_companies(kit: Kit, make: Make, stub: StubDns) -> None:
    await run_as(kit.urls.superuser, "TRUNCATE core.mail_domains")
    checks = make(kit.database)
    stub.records["acme.example"] = [(10, "mxa-1.pphosted.com")]
    await kit.load(ASHA)
    assert "email_provider" not in (await kit.companies())[0]
    assert await checks.refresh() == 1
    [company] = await kit.companies()
    # A gateway shows its own name.
    assert (company["email_provider"], company["email_gateway"]) == ("Proofpoint", "Proofpoint")
    assert await checks.refresh() == 0
    # A new load makes the record again from its sources. The provider must stay.
    await kit.load(ASHA | {"employees": "20", "city": "Mumbai"})
    [company] = await kit.companies()
    assert company["email_provider"] == "Proofpoint"
    assert stub.asked == ["acme.example"]


async def test_the_provider_belongs_to_the_company_domain(
    kit: Kit, make: Make, stub: StubDns
) -> None:
    await run_as(kit.urls.superuser, "TRUNCATE core.mail_domains")
    checks = make(kit.database)
    stub.records["acme.example"] = [(10, "mx.zoho.in")]
    await kit.load(ASHA | {"primary_email": "asha@gmail.com"})
    await checks.refresh()
    assert stub.asked == ["acme.example"]


async def test_a_fault_waits_one_hour_and_keeps_the_provider(
    kit: Kit, make: Make, stub: StubDns, clock: Clock
) -> None:
    await run_as(kit.urls.superuser, "TRUNCATE core.mail_domains")
    checks = make(kit.database)
    stub.records["acme.example"] = [(10, "mx.zoho.in")]
    await kit.load(ASHA)
    await checks.refresh()
    clock.add(days=31)
    stub.records["acme.example"] = "SERVFAIL"
    assert await checks.refresh() == 1
    assert await checks.refresh() == 0
    assert (await kit.companies())[0]["email_provider"] == "Zoho"
    clock.add(minutes=61)
    stub.records["acme.example"] = [(1, "smtp.google.com")]
    assert await checks.refresh() == 1
    [company] = await kit.companies()
    assert company["email_provider"] == "Google Workspace"
    assert "email_gateway" not in company


async def test_two_workers_ask_one_time(kit: Kit, make: Make, stub: StubDns) -> None:
    await run_as(kit.urls.superuser, "TRUNCATE core.mail_domains")
    rows = [
        ASHA | {"company_name": f"Company {n}", "domain": f"c{n}.example",
                "primary_email": f"asha@c{n}.example"}
        for n in range(30)
    ]  # fmt: skip
    await kit.load(*rows)
    first, second = make(kit.database), make(kit.database)
    while sum(await asyncio.gather(first.refresh(), second.refresh())):
        pass
    assert sorted(stub.asked) == sorted(f"c{n}.example" for n in range(30))
    assert {company["email_provider"] for company in await kit.companies()} == {"None"}


async def test_a_new_provider_reaches_the_search_index(
    index: Index, make: Make, stub: StubDns
) -> None:
    await run_as(index.kit.urls.superuser, "TRUNCATE core.mail_domains")
    await index.kit.load(ASHA)
    await index.copy()
    stub.records["acme.example"] = [(1, "smtp.google.com")]
    await make(index.database).refresh()
    await index.copy()
    for name in ("companies", "people"):
        [found] = (await index.all(name)).values()
        assert found["email_provider"] == "Google Workspace"
        assert "email_provider" in found["known"]


def test_the_provider_is_a_filter_and_an_export_field() -> None:
    [field] = [field for field in starting_fields() if field.key == "email_provider"]
    assert can_filter(field)
    assert field.exportable and field.visible and field.entity == Entity.company


async def test_a_stored_result_does_not_wait_for_an_import(
    checks: MailProviders, stub: StubDns, database_urls: DatabaseUrls
) -> None:
    """A dry run can keep a new domain locked for some minutes."""
    stub.records["acme.example"] = [(10, "mx.zoho.in")]
    other = Database(database_urls.app)
    try:
        async with other.session(WORKER) as session:
            await session.execute(
                text("INSERT INTO core.mail_domains (domain) VALUES ('acme.example')")
            )
            async with asyncio.timeout(10):
                assert await checks.provider("acme.example") == Provider.zoho
    finally:
        await other.dispose()


async def test_a_log_has_no_domain(
    checks: MailProviders, stub: StubDns, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG, logger="prooflead")
    stub.records["acme.example"] = "SERVFAIL"
    await checks.provider("acme.example")
    assert "acme" not in " ".join(str(vars(record)) for record in caplog.records)


async def test_the_worker_continues_after_a_fault(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("prooflead.worker.FAULT_SECONDS", 0)
    calls = 0
    enough = asyncio.Event()

    class Broken:
        async def refresh(self) -> int:
            nonlocal calls
            calls += 1
            if calls == 3:
                enough.set()
            raise OSError("no database")

    task = asyncio.create_task(find_providers(cast(MailProviders, Broken())))
    async with asyncio.timeout(5):
        await enough.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
