"""The worker process: python -m prooflead.worker [files | rest]

Without a name, one process does all work. In the cloud, the group `files` reads the files of the
customers and has no way to the internet. The group `rest` does all other work.
"""

import asyncio
import logging
import signal
import sys
import uuid
from collections.abc import Container, Coroutine, Mapping, Sequence
from typing import Any

import dns.asyncresolver
import httpx2
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.api import keys as api_keys
from prooflead.api import oauth
from prooflead.bounces import service as bounces
from prooflead.checks.email import EmailCheck, EmailChecks, NoEmailCheck, Reacher, email_check
from prooflead.checks.mx import MailProviders
from prooflead.companies.logos import copy_logos
from prooflead.config import Settings
from prooflead.control import suppression
from prooflead.credits.changes import run_due
from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.exports.run import ExportWork, queue_due, remove_old_files
from prooflead.exports.service import RUN as EXPORT
from prooflead.fields.models import Entity
from prooflead.imports import service
from prooflead.imports.load import fill_hashes, rebuild_companies, run_batch, undo_batch
from prooflead.imports.models import Status
from prooflead.jobs import WORKER, Handler, Job, Queue, enqueue
from prooflead.listaudit import service as list_audits
from prooflead.logging import configure_logging
from prooflead.payments.providers import Providers
from prooflead.payments.service import run_due as settle_due_payments
from prooflead.payments.service import stop_due
from prooflead.reseal import RESEAL, queue_reseal, reseal
from prooflead.search.client import SearchClient
from prooflead.search.compare import CHECK, check_index, queue_check
from prooflead.search.copy import REBUILD, copy_some, needs_rebuild, rebuild_index
from prooflead.signals.adapters import SignalSource
from prooflead.signals.service import READ, queue_reads, read_source
from prooflead.storage import Storage, make_storage

log = logging.getLogger("prooflead.worker")

# The rows of one transaction. More rows are faster, but other work waits longer for the lock.
LOAD_ROWS = 4000
IDLE_SECONDS = 1
FAULT_SECONDS = 5
CREDIT_SECONDS = 60
PAYMENT_SECONDS = 60
EXPORT_SECONDS = 60
CHECK_SECONDS = 3600
# The adapters by name. The user did not select a provider yet, so there is none.
NO_SOURCES: Mapping[str, SignalSource] = {}
# The status of a batch while its job runs.
STEPS = {
    service.PROFILE: Status.profiling,
    service.DRY_RUN: Status.dry_run,
    service.RUN: Status.running,
    service.UNDO: Status.undoing,
}


def _batch(job: Job) -> uuid.UUID:
    return uuid.UUID(job.payload["batch"])


def handlers(
    database: Database,
    storage: Storage,
    cipher: ContactCipher,
    search: SearchClient | None = None,
    checks: EmailCheck | None = None,
    sources: Mapping[str, SignalSource] = NO_SOURCES,
) -> Mapping[str, Handler]:
    async def profile(job: Job) -> None:
        await service.profile_upload(database, storage, cipher, _batch(job))

    async def dry_run(job: Job) -> None:
        await run_batch(database, storage, cipher, _batch(job), dry=True)

    async def run(job: Job) -> None:
        def moved() -> None:
            job.moved = True

        await run_batch(
            database, storage, cipher, _batch(job), dry=False, chunk=LOAD_ROWS, on_progress=moved
        )

    async def undo(job: Job) -> None:
        await undo_batch(database, cipher, _batch(job))

    async def export(job: Job) -> None:
        def moved() -> None:
            job.moved = True

        work = ExportWork(database, storage, cipher, checks or NoEmailCheck())
        await work.run(uuid.UUID(job.payload["export"]), moved)

    async def change_key(job: Job) -> None:
        def moved() -> None:
            job.moved = True

        await reseal(database, cipher, moved)

    found: dict[str, Handler] = {
        RESEAL: change_key,
        EXPORT: export,
        service.PROFILE: profile,
        service.DRY_RUN: dry_run,
        service.RUN: run,
        service.UNDO: undo,
    }
    if sources:

        async def make_again(session: AsyncSession, companies: set[uuid.UUID]) -> None:
            await rebuild_companies(session, cipher, companies)

        async def read(job: Job) -> None:
            key = job.payload["source"]
            if key in sources:
                await read_source(database, make_again, key, sources[key])

        found[READ] = read
    if search is not None:

        async def rebuild(job: Job) -> None:
            await rebuild_index(database, search, cipher, Entity(job.payload["entity"]))

        async def check(job: Job) -> None:
            for entity in Entity:
                await check_index(database, search, cipher, entity)

        found[REBUILD] = rebuild
        found[CHECK] = check
    return found


