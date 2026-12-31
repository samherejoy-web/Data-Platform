"""The work of an export: check the emails, deliver groups, make the file and the receipt.

A group charges and delivers in one transaction. So a stop at any place loses no group, charges
nothing two times, and delivers nothing without a charge. The job can run again at any time.
"""

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from multiprocessing import get_context
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.bounces.evidence import UNDELIVERABLE, statuses
from prooflead.checks.email import EmailCheck
from prooflead.credits import service as credits
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database, Role
from prooflead.delivery import service as delivery
from prooflead.delivery.models import Why
from prooflead.delivery.service import EmailState, Priced, Record, staff_rights
from prooflead.errors import ApiError
from prooflead.exports.files import make_file
from prooflead.exports.models import Format
from prooflead.exports.recheck import DO_NOT_CALL, EXTENSION, Row, check_rows
from prooflead.exports.service import DELIVERED, FILE_DAYS, RUN, Exports, close, read_export
from prooflead.fields.models import CONTACT_TYPES, Entity, FieldDef, FieldType
from prooflead.jobs import WORKER, enqueue
from prooflead.plans.service import check_not_suspended
from prooflead.rates.models import RateCard, RateVersion
from prooflead.rates.service import for_plan
from prooflead.storage import Storage

log = logging.getLogger("prooflead.exports")

GROUP = 500
CHECK_DAYS = 30
# After this time, an email without a result is Unknown.
WAIT_HOURS = 24
FAULT_WAIT = timedelta(minutes=30)
_EXTENSION = "_extension"
# A larger file needs more than some milliseconds, so a different process makes it.
_CELLS_HERE = 5_000
# These faults end the export. The account keeps what it got.
_ENDS = frozenset(
    {"account_suspended", "approval_needed", "country_refused", "daily_limit", "invalid_request"}
)

_GROUP = text(
    "SELECT position, record_id FROM core.export_rows WHERE export_id = :id AND state = 'waiting'"
    " AND (retry_at IS NULL OR retry_at <= clock_timestamp()) ORDER BY position LIMIT :rows"
)
# A different worker can have delivered a part of the group.
_STILL = text(
    "SELECT position, record_id FROM core.export_rows WHERE export_id = :id AND state = 'waiting'"
    " AND position = ANY(CAST(:positions AS integer[])) ORDER BY position"
)
_NEXT = text(
    "SELECT count(*) AS rows, min(retry_at) AS at FROM core.export_rows"
    " WHERE export_id = :id AND state = 'waiting'"
)
_ROOTS = text(
    "SELECT root_id FROM core.export_rows WHERE export_id = :id"
    " AND root_id = ANY(CAST(:roots AS uuid[]))"
)
_WAIT = text(
    "UPDATE core.export_rows r SET retry_at = n.at FROM jsonb_to_recordset(CAST(:rows AS jsonb))"
    " AS n (position integer, at timestamptz) WHERE r.export_id = :id AND r.position = n.position"
    " AND r.state = 'waiting'"
)
# The status can change after the caller read it, for example after a cancel.
_WAKE = text("UPDATE core.exports SET wake_at = :at WHERE id = :id AND status = :status")
_REFUSED = text(
    "UPDATE core.export_rows r SET state = n.state FROM jsonb_to_recordset(CAST(:rows AS jsonb))"
    " AS n (position integer, state text) WHERE r.export_id = :id AND r.position = n.position"
)
_DELIVERED = text(
    "UPDATE core.export_rows SET state = 'delivered', root_id = :root, credits = :credits,"
    " charge_id = :charge, content_hash = :hash, content = :content"
    " WHERE export_id = :id AND position = :position"
)
# Before the file: the row is like a row that never went out.
_WITHDRAW = text(
    "UPDATE core.export_rows SET state = :state, root_id = NULL, credits = 0, charge_id = NULL,"
    " content_hash = NULL, content = NULL WHERE export_id = :id AND position = :position"
)
_CHANGE = text(
    "UPDATE core.export_rows SET credits = 0, charge_id = NULL, content_hash = :hash,"
    " content = :content WHERE export_id = :id AND position = :position"
)
_PAID = text(
    "SELECT charge_id, sum(credits) AS credits, min(position) AS position FROM core.export_rows"
    " WHERE export_id = :id AND credits > 0 AND position = ANY(CAST(:positions AS integer[]))"
    " GROUP BY charge_id ORDER BY charge_id"
)
_ALL = text(
    "SELECT array_agg(position) FROM core.export_rows WHERE export_id = :id AND state = 'delivered'"
)
# After the file: the receipt keeps the row, and only its values go away.
_REPLACE = text(
    "UPDATE core.export_rows SET content = :content WHERE export_id = :id AND position = :position"
)
_COUNTS = text(
    "SELECT state, count(*) AS rows, sum(credits) AS credits FROM core.export_rows"
    " WHERE export_id = :id GROUP BY state ORDER BY state"
)
_DONE = text(
    "UPDATE core.exports SET status = 'done', wake_at = NULL, finished_at = :now,"
    " file_key = :file, receipt = CAST(:receipt AS jsonb) WHERE id = :id AND status = 'closing'"
)
# The unique text of the queue lets one job run for each export.
_DUE = text(
    "SELECT id FROM core.exports WHERE status <> 'done'"
    " AND (wake_at IS NULL OR wake_at <= now()) ORDER BY created_at LIMIT 1000"
)
_OLD_FILES = text(
    "SELECT id, file_key FROM core.exports WHERE file_key IS NOT NULL"
    " AND finished_at <= now() - make_interval(days => :days) ORDER BY finished_at LIMIT 100"
)
_FORGET_FILE = text("UPDATE core.exports SET file_key = NULL WHERE id = :id")
_FORGET_ROWS = text(
    "UPDATE core.export_rows SET content = NULL WHERE export_id = :id AND content IS NOT NULL"
)


