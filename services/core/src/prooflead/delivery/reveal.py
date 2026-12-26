"""The reveal: the price, the charge and the deliveries are one transaction."""

import json
import logging
import uuid
from collections.abc import Iterable, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.credits import service as credits
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext
from prooflead.delivery import service
from prooflead.delivery.models import Contact, PriceIn, PriceOut, PriceRow, RevealIn, RevealOut
from prooflead.delivery.models import RevealRow as Row
from prooflead.delivery.service import Priced, Record
from prooflead.errors import ApiError
from prooflead.fields.models import CONTACT_TYPES
from prooflead.plans.service import active_plan, check_not_suspended
from prooflead.rates.models import RateCard
from prooflead.rates.service import active, for_plan

log = logging.getLogger("prooflead.delivery")

_FIND = text(
    "SELECT request_hash, rows, charged, balance FROM core.reveals"
    " WHERE account_id = :account AND key = :key"
)
_KEEP = text(
    "INSERT INTO core.reveals"
    " (account_id, key, user_id, request_hash, charge_id, rows, charged, balance, created_at)"
    " VALUES (:account, :key, :user, :hash, :charge, CAST(:rows AS jsonb), :charged, :balance,"
    " :now)"
)


async def _card(session: AsyncSession, account: str) -> RateCard:
    card = RateCard.model_validate((await active(session)).card)
    return for_plan(card, (await active_plan(session, account)).key)


def _price_row(record: Record, priced: Priced) -> PriceRow:
    return PriceRow(
        id=record.id,
        requested_ids=record.requested,
        credits=priced.credits,
        reasons=priced.reasons,
    )


async def price(
    session: AsyncSession, cipher: ContactCipher, account: str, body: PriceIn
) -> PriceOut:
    """The price now. A later reveal can have a different price."""
    await check_not_suspended(session, account)
    fields = await service.chosen_fields(session, account, body.entity, body.fields)
    records = await service.read_records(session, cipher, body.entity, body.ids)
    priced = await service.price_records(
        session, account, records, fields, await _card(session, account),
        allow_unknown=body.allow_unknown,
    )  # fmt: skip
    rows = [_price_row(*pair) for pair in zip(records, priced, strict=True)]
    return PriceOut(rows=rows, credits=sum(row.credits for row in rows))


async def reveal(
    session: AsyncSession, cipher: ContactCipher, ctx: AccessContext, body: RevealIn
) -> RevealOut:
    """Takes the credits and gives the values. The same key gives the first answer again."""
    account = str(ctx.account_id)
    # The lock comes first. So a parallel request sees the deliveries and the key of this one.
    now = await credits.lock_account(session, account)
    await check_not_suspended(session, account)
    digest = credits.request_hash(**body.model_dump(exclude={"key"}), user=ctx.user_id)
    old = (await session.execute(_FIND, {"account": account, "key": body.key})).one_or_none()
    if old is not None:
        if old.request_hash != digest:
            raise credits.key_reused()
        ids = [uuid.UUID(row["id"]) for row in old.rows]
        records = await service.read_records(session, cipher, body.entity, ids)
        return RevealOut(rows=_rows(old.rows, records), charged=old.charged, balance=old.balance)

    fields = await service.chosen_fields(session, account, body.entity, body.fields)
    if faults := {
        f"fields.{body.fields.index(item.key)}": "The search shows this value without a price."
        for item in fields
        if item.type not in CONTACT_TYPES
    }:
        raise ApiError(422, "invalid_request", "The request is not valid.", faults)
    records = await service.read_records(session, cipher, body.entity, body.ids)
    priced = await service.price_records(
        session, account, records, fields, await _card(session, account),
        allow_unknown=body.allow_unknown, now=now,
    )  # fmt: skip
    charged = sum(item.credits for item in priced)
    charge = None
    if charged:
        charge = await credits.charge(session, account, charged, f"reveal:{body.key}", ctx.user_id)
    await service.save_deliveries(session, account, priced, charge, ctx.user_id, now)
    balance = (await credits.balance(session, account)).available
    # Only the hashes of the values, so that the answer can find the same values again.
    rows = [
        _price_row(record, item).model_dump(mode="json")
        | {"digests": {key: _open(record)[1][key] for key in service.given(item)}}
        for record, item in zip(records, priced, strict=True)
    ]
    values: dict[str, Any] = {
        "account": account,
        "key": body.key,
        "user": ctx.user_id,
        "hash": digest,
    }
    values |= {"charge": charge, "charged": charged, "balance": balance, "now": now}
    async with service.staff_rights(session):
        await session.execute(_KEEP, values | {"rows": json.dumps(rows)})
    log.info("reveal", extra={"records": len(rows), "credits": charged})
    return RevealOut(rows=_rows(rows, records), charged=charged, balance=balance)


def _open(record: Record) -> tuple[dict[str, str], dict[str, str]]:
    """The contact values and their hashes, with those of the company."""
    firm = record.company or record
    return firm.contacts | record.contacts, firm.digests | record.digests


def _rows(stored: Iterable[dict[str, Any]], records: Sequence[Record]) -> list[Row]:
    """The rows of an answer. A value that changed after the payment is not in them."""
    found = {one: record for record in records for one in (record.id, *record.requested)}
    result = []
    for row in stored:
        if record := found.get(uuid.UUID(row["id"])):
            digests = _open(record)[1]
            contacts = {
                key: _contact(record, key)
                for key, digest in row["digests"].items()
                if digests.get(key) == digest
            }
            values = {name: value for name, value in row.items() if name != "digests"}
            result.append(Row(**values, contacts=contacts))
    return result


def _contact(record: Record, key: str) -> Contact:
    owner = record if key in record.contacts else record.company
    assert owner is not None  # noqa: S101 - the caller found the hash of this value
    value = owner.contacts[key]
    if key in owner.emails:
        return Contact(value=value, **owner.emails[key]._asdict())
    more = owner.row["attributes"]
    extension = more.get(f"{key}_extension")
    return Contact(
        value=value,
        extension=None if extension is None else str(extension),
        line_type=more.get(f"{key}_line_type"),
        # The person asked for this, so the flag is for the number in each field.
        do_not_call=any(
            more.get(f"{name}_do_not_call") is True
            for name, other in owner.contacts.items()
            if other == value
        ),
    )
