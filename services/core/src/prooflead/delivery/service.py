"""Reads records with their contact values, prices them, and stores what an account paid for.

The steps of a group of an export:
1. In a short transaction: `chosen_fields`, `read_records`, `addresses`. Then end the transaction.
2. Without a transaction and without the account lock: check these addresses.
3. In one new transaction: `lock_account`, `check_not_suspended`, `chosen_fields`, `read_records`,
   `use_checks`, `price_records`, `check_limits`, `charge`, `save_deliveries`.

A check can need minutes, and the lock stops all other requests of the account. A reveal has only
the steps of number 3, without `use_checks`. The lock must be the first of them. Without it, two
requests can both pay for the same record.
"""

import json
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, NamedTuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.control import check
from prooflead.credits import service as credits
from prooflead.crypto import ContactCipher
from prooflead.db import StaffRole
from prooflead.delivery.models import GIVEN, Why
from prooflead.errors import ApiError
from prooflead.fields.models import CONTACT_TYPES, Entity, FieldDef, FieldType, Storage, is_hidden
from prooflead.imports.load import members_of, roots_of
from prooflead.plans.models import FREE, AccountStatus
from prooflead.plans.service import active_plan
from prooflead.rates.models import RateCard
from prooflead.search import service as search

_EXTENSION = "_extension"
_MOBILE = "mobile_phone"
# US numbers often have the second type.
_MOBILE_LINES = (None, "mobile", "fixed line or mobile")
_UNKNOWN = "Unknown"
# PostgreSQL has no date before 4713 BC, and the card permits 100,000 months.
_MOST_MONTHS = 1200

_SET_STAFF = text(
    "WITH old AS MATERIALIZED (SELECT current_setting('app.staff', true) AS staff)"
    " SELECT staff, set_config('app.staff', :staff, true) FROM old"
)
_PAID = text(
    "SELECT d.record_id, item FROM core.deliveries d, jsonb_array_elements(d.paid) AS item"
    " WHERE d.account_id = :account AND d.record_id = ANY(CAST(:ids AS uuid[]))"
    " AND CAST(item ->> 'at' AS timestamptz)"
    "   > CAST(:now AS timestamptz) - make_interval(months => :months)"
    " ORDER BY CAST(item ->> 'at' AS timestamptz)"
)
_SAVE = text(
    "INSERT INTO core.deliveries"
    " (account_id, record_id, entity, paid, first_at, last_at, counted_at)"
    " SELECT :account, r.record_id, r.entity, r.paid, n.at, n.at, CASE WHEN r.counted THEN n.at END"
    " FROM (SELECT CAST(:now AS timestamptz) AS at) AS n, jsonb_to_recordset(CAST(:rows AS jsonb))"
    "   AS r (record_id uuid, entity text, paid jsonb, counted boolean)"
    " ON CONFLICT (account_id, record_id) DO UPDATE"
    " SET paid = deliveries.paid || excluded.paid, last_at = excluded.last_at,"
    " counted_at = coalesce(excluded.counted_at, deliveries.counted_at)"
)
_COMPANIES = text(
    "SELECT company_id FROM core.delivery_companies"
    " WHERE account_id = :account AND request = :request"
)
_ADD_COMPANIES = text(
    "INSERT INTO core.delivery_companies (account_id, request, company_id)"
    " SELECT :account, :request, unnest(CAST(:ids AS uuid[]))"
)
_SETTINGS = text(
    "SELECT status, daily_export_limit FROM core.account_settings WHERE account_id = :account"
)
# The records of these IDs do not count a second time.
_NEVER_DELIVERED = text(
    "SELECT unnest(CAST(:ids AS uuid[])) EXCEPT SELECT record_id FROM core.deliveries"
    " WHERE account_id = :account AND record_id = ANY(CAST(:ids AS uuid[]))"
)
_COUNTED = text(
    "SELECT count(*) FROM core.deliveries WHERE account_id = :account"
    " AND counted_at >= coalesce(CAST(:since AS timestamptz), '-infinity')"
    " AND record_id <> ALL(CAST(:ids AS uuid[]))"
)


class EmailState(NamedTuple):
    status: str
    catch_all: bool
    last_checked_date: str | None


