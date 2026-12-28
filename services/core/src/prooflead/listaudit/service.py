"""The steps of a list audit.

1. `receive` stores the encrypted file and adds a job. The job reads the columns.
2. The user confirms the columns. `start` counts the use of the quota and adds the second job.
3. The second job makes the report and removes the file.

The list belongs to the customer. No row, address or domain of it goes into our records, and the
results of the email check have hashes of their own. All of it goes away after 7 days.
"""

import asyncio
import base64
import hashlib
import json
import logging
import random
import tempfile
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from anyio import to_thread
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead import audit
from prooflead.checks.email import Check, EmailCheck
from prooflead.checks.mx import Provider
from prooflead.control import gates
from prooflead.control.check import allowed
from prooflead.control.models import FieldClass
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database
from prooflead.errors import ApiError
from prooflead.fields.models import Entity
from prooflead.imports.countries import country_code
from prooflead.imports.load import roots_of
from prooflead.imports.readers import BadFile
from prooflead.imports.service import map_fields
from prooflead.jobs import WORKER, enqueue
from prooflead.listaudit import report
from prooflead.listaudit.models import (
    BAD_FILE,
    FAULTS,
    AuditItem,
    AuditOut,
    ColumnIn,
    Replacements,
    Report,
    Sample,
    StartIn,
    Status,
)
from prooflead.listaudit.report import Contact, Counted
from prooflead.plans.models import FREE
from prooflead.plans.service import check_not_suspended

log = logging.getLogger("prooflead.listaudit")

READ, RUN = "list_audit.read", "list_audit.run"
KEPT_FOR = timedelta(days=7)
QUOTA_DAYS = 30
FREE_AUDITS = 3
PAID_AUDITS = 20
# The number of accounts that can use the same file.
FILE_ACCOUNTS = 2
# The audits of one account that did not end.
OPEN_AUDITS = 5
# A list with less rows gives no comparison, so nobody can ask about one person.
SMALLEST_COMPARISON = 50
# The job must end in less than 10 minutes.
CHECK_SECONDS = 400
SERVER_SECONDS = 120
SERVERS_AT_ONCE = 20
CANDIDATES = 5
IDS_AT_ONCE = 1000
LIST_LIMIT = 100
# The kind of the hashes for the email check.
LIST_EMAIL = "list_email"

