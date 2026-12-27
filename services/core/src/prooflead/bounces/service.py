"""Bounce reports. A hard bounce of a delivered address gives the credits back.

The steps of a report, each with its own transactions:
1. `receive` stores the encrypted file and adds the job.
2. The job reads the file, stores one item for each line and removes the file. `hold` then says if
   staff must look at the report.
3. The job decides the items in groups, under the lock of the account.
4. The job changes the status of the records.
Each step can run again. The items have keyed hashes and no addresses.

All writes use the rights of the worker or of staff, because an item gives credits. A customer
session can only read.
"""

import asyncio
import base64
import hashlib
import json
import logging
import tempfile
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from anyio import to_thread
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.bounces.evidence import RISKY, UNDELIVERABLE, statuses
from prooflead.bounces.models import (
    BAD_FILE,
    FAULTS,
    MESSAGES,
    DecisionIn,
    FileKind,
    Hold,
    LineOut,
    ReasonCount,
    ReportOut,
    State,
    StateOut,
    WaitingReport,
    Why,
)
from prooflead.bounces.parse import Line, read_report
from prooflead.checks.email import GOOD_FOR
from prooflead.credits import service as credits
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database
from prooflead.errors import ApiError
from prooflead.imports.load import members_of, rebuild_people, roots_of
from prooflead.imports.readers import BadFile
from prooflead.jobs import WORKER, enqueue
from prooflead.plans.service import check_not_suspended

log = logging.getLogger("prooflead.bounces")

PROCESS = "bounces.process"
REPORT_DAYS = 14
NEW_ACCOUNT_DAYS = 7
RATIO_DAYS = 30
MOST_PERCENT = 25
# The reports of one account that the worker did not end.
OPEN_REPORTS = 5
GROUP = 200
BUSY_TRIES = 5
BUSY_SECONDS = 1.0
PAGE = 500
LIST_LIMIT = 100

