"""The order of an export: the price, the hold, the list, the cancel and the receipt.

The worker does the rest in `run.py`. All changes of an export happen under the account lock.
"""

import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, NamedTuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.control.gates import need_country
from prooflead.credits import service as credits
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database, Role
from prooflead.delivery.service import check_order, chosen_fields, staff_rights
from prooflead.errors import ApiError
from prooflead.exports.models import (
    ExportIn,
    ExportOut,
    ExportPrice,
    ExportPriceIn,
    ExportStatus,
    ReceiptRow,
)
from prooflead.fields.models import Entity, FieldDef, FieldType
from prooflead.jobs import enqueue
from prooflead.plans.service import active_plan, active_version, check_not_suspended
from prooflead.rates.models import RateCard
from prooflead.rates.service import active, for_plan

log = logging.getLogger("prooflead.exports")

RUN = "export_run"
FILE_DAYS = 7
DELIVERED = "delivered"

Select = Callable[[ExportPriceIn], Awaitable[list[uuid.UUID]]]

_COLUMNS = (
    "e.id, e.account_id, e.user_id, e.status, e.outcome, e.fault, e.entity, e.format, e.columns,"
    " e.filters, e.allow_unknown, e.total, e.rate_version_id, e.plan_version_id, e.plan,"
    " e.most_credits, e.hold_id, e.wake_at, e.created_at, e.finished_at, e.file_key, e.receipt,"
    " e.request_hash"
)
_ONE = text(f"SELECT {_COLUMNS} FROM core.exports e WHERE e.id = :id")  # noqa: S608
_BY_KEY = text(
    f"SELECT {_COLUMNS} FROM core.exports e"  # noqa: S608
    " WHERE e.account_id = :account AND e.key = :key"
)
_LIST = text(
    f"SELECT {_COLUMNS} FROM core.exports e"  # noqa: S608
    " WHERE e.account_id = :account"
    " AND (CAST(:user AS text) IS NULL OR e.user_id = :user)"
    " AND (CAST(:before AS uuid) IS NULL OR (e.created_at, e.id) <"
    "   (SELECT b.created_at, b.id FROM core.exports b WHERE b.id = CAST(:before AS uuid)))"
    " ORDER BY e.created_at DESC, e.id DESC LIMIT :rows"
)
_ADD = text(
    "INSERT INTO core.exports (id, account_id, user_id, key, request_hash, entity, format,"
    " columns, filters, allow_unknown, total, rate_version_id, plan_version_id, plan,"
    " most_credits, hold_id, created_at)"
    " VALUES (:id, :account, :user, :key, :hash, :entity, :format, CAST(:columns AS jsonb),"
    " :filters, :allow_unknown, :total, :rate, :plan_version, :plan, :most, :hold, :now)"
)
_ADD_ROWS = text(
    "INSERT INTO core.export_rows (export_id, account_id, position, record_id)"
    " SELECT :id, :account, r.position, r.record_id"
    " FROM unnest(CAST(:ids AS uuid[])) WITH ORDINALITY AS r (record_id, position)"
)
_COUNTS = text(
    "SELECT export_id, state, count(*) AS rows, sum(credits) AS credits FROM core.export_rows"
    " WHERE export_id = ANY(CAST(:ids AS uuid[])) GROUP BY export_id, state"
)
_REFUSE_REST = text(
    "UPDATE core.export_rows SET state = :state WHERE export_id = :id AND state = 'waiting'"
)
_CLOSE = text(
    "UPDATE core.exports SET status = 'closing', outcome = :outcome, fault = :fault,"
    " wake_at = NULL WHERE id = :id AND status = 'open'"
)
_RECEIPT_ROWS = text(
    "SELECT position, record_id, state, credits, encode(content_hash, 'hex') AS content_hash"
    " FROM core.export_rows WHERE export_id = :id AND position > :after"
    " ORDER BY position LIMIT :rows"
)


class Terms(NamedTuple):
    """What the price of an export depends on."""

    fields: list[FieldDef]
    rate_version: int
    plan_version: int
    plan: str
    card: RateCard


def not_found() -> ApiError:
    return ApiError(404, "not_found", "This export does not exist.")