_LOCK = text("SELECT pg_advisory_xact_lock(hashtext('list_audits'))")
_ADD = text(
    "INSERT INTO core.list_audits (account_id, user_id, kind, file_hash, file)"
    " VALUES (:account, :user, :kind, :hash, :file) RETURNING id"
)
_OPEN = text(
    "SELECT count(*) FROM core.list_audits WHERE account_id = :account"
    " AND status IN ('reading', 'mapping', 'running')"
)
_READ = text("SELECT * FROM core.list_audits WHERE id = :id")
_MINE = text("SELECT * FROM core.list_audits WHERE id = :id AND account_id = :account")
_MINE_LOCKED = text(f"{_MINE.text} FOR UPDATE")
_LIST = text(
    "SELECT id, status, created_at FROM core.list_audits WHERE account_id = :account"
    " ORDER BY created_at DESC, id LIMIT :rows"
)
_MAPPING = text(
    "UPDATE core.list_audits SET status = 'mapping', columns = CAST(:columns AS jsonb)"
    " WHERE id = :id AND status = 'reading'"
)
_START = text(
    "UPDATE core.list_audits SET status = 'running', mapping = CAST(:mapping AS jsonb),"
    " country = :country WHERE id = :id"
)
_PROGRESS = text(
    "UPDATE core.list_audits SET progress = :progress WHERE id = :id AND status = 'running'"
)
_DONE = text(
    "UPDATE core.list_audits SET status = 'done', progress = 100, file = NULL,"
    " report = CAST(:report AS jsonb), finished_at = now() WHERE id = :id AND status = 'running'"
)
_FAIL = text(
    "UPDATE core.list_audits SET status = 'failed', error_code = :code, file = NULL,"
    " finished_at = now() WHERE id = :id AND status IN ('reading', 'running')"
)
_USED = text(
    "SELECT count(*) FILTER (WHERE account_id = :account) AS mine,"
    " count(DISTINCT account_id) FILTER (WHERE file_hash = :hash AND account_id <> :account)"
    "   AS others"
    " FROM core.list_audit_uses WHERE (account_id = :account OR file_hash = :hash)"
    " AND used_at > now() - make_interval(days => :days)"
)
_USE = text(
    "INSERT INTO core.list_audit_uses (audit_id, account_id, file_hash)"
    " VALUES (:id, :account, :hash)"
)
_UNUSE = text("DELETE FROM core.list_audit_uses WHERE audit_id = :id")
_DELETE = text("DELETE FROM core.list_audits WHERE id = :id")
_REMOVE_OLD = text(
    "DELETE FROM core.list_audits WHERE created_at < now() - make_interval(days => :days)"
)
_REMOVE_USES = text(
    "DELETE FROM core.list_audit_uses WHERE used_at < now() - make_interval(days => :days)"
)
_KEYS = text(
    "SELECT k.kind, k.digest, k.record_id FROM core.record_keys k"
    " JOIN unnest(CAST(:kinds AS text[]), CAST(:digests AS bytea[])) AS n (kind, digest)"
    " ON k.digest = n.digest AND k.kind = n.kind WHERE k.entity = 'company'"
)
# The people with a good address in the same department at the same level.
_SAME_ROLE = text(
    "SELECT w.place, p.id"
    " FROM jsonb_to_recordset(CAST(:wanted AS jsonb))"
    "   AS w (place integer, company uuid, department text, seniority text)"
    " CROSS JOIN LATERAL (SELECT p.id FROM core.people p WHERE p.company_id = w.company"
    "   AND p.status = 'active' AND p.department = w.department AND p.seniority = w.seniority"
    "   AND p.primary_email_status = 'Deliverable' LIMIT :limit) p"
)


class MailServers(Protocol):
    async def peek(self, domain: str) -> Provider: ...


class ListCheck(EmailCheck, Protocol):
    async def forget(self, addresses: Iterable[str]) -> None: ...


class NoListCheck:
    """There is no Reacher server."""

    async def check(self, address: str) -> Any:
        raise NotImplementedError

    async def check_all(self, addresses: Iterable[str], seconds: float = 600) -> dict[str, Check]:
        return {}

    async def forget(self, addresses: Iterable[str]) -> None:
        return None


def utc_now() -> datetime:
    return datetime.now(UTC)


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "This audit does not exist.")


def _refuse(code: str, message: str) -> ApiError:
    return ApiError(422, code, message)


# The requests of the customer


async def receive(
    database: Database, cipher: ContactCipher, ctx: AccessContext, name: str, data: bytes
) -> uuid.UUID:
    account = str(ctx.account_id)
    kind = Path(name.replace("\\", "/")).suffix.lower()
    values = {
        "account": account,
        "user": ctx.user_id,
        "kind": kind if kind in report.KINDS else "other",
        "hash": cipher.digest("list_file", hashlib.sha256(data).hexdigest()),
        "file": cipher.seal(base64.b64encode(data).decode()),
    }
    async with database.session(WORKER) as session:
        await check_not_suspended(session, account)
        await session.execute(_LOCK)
        if (await session.execute(_OPEN, values)).scalar_one() >= OPEN_AUDITS:
            raise ApiError(
                429, "too_many_audits", "Complete or delete one of your other audits first."
            )
        found: uuid.UUID = (await session.execute(_ADD, values)).scalar_one()
        await enqueue(session, READ, {"audit": str(found)})
    return found