_ADD = text(
    "INSERT INTO core.bounce_reports (account_id, user_id, file_hash, kind, file, created_at)"
    " VALUES (:account, :user, :hash, :kind, :file, :now)"
    " ON CONFLICT (account_id, file_hash) DO NOTHING RETURNING id"
)
_SAME = text(
    "SELECT id, status FROM core.bounce_reports"
    " WHERE account_id = :account AND file_hash = :hash FOR UPDATE"
)
_AGAIN = text(
    "UPDATE core.bounce_reports SET status = 'processing', error_code = NULL, finished_at = NULL,"
    " kind = :kind, file = CASE WHEN parsed_at IS NULL THEN CAST(:file AS bytea) END"
    " WHERE id = :id"
)
_OPEN = text(
    "SELECT count(*) FROM core.bounce_reports WHERE account_id = :account AND status = 'processing'"
)
_REPORT = text("SELECT * FROM core.bounce_reports WHERE id = :id")
_LOCKED = text("SELECT * FROM core.bounce_reports WHERE id = :id FOR UPDATE")
_END = text(
    "UPDATE core.bounce_reports SET status = :status, error_code = :error, file = NULL,"
    " finished_at = now() WHERE id = :id AND status = 'processing'"
)
_PARSED = text(
    "UPDATE core.bounce_reports SET parsed_at = now(), hold = :hold, file = NULL WHERE id = :id"
)
# Each delivery of these addresses to the account. An address that is only in `covers` is not here.
_DELIVERED = text(
    "SELECT h.digest, d.record_id, item ->> 'kind' AS kind,"
    " CAST(item ->> 'charge' AS bigint) AS charge, CAST(item ->> 'worth' AS integer) AS worth,"
    " CAST(item ->> 'at' AS timestamptz) AS at"
    " FROM core.deliveries d, jsonb_array_elements(d.paid) AS item,"
    " jsonb_array_elements_text(item -> 'delivered') AS h (digest)"
    " WHERE d.account_id = :account AND h.digest = ANY(CAST(:digests AS text[]))"
)
_ADD_ITEMS = text(
    "INSERT INTO core.bounce_items"
    " (report_id, account_id, line, digest, bounced, state, reason, record_id, charge_id, credits)"
    " SELECT :report, :account, r.line, decode(r.digest, 'hex'), r.bounced, r.state, r.reason,"
    " r.record_id, r.charge_id, r.credits FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r"
    " (line integer, digest text, bounced boolean, state text, reason text, record_id uuid,"
    " charge_id bigint, credits integer)"
)
_FIRST_SEEN = text("SELECT min(created_at) FROM core.credit_ledger WHERE account_id = :account")
# The records with a claim for credits, also if staff refused it, and all records whose email the
# account got. A bounce that is too old is no claim.
_RATIO = text(
    "SELECT (SELECT count(DISTINCT i.record_id) FROM core.bounce_items i"
    "   JOIN core.bounce_reports r ON r.id = i.report_id"
    "   WHERE i.account_id = :account AND i.charge_id IS NOT NULL"
    "   AND r.created_at > :since) AS bounced,"
    " (SELECT count(*) FROM core.deliveries d WHERE d.account_id = :account"
    "   AND d.last_at > :since AND EXISTS (SELECT FROM jsonb_array_elements(d.paid) AS item"
    "     WHERE item ->> 'kind' = 'email' AND item -> 'delivered' <> '[]'"
    "     AND CAST(item ->> 'at' AS timestamptz) > :since)) AS delivered"
)
_NEXT = text(
    "SELECT id, record_id, charge_id, credits FROM core.bounce_items WHERE report_id = :report"
    " AND (state = 'new' OR state = 'waiting' AND CAST(:decided AS boolean))"
    " ORDER BY id LIMIT :rows"
)
_RETURNED = text(
    "SELECT record_id FROM core.bounce_items WHERE account_id = :account AND state = 'accepted'"
    " AND record_id = ANY(CAST(:ids AS uuid[]))"
)
_DECIDE = text("UPDATE core.bounce_items SET state = :state, reason = :reason WHERE id = :id")
_BOUNCED = text(
    "SELECT DISTINCT digest FROM core.bounce_items WHERE report_id = :report AND bounced"
    " AND digest > :after ORDER BY digest LIMIT :rows"
)
# All records with these addresses, not only those of this account.
_RECORDS = text(
    "SELECT record_id FROM core.record_keys"
    " WHERE kind = 'email' AND digest = ANY(CAST(:digests AS bytea[]))"
    " UNION SELECT record_id FROM core.bounce_items WHERE report_id = :report AND bounced"
    " AND digest = ANY(CAST(:digests AS bytea[]))"
)
# The next export asks for a new check of a risky address, because the stored one is old now.
_CHECK_AGAIN = text(
    "UPDATE core.email_checks SET status = 'Risky', checked_at = :old, retry_at = NULL,"
    " retries = 0 WHERE digest = ANY(CAST(:digests AS bytea[])) AND checked_at <= :at"
    " AND status <> 'Undeliverable'"
)
_UNDELIVERABLE = text(
    "INSERT INTO core.email_checks (digest, status, checked_at)"
    " SELECT digest, 'Undeliverable', :at FROM unnest(CAST(:digests AS bytea[])) AS digest"
    " ON CONFLICT (digest) DO UPDATE SET status = excluded.status, catch_all = false,"
    " checked_at = excluded.checked_at, retry_at = NULL, retries = 0"
    " WHERE email_checks.checked_at <= excluded.checked_at"
)
_MINE = text("SELECT * FROM core.bounce_reports WHERE id = :id AND account_id = :account")
_COUNTS = text(
    "SELECT state, reason, count(*) AS lines, sum(credits) AS credits FROM core.bounce_items"
    " WHERE report_id = :id AND state <> 'new' GROUP BY state, reason ORDER BY state, reason"
)
_LINES = text(
    "SELECT line, state, reason FROM core.bounce_items WHERE report_id = :id"
    " AND state IN ('refused', 'waiting') AND line > :after ORDER BY line LIMIT :rows"
)
_WAITING = text(
    "SELECT r.id, r.account_id, r.user_id, r.created_at, r.hold, count(*) AS waiting,"
    " sum(i.credits) AS credits FROM core.bounce_reports r"
    " JOIN core.bounce_items i ON i.report_id = r.id AND i.state = 'waiting'"
    " WHERE r.status <> 'processing' GROUP BY r.id ORDER BY r.created_at, r.id LIMIT :rows"
)
_WAITS = text(
    "SELECT count(*) AS lines, coalesce(sum(credits), 0) AS credits FROM core.bounce_items"
    " WHERE report_id = :id AND state = 'waiting'"
)
_SAVE_DECISION = text(
    "UPDATE core.bounce_reports SET decision = :decision, decided_by = :user, decided_at = now(),"
    " status = 'processing', error_code = NULL, finished_at = NULL WHERE id = :id"
)


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "This report does not exist.")