def _is_fresh(state: EmailState, today: date) -> bool:
    """True if the record has a good status that is not older than 30 days."""
    if state.status.lower() == "unknown" or state.last_checked_date is None:
        return False
    try:
        checked = date.fromisoformat(state.last_checked_date[:10])
    except ValueError:
        return False
    return today - timedelta(days=CHECK_DAYS) <= checked <= today


def _of_email(record: Record, key: str) -> tuple[bool, Any]:
    """The state of an email from the newest check, for the columns that show it."""
    for owner in (record, record.company):
        for name, state in owner.emails.items() if owner else ():
            found = {
                f"{name}_status": state.status,
                f"{name}_catch_all": state.catch_all,
                f"{name}_last_checked_date": state.last_checked_date,
            }
            if key in found:
                return True, found[key]
    return False, None


def _values(record: Record, fields: Sequence[FieldDef], priced: Priced) -> dict[str, Any]:
    """The values of the file. A contact value is in it only if the price has it."""
    given = set(delivery.given(priced))
    values: dict[str, Any] = {}
    for item in fields:
        if item.type in CONTACT_TYPES and item.key not in given:
            continue
        known, value = _of_email(record, item.key)
        # In a file of people, the record of the company has the company fields.
        owner = record.owner(item)
        if not known and owner is not None:
            value = owner.value(item)
        if value is not None and owner is not None and item.key in owner.contacts:
            if extra := owner.row["attributes"].get(f"{item.key}{_EXTENSION}"):
                value = f"{value}{EXTENSION}{extra}"
            if item.type == FieldType.phone:
                # Also without this column in the order, because the customer must know it.
                flag = delivery.do_not_call(owner, owner.contacts[item.key])
                values[f"{item.key}{DO_NOT_CALL}"] = flag
        if value is not None:
            values[item.key] = value
    return values