def make_queue(
    database: Database,
    storage: Storage,
    cipher: ContactCipher,
    search: SearchClient | None = None,
    checks: EmailCheck | None = None,
    kinds: Container[str] | None = None,
    sources: Mapping[str, SignalSource] = NO_SOURCES,
) -> Queue:
    """`kinds` limits the jobs, so that a long job of one kind does not stop the others."""

    async def gave_up(job: Job) -> None:
        if job.kind in STEPS:
            # Without this, the page shows a step that never ends.
            await service.fail(database, _batch(job), "internal_error", STEPS[job.kind])
        if job.kind == EXPORT:
            work = ExportWork(database, storage, cipher, NoEmailCheck())
            await work.gave_up(uuid.UUID(job.payload["export"]))

    found = handlers(database, storage, cipher, search, checks, sources)
    if kinds is not None:
        found = {kind: handler for kind, handler in found.items() if kind in kinds}
    return Queue(database, found, gave_up=gave_up)


def make_bounce_queue(database: Database, cipher: ContactCipher) -> Queue:
    """A queue of its own, because an import can need hours."""

    async def process(job: Job) -> None:
        def moved() -> None:
            job.moved = True

        await bounces.process(database, cipher, uuid.UUID(job.payload["report"]), moved)

    async def gave_up(job: Job) -> None:
        await bounces.fail(database, uuid.UUID(job.payload["report"]), "internal_error")

    return Queue(database, {bounces.PROCESS: process}, gave_up=gave_up)


def make_audit_queue(
    database: Database,
    cipher: ContactCipher,
    mail: list_audits.MailServers,
    checks: list_audits.ListCheck,
    kinds: Container[str] = (list_audits.READ, list_audits.RUN),
) -> Queue:
    """A queue of its own, because the user waits for the result."""

    async def read(job: Job) -> None:
        await list_audits.read_file(database, cipher, uuid.UUID(job.payload["audit"]))

    async def run(job: Job) -> None:
        audit = uuid.UUID(job.payload["audit"])
        await list_audits.run(database, cipher, mail, checks, audit)

    async def gave_up(job: Job) -> None:
        await list_audits.fail(database, uuid.UUID(job.payload["audit"]), "internal_error")

    found = {list_audits.READ: read, list_audits.RUN: run}
    found = {kind: handler for kind, handler in found.items() if kind in kinds}
    return Queue(database, found, gave_up=gave_up)


def make_queues(
    part: str,
    database: Database,
    storage: Storage,
    cipher: ContactCipher,
    search: SearchClient | None,
    mail: list_audits.MailServers,
    checks: EmailCheck,
    list_checks: list_audits.ListCheck,
) -> list[Queue]:
    """The queues of a group. A long job stops only the other jobs of its own queue."""
    files = [
        make_queue(database, storage, cipher, kinds=STEPS),
        make_bounce_queue(database, cipher),
        make_audit_queue(database, cipher, mail, list_checks, (list_audits.READ,)),
    ]
    rest = [
        make_queue(database, storage, cipher, search, kinds={REBUILD, CHECK}),
        make_queue(database, storage, cipher, checks=checks, kinds={EXPORT}),
        make_queue(database, storage, cipher, kinds={RESEAL}),
        make_audit_queue(database, cipher, mail, list_checks, (list_audits.RUN,)),
    ]
    return {"files": files, "rest": rest, "all": files + rest}[part]


def part_of(arguments: Sequence[str]) -> str:
    match list(arguments):
        case []:
            return "all"
        case ["files" | "rest" as part]:
            return part
    raise SystemExit("Give no group, or one of these: files, rest")


async def queue_rebuilds(database: Database, search: SearchClient) -> None:
    """Queues a new index if there is none, or if it has an old form."""
    for entity in Entity:
        if await needs_rebuild(search, entity):
            async with database.session(WORKER) as session:
                await enqueue(session, REBUILD, {"entity": str(entity)}, unique=str(entity))


async def copy_records(database: Database, search: SearchClient, cipher: ContactCipher) -> None:
    """Keeps the search index equal to the records."""
    checked = False
    while True:
        try:
            if not checked:
                await queue_rebuilds(database, search)
                checked = True
            found = await copy_some(database, search, cipher)
        except Exception as error:
            log.error("copy to search failed", extra={"error": type(error).__name__})
            checked = False
            await asyncio.sleep(FAULT_SECONDS)
            continue
        if not found:
            await asyncio.sleep(IDLE_SECONDS)


async def keep_suppression(database: Database, cipher: ContactCipher) -> None:
    """Moves the records of new and ended suppression entries, and ends due entries."""
    while True:
        try:
            found = await fill_hashes(database, cipher)
            found += await suppression.match_new(database)
            await suppression.apply_due(database)
        except Exception as error:
            log.error("suppression work failed", extra={"error": type(error).__name__})
            await asyncio.sleep(FAULT_SECONDS)
            continue
        if not found:
            await asyncio.sleep(IDLE_SECONDS)


