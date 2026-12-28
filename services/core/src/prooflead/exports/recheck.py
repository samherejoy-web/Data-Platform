"""The second check of the delivered records, before each time that their file goes out.

A person can opt out, or a market can close, after the delivery of a group. So the worker checks
all rows before it makes the file, and each download checks them again.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.control.entries import find_entries
from prooflead.control.keys import record_hashes
from prooflead.crypto import ContactCipher
from prooflead.delivery.service import Record, read_records, staff_rights
from prooflead.fields.models import CONTACT_TYPES, Entity, FieldDef

EXTENSION = " ext. "
DO_NOT_CALL = "_do_not_call"
_AT_ONCE = 1000

_CONTENT = text(
    "SELECT position, root_id, content FROM core.export_rows"
    " WHERE export_id = :id AND state = 'delivered' AND content IS NOT NULL AND position > :after"
    " ORDER BY position LIMIT :rows"
)


@dataclass(repr=False)
class Row:
    """A delivered row with its values of now. It has contact values in clear text."""

    position: int
    # Null: the record cannot go out now.
    values: dict[str, Any] | None
    changed: bool


def _open_values(
    record: Record, values: Mapping[str, Any], fields: Mapping[str, FieldDef]
) -> tuple[dict[str, Any], dict[str, str]]:
    """The values that can go out, and the contact values that the record does not have now.

    It leaves out the values of a closed class and of a hidden company.
    """
    kept, old = {}, {}
    for key, value in values.items():
        item = fields.get(key) or fields.get(key.removesuffix(DO_NOT_CALL))
        owner = record.owner(item) if item else None
        if item is None or owner is None:
            continue
        if item.type in CONTACT_TYPES:
            now = owner.contacts.get(item.key)
            if now is None:
                continue
            if key == item.key and (found := str(value).partition(EXTENSION)[0]) != now:
                old[key] = found
        kept[key] = value
    return kept, old


async def check_rows(session: AsyncSession, cipher: ContactCipher, export: Any) -> list[Row]:
    """All delivered rows of an export, in their order. An error must stop the file."""
    entity = Entity(export.entity)
    wanted = select(FieldDef).where(FieldDef.key.in_([item["key"] for item in export.columns]))
    fields = {item.key: item for item in await session.scalars(wanted)}
    result: list[Row] = []
    after = 0
    while True:
        values = {"id": export.id, "after": after, "rows": _AT_ONCE}
        rows = (await session.execute(_CONTENT, values)).all()
        if not rows:
            return result
        after = rows[-1].position
        # This is the one check for "can this account get this record now?".
        records = await read_records(
            session, cipher, export.account_id, entity, [row.root_id for row in rows]
        )
        place = {one: record for record in records for one in record.requested}
        checked = []
        for row in rows:
            before = json.loads(cipher.open(row.content))
            record = place.get(row.root_id)
            now, old = _open_values(record, before, fields) if record else (None, {})
            checked.append((row.position, before, now, old))
        # The check knows only the hashes of the record. An older value of the file has its own.
        hashes = {
            value: record_hashes(cipher, [value])
            for _, _, _, old in checked
            for value in old.values()
        }
        async with staff_rights(session):
            entries = await find_entries(session, set().union(*hashes.values()), export.account_id)
        for position, before, now, old in checked:
            for key, value in old.items():
                if now is None or not entries.keys() & hashes[value]:
                    continue
                if fields[key].entity == entity:
                    now = None
                else:
                    now = {one: kept for one, kept in now.items() if one != key}
            result.append(Row(position, now, now != before))