def _refusal(priced: Priced) -> str:
    """The most useful reason: an email that we skipped says more than an empty phone."""
    reasons = set(priced.reasons.values())
    for why in (Why.undeliverable, Why.catch_all, Why.unknown):
        if why in reasons:
            return str(why)
    return str(Why.empty)


def _with_flags(
    columns: Sequence[Mapping[str, str]], rows: Sequence[Mapping[str, Any]]
) -> list[dict[str, str]]:
    """Each phone column gets its do-not-call column, if the order does not have it."""
    there = {item["key"] for item in columns}
    flags = {key for row in rows for key in row if key.endswith(DO_NOT_CALL)} - there
    result = []
    for item in columns:
        result.append(dict(item))
        flag = f"{item['key']}{DO_NOT_CALL}"
        if flag in flags:
            result.append({"key": flag, "label": f"{item['label']} do not call"})
    return result


async def file_of(
    form: Format, columns: Sequence[tuple[str, str]], rows: Sequence[Mapping[str, Any]]
) -> bytes:
    """The file. A large one can need a minute of CPU time, and the other jobs must go on."""
    if len(columns) * len(rows) <= _CELLS_HERE:
        return make_file(form, columns, rows)
    # A new process has no open connection and no lock of this one.
    pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
    try:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(pool, make_file, form, columns, rows)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