async def _start(session: AsyncSession, report: uuid.UUID) -> None:
    # Without a unique key: a job that ends now must not hide the new one.
    await enqueue(session, PROCESS, {"report": str(report)})


# The upload


async def receive(
    database: Database, cipher: ContactCipher, ctx: AccessContext, kind: FileKind, data: bytes
) -> tuple[uuid.UUID, bool]:
    """The ID of the report, and if it is new. The same file gives the same report.

    A report that failed starts again.
    """
    account = str(ctx.account_id)
    values: dict[str, Any] = {
        "account": account,
        "user": ctx.user_id,
        # A keyed hash, because a small file with one address is easy to guess.
        "hash": cipher.digest("bounce_file", hashlib.sha256(data).hexdigest()),
        "kind": str(kind),
        "file": cipher.seal(base64.b64encode(data).decode()),
    }
    async with database.session(WORKER) as session:
        await check_not_suspended(session, account)
        values["now"] = await credits.clock(session)
        new = await session.scalar(_ADD, values)
        if new is None:
            old = (await session.execute(_SAME, values)).one()
            if old.status != "failed":
                return old.id, False
            await session.execute(_AGAIN, values | {"id": old.id})
        report: uuid.UUID = new or old.id
        # The count has this report too.
        if (await session.execute(_OPEN, values)).scalar_one() > OPEN_REPORTS:
            raise ApiError(429, "too_many_reports", "Wait until your other reports are ready.")
        await _start(session, report)
    return report, True


# The job


async def process(
    database: Database,
    cipher: ContactCipher,
    report_id: uuid.UUID,
    on_progress: Callable[[], None] = lambda: None,
) -> None:
    async with database.session(WORKER) as session:
        report = (await session.execute(_REPORT, {"id": report_id})).one_or_none()
    if report is None or report.status != "processing":
        return
    if report.parsed_at is None:
        try:
            data = base64.b64decode(cipher.open(report.file))
            lines = await to_thread.run_sync(_read, data, FileKind(report.kind))
        except BadFile as error:
            await fail(database, report_id, error.code)
            return
        await _patiently(lambda: _store(database, cipher, report_id, lines))
        on_progress()
    while await _patiently(lambda: _decide_some(database, report_id)):
        on_progress()
    await _mark_records(database, cipher, report_id, report.created_at)
    async with database.session(WORKER) as session:
        await session.execute(_END, {"id": report_id, "status": "done", "error": None})


async def fail(database: Database, report_id: uuid.UUID, code: str) -> None:
    async with database.session(WORKER) as session:
        await session.execute(_END, {"id": report_id, "status": "failed", "error": code})


def _read(data: bytes, kind: FileKind) -> list[Line]:
    with tempfile.TemporaryDirectory(prefix="bounces-") as folder:
        path = Path(folder) / "report"
        path.write_bytes(data)
        return read_report(path, kind)


async def _patiently[T](step: Callable[[], Awaitable[T]]) -> T:
    """Runs a step again if a different request has the credits.

    The step is one transaction, so nothing of the first try stays. The keys are the same.
    """
    for _ in range(BUSY_TRIES - 1):
        try:
            return await step()
        except credits.Busy:
            await asyncio.sleep(BUSY_SECONDS)
    return await step()