def most_credits(entity: Entity, fields: Sequence[FieldDef], card: RateCard, records: int) -> int:
    """The price if each record is new, has all values, and each phone is a mobile."""
    companies = -(-records // card.companies_per_credit)
    if entity == Entity.company:
        return companies
    each = total = 0
    contacts = [item for item in fields if item.type in (FieldType.email, FieldType.phone)]
    of_person = [item for item in contacts if item.entity == Entity.person]
    if any(item.type == FieldType.email for item in of_person) or not of_person:
        each += card.email_record
    phones = sum(item.type == FieldType.phone for item in of_person)
    each += phones * max(card.mobile_phone, card.other_phone)
    if len(contacts) > len(of_person):
        total += companies
    return total + each * records


async def _terms(session: AsyncSession, account: str, body: ExportPriceIn) -> Terms:
    await check_not_suspended(session, account)
    fields = await chosen_fields(session, account, body.entity, body.columns)
    faults = {
        f"columns.{number}": "An export cannot have this field."
        for number, key in enumerate(body.columns)
        if any(item.key == key and not item.exportable for item in fields)
    }
    if faults:
        raise ApiError(422, "invalid_request", "The request is not valid.", faults)
    now = await credits.clock(session)
    version = await active(session, now)
    plan = (await active_plan(session, account)).key
    card = for_plan(RateCard.model_validate(version.card), plan)
    return Terms(fields, version.id, (await active_version(session, now)).id, plan, card)


@dataclass
class Exports:
    """The exports of one member. `select` finds the IDs of a request in the search."""

    database: Database
    cipher: ContactCipher
    ctx: AccessContext  # Without staff rights.

    @property
    def account(self) -> str:
        return str(self.ctx.account_id)

    async def _ids(self, body: ExportPriceIn, select: Select) -> list[uuid.UUID]:
        # The columns and the account come first, so a wrong request does no search.
        async with self.database.session(self.ctx) as session:
            await _terms(session, self.account, body)
        found = list(dict.fromkeys(body.ids or await select(body)))
        if not found:
            raise ApiError(422, "no_records", "The search has no records.")
        return found

    async def price(self, body: ExportPriceIn, select: Select) -> ExportPrice:
        found = await self._ids(body, select)
        async with self.database.session(self.ctx) as session:
            terms = await _terms(session, self.account, body)
            balance = await credits.balance(session, self.account)
            most = most_credits(body.entity, terms.fields, terms.card, len(found))
        return ExportPrice(records=len(found), max_credits=most, available=balance.available)

    async def create(self, body: ExportIn, select: Select) -> ExportOut:
        """Holds the highest price and queues the work. The same key gives the same export."""
        digest = credits.request_hash(body=body.model_dump(mode="json"), user=self.ctx.user_id)
        if old := await self._replay(body.key, digest):
            return old
        found = await self._ids(body, select)
        async with self.database.session(self.ctx) as session:
            now = await credits.lock_account(session, self.account)
            values = {"account": self.account, "key": body.key}
            if row := (await session.execute(_BY_KEY, values)).one_or_none():
                return await self._same(session, row, digest)
            await need_country(session, self.account)
            terms = await _terms(session, self.account, body)
            most = most_credits(body.entity, terms.fields, terms.card, len(found))
            if most > body.max_credits:
                raise ApiError(409, "price_changed", f"The price is now up to {most:,} credits.")
            await check_order(session, self.account, found, terms.card, now)
            one = uuid.uuid4()
            hold = None
            if most:
                key = f"export:{one}"
                hold = await credits.hold(session, self.account, most, key, self.ctx.user_id)
            filters = None
            if body.filters is not None:
                filters = self.cipher.seal(body.filters.model_dump_json(exclude_none=True))
            columns = [{"key": item.key, "label": item.label} for item in terms.fields]
            async with staff_rights(session):
                await session.execute(
                    _ADD,
                    values
                    | {
                        "id": one,
                        "user": self.ctx.user_id,
                        "hash": digest,
                        "entity": body.entity,
                        "format": body.format,
                        "columns": json.dumps(columns),
                        "filters": filters,
                        "allow_unknown": body.allow_unknown,
                        "total": len(found),
                        "rate": terms.rate_version,
                        "plan_version": terms.plan_version,
                        "plan": terms.plan,
                        "most": most,
                        "hold": hold,
                        "now": now,
                    },
                )
                await session.execute(_ADD_ROWS, {"id": one, "account": self.account, "ids": found})
                await enqueue(session, RUN, {"export": str(one)}, unique=str(one))
            log.info("export ordered", extra={"records": len(found), "credits": most})
            return await self._out(session, await read_export(session, one))

    async def _replay(self, key: str, digest: bytes) -> ExportOut | None:
        async with self.database.session(self.ctx) as session:
            values = {"account": self.account, "key": key}
            row = (await session.execute(_BY_KEY, values)).one_or_none()
            return None if row is None else await self._same(session, row, digest)

    async def _same(self, session: AsyncSession, row: Any, digest: bytes) -> ExportOut:
        if row.request_hash != digest:
            raise credits.key_reused()
        return await self._out(session, row)

    async def _out(self, session: AsyncSession, *rows: Any) -> ExportOut:
        return (await exports_out(session, rows))[0]

    async def _mine(self, session: AsyncSession, one: uuid.UUID, *others: Role) -> Any:
        """A member sees only the own exports. These other roles see all of the account."""
        row = await read_export(session, one)
        all_of_it = self.ctx.role in (Role.owner, Role.admin, *others)
        if row is None or row.account_id != self.account:
            raise not_found()
        if not all_of_it and row.user_id != self.ctx.user_id:
            raise not_found()
        return row

    async def page(self, before: uuid.UUID | None, rows: int) -> list[ExportOut]:
        """The newest first."""
        user = self.ctx.user_id if self.ctx.role == Role.member else None
        values = {"account": self.account, "user": user, "before": before, "rows": rows}
        async with self.database.session(self.ctx) as session:
            return await exports_out(session, (await session.execute(_LIST, values)).all())

    async def one(self, one: uuid.UUID) -> ExportOut:
        async with self.database.session(self.ctx) as session:
            return await self._out(session, await self._mine(session, one, Role.billing))

    async def cancel(self, one: uuid.UUID) -> ExportOut:
        """Stops the next groups. What the account got stays charged and comes in the file."""
        async with self.database.session(self.ctx) as session:
            await self._mine(session, one)
            await credits.lock_account(session, self.account)
            await close(session, await read_export(session, one), "cancelled")
            return await self._out(session, await read_export(session, one))

    async def file(self, one: uuid.UUID) -> Any:
        """The row of an export with a file. A suspended account cannot read it."""
        async with self.database.session(self.ctx) as session:
            await check_not_suspended(session, self.account)
            row = await self._mine(session, one)
            now = await credits.clock(session)
        if row.status != "done":
            raise ApiError(409, "not_ready", "The file is not ready.")
        if row.file_key is None or row.finished_at + timedelta(days=FILE_DAYS) <= now:
            raise ApiError(410, "file_expired", f"A file stays for {FILE_DAYS} days.")
        return row

    async def receipt(self, one: uuid.UUID) -> dict[str, Any]:
        async with self.database.session(self.ctx) as session:
            row = await self._mine(session, one, Role.billing)
        if row.receipt is None:
            raise ApiError(409, "not_ready", "The receipt is not ready.")
        found: dict[str, Any] = row.receipt
        if row.filters is not None:
            # The filters can hold a name, so the stored receipt does not have them.
            found = found | {"filters": json.loads(self.cipher.open(row.filters))}
        return found

    async def receipt_rows(self, one: uuid.UUID, after: int, rows: int) -> list[ReceiptRow]:
        async with self.database.session(self.ctx) as session:
            row = await self._mine(session, one, Role.billing)
            if row.receipt is None:
                raise ApiError(409, "not_ready", "The receipt is not ready.")
            found = await session.execute(_RECEIPT_ROWS, {"id": one, "after": after, "rows": rows})
            return [ReceiptRow(**item._mapping) for item in found]


async def read_export(session: AsyncSession, one: uuid.UUID) -> Any:
    return (await session.execute(_ONE, {"id": one})).one_or_none()


async def close(
    session: AsyncSession, row: Any, outcome: str, fault: str | None = None, state: str = ""
) -> bool:
    """Ends the deliveries and gives the held credits back. The account lock must be open.

    The rows that wait get `state`. False if the export is closed already.
    """
    if row.status != "open":
        return False
    async with staff_rights(session):
        await session.execute(_REFUSE_REST, {"id": row.id, "state": state or outcome})
        await session.execute(_CLOSE, {"id": row.id, "outcome": outcome, "fault": fault})
        await enqueue(session, RUN, {"export": str(row.id)}, unique=str(row.id))
    if row.hold_id is not None:
        await credits.release(session, row.hold_id)
    return True


async def exports_out(session: AsyncSession, rows: Sequence[Any]) -> list[ExportOut]:
    counts: dict[uuid.UUID, dict[str, tuple[int, int]]] = {row.id: {} for row in rows}
    for item in await session.execute(_COUNTS, {"ids": list(counts)}):
        counts[item.export_id][item.state] = (item.rows, item.credits)
    result = []
    for row in rows:
        mine = counts[row.id]
        delivered, charged = mine.pop(DELIVERED, (0, 0))
        mine.pop("waiting", None)
        if row.status == "done":
            status = ExportStatus(row.outcome)
        elif row.status == "closing":
            status = ExportStatus.finishing
        else:
            status = ExportStatus.waiting if row.wake_at else ExportStatus.running
        until = row.finished_at + timedelta(days=FILE_DAYS) if row.file_key else None
        result.append(
            ExportOut(
                id=row.id,
                user_id=row.user_id,
                entity=row.entity,
                format=row.format,
                status=status,
                fault=row.fault,
                total=row.total,
                delivered=delivered,
                left_out={state: number for state, (number, _) in sorted(mine.items())},
                charged=charged,
                max_credits=row.most_credits,
                created_at=row.created_at,
                wake_at=row.wake_at,
                finished_at=row.finished_at,
                file_until=until,
            )
        )
    return result