async def start(database: Database, ctx: AccessContext, audit_id: uuid.UUID, body: StartIn) -> None:
    """Counts one use, and starts the checks."""
    account = str(ctx.account_id)
    async with database.session(WORKER) as session:
        await check_not_suspended(session, account)
        await session.execute(_LOCK)
        values: dict[str, Any] = {"id": audit_id, "account": account}
        row = (await session.execute(_MINE_LOCKED, values)).one_or_none()
        if row is None:
            raise _not_found()
        if row.status != Status.mapping:
            raise ApiError(409, "wrong_status", "This audit is not at this step.")
        _check_mapping(body.columns, len(row.columns))
        country = country_code(body.country) if body.country else None
        if body.country and country is None:
            raise _refuse("bad_country", "We do not know this country.")
        _, plan = await gates.for_account(session, account)
        values |= {"hash": row.file_hash, "days": QUOTA_DAYS}
        used = (await session.execute(_USED, values)).one()
        most = FREE_AUDITS if plan == FREE else PAID_AUDITS
        if used.mine >= most:
            message = f"You can make {most} audits in {QUOTA_DAYS} days."
            raise ApiError(429, "audit_limit", message)
        if used.others >= FILE_ACCOUNTS:
            raise ApiError(429, "file_limit", "Other accounts already used this file.")
        await session.execute(_USE, values)
        mapping = json.dumps([one.model_dump() for one in body.columns])
        await session.execute(_START, values | {"mapping": mapping, "country": country})
        await enqueue(session, RUN, {"audit": str(audit_id)})


def _check_mapping(columns: Sequence[ColumnIn], width: int) -> None:
    positions, keys = [one.position for one in columns], [one.key for one in columns]
    if (
        len(set(positions)) < len(positions)
        or len(set(keys)) < len(keys)
        or not set(keys) <= report.FIELD_KEYS
        or any(place >= width for place in positions)
    ):
        raise _refuse("bad_mapping", "One column goes to one field. Select each field one time.")
    if report.EMAIL not in keys:
        raise _refuse("no_email_column", "Select the column with the email addresses.")


async def newest(session: AsyncSession, account: str) -> list[AuditItem]:
    found = await session.execute(_LIST, {"account": account, "rows": LIST_LIMIT})
    return [
        AuditItem(
            id=row.id,
            status=row.status,
            created_at=row.created_at,
            expires_at=row.created_at + KEPT_FOR,
        )
        for row in found
    ]


async def read(session: AsyncSession, account: str, audit_id: uuid.UUID) -> AuditOut:
    row = (await session.execute(_MINE, {"id": audit_id, "account": account})).one_or_none()
    if row is None:
        raise _not_found()
    return AuditOut(
        id=row.id,
        status=row.status,
        created_at=row.created_at,
        expires_at=row.created_at + KEPT_FOR,
        progress=row.progress,
        error=row.error_code,
        message=row.error_code and FAULTS.get(row.error_code, BAD_FILE),
        columns=row.columns,
        report=row.report,
    )


async def delete(database: Database, ctx: AccessContext, audit_id: uuid.UUID) -> None:
    """Removes the file and the report at once. The use of the quota stays."""
    async with database.session(WORKER) as session:
        values = {"id": audit_id, "account": ctx.account_id}
        if (await session.execute(_MINE_LOCKED, values)).one_or_none() is None:
            raise _not_found()
        await session.execute(_DELETE, values)
        target = f"list_audit:{audit_id}"
        await audit.record(session, ctx, "list_audit.delete", target, None, None)


async def remove_old(database: Database) -> None:
    async with database.session(WORKER) as session:
        await session.execute(_REMOVE_OLD, {"days": KEPT_FOR.days})
        await session.execute(_REMOVE_USES, {"days": QUOTA_DAYS})


# The jobs


async def fail(database: Database, audit_id: uuid.UUID, code: str) -> None:
    """Ends an audit without a report. It gives the use of the quota back."""
    async with database.session(WORKER) as session:
        await session.execute(_FAIL, {"id": audit_id, "code": code})
        await session.execute(_UNUSE, {"id": audit_id})