@dataclass
class ExportWork:
    database: Database
    storage: Storage
    cipher: ContactCipher
    checks: EmailCheck
    now: Callable[[], datetime] = lambda: datetime.now(UTC)

    async def run(self, one: uuid.UUID, moved: Callable[[], None] = lambda: None) -> None:
        """Works until the export is done, or until it must wait for the email servers."""
        while True:
            async with self.database.session(WORKER) as session:
                row = await read_export(session, one)
            if row is None or row.status == "done":
                return
            if row.status == "closing":
                await self._finish(row)
                return
            if not await self._group(row):
                return
            moved()

    def _context(self, row: Any) -> AccessContext:
        """The rights of the account, so the money works as in a request of the member."""
        return AccessContext(row.user_id, row.account_id, Role.member, None, False)

    async def _group(self, row: Any) -> bool:
        """One group. False if the export must wait."""
        async with self.database.session(WORKER) as session:
            found = (await session.execute(_GROUP, {"id": row.id, "rows": GROUP})).all()
            if not found:
                return await self._wait_or_close(session, row)
        try:
            async with self.database.session(self._context(row)) as session:
                fields = await self._fields(session, row)
                records = await delivery.read_records(
                    session,
                    self.cipher,
                    row.account_id,
                    Entity(row.entity),
                    [item.record_id for item in found],
                )
            states, later = await self._check(row, records, fields)
            ready = {}
            postponed = []
            retries = {
                one: later[digest]
                for record in records
                for digest in delivery.addresses([record], fields)
                if digest in later
                for one in record.requested
            }
            for item in found:
                if at := retries.get(item.record_id):
                    postponed.append({"position": item.position, "at": at.isoformat()})
                else:
                    ready[item.position] = item.record_id
            if postponed:
                async with self.database.session(WORKER) as session:
                    values = {"id": row.id, "rows": json.dumps(postponed)}
                    await session.execute(_WAIT, values)
            if ready:
                await self._deliver(row, list(ready), states)
        except ApiError as error:
            if error.code not in _ENDS:
                raise  # For example, a different request holds the lock. The queue tries again.
            await self._stop(row, error.code)
        return True

    async def _wait_or_close(self, session: AsyncSession, row: Any) -> bool:
        waiting = (await session.execute(_NEXT, {"id": row.id})).one()
        if waiting.rows:
            # Without a time, a row became ready after the first query.
            await session.execute(_WAKE, {"id": row.id, "at": waiting.at, "status": "open"})
            return False
        await credits.lock_account(session, row.account_id)
        await close(session, await read_export(session, row.id), "complete")
        return True

    async def _stop(self, row: Any, fault: str) -> None:
        async with self.database.session(WORKER) as session:
            await credits.lock_account(session, row.account_id)
            current = await read_export(session, row.id)
            code = "fields_changed" if fault == "invalid_request" else fault
            await close(session, current, "stopped", code, state=code)

    async def _fields(self, session: AsyncSession, row: Any) -> list[FieldDef]:
        keys = [item["key"] for item in row.columns]
        fields = await delivery.chosen_fields(session, row.account_id, Entity(row.entity), keys)
        if not all(item.exportable for item in fields):
            raise ApiError(422, "invalid_request", "A field cannot be in an export now.")
        return fields

    async def _check(
        self, row: Any, records: Sequence[Record], fields: Sequence[FieldDef]
    ) -> tuple[dict[str, EmailState], dict[str, datetime]]:
        """The state of each address by its hash, and the time of the next try.

        No lock and no transaction is open here, because a check can need minutes.
        """
        states: dict[str, EmailState] = {}
        today = self.now().date()
        for record in records:
            for owner in (record, record.company):
                for key, state in owner.emails.items() if owner else ():
                    if owner and _is_fresh(state, today):
                        states[owner.digests[key]] = state
        wanted = {
            digest: address
            for digest, address in delivery.addresses(records, fields).items()
            if digest not in states
        }
        # A mail server that accepts an address does not remove a bounce.
        async with self.database.session(WORKER) as session:
            found = await statuses(session, map(bytes.fromhex, wanted))
        worse = {digest.hex(): status for digest, status in found.items()}
        for digest, status in worse.items():
            if status == UNDELIVERABLE:
                states[digest] = EmailState(status, False, None)
                del wanted[digest]
        if not wanted:
            return states, {}
        results = await self.checks.check_all(list(wanted.values()))
        last_try = row.created_at + timedelta(hours=WAIT_HOURS)
        later: dict[str, datetime] = {}
        for digest, address in wanted.items():
            result = results[address]
            if result.retry_at is not None and self.now() < last_try:
                later[digest] = min(result.retry_at, last_try)
                continue
            checked = result.checked_at.date().isoformat() if result.checked_at else None
            status = str(result.status)
            if status != UNDELIVERABLE:
                status = worse.get(digest, status)
            states[digest] = EmailState(status, result.catch_all, checked)
        return states, later

    async def _deliver(
        self, row: Any, positions: Sequence[int], states: Mapping[str, EmailState]
    ) -> None:
        """The price, the charge, the deliveries and the rows are one transaction."""
        account, entity = row.account_id, Entity(row.entity)
        async with self.database.session(self._context(row)) as session:
            now = await credits.lock_account(session, account)
            current = await read_export(session, row.id)
            if current.status != "open":
                return  # Somebody cancelled it during the checks.
            await check_not_suspended(session, account)
            fields = await self._fields(session, row)
            values = {"id": row.id, "positions": list(positions)}
            waiting = (await session.execute(_STILL, values)).all()
            # The records can change during the checks. This read is the one that counts, and it
            # leaves out each record that a customer cannot get now.
            records = await delivery.read_records(
                session, self.cipher, account, entity, [item.record_id for item in waiting]
            )
            delivery.use_checks(records, states)
            place = {one: record for record in records for one in record.requested}
            roots = {"id": row.id, "roots": [record.id for record in records]}
            given_before = set(await session.scalars(_ROOTS, roots))
            refused, first = [], {}
            for item in waiting:
                record = place.get(item.record_id)
                if record is None:
                    refused.append({"position": item.position, "state": "removed"})
                elif record.id in given_before or record.id in first:
                    refused.append({"position": item.position, "state": "duplicate"})
                else:
                    first[record.id] = (item.position, record)
            card = await self._card(session, row)
            request = f"export:{row.id}"
            priced = await delivery.price_records(
                session, account, [record for _, record in first.values()], fields, card,
                allow_unknown=row.allow_unknown, now=now, request=request, whole_records=True,
            )  # fmt: skip
            kept = [item for item in priced if delivery.given(item)]
            await delivery.check_limits(session, account, kept, card, now)
            total = sum(item.credits for item in kept)
            charge = None
            if total:
                key = f"{request}:{waiting[0].position}"
                charge = await credits.charge(
                    session, account, total, key, row.user_id, row.hold_id
                )
            await delivery.save_deliveries(
                session, account, kept, charge, row.user_id, now, request=request
            )
            rows = []
            for result in priced:
                position, record = first[result.record_id]
                if not delivery.given(result):
                    refused.append({"position": position, "state": _refusal(result)})
                    continue
                content = json.dumps(_values(record, fields, result), default=str, sort_keys=True)
                rows.append(
                    {
                        "id": row.id,
                        "position": position,
                        "root": result.record_id,
                        "credits": result.credits,
                        "charge": charge if result.credits else None,
                        "hash": hashlib.sha256(content.encode()).digest(),
                        "content": self.cipher.seal(content),
                    }
                )
            async with staff_rights(session):
                if rows:
                    await session.execute(_DELIVERED, rows)
                if refused:
                    await session.execute(_REFUSED, {"id": row.id, "rows": json.dumps(refused)})
        log.info("export group", extra={"records": len(rows), "credits": total})

    async def _card(self, session: AsyncSession, row: Any) -> RateCard:
        """The prices that the user confirmed, also if staff changed them later."""
        version = await session.get_one(RateVersion, row.rate_version_id)
        return for_plan(RateCard.model_validate(version.card), row.plan)

    async def _finish(self, row: Any) -> None:
        """Makes the file and the receipt. It gives the same file each time."""
        rows = await self._last_check(row)
        async with self.database.session(WORKER) as session:
            counts = {item.state: item for item in await session.execute(_COUNTS, {"id": row.id})}
        columns = _with_flags(row.columns, rows)
        file_key = digest = None
        size = 0
        if rows:
            names = [(item["key"], item["label"]) for item in columns]
            data = await file_of(Format(row.format), names, rows)
            file_key = f"exports/{row.id}.{row.format}"
            digest, size = hashlib.sha256(data).hexdigest(), len(data)
            await self.storage.put(file_key, data)
        async with self.database.session(WORKER) as session:
            now = await credits.clock(session)
            delivered = counts.pop(DELIVERED, None)
            receipt = {
                "id": str(row.id),
                "account_id": row.account_id,
                "user_id": row.user_id,
                "ordered_at": row.created_at.isoformat(),
                "finished_at": now.isoformat(),
                "outcome": row.outcome,
                "fault": row.fault,
                "entity": row.entity,
                "columns": columns,
                "allow_unknown": row.allow_unknown,
                "records": row.total,
                "delivered": delivered.rows if delivered else 0,
                "left_out": {state: item.rows for state, item in counts.items()},
                "credits": int(delivered.credits) if delivered else 0,
                "rate_version": row.rate_version_id,
                "plan_version": row.plan_version_id,
                "plan": row.plan,
                "file": {
                    "format": row.format, "bytes": size, "sha256": digest, "days": FILE_DAYS
                } if digest else None,
            }  # fmt: skip
            values = {"id": row.id, "now": now, "file": file_key, "receipt": json.dumps(receipt)}
            await session.execute(_DONE, values)

    async def _last_check(self, row: Any) -> list[dict[str, Any]]:
        """The rows that can go out now. The account gets the credits of the others back.

        A row that loses a part of its values stays in the file, and it costs nothing.
        """
        refused = "removed"
        try:
            async with self.database.session(WORKER) as session:
                rows = await check_rows(session, self.cipher, row)
        except ApiError as error:
            if error.code != "country_refused":
                raise
            refused = error.code
            async with self.database.session(WORKER) as session:
                positions = await session.scalar(_ALL, {"id": row.id})
            rows = [Row(one, None, True) for one in positions or ()]
        if changed := [item for item in rows if item.changed]:
            async with self.database.session(WORKER) as session:
                await credits.lock_account(session, row.account_id)
                values = {"id": row.id, "positions": [item.position for item in changed]}
                for paid in (await session.execute(_PAID, values)).all():
                    key = f"export:{row.id}:back:{paid.position}"
                    await credits.give_back(session, paid.charge_id, int(paid.credits), key)
                for item in changed:
                    place = {"id": row.id, "position": item.position}
                    if item.values is None:
                        await session.execute(_WITHDRAW, place | {"state": refused})
                        continue
                    content = json.dumps(item.values, default=str, sort_keys=True)
                    place |= {
                        "hash": hashlib.sha256(content.encode()).digest(),
                        "content": self.cipher.seal(content),
                    }
                    await session.execute(_CHANGE, place)
            log.info("export rows withdrawn", extra={"records": len(changed)})
        return [item.values for item in rows if item.values is not None]

    async def gave_up(self, one: uuid.UUID) -> None:
        """The last attempt failed. The held credits must not stay held for all time."""
        async with self.database.session(WORKER) as session:
            row = await read_export(session, one)
            if row is None or row.status == "done":
                return
            await credits.lock_account(session, row.account_id)
            await close(
                session, await read_export(session, one), "stopped", "internal_error",
                state="internal_error",
            )  # fmt: skip
            # The next sweep starts the work for the file. The account paid for these records.
            wake = {"id": one, "at": self.now() + FAULT_WAIT, "status": "closing"}
            await session.execute(_WAKE, wake)