# The default repr would show the contact values.
@dataclass(repr=False)
class Record:
    """An active record with its contact values in clear text."""

    id: uuid.UUID
    entity: Entity
    # The IDs of the request that lead to this record.
    requested: list[uuid.UUID]
    row: Mapping[str, Any]
    contacts: dict[str, str]
    # The keyed hash of each contact value.
    digests: dict[str, str]
    # The state of each email. See `use_checks`.
    emails: dict[str, EmailState]
    # This record and all records that became a part of it.
    members: list[uuid.UUID] = field(default_factory=list)
    # The company of a person. For a company, the record itself.
    company: "Record | None" = None

    def owner(self, key: FieldDef) -> "Record | None":
        """The record that has the value of this field."""
        return self if key.entity == self.entity else self.company

    def value(self, key: FieldDef) -> Any:
        """The value in clear text."""
        if key.key in self.contacts:
            return self.contacts[key.key]
        value = self.row.get(key.key) if key.storage == Storage.column else None
        return self.row["attributes"].get(key.key) if value is None else value


Kind = Literal["email", "phone", "company", "record"]


class Part(NamedTuple):
    """An item for `deliveries.paid`. For a company of a person, the ID is that of the company."""

    record_id: uuid.UUID
    entity: Entity
    kind: Kind
    fields: list[str]
    # What this payment makes free: hashes of values, or the name of the kind for a company and
    # for a record without contact fields. Empty if an earlier payment covers the delivery.
    covers: list[str]
    # The hashes of the contact values that the account gets now for the first time.
    delivered: list[str]
    credits: int
    # The charge and the credits of the payment that covers the delivery.
    charge: int | None = None
    worth: int = 0


class Priced(NamedTuple):
    record_id: uuid.UUID
    entity: Entity
    credits: int
    # For each chosen contact field. For a company, and for a record without contact fields, for
    # each chosen field.
    reasons: dict[str, Why]
    parts: list[Part]

    @property
    def is_new(self) -> bool:
        """False if all of it is free again. Only a new record counts for the limits."""
        return any(part.covers for part in self.parts)


class _Paid:
    """What the account paid for in the free time, for one record."""

    def __init__(self) -> None:
        # The first payment for each hash of each kind.
        self.covers: dict[str, dict[str, Mapping[str, Any]]] = defaultdict(dict)
        self.delivered: set[str] = set()

    def add(self, item: Mapping[str, Any]) -> None:
        for digest in item["covers"]:
            self.covers[item["kind"]].setdefault(digest, item)
        self.delivered.update(item["delivered"])


async def allowed_fields(
    session: AsyncSession, account: str, entity: Entity
) -> dict[str, FieldDef]:
    """The fields that the account can get now. The session must have the account."""
    free = (await active_plan(session, account)).key == FREE
    return {
        item.key: item
        for item in await search.usable_fields(session, entity)
        if item.visible and not (free and item.type == FieldType.phone)
    }


def find_field(allowed: Mapping[str, FieldDef], key: str) -> FieldDef | None:
    """The field that a delivery has for this key.

    The extension of a phone number is a part of the number, so it gives the number.
    """
    found = allowed.get(key)
    if found and is_hidden(key, found.type) and found.type not in CONTACT_TYPES:
        return allowed.get(key.removesuffix(_EXTENSION))
    return found


async def chosen_fields(
    session: AsyncSession, account: str, entity: Entity, keys: Sequence[str]
) -> list[FieldDef]:
    """The fields of these keys, or 422. The session must have the account."""
    allowed = await allowed_fields(session, account, entity)
    chosen, faults = {}, {}
    for number, key in enumerate(keys):
        found = find_field(allowed, key)
        if found is None:
            faults[f"fields.{number}"] = "Your plan does not have this field."
        else:
            chosen[found.key] = found
    if faults:
        raise ApiError(422, "invalid_request", "The request is not valid.", faults)
    return list(chosen.values())


@asynccontextmanager
async def staff_rights(session: AsyncSession) -> AsyncIterator[None]:
    """The records and the deliveries need staff rights, and the money must not have them.

    So a transaction of an account has these rights only inside this block. The savepoint removes
    them after an error, also if the caller catches the error.
    """
    async with session.begin_nested():
        before = await session.scalar(_SET_STAFF, {"staff": str(StaffRole.operations)})
        yield
        await session.execute(_SET_STAFF, {"staff": before or ""})


