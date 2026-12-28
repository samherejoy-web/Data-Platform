"""The one check for the question "can this account get this record now?"

The search, the price, the reveal and the export call `allowed`. No other code reads records for
a customer. An error here must stop the request, so no caller can catch it.
"""

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.control import gates
from prooflead.control.entries import group_hits
from prooflead.control.keys import Kind
from prooflead.crypto import ContactCipher
from prooflead.fields.models import Entity
from prooflead.imports.load import members_of

_TABLES = {Entity.person: "people", Entity.company: "companies"}


async def hidden_for(
    session: AsyncSession,
    entity: Entity,
    records: Mapping[uuid.UUID, Mapping[str, Any]],
    account: str | None = None,
) -> dict[uuid.UUID, set[str | None]]:
    """Who cannot get each record. None in the set means everybody.

    With `account`, this reads only the global list and the list of this account. A person also
    goes away if the account has the domain of the company in its list.
    """
    companies = {row["company_id"] for row in records.values() if row.get("company_id")}
    if entity == Entity.company:
        companies = set()
    groups: dict[uuid.UUID, Sequence[uuid.UUID]] = {one: () for one in (*records, *companies)}
    groups |= await members_of(session, groups)
    hits = await group_hits(session, groups, account)
    result = {}
    for key, row in records.items():
        hidden = {hit.account for hit in hits[key]}
        if companies and row.get("company_id"):
            of_company = hits[row["company_id"]]
            hidden |= {hit.account for hit in of_company if hit.kind == Kind.domain}
        result[key] = hidden
    return result


async def allowed(
    session: AsyncSession,
    cipher: ContactCipher,
    account: str,
    entity: Entity,
    ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, Mapping[str, Any]]:
    """The records that this account can get now. The session needs staff rights.

    It leaves out a record if one hash of the full merged record is in the global list or in the
    list of the account. A record whose hashes are not known also stays out.

    It also leaves out a person of a closed market. If only the emails or only the phone numbers
    of the market are open, the person has no other contact values. It refuses a buyer of a
    refused country.
    """
    if not account:
        raise ValueError("the check needs an account")
    now, plan = await gates.for_account(session, account)
    rows = await session.execute(
        text(
            f"SELECT * FROM core.{_TABLES[entity]}"  # noqa: S608 - a fixed name
            " WHERE id = ANY(CAST(:ids AS uuid[])) AND status = 'active'"
        ),
        {"ids": list(ids)},
    )
    records: dict[uuid.UUID, Mapping[str, Any]] = {row["id"]: dict(row) for row in rows.mappings()}
    hidden = await hidden_for(session, entity, records, account)
    records = {key: row for key, row in records.items() if not hidden[key]}
    if entity == Entity.company:
        return records
    markets = await gates.markets_of(session, cipher, records)
    classes = {key: gates.open_classes(now, plan, market) for key, market in markets.items()}
    return {
        key: gates.without_closed(cipher, row, classes[key])
        for key, row in records.items()
        if classes[key]
    }