async def _with_file[T](cipher: ContactCipher, sealed: bytes, work: Callable[[Path], T]) -> T:
    def run() -> T:
        with tempfile.TemporaryDirectory(prefix="list-") as folder:
            path = Path(folder) / "list"
            path.write_bytes(base64.b64decode(cipher.open(sealed)))
            return work(path)

    return await to_thread.run_sync(run)


async def read_file(database: Database, cipher: ContactCipher, audit_id: uuid.UUID) -> None:
    async with database.session(WORKER) as session:
        row = (await session.execute(_READ, {"id": audit_id})).one_or_none()
        fields = [one for one in await map_fields(session) if one.key in report.FIELD_KEYS]
    if row is None or row.status != Status.reading:
        return
    try:
        columns = await _with_file(
            cipher, row.file, lambda path: report.read_columns(path, row.kind, fields)
        )
    except BadFile as error:
        await fail(database, audit_id, error.code)
        return
    values = {"id": audit_id, "columns": json.dumps([one.model_dump() for one in columns])}
    async with database.session(WORKER) as session:
        await session.execute(_MAPPING, values)


async def run(
    database: Database,
    cipher: ContactCipher,
    mail: MailServers,
    checks: ListCheck,
    audit_id: uuid.UUID,
) -> None:
    async with database.session(WORKER) as session:
        row = (await session.execute(_READ, {"id": audit_id})).one_or_none()
        if row is None or row.status != Status.running:
            return
        now, plan = await gates.for_account(session, row.account_id)
    mapping = [ColumnIn.model_validate(one) for one in row.mapping]
    counted = await _with_file(
        cipher, row.file, lambda path: report.count_rows(path, row.kind, mapping, row.country)
    )

    async def progress(percent: int) -> None:
        async with database.session(WORKER) as session:
            await session.execute(_PROGRESS, {"id": audit_id, "progress": percent})

    await progress(10)
    classes = {
        market: gates.open_classes(now, plan, market)
        for market in {market for market, _ in counted.contacts}
    }
    rows = [one for market, one in counted.contacts if classes[market]]
    # A check of an address needs a market that is open for email addresses.
    mailable = [
        one for market, one in counted.contacts if one.email and FieldClass.email in classes[market]
    ]
    await _find_servers(mail, mailable, counted)
    await progress(30)
    sample, faults = await _check_sample(checks, mailable, audit_id)
    await progress(80)
    for one in mailable:
        one.fault = one.fault or one.email in faults
    replacements = None
    if len(rows) >= SMALLEST_COMPARISON:
        replacements = await _compare(database, cipher, row.account_id, rows)
    done = Report(
        rows=counted.rows,
        unreadable_rows=counted.unreadable_rows,
        closed_rows=len(counted.contacts) - len(rows),
        emails=counted.emails,
        phones=counted.phones,
        sample=sample,
        replacements=replacements,
    )
    async with database.session(WORKER) as session:
        await session.execute(_DONE, {"id": audit_id, "report": done.model_dump_json()})
    log.info("list audit done", extra={"audit": str(audit_id), "rows": counted.rows})


async def _find_servers(mail: MailServers, rows: Sequence[Contact], counted: Counted) -> None:
    """Counts the addresses whose domain has no mail server. Such an address has a fault."""
    room, found = asyncio.Semaphore(SERVERS_AT_ONCE), dict[str, Provider]()

    async def one(domain: str) -> None:
        async with room:
            found[domain] = await mail.peek(domain)

    async def all_of_them() -> None:
        async with asyncio.TaskGroup() as group:
            for domain in sorted({row.domain for row in rows if row.domain}):
                group.create_task(one(domain))

    try:
        await asyncio.wait_for(all_of_them(), SERVER_SECONDS)
    except TimeoutError:
        log.warning("not all mail domains have a result")
    for row in rows:
        provider = found.get(row.domain or "", Provider.unknown)
        if provider == Provider.none:
            counted.emails.no_mail_server += 1
            row.fault, row.email = True, None
        elif provider == Provider.unknown:
            counted.emails.server_unknown += 1