async def _store(
    database: Database, cipher: ContactCipher, report_id: uuid.UUID, lines: Sequence[Line]
) -> None:
    """Stores one item for each line, and decides if the report must wait."""
    async with database.session(WORKER) as session:
        report = (await session.execute(_LOCKED, {"id": report_id})).one()
        if report.parsed_at is not None:
            return
        digests = {
            line.number: cipher.digest("email", line.address.lower()).hex()
            for line in lines
            if line.address
        }
        hard = {digests[line.number] for line in lines if line.address and line.why is None}
        values = {"account": report.account_id, "digests": list(hard)}
        delivered: dict[str, list[Any]] = defaultdict(list)
        for row in await session.execute(_DELIVERED, values):
            delivered[row.digest].append(row)
        rows, seen = [], set()
        for line in lines:
            digest = digests.get(line.number)
            item: dict[str, Any] = {"bounced": False, "state": State.refused, "reason": line.why}
            if line.why is None and digest is not None:
                if digest in seen:
                    item["reason"] = Why.duplicate
                else:
                    seen.add(digest)
                    item |= _claim(delivered[digest], report.created_at)
            rows.append(item | {"line": line.number, "digest": digest})
        values = {"report": report_id, "account": report.account_id}
        for start in range(0, len(rows), 5000):
            part = json.dumps(rows[start : start + 5000], default=str)
            await session.execute(_ADD_ITEMS, values | {"rows": part})
        # Two reports of one account wait here for each other. So the second one counts the first.
        await credits.lock_account(session, report.account_id)
        hold = await _hold(session, report.account_id, report.created_at)
        await session.execute(_PARSED, {"id": report_id, "hold": hold})
    log.info("bounce report read", extra={"report": str(report_id), "lines": len(lines)})


def _claim(delivered: Sequence[Any], at: datetime) -> Mapping[str, Any]:
    """What a hard bounce of an address gives, from all deliveries of this address."""
    mine = sorted((d for d in delivered if d.kind == "email"), key=lambda d: d.at, reverse=True)
    if not mine:
        return {"reason": Why.company_address if delivered else Why.not_delivered}
    # The report also counts for the status of the record if it gives no credit.
    found = {"bounced": True, "record_id": mine[0].record_id}
    recent = [d for d in mine if d.at >= at - timedelta(days=REPORT_DAYS)]
    if not recent:
        return found | {"reason": Why.too_old}
    paid = next((d for d in recent if d.charge is not None and d.worth > 0), None)
    if paid is None:
        return found | {"reason": Why.no_charge}
    return found | {
        "state": State.new,
        "reason": None,
        "record_id": paid.record_id,
        "charge_id": paid.charge,
        "credits": paid.worth,
    }


async def _hold(session: AsyncSession, account: str, at: datetime) -> Hold | None:
    # The first row of the ledger is the first use of the account. The lock makes it if necessary.
    first = (await session.execute(_FIRST_SEEN, {"account": account})).scalar_one()
    if at - first < timedelta(days=NEW_ACCOUNT_DAYS):
        return Hold.new_account
    values = {"account": account, "since": at - timedelta(days=RATIO_DAYS)}
    ratio = (await session.execute(_RATIO, values)).one()
    if ratio.bounced * 100 > ratio.delivered * MOST_PERCENT:
        return Hold.many_bounces
    return None


async def _decide_some(database: Database, report_id: uuid.UUID) -> bool:
    """Decides the next items. False if there are none."""
    async with database.session(WORKER) as session:
        report = (await session.execute(_REPORT, {"id": report_id})).one()
        # The lock comes before the read of the items. So no other worker decides them too.
        await credits.lock_account(session, report.account_id)
        values = {"report": report_id, "decided": report.decision is not None, "rows": GROUP}
        items = (await session.execute(_NEXT, values)).all()
        if not items:
            return False
        roots = await roots_of(session, [item.record_id for item in items])
        members = await members_of(session, roots.values())
        everyone = [member for group in members.values() for member in group]
        values = {"account": report.account_id, "ids": everyone}
        returned = set(await session.scalars(_RETURNED, values))
        for item in items:
            group = members[roots[item.record_id]]
            state, reason = State.refused, Why.already_returned
            if report.decision == "refused":
                reason = Why.staff_refused
            elif returned.isdisjoint(group):
                if report.hold is not None and report.decision is None:
                    state, reason = State.waiting, Why(report.hold)
                elif await _return(session, item):
                    state, reason = State.accepted, Why.returned
                    returned.add(item.record_id)
            await session.execute(_DECIDE, {"id": item.id, "state": state, "reason": reason})
    return True


