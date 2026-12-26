"""Reads records with their contact values, prices them, and stores what an account paid for.

A reveal and an export use these steps in one transaction with the rights of the account:
`lock_account`, `chosen_fields`, `read_records`, `price_records`, `charge`, `save_deliveries`.
The account lock must come first. Without it, two requests can both pay for the same record.
"""

import json
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, NamedTuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.credits import service as credits
from prooflead.crypto import ContactCipher
from prooflead.db import StaffRole
from prooflead.delivery.models import GIVEN, Why
from prooflead.errors import ApiError
from prooflead.fields.models import CONTACT_TYPES, Entity, FieldDef, FieldType, Storage, is_hidden
from prooflead.imports.load import members_of, roots_of
from prooflead.plans.models import FREE
from prooflead.plans.service import active_plan
from prooflead.rates.models import RateCard
from prooflead.search import service as search

_EXTENSION = "_extension"
_MOBILE = "mobile_phone"
# US numbers often have the second type.
_MOBILE_LINES = (None, "mobile", "fixed line or mobile")
# PostgreSQL has no date before 4713 BC, and the card permits 100,000 months.
_MOST_MONTHS = 1200

_SET_STAFF = text(
    "WITH old AS MATERIALIZED (SELECT current_setting('app.staff', true) AS staff)"
    " SELECT staff, set_config('app.staff', :staff, true) FROM old"
)
_PAID = text(
    "SELECT d.record_id, part ->> 'kind' AS kind, part -> 'digests' AS digests"
    " FROM core.deliveries d, jsonb_array_elements(d.paid) AS part"
    " WHERE d.account_id = :account AND d.record_id = ANY(CAST(:ids AS uuid[]))"
    " AND CAST(part ->> 'at' AS timestamptz)"
    "   > CAST(:now AS timestamptz) - make_interval(months => :months)"
)
_SAVE = text(
    "INSERT INTO core.deliveries (account_id, record_id, entity, paid, first_at, last_at)"
    " SELECT :account, r.record_id, r.entity, r.paid, :now, :now"
    " FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r (record_id uuid, entity text, paid jsonb)"
    " ON CONFLICT (account_id, record_id) DO UPDATE"
    " SET paid = deliveries.paid || excluded.paid, last_at = excluded.last_at"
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
    # The state of each email. An export can replace it with the result of a new check.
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


class Part(NamedTuple):
    """A new thing that the account pays for. For a company of a person, the ID of the company."""

    record_id: uuid.UUID
    entity: Entity
    kind: Literal["email", "phone", "company"]
    fields: list[str]
    digests: list[str]
    credits: int


class Priced(NamedTuple):
    record_id: uuid.UUID
    credits: int
    # For each chosen contact field. For a company, for each chosen field.
    reasons: dict[str, Why]
    parts: list[Part]

    @property
    def companies(self) -> int:
        """The number of new companies in this price."""
        return sum(part.kind == "company" for part in self.parts)


async def chosen_fields(
    session: AsyncSession, account: str, entity: Entity, keys: Sequence[str]
) -> list[FieldDef]:
    """The fields of these keys, or 422. The session must have the account.

    The extension of a phone number is a part of the number, so it gives the number.
    """
    usable = {item.key: item for item in await search.usable_fields(session, entity)}
    free = (await active_plan(session, account)).key == FREE
    chosen, faults = {}, {}
    for number, key in enumerate(keys):
        found = usable.get(key)
        if found and is_hidden(key, found.type) and found.type not in CONTACT_TYPES:
            found = usable.get(key.removesuffix(_EXTENSION))
        if found is None or not found.visible:
            faults[f"fields.{number}"] = "You cannot use this field."
        elif free and found.type == FieldType.phone:
            faults[f"fields.{number}"] = "Your plan has no phone numbers."
        else:
            chosen[found.key] = found
    if faults:
        raise ApiError(422, "invalid_request", "The request is not valid.", faults)
    return list(chosen.values())


@asynccontextmanager
async def staff_rights(session: AsyncSession) -> AsyncIterator[None]:
    """The records and the deliveries need staff rights, and the money must not have them.

    So a transaction of an account has these rights only inside this block. After an error the
    transaction must roll back, and this also removes the rights.
    """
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
                str(state[0] or "Unknown"), state[1] is True, str(state[2]) if state[2] else None
            )
    return Record(row["id"], entity, requested, row, contacts, digests, emails)


async def read_records(
    session: AsyncSession, cipher: ContactCipher, entity: Entity, ids: Sequence[uuid.UUID]
) -> list[Record]:
    """The records that a customer can get, in the order of the IDs.

    A record that became a part of a different record gives that record. If this function fails,
    roll the transaction back.
    """
    async with staff_rights(session):
        roots = await roots_of(session, ids)
        requested: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for one in dict.fromkeys(ids):
            requested[roots[one]].append(one)
        rows = await search.visible(session, entity, list(requested))
        companies: Mapping[uuid.UUID, Mapping[str, Any]] = {}
        if entity == Entity.person:
            wanted = {row["company_id"] for row in rows.values() if row["company_id"]}
            companies = await search.visible(session, Entity.company, list(wanted))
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