def _record(
    cipher: ContactCipher, entity: Entity, row: Mapping[str, Any], requested: list[uuid.UUID]
) -> Record:
    opened = json.loads(cipher.open(row["contacts"])) if row["contacts"] else {}
    contacts = {key: str(value) for key, value in opened.items() if value}
    digests, emails = {}, {}
    for key, value in contacts.items():
        kind = "email" if "@" in value else "phone"
        # The same hash as the match keys, the email checks and the suppression list.
        digests[key] = cipher.digest(kind, value.lower()).hex()
        if kind == "email":
            state = [
                row["attributes"].get(name) if row.get(name) is None else row[name]
                for name in (f"{key}_status", f"{key}_catch_all", f"{key}_last_checked_date")
            ]
            emails[key] = EmailState(
                str(state[0] or _UNKNOWN), state[1] is True, str(state[2]) if state[2] else None
            )
    return Record(row["id"], entity, requested, row, contacts, digests, emails)


async def read_records(
    session: AsyncSession,
    cipher: ContactCipher,
    account: str,
    entity: Entity,
    ids: Sequence[uuid.UUID],
) -> list[Record]:
    """The records that this account can get now, in the order of the IDs.

    A record that became a part of a different record gives that record.
    """
    async with staff_rights(session):
        roots = await roots_of(session, ids)
        requested: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for one in dict.fromkeys(ids):
            requested[roots[one]].append(one)
        rows = await check.allowed(session, cipher, account, entity, list(requested))
        companies: Mapping[uuid.UUID, Mapping[str, Any]] = {}
        if entity == Entity.person:
            wanted = {row["company_id"] for row in rows.values() if row["company_id"]}
            companies = await check.allowed(session, cipher, account, Entity.company, list(wanted))
        members = await members_of(session, [*rows, *companies])
    firms = {key: _record(cipher, Entity.company, row, []) for key, row in companies.items()}
    records = [
        _record(cipher, entity, rows[root], mine)
        for root, mine in requested.items()
        if root in rows
    ]
    for record in (*firms.values(), *records):
        record.members = members[record.id]
        record.company = (
            record if record.entity == Entity.company else firms.get(record.row["company_id"])
        )
    return records


def addresses(records: Iterable[Record], fields: Iterable[FieldDef]) -> dict[str, str]:
    """The emails of these fields by their hash, for a check before the account lock."""
    return {
        owner.digests[item.key]: owner.contacts[item.key]
        for record in records
        for item in fields
        if (owner := record.owner(item)) and item.key in owner.emails
    }


def use_checks(records: Iterable[Record], checks: Mapping[str, EmailState]) -> None:
    """Gives each email the result for the hash of its address.

    An address without a result is Unknown. So a result never goes to an address that changed
    after the check.
    """
    nothing = EmailState(_UNKNOWN, False, None)
    for record in records:
        for owner in (record, record.company):
            if owner is not None:
                for key in owner.emails:
                    owner.emails[key] = checks.get(owner.digests[key], nothing)


def _email_fault(state: EmailState, allow_unknown: bool) -> Why | None:
    status = state.status.lower()
    if status == "undeliverable":
        return Why.undeliverable
    if allow_unknown:
        return None
    if state.catch_all:
        return Why.catch_all
    return None if status in ("deliverable", "risky") else Why.unknown


def _fault(record: Record | None, item: FieldDef, allow_unknown: bool) -> Why | None:
    """Why this field is not in the delivery, or None."""
    if record is None or record.value(item) in (None, "", []):
        return Why.empty
    if item.key in record.emails:
        return _email_fault(record.emails[item.key], allow_unknown)
    return None


def _phone_price(record: Record, digest: str, card: RateCard) -> int:
    """The highest price of all fields with this number, also those that the user did not select.

    So the price does not change with the field that a user selects.
    """
    prices = []
    for key, other in record.digests.items():
        if other == digest:
            line = record.row["attributes"].get(f"{key}_line_type")
            mobile = line in _MOBILE_LINES if key == _MOBILE else line == "mobile"
            prices.append(card.mobile_phone if mobile else card.other_phone)
    return max(prices)


async def _paid_before(
    session: AsyncSession, account: str, records: Iterable[Record], card: RateCard, now: datetime
) -> dict[uuid.UUID, _Paid]:
    """What the account paid for and what is still free, by record."""
    owners = {member: record.id for record in records for member in record.members}
    values = {
        "account": account,
        "ids": list(owners),
        "now": now,
        "months": min(card.repeat_free_months, _MOST_MONTHS),
    }
    paid: dict[uuid.UUID, _Paid] = defaultdict(_Paid)
    for row in await session.execute(_PAID, values):
        paid[owners[row.record_id]].add(row.item)
    return paid