async def settle_credits(database: Database) -> None:
    """Ends old credits, and applies the credit changes that waited 24 hours."""
    while True:
        try:
            await run_due(database)
        except Exception as error:
            log.error("credit work failed", extra={"error": type(error).__name__})
        await asyncio.sleep(CREDIT_SECONDS)


async def find_providers(providers: MailProviders) -> None:
    """Keeps the email provider of each company domain."""
    while True:
        try:
            found = await providers.refresh()
        except Exception as error:
            log.error("mail domains failed", extra={"error": type(error).__name__})
            await asyncio.sleep(FAULT_SECONDS)
            continue
        if not found:
            await asyncio.sleep(IDLE_SECONDS)


async def settle_exports(database: Database, storage: Storage) -> None:
    """Starts the exports that waited, and removes the old files."""
    while True:
        try:
            await queue_due(database)
            await remove_old_files(database, storage)
        except Exception as error:
            log.error("export work failed", extra={"error": type(error).__name__})
        await asyncio.sleep(EXPORT_SECONDS)


async def check_each_night(database: Database) -> None:
    """Compares a part of the search index with the database one time each day."""
    while True:
        # The first check waits, so that a new index can fill.
        await asyncio.sleep(CHECK_SECONDS)
        try:
            await queue_check(database)
        except Exception as error:
            log.error("index check not queued", extra={"error": type(error).__name__})


async def read_signals(database: Database, sources: Mapping[str, SignalSource]) -> None:
    """Reads each source of signals one time each day."""
    while True:
        try:
            await queue_reads(database, sources)
        except Exception as error:
            log.error("signals not queued", extra={"error": type(error).__name__})
        await asyncio.sleep(CHECK_SECONDS)


async def settle_payments(database: Database, providers: Providers) -> None:
    """Gives the monthly credits, ends the plans, and stops renewals at the providers."""
    while True:
        try:
            await settle_due_payments(database)
            await stop_due(database, providers)
        except Exception as error:
            log.error("payment work failed", extra={"error": type(error).__name__})
        await asyncio.sleep(PAYMENT_SECONDS)


async def work(queue: Queue) -> None:
    while True:
        try:
            found = await queue.run_one()
        except Exception as error:
            # The database does not answer. The message can hold data, so log only the type.
            log.error("queue failed", extra={"error": type(error).__name__})
            await asyncio.sleep(FAULT_SECONDS)
            continue
        if not found:
            await asyncio.sleep(IDLE_SECONDS)


async def main(part: str) -> None:
    configure_logging()
    settings = Settings()
    cipher = settings.cipher()
    if cipher is None:
        raise SystemExit("Set PL_DATA_KEYS and PL_HASH_KEY. Run: make secrets")
    database = Database(settings.database_url)
    payments = Providers(settings)
    # Without OpenSearch, the changed records stay in their queue.
    search = None
    if settings.opensearch_url:
        search = SearchClient(
            settings.opensearch_url,
            settings.opensearch_prefix,
            shards=settings.search_shards,
            replicas=settings.search_replicas,
        )
    mail = MailProviders(database, dns.asyncresolver.Resolver())
    storage = make_storage(settings)
    http = httpx2.AsyncClient(trust_env=False)
    checks = email_check(settings, database, cipher, http)
    list_checks: list_audits.ListCheck = list_audits.NoListCheck()
    if settings.reacher_url:
        reacher = Reacher(http, settings.reacher_url, settings.reacher_key.get_secret_value())
        kind = list_audits.LIST_EMAIL
        list_checks = EmailChecks(database, cipher, reacher, kind=kind)
    queues = make_queues(part, database, storage, cipher, search, mail, checks, list_checks)
    jobs: list[Coroutine[Any, Any, None]] = [work(queue) for queue in queues]
    if part != "files":
        jobs += [
            settle_exports(database, storage),
            list_audits.tidy(database),
            api_keys.tidy(database),
            oauth.tidy(database),
            copy_logos(database, storage, http),
            find_providers(mail),
            keep_suppression(database, cipher),
            settle_credits(database),
            settle_payments(database, payments),
            work(make_queue(database, storage, cipher, kinds={READ}, sources=NO_SOURCES)),
            read_signals(database, NO_SOURCES),
        ]
        if search is not None:
            jobs.append(copy_records(database, search, cipher))
            jobs.append(check_each_night(database))
        await queue_reseal(database, cipher)
    task = asyncio.gather(*jobs)
    for name in (signal.SIGTERM, signal.SIGINT):
        # The queue gives the open job back, so a different worker can take it at once.
        asyncio.get_running_loop().add_signal_handler(name, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        if search is not None:
            await search.close()
        await payments.close()
        await http.aclose()
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(main(part_of(sys.argv[1:])))