async def _check_sample(
    checks: ListCheck, rows: Sequence[Contact], audit_id: uuid.UUID
) -> tuple[Sample, set[str]]:
    """The estimate from a sample, and the addresses of the sample that have a fault."""
    population = sorted({row.email for row in rows if row.email})
    # A job that runs again selects the same addresses.
    chooser = random.Random(audit_id.bytes)  # noqa: S311 - no secret
    asked = chooser.sample(population, min(report.SAMPLE, len(population)))
    results: dict[str, Check] = {}
    if asked:
        try:
            results = await checks.check_all(asked, CHECK_SECONDS)
        finally:
            await checks.forget(asked)
    answers = {
        address: str(check.status).lower()
        for address, check in results.items()
        if check.final and check.checked_at is not None
    }
    answered, reason, estimate = len(answers), None, None
    if answered >= report.SMALLEST_SAMPLE:
        estimate = report.estimate(Counter(answers.values()), answered, len(population))
    else:
        few = len(population) < report.SMALLEST_SAMPLE
        reason = "too_small" if few or answered else "not_available"
    sample = Sample(
        population=len(population),
        asked=len(asked),
        answered=answered,
        estimate=estimate,
        reason=reason,
    )
    return sample, {one for one, status in answers.items() if status in ("undeliverable", "risky")}


async def _compare(
    database: Database, cipher: ContactCipher, account: str, rows: Sequence[Contact]
) -> Replacements:
    """Counts the rows whose company we hold, and the faults that a contact of ours can replace."""
    digests = {key: cipher.digest(*key) for row in rows for key in row.company}
    async with database.session(WORKER) as session:
        values = {"kinds": [kind for kind, _ in digests], "digests": list(digests.values())}
        keys = {
            (row.kind, bytes(row.digest)): row.record_id
            for row in await session.execute(_KEYS, values)
        }
        roots = await roots_of(session, keys.values())
        held = {
            key: roots[keys[key[0], digest]]
            for key, digest in digests.items()
            if (key[0], digest) in keys
        }
        companies = await _allowed(session, cipher, account, Entity.company, held.values())
        # The first key of a row is the strongest one.
        found = [next((held[key] for key in row.company if key in held), None) for row in rows]
        found = [one if one in companies else None for one in found]
        wanted = [
            {
                "place": place,
                "company": str(one),
                "department": row.role[0],
                "seniority": row.role[1],
            }
            for place, (row, one) in enumerate(zip(rows, found, strict=True))
            if one is not None and row.role is not None and row.fault
        ]
        people = (
            await session.execute(_SAME_ROLE, {"wanted": json.dumps(wanted), "limit": CANDIDATES})
        ).all()
        good = await _allowed(session, cipher, account, Entity.person, {one.id for one in people})
    # One contact of ours replaces one row only, so the count is not too high.
    used, places = set[uuid.UUID](), set[int]()
    for one in people:
        if one.place not in places and one.id in good and one.id not in used:
            places.add(one.place)
            used.add(one.id)
    return Replacements(
        compared=len(rows),
        companies=report.small(len({one for one in found if one is not None})),
        replaceable=report.small(len(places)),
    )


async def _allowed(
    session: AsyncSession,
    cipher: ContactCipher,
    account: str,
    entity: Entity,
    ids: Iterable[uuid.UUID],
) -> set[uuid.UUID]:
    """The records that this account can get. A person must still have the email address."""
    wanted, found = sorted(set(ids)), set[uuid.UUID]()
    for start in range(0, len(wanted), IDS_AT_ONCE):
        part = wanted[start : start + IDS_AT_ONCE]
        for key, row in (await allowed(session, cipher, account, entity, part)).items():
            if entity == Entity.company or (
                row["contacts"] and report.EMAIL in json.loads(cipher.open(row["contacts"]))
            ):
                found.add(key)
    return found


async def tidy(database: Database, seconds: float = 600) -> None:
    """Removes the old audits, again and again."""
    while True:
        try:
            await remove_old(database)
        except Exception as error:
            log.error("old audits stay", extra={"error": type(error).__name__})
        await asyncio.sleep(seconds)