async def _return(session: AsyncSession, item: Any) -> bool:
    """Gives the credits back. False if the charge has less credits left."""
    try:
        # The key has the record. So the ledger also refuses a second return for it.
        await credits.give_back(session, item.charge_id, item.credits, f"bounce:{item.record_id}")
    except credits.Busy:
        raise  # The transaction rolls back, and the group runs again with the same keys.
    except ApiError as error:
        log.warning("credits not returned", extra={"item": item.id, "code": error.code})
        return False
    return True


async def _mark_records(
    database: Database, cipher: ContactCipher, report_id: uuid.UUID, at: datetime
) -> None:
    """Changes the status of the records with the addresses of this report."""
    after = b""
    while True:
        # The lock of the imports is in this transaction, and no lock of an account.
        async with database.session(WORKER) as session:
            values: dict[str, Any] = {"report": report_id, "after": after, "rows": GROUP}
            digests = list(await session.scalars(_BOUNCED, values))
            if not digests:
                return
            found = await statuses(session, digests)
            risky = [digest for digest, status in found.items() if status == RISKY]
            gone = [digest for digest, status in found.items() if status == UNDELIVERABLE]
            old = at - GOOD_FOR
            await session.execute(_CHECK_AGAIN, {"digests": risky, "at": at, "old": old})
            await session.execute(_UNDELIVERABLE, {"digests": gone, "at": at})
            records = await session.scalars(_RECORDS, {"report": report_id, "digests": digests})
            await rebuild_people(session, cipher, records.all())
        after = digests[-1]


# The result


async def read(session: AsyncSession, account: str, report_id: uuid.UUID, after: int) -> ReportOut:
    report = (await session.execute(_MINE, {"id": report_id, "account": account})).one_or_none()
    if report is None:
        raise _not_found()
    values = {"id": report_id, "after": after, "rows": PAGE + 1}
    states: dict[State, StateOut] = defaultdict(StateOut)
    total = 0
    for row in await session.execute(_COUNTS, values):
        found, reason = states[State(row.state)], Why(row.reason)
        found.count += row.lines
        found.reasons.append(ReasonCount(reason=reason, message=MESSAGES[reason], count=row.lines))
        if row.state == State.accepted:
            total += row.credits
    lines = [
        LineOut(line=row.line, state=row.state, reason=row.reason)
        for row in await session.execute(_LINES, values)
    ]
    more = len(lines) > PAGE
    return ReportOut(
        id=report.id,
        status=report.status,
        error=report.error_code,
        message=report.error_code and FAULTS.get(report.error_code, BAD_FILE),
        created_at=report.created_at,
        finished_at=report.finished_at,
        credits=total,
        accepted=states[State.accepted],
        refused=states[State.refused],
        waiting=states[State.waiting],
        lines=lines[:PAGE],
        next_after=lines[PAGE - 1].line if more else None,
    )


# Staff


async def list_waiting(session: AsyncSession) -> list[WaitingReport]:
    """The oldest reports first."""
    rows = await session.execute(_WAITING, {"rows": LIST_LIMIT})
    return [WaitingReport.model_validate(row) for row in rows]


async def decide(
    session: AsyncSession, ctx: AccessContext, report_id: uuid.UUID, body: DecisionIn
) -> None:
    """Approves or refuses all lines that wait. The worker then does the work."""
    report = (await session.execute(_LOCKED, {"id": report_id})).one_or_none()
    if report is None:
        raise _not_found()
    if report.user_id == ctx.user_id:
        raise ApiError(403, "own_report", "A different person must decide about your report.")
    waits = (await session.execute(_WAITS, {"id": report_id})).one()
    if report.status == "processing" or not waits.lines:
        raise ApiError(409, "not_waiting", "This report does not wait for a decision.")
    decision = "approved" if body.approve else "refused"
    values = {"id": report_id, "decision": decision, "user": ctx.user_id}
    await session.execute(_SAVE_DECISION, values)
    await _start(session, report_id)
    await record(
        session, ctx, "bounces.decide", f"bounce_report:{report_id}",
        {"account": report.account_id, "hold": report.hold},
        {"decision": decision, "lines": waits.lines, "credits": int(waits.credits)},
        body.reason,
    )  # fmt: skip