async def current_file(exports: Exports, storage: Storage, one: uuid.UUID) -> tuple[Any, bytes]:
    """The export and its file, without the records that closed after the file was made.

    The customer could read the first file before, so a later change gives no credits back.
    """
    row = await exports.file(one)
    async with exports.database.session(exports.ctx) as session:
        rows = await check_rows(session, exports.cipher, row)
    if changed := [item for item in rows if item.changed]:
        names = [(item["key"], item["label"]) for item in row.receipt["columns"]]
        left = [item.values for item in rows if item.values is not None]
        # The file comes first. After a stop, the next download finds the same rows again.
        await storage.put(row.file_key, await file_of(Format(row.format), names, left))
        values = [
            {
                "id": row.id,
                "position": item.position,
                "content": item.values
                and exports.cipher.seal(json.dumps(item.values, default=str, sort_keys=True)),
            }
            for item in changed
        ]
        async with exports.database.session(WORKER) as session:
            await session.execute(_REPLACE, values)
        log.info("export file made again", extra={"records": len(changed)})
    data = await storage.get(row.file_key)
    if data is None:
        raise ApiError(410, "file_expired", "This file is not available.")
    return row, data


async def queue_due(database: Database) -> int:
    """Starts the exports that waited, and those that lost their job."""
    async with database.session(WORKER) as session:
        found = list(await session.scalars(_DUE))
        for one in found:
            await enqueue(session, RUN, {"export": str(one)}, unique=str(one))
    return len(found)


async def remove_old_files(database: Database, storage: Storage) -> int:
    """Removes the files and the values after 7 days. The receipt stays."""
    async with database.session(WORKER) as session:
        found = (await session.execute(_OLD_FILES, {"days": FILE_DAYS})).all()
    removed = 0
    for row in found:
        try:
            await storage.delete(row.file_key)
            async with database.session(WORKER) as session:
                await session.execute(_FORGET_ROWS, {"id": row.id})
                await session.execute(_FORGET_FILE, {"id": row.id})
            removed += 1
        except Exception as error:
            # One bad file must not keep the others. The next run tries again.
            log.error("export file not removed", extra={"error": type(error).__name__})
    return removed