def _is_mobile(record: Record, key: str) -> bool:
    # A fixed line in this field has the price of a fixed line.
    return key == _MOBILE and record.row["attributes"].get(f"{key}_line_type") in _MOBILE_LINES


async def _paid_before(
    session: AsyncSession, account: str, records: Iterable[Record], card: RateCard, now: datetime
) -> dict[uuid.UUID, dict[str, set[str]]]:
    """The hashes of each kind that the account paid for and that are still free, by record."""
    # A company is in this list one time for each of its people.
    owners = {member: record.id for record in records for member in record.members}
    values = {
        "account": account,
        "ids": list(owners),
        "now": now,
        "months": min(card.repeat_free_months, _MOST_MONTHS),
    }
    paid: dict[uuid.UUID, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for row in await session.execute(_PAID, values):
        paid[owners[row.record_id]][row.kind].update(row.digests)
    return paid


async def price_records(
    session: AsyncSession,
    account: str,
    records: Sequence[Record],
    fields: Sequence[FieldDef],
    card: RateCard,
    *,
    allow_unknown: bool = False,
    now: datetime | None = None,
    companies_before: int = 0,
) -> list[Priced]:
    """The price of each record, in the same order. It changes nothing.

    `card` has the prices of the plan: use `for_plan`. The company price rounds up for each
    request. So a request with more than one group gives the new companies of the earlier groups
    in `companies_before`.

    A value is new if the account did not pay for the same value of this record in the free time.
    The email price is for all emails that the record has at that moment. Each phone number has
    its own price. The company price is for the full company, also if a value changes later.
    """
    now = now or await credits.clock(session)
    everyone = {one.id: one for record in records for one in (record, record.company) if one}
    paid = await _paid_before(session, account, everyone.values(), card, now)
    # The mobile price wins if two fields have the same number.
    chosen = sorted(fields, key=lambda item: item.key != _MOBILE)
    firms, companies = set(), companies_before
    result = []
    for record in records:
        reasons: dict[str, Why] = {}
        parts: list[Part] = []
        mine = paid[record.id]
        new_emails, of_company = [], []
        for item in chosen:
            owner = record.owner(item)
            if record.entity == Entity.person and item.type not in CONTACT_TYPES:
                continue  # The search shows it without a price.
            if fault := _fault(owner, item, allow_unknown):
                reasons[item.key] = fault
            elif item.entity == Entity.company:
                of_company.append(item.key)
            elif record.digests[item.key] in mine[item.type]:
                reasons[item.key] = Why.paid_before
            else:
                reasons[item.key] = Why.charged
                if item.type == FieldType.email:
                    new_emails.append(item.key)
                    continue
                price = card.mobile_phone if _is_mobile(record, item.key) else card.other_phone
                number = record.digests[item.key]
                parts.append(Part(record.id, record.entity, "phone", [item.key], [number], price))
                mine["phone"].add(number)
        if new_emails:
            digests = sorted({record.digests[key] for key in record.emails})
            parts.append(
                Part(record.id, record.entity, "email", new_emails, digests, card.email_record)
            )
        if of_company and record.company:
            firm = record.company
            new = firm.id not in firms and "company" not in paid[firm.id]
            firms.add(firm.id)
            reasons |= dict.fromkeys(of_company, Why.charged if new else Why.paid_before)
            if new:
                # One credit for the first company of each group.
                price = int(companies % card.companies_per_credit == 0)
                companies += 1
                parts.append(Part(firm.id, firm.entity, "company", of_company, [], price))
        reasons = {item.key: reasons[item.key] for item in fields if item.key in reasons}
        result.append(Priced(record.id, sum(part.credits for part in parts), reasons, parts))
    return result


def given(priced: Priced) -> list[str]:
    """The keys of the fields that this delivery contains."""
    return [key for key, why in priced.reasons.items() if why in GIVEN]


async def save_deliveries(
    session: AsyncSession,
    account: str,
    priced: Iterable[Priced],
    charge_id: int | None,
    user: str,
    now: datetime,
) -> None:
    """Stores the new parts, also those with a price of 0. The account lock must be open.

    `charge_id` is the ledger row that paid for them. A return of credits uses it.
    """
    rows: dict[uuid.UUID, dict[str, Any]] = {}
    for part in (part for item in priced for part in item.parts):
        row = rows.setdefault(
            part.record_id, {"record_id": str(part.record_id), "entity": part.entity, "paid": []}
        )
        row["paid"].append(
            {
                "kind": part.kind,
                "fields": part.fields,
                "digests": part.digests,
                "credits": part.credits,
                "charge": charge_id if part.credits else None,
                "user": user,
                "at": now.isoformat(),
            }
        )
    if rows:
        values = {"account": account, "now": now, "rows": json.dumps(list(rows.values()))}
        async with staff_rights(session):
            await session.execute(_SAVE, values)