def _first_time(owner: Record, kind: Kind, keys: Iterable[str], paid: _Paid) -> list[Part]:
    """The values that an earlier payment covers and that the account did not get before."""
    parts = []
    for key in keys:
        digest = owner.digests.get(key)
        cover = paid.covers[kind].get(kind if kind == "company" else str(digest))
        if digest and cover and digest not in paid.delivered:
            paid.delivered.add(digest)
            price, charge, worth = 0, cover["charge"], cover["worth"]
            parts.append(
                Part(owner.id, owner.entity, kind, [key], [], [digest], price, charge, worth)
            )
    return parts


def _price_person(
    record: Record, keys: Mapping[str, str], reasons: dict[str, Why], paid: _Paid, card: RateCard
) -> list[Part]:
    """The parts for the contact values of a person. `keys` gives the type of each field."""
    parts: list[Part] = []
    emails: dict[Why, list[str]] = {Why.charged: [], Why.paid_before: []}
    for key, kind in keys.items():
        digest = record.digests[key]
        reasons[key] = Why.paid_before if digest in paid.covers[kind] else Why.charged
        if kind == FieldType.email:
            emails[reasons[key]].append(key)
        elif reasons[key] == Why.charged:
            price = _phone_price(record, digest, card)
            part = Part(record.id, record.entity, "phone", [key], [digest], [digest], price)
            parts.append(part)
            paid.add(part._asdict())
    parts += _first_time(record, "email", emails[Why.paid_before], paid)
    if new := emails[Why.charged]:
        covers = sorted({record.digests[key] for key in record.emails})
        delivered = sorted({record.digests[key] for key in new})
        price = card.email_record
        parts.append(Part(record.id, record.entity, "email", new, covers, delivered, price))
    return parts


async def price_records(
    session: AsyncSession,
    account: str,
    records: Sequence[Record],
    fields: Sequence[FieldDef],
    card: RateCard,
    *,
    allow_unknown: bool = False,
    now: datetime | None = None,
    request: str | None = None,
    whole_records: bool = False,
) -> list[Priced]:
    """The price of each record, in the same order. It changes nothing.

    `card` has the prices of the plan: use `for_plan`. The company price rounds up for each
    request. So a request with more than one group gives the same `request` for each group, here
    and in `save_deliveries`. The database then knows the companies of the earlier groups.

    `whole_records` says that the caller also delivers the other values of the record. Then a
    person without a chosen email or phone field of the person has the price of an email record.
    Each payment for the person makes this free.

    A value is new if the account did not pay for the same value of this record in the free time.
    The email price is for all emails that the record has at that moment. Each phone number has
    its own price. The company price is for the full company, also if a value changes later.
    """
    now = now or await credits.clock(session)
    everyone = {one.id: one for record in records for one in (record, record.company) if one}
    paid = await _paid_before(session, account, everyone.values(), card, now)
    counted: set[uuid.UUID] = set()
    if request is not None:
        values = {"account": account, "request": request}
        counted = set(await session.scalars(_COMPANIES, values))
    alone = whole_records and not any(
        item.entity == Entity.person and item.type in CONTACT_TYPES for item in fields
    )
    result = []
    for record in records:
        reasons: dict[str, Why] = {}
        parts: list[Part] = []
        of_person: dict[str, str] = {}
        of_company, others = [], []
        for item in fields:
            contact = item.type in CONTACT_TYPES
            if record.entity == Entity.person and not contact and not alone:
                continue  # It is free with a record that gives a contact value.
            if fault := _fault(record.owner(item), item, allow_unknown):
                reasons[item.key] = fault
            elif record.entity == Entity.person and not contact:
                others.append(item.key)
            elif item.entity == Entity.company:
                of_company.append(item.key)
            else:
                of_person[item.key] = item.type
        mine = paid[record.id]
        parts += _price_person(record, of_person, reasons, mine, card)
        if others:
            new = not any(mine.covers.values())
            reasons |= dict.fromkeys(others, Why.charged if new else Why.paid_before)
            if new:
                price = card.email_record
                parts.append(
                    Part(record.id, record.entity, "record", others, ["record"], [], price)
                )
        if of_company and (firm := record.company):
            bought = paid[firm.id]
            new = not bought.covers["company"] and counted.isdisjoint(firm.members)
            reasons |= dict.fromkeys(of_company, Why.charged if new else Why.paid_before)
            if new:
                # One credit for the first company of each group.
                price = int(len(counted) % card.companies_per_credit == 0)
                counted.add(firm.id)
                got = sorted({firm.digests[key] for key in of_company if key in firm.digests})
                part = Part(firm.id, firm.entity, "company", of_company, ["company"], got, price)
                parts.append(part)
                bought.add(part._asdict())
            else:
                parts += _first_time(firm, "company", of_company, bought)
        reasons = {item.key: reasons[item.key] for item in fields if item.key in reasons}
        total = sum(part.credits for part in parts)
        result.append(Priced(record.id, record.entity, total, reasons, parts))
    return result


async def check_limits(
    session: AsyncSession, account: str, priced: Iterable[Priced], card: RateCard, now: datetime
) -> None:
    """Refuses new records above a limit. Reveals and exports count together.

    Call it under the account lock, after the price and before the charge.
    """
    ids = [item.record_id for item in priced if item.is_new]
    await check_new_records(session, account, ids, card, now)


async def check_order(
    session: AsyncSession, account: str, ids: Sequence[uuid.UUID], card: RateCard, now: datetime
) -> None:
    """The limits for an export before its price for each record is known.

    A record that the account got before can be free, so it does not count here. The delivery of
    each group then does the exact check.
    """
    new = await session.scalars(_NEVER_DELIVERED, {"account": account, "ids": list(ids)})
    await check_new_records(session, account, list(new), card, now)


async def check_new_records(
    session: AsyncSession, account: str, ids: Sequence[uuid.UUID], card: RateCard, now: datetime
) -> None:
    """The same limits for these IDs.

    `card` has the values of the plan. An account without approval has a limit for all time. The
    daily limit is the value of the account, or that of the card. A day starts at midnight in UTC.
    """
    if not ids:
        return
    settings = (await session.execute(_SETTINGS, {"account": account})).one_or_none()
    values: dict[str, Any] = {"account": account, "ids": list(ids), "since": None}
    if settings is None or settings.status != AccountStatus.approved:
        before = (await session.execute(_COUNTED, values)).scalar_one()
        if before + len(ids) > card.approval_over_records:
            raise ApiError(
                403,
                "approval_needed",
                f"We must approve this account before it gets more than"
                f" {card.approval_over_records:,} records.",
            )
    limit = card.daily_export_limit
    if settings is not None and settings.daily_export_limit is not None:
        limit = settings.daily_export_limit
    day = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    today = (await session.execute(_COUNTED, values | {"since": day})).scalar_one()
    if today + len(ids) > limit:
        raise ApiError(
            403, "daily_limit", f"This is more than the daily limit of {limit:,} records."
        )


def do_not_call(owner: Record, value: str) -> bool:
    """True if a field with this phone number has the flag. The flag is for the number."""
    return any(
        owner.row["attributes"].get(f"{name}_do_not_call") is True
        for name, other in owner.contacts.items()
        if other == value
    )


def given(priced: Priced) -> list[str]:
    """The keys of the fields that this delivery contains.

    If it is empty, do not deliver the record.
    """
    return [key for key, why in priced.reasons.items() if why in GIVEN]


async def save_deliveries(
    session: AsyncSession,
    account: str,
    priced: Iterable[Priced],
    charge_id: int | None,
    user: str,
    now: datetime,
    *,
    request: str | None = None,
) -> None:
    """Stores the parts, also those with a price of 0. The account lock must be open.

    `charge_id` is the ledger row that paid for the new parts. A return of credits uses it.
    `request` is the same as in `price_records`.
    """
    rows: dict[uuid.UUID, dict[str, Any]] = {}

    def row(record: uuid.UUID, entity: Entity) -> dict[str, Any]:
        new = {"record_id": str(record), "entity": entity, "paid": [], "counted": False}
        return rows.setdefault(record, new)

    companies = []
    for item in priced:
        if item.is_new:
            row(item.record_id, item.entity)["counted"] = True
        for part in item.parts:
            charge, worth = part.charge, part.worth
            if part.covers:
                charge, worth = charge_id if part.credits else None, part.credits
                if part.kind == "company":
                    companies.append(part.record_id)
            row(part.record_id, part.entity)["paid"].append(
                {
                    "kind": part.kind,
                    "fields": part.fields,
                    "covers": part.covers,
                    "delivered": part.delivered,
                    "credits": part.credits,
                    "charge": charge,
                    "worth": worth,
                    "user": user,
                    "at": now.isoformat(),
                }
            )
    if not rows:
        return
    values = {"account": account, "now": now, "rows": json.dumps(list(rows.values()))}
    async with staff_rights(session):
        await session.execute(_SAVE, values)
        if request is not None and companies:
            await session.execute(
                _ADD_COMPANIES, {"account": account, "request": request, "ids": companies}
            )
