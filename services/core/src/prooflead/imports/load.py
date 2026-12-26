"""Writes the clean rows of a batch, merges records, and undoes a batch.

record_sources keeps the values of each batch for each record. `_rebuild` makes the visible record
from these rows. So a load and an undo use the same rule for the value that wins.

A chunk of rows and its checkpoint are one transaction. After a stop, the next worker continues
at the checkpoint.
"""

import json
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from itertools import islice
from typing import Any

from anyio import to_thread
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.fields.models import CONTACT_TYPES, Entity, FieldDef, FieldStatus
from prooflead.fields.models import Storage as FieldStorage
from prooflead.imports.mapping import MapItem, apply
from prooflead.imports.models import Batch, Status
from prooflead.imports.normalise import Clean, clean_record, company_match_name
from prooflead.imports.readers import BadFile, Row, open_tables
from prooflead.imports.service import SYSTEM_KEYS, fail, local_copy
from prooflead.jobs import WORKER
from prooflead.storage import Storage

DRY_ROWS = 10_000
UNDO_RECORDS = 500
# Any fixed number. All loads and undos take the same lock, so two batches cannot make the same
# record two times. The slow parts, which read and clean the rows, run without the lock.
_LOCK = text("SELECT pg_advisory_xact_lock(7266003)")

# The match keys from strong to weak.
_ORDER = {
    Entity.person: ("linkedin", "email", "phone_name", "name_company_city"),
    Entity.company: ("cin", "domain", "company_linkedin", "company_name_country"),
}
# A record has only one value of these. Two records with different values are not the same, if
# only a weaker key connects them.
_SINGLE = {
    Entity.person: ("linkedin",),
    Entity.company: ("cin", "domain", "company_linkedin"),
}
# The same name at the same company is not sufficient for a merge. It makes a review pair.
_SOFT = "name_company"
# These values describe the title, so they always come from the same source as the title.
_TITLE_VALUES = frozenset(
    "normalised_title job_specialty sub_department department job_function seniority"
    " seniority_rank management_level board_member".split()
)
_TABLES = {Entity.person: "people", Entity.company: "companies"}

Key = tuple[str, bytes]


@dataclass
class Counts:
    read: int = 0
    created: int = 0
    merged: int = 0
    rejected: int = 0
    quarantined: int = 0

    def add(self, other: "Counts") -> None:
        for name, value in asdict(other).items():
            setattr(self, name, getattr(self, name) + value)


class _Schema:
    """The parts of the field registry that a load needs."""

    def __init__(self, fields: Sequence[FieldDef]) -> None:
        self.types = {f.key: (f.entity, f.type) for f in fields if f.key not in SYSTEM_KEYS}
        self.contacts = frozenset(f.key for f in fields if f.type in CONTACT_TYPES)
        self.columns = {
            entity: sorted(
                f.key
                for f in fields
                if f.entity == entity
                and f.storage == FieldStorage.column
                and f.key not in self.contacts
                and not f.key.endswith(("created_date", "updated_date"))
            )
            for entity in Entity
        }


@dataclass
class _Source:
    """The values of one batch for one record."""

    record_id: uuid.UUID
    entity: Entity
    fields: dict[str, Any] = field(default_factory=dict)
    contacts: dict[str, str] = field(default_factory=dict)
    keys: set[Key] = field(default_factory=set)
    company_id: uuid.UUID | None = None

    def join(self, fields: dict[str, Any], contacts: dict[str, str]) -> None:
        """Adds one more row of the same batch. The longer value wins, and lists join."""
        title = fields.get("title")
        if title and _longer(title, self.fields.get("title")):
            for name in _TITLE_VALUES:
                self.fields.pop(name, None)
        elif title or "title" in self.fields:
            fields = {k: v for k, v in fields.items() if k not in _TITLE_VALUES}
        for old, new in ((self.fields, fields), (self.contacts, contacts)):
            for name, value in new.items():
                if isinstance(value, list) and isinstance(old.get(name), list):
                    old[name] = list(dict.fromkeys([*old[name], *value]))
                elif _longer(value, old.get(name)):
                    old[name] = value


def _longer(new: Any, old: Any) -> bool:
    return old is None or (len(str(new)), str(new)) > (len(str(old)), str(old))


def _plain(value: object) -> object:
    """A value that JSON can hold. PostgreSQL makes it into the type of the column again."""
    if isinstance(value, date):
        return value.isoformat()
    return str(value) if isinstance(value, Decimal) else value


# Which record gets a row


@dataclass
class _Item:
    keys: list[Key]
    soft: bytes | None = None


@dataclass
class _Decision:
    records: list[uuid.UUID]
    created: set[uuid.UUID]
    first: list[bool]  # This row made its record.
    merges: list[tuple[uuid.UUID, uuid.UUID]]  # The loser and the winner.
    pairs: set[tuple[uuid.UUID, uuid.UUID]]
    new_keys: dict[Key, uuid.UUID]


class _Matcher:
    """Finds the record of each row. It works in memory, on the keys that one chunk needs."""

    def __init__(
        self,
        entity: Entity,
        known: dict[Key, uuid.UUID],
        singles: dict[uuid.UUID, dict[str, set[bytes]]],
    ) -> None:
        self._rank = {kind: number for number, kind in enumerate(_ORDER[entity])}
        self._single = _SINGLE[entity]
        self._known = known
        self._singles = singles
        self._moved: dict[uuid.UUID, uuid.UUID] = {}
        self.result = _Decision([], set(), [], [], set(), {})

    def _root(self, record: uuid.UUID) -> uuid.UUID:
        while record in self._moved:
            record = self._moved[record]
        return record

    def _differ(
        self, one: dict[str, set[bytes]], record: uuid.UUID, linked_by: str
    ) -> bool:
        other = self._singles.get(record, {})
        return any(
            kind in one and kind in other and not one[kind] & other[kind]
            for kind in self._single
            if self._rank[kind] < self._rank[linked_by]
        )

    def _pair(self, one: uuid.UUID, other: uuid.UUID) -> None:
        if one != other:
            self.result.pairs.add((min(one, other), max(one, other)))

    def add(self, item: _Item) -> None:
        keys = sorted(item.keys, key=lambda key: self._rank[key[0]])
        own = {kind: {digest} for kind, digest in keys if kind in self._single}
        hits: dict[uuid.UUID, str] = {}
        for key in keys:
            if key in self._known:
                hits.setdefault(self._root(self._known[key]), key[0])
        target = next((r for r, kind in hits.items() if not self._differ(own, r, kind)), None)
        self.result.first.append(target is None)
        if target is None:
            target = uuid.uuid4()
            self.result.created.add(target)
        for record, kind in hits.items():
            if record == target:
                continue
            both = {k: own.get(k, set()) | self._singles.get(target, {}).get(k, set())
                    for k in self._single}  # fmt: skip
            if self._differ({k: v for k, v in both.items() if v}, record, kind):
                self._pair(record, target)
            else:
                self._merge(record, target)
        mine = self._singles.setdefault(target, {})
        for kind, digests in own.items():
            mine.setdefault(kind, set()).update(digests)
        for key in keys:
            self._claim(key, target)
        if item.soft is not None:
            holder = self._root(self._claim((_SOFT, item.soft), target))
            self._pair(holder, target)
        self.result.records.append(target)

    def _claim(self, key: Key, target: uuid.UUID) -> uuid.UUID:
        if key not in self._known:
            self._known[key] = self.result.new_keys[key] = target
        return self._known[key]

    def _merge(self, loser: uuid.UUID, winner: uuid.UUID) -> None:
        self._moved[loser] = winner
        self.result.merges.append((loser, winner))
        mine = self._singles.setdefault(winner, {})
        for kind, digests in self._singles.get(loser, {}).items():
            mine.setdefault(kind, set()).update(digests)


_FIND_KEYS = text(
    "SELECT k.kind, k.digest, k.record_id FROM core.record_keys k"
    " JOIN unnest(CAST(:kinds AS text[]), CAST(:digests AS bytea[])) AS n (kind, digest)"
    " ON k.digest = n.digest AND k.kind = n.kind"
)
# The path from each record to the record that it is a part of now.
_FIND_ROOTS = text(
    "WITH RECURSIVE path (start, id) AS ("
    " SELECT i, i FROM unnest(CAST(:ids AS uuid[])) AS i"
    " UNION ALL SELECT p.start, m.winner_id FROM path p"
    " JOIN core.record_merges m ON m.loser_id = p.id)"
    " SELECT p.start, p.id FROM path p WHERE NOT EXISTS"
    " (SELECT FROM core.record_merges m WHERE m.loser_id = p.id)"
)
# Each root and all records that are a part of it.
_FIND_MEMBERS = text(
    "WITH RECURSIVE part (root, id) AS ("
    " SELECT i, i FROM unnest(CAST(:ids AS uuid[])) AS i"
    " UNION ALL SELECT p.root, m.loser_id FROM part p"
    " JOIN core.record_merges m ON m.winner_id = p.id)"
    " SELECT root, id FROM part"
)
_FIND_SINGLES = text(
    "SELECT record_id, kind, digest FROM core.record_keys"
    " WHERE record_id = ANY(CAST(:ids AS uuid[])) AND kind = ANY(CAST(:kinds AS text[]))"
)
_ADD_KEYS = text(
    "INSERT INTO core.record_keys (kind, digest, entity, record_id, batch_id)"
    " SELECT * FROM unnest(CAST(:kinds AS text[]), CAST(:digests AS bytea[]),"
    " CAST(:entities AS text[]), CAST(:records AS uuid[]), CAST(:batches AS uuid[]))"
    " ON CONFLICT DO NOTHING"
)


async def _roots(session: AsyncSession, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    rows = await session.execute(_FIND_ROOTS, {"ids": list(set(ids))})
    return {start: root for start, root in rows}


async def _members(
    session: AsyncSession, roots: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    found: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for root, member in await session.execute(_FIND_MEMBERS, {"ids": list(set(roots))}):
        found[root].append(member)
    return found


async def _match(session: AsyncSession, entity: Entity, items: Sequence[_Item]) -> _Decision:
    wanted = {key for item in items for key in item.keys}
    wanted |= {(_SOFT, item.soft) for item in items if item.soft is not None}
    values = {"kinds": [kind for kind, _ in wanted], "digests": [digest for _, digest in wanted]}
    rows = (await session.execute(_FIND_KEYS, values)).all()
    roots = await _roots(session, (row.record_id for row in rows))
    known = {(row.kind, row.digest): roots[row.record_id] for row in rows}
    owner = {
        member: root
        for root, members in (await _members(session, known.values())).items()
        for member in members
    }
    singles: dict[uuid.UUID, dict[str, set[bytes]]] = defaultdict(lambda: defaultdict(set))
    ids = {"ids": list(owner), "kinds": list(_SINGLE[entity])}
    for record, kind, digest in await session.execute(_FIND_SINGLES, ids):
        singles[owner[record]][kind].add(digest)
    matcher = _Matcher(entity, known, {record: dict(kinds) for record, kinds in singles.items()})
    for item in items:
        matcher.add(item)
    return matcher.result


async def _save_decision(
    session: AsyncSession, entity: Entity, batch_id: uuid.UUID, decision: _Decision
) -> None:
    if decision.new_keys:
        count = len(decision.new_keys)
        await session.execute(
            _ADD_KEYS,
            {
                "kinds": [kind for kind, _ in decision.new_keys],
                "digests": [digest for _, digest in decision.new_keys],
                "entities": [str(entity)] * count,
                "records": list(decision.new_keys.values()),
                "batches": [batch_id] * count,
            },
        )
    if decision.merges:
        await session.execute(
            text(
                "INSERT INTO core.record_merges (loser_id, winner_id, entity, batch_id)"
                " VALUES (:loser, :winner, :entity, :batch)"
            ),
            [
                {"loser": loser, "winner": winner, "entity": str(entity), "batch": batch_id}
                for loser, winner in decision.merges
            ],
        )
    if decision.pairs:
        await session.execute(
            text(
                "INSERT INTO core.review_pairs (entity, left_id, right_id, reason, batch_id)"
                " VALUES (:entity, :left, :right, 'keys_disagree', :batch) ON CONFLICT DO NOTHING"
            ),
            [
                {"entity": str(entity), "left": left, "right": right, "batch": batch_id}
                for left, right in decision.pairs
            ],
        )


# The values of each batch, and the visible record


async def _save_sources(
    session: AsyncSession, cipher: ContactCipher, batch: Batch, sources: dict[uuid.UUID, _Source]
) -> None:
    """Adds the values. An earlier chunk of the same batch can have values of the same record."""
    if not sources:
        return
    rows = await session.execute(
        text(
            "SELECT record_id, fields, contacts, keys, company_id FROM core.record_sources"
            " WHERE batch_id = :batch AND record_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"batch": batch.id, "ids": list(sources)},
    )
    for row in rows:
        source = sources[row.record_id]
        source.join(row.fields, _open(cipher, row.contacts))
        source.keys |= {(kind, bytes.fromhex(digest)) for kind, digest in row.keys}
        source.company_id = source.company_id or row.company_id
    await session.execute(
        text(
            "INSERT INTO core.record_sources (record_id, batch_id, entity, source_date, priority,"
            " fields, contacts, keys, company_id) VALUES (:record, :batch, :entity, :date,"
            " :priority, CAST(:fields AS jsonb), :contacts, CAST(:keys AS jsonb), :company)"
            " ON CONFLICT (record_id, batch_id) DO UPDATE SET fields = excluded.fields,"
            " contacts = excluded.contacts, keys = excluded.keys, company_id = excluded.company_id"
        ),
        [
            {
                "record": source.record_id,
                "batch": batch.id,
                "entity": str(source.entity),
                "date": batch.source_date,
                "priority": batch.priority,
                "fields": json.dumps(source.fields),
                "contacts": _seal(cipher, source.contacts),
                "keys": json.dumps([[kind, digest.hex()] for kind, digest in sorted(source.keys)]),
                "company": source.company_id,
            }
            for source in sources.values()
        ],
    )


def _seal(cipher: ContactCipher, contacts: dict[str, str]) -> bytes | None:
    return cipher.seal(json.dumps(contacts)) if contacts else None


def _open(cipher: ContactCipher, contacts: bytes | None) -> dict[str, str]:
    values: dict[str, str] = json.loads(cipher.open(contacts)) if contacts else {}
    return values


@dataclass
class _Values:
    """One row of record_sources with its contact values in clear text."""

    date: date | None
    priority: int
    values: dict[str, Any]
    company_id: uuid.UUID | None
    meta: dict[str, Any]

    @property
    def rank(self) -> tuple[date, int]:
        return self.date or date.min, self.priority


def _fold(sources: Sequence[_Values], contacts: frozenset[str]) -> dict[str, Any]:
    """The value that wins for each field: newest source, then priority, then longest value."""
    winners: dict[str, _Values] = {}
    result: dict[str, Any] = {}
    ordered = sorted(sources, key=lambda source: source.rank, reverse=True)
    for source in ordered:
        for name, value in source.values.items():
            old = result.get(name)
            if isinstance(value, list) and isinstance(old, list):
                result[name] = list(dict.fromkeys([*old, *value]))
            elif old is None or (
                winners[name].rank == source.rank and _longer(value, old)
            ):
                result[name], winners[name] = value, source
    # A value that describes another value comes from the same source, or it is empty.
    for name in list(result):
        leader = "title" if name in _TITLE_VALUES else _contact_of(name, contacts)
        if leader and leader in winners:
            value = winners[leader].values.get(name)
            if value is None:
                del result[name]
            else:
                result[name] = value
    return result


def _contact_of(name: str, contacts: frozenset[str]) -> str | None:
    """The email or phone field that a field such as primary_email_status describes."""
    while "_" in name:
        name = name.rpartition("_")[0]
        if name in contacts:
            return name
    return None


async def _rebuild(
    session: AsyncSession,
    cipher: ContactCipher,
    schema: _Schema,
    entity: Entity,
    touched: Iterable[uuid.UUID],
) -> None:
    """Makes the visible records again from their sources. It removes a record without sources."""
    ids = set(touched)
    if not ids:
        return
    roots = set((await _roots(session, ids)).values())
    parts = await _members(session, roots)
    members = [member for group in parts.values() for member in group]
    rows = await session.execute(
        text(
            "SELECT s.record_id, s.batch_id, s.source_date, s.priority, s.fields, s.contacts,"
            " s.company_id, b.source_name, b.source_class FROM core.record_sources s"
            " JOIN core.import_batches b ON b.id = s.batch_id"
            " WHERE s.record_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": members},
    )
    prefix = "company_" if entity == Entity.company else ""
    found: dict[uuid.UUID, list[_Values]] = defaultdict(list)
    for row in rows:
        found[row.record_id].append(
            _Values(
                row.source_date,
                row.priority,
                row.fields | _open(cipher, row.contacts),
                row.company_id,
                {
                    f"{prefix}import_batch": str(row.batch_id),
                    f"{prefix}source_name": row.source_name,
                    f"{prefix}source_class": row.source_class,
                    f"{prefix}collected_date": row.source_date and row.source_date.isoformat(),
                },
            )
        )
    companies = await _roots(
        session, {s.company_id for group in found.values() for s in group if s.company_id}
    )
    records, gone = [], []
    for root, group in parts.items():
        everything = [source for member in group for source in found[member]]
        if not everything:
            gone += group
            continue
        for member in group:
            sources = everything if member == root else found[member]
            records.append(_record(cipher, schema, entity, member, root, sources, companies))
    await _write_records(session, schema, entity, records)
    if gone:
        await _delete_records(session, entity, gone)


def _record(
    cipher: ContactCipher,
    schema: _Schema,
    entity: Entity,
    member: uuid.UUID,
    root: uuid.UUID,
    sources: Sequence[_Values],
    companies: dict[uuid.UUID, uuid.UUID],
) -> dict[str, Any]:
    values = _fold(sources, schema.contacts)
    contacts = {name: values.pop(name) for name in list(values) if name in schema.contacts}
    sealed = _seal(cipher, contacts)
    record: dict[str, Any] = {name: None for name in schema.columns[entity]}
    if sources:
        best = max(sources, key=lambda source: source.rank)
        record |= best.meta
        if entity == Entity.person:
            with_company = [source for source in sources if source.company_id]
            if with_company:
                company = max(with_company, key=lambda source: source.rank).company_id
                assert company  # noqa: S101 - for the type check
                record["company_id"] = str(companies[company])
    record |= {name: values.pop(name) for name in list(values) if name in record}
    return record | {
        "id": str(member),
        "status": "active" if member == root else "merged",
        "merged_into": None if member == root else str(root),
        "attributes": values,
        # The text form of bytea, because the row goes to the database as JSON.
        "contacts": None if sealed is None else "\\x" + sealed.hex(),
    }


async def _write_records(
    session: AsyncSession, schema: _Schema, entity: Entity, records: Sequence[dict[str, Any]]
) -> None:
    if not records:
        return
    names = ["id", "status", "merged_into", "attributes", "contacts", *schema.columns[entity]]
    if entity == Entity.person:
        names.append("company_id")
    table, columns = _TABLES[entity], ", ".join(names)
    changes = ", ".join(f"{name} = excluded.{name}" for name in names[1:])
    updated = "company_updated_date" if entity == Entity.company else "updated_date"
    # The names are the keys of the registry that have a real column. Their form is fixed.
    await session.execute(
        text(
            f"INSERT INTO core.{table} ({columns})"  # noqa: S608
            f" SELECT {columns} FROM jsonb_populate_recordset(NULL::core.{table},"
            " CAST(:rows AS jsonb))"
            f" ON CONFLICT (id) DO UPDATE SET {changes}, {updated} = CURRENT_DATE,"
            " changed_at = now()"
        ),
        {"rows": json.dumps(records)},
    )


async def _delete_records(
    session: AsyncSession, entity: Entity, ids: Sequence[uuid.UUID]
) -> None:
    values = {"ids": list(ids)}
    for statement in (
        "DELETE FROM core.record_keys WHERE record_id = ANY(CAST(:ids AS uuid[]))",
        "DELETE FROM core.record_merges WHERE loser_id = ANY(CAST(:ids AS uuid[]))",
        "DELETE FROM core.review_pairs WHERE left_id = ANY(CAST(:ids AS uuid[]))"
        " OR right_id = ANY(CAST(:ids AS uuid[]))",
        f"DELETE FROM core.{_TABLES[entity]}"  # noqa: S608 - a fixed name
        " WHERE id = ANY(CAST(:ids AS uuid[]))",
    ):
        await session.execute(text(statement), values)


# One chunk of rows


@dataclass
class _Ready:
    """A row of the file after the cleaning. The keys are hashes already."""

    number: int
    clean: Clean | None
    quarantine: str | None = None
    person_keys: list[Key] = field(default_factory=list)
    company_keys: list[Key] = field(default_factory=list)


def _prepare(
    rows: Iterator[Row],
    size: int,
    items: Sequence[MapItem],
    schema: _Schema,
    cipher: ContactCipher,
) -> list[_Ready]:
    """Reads and cleans the next rows. This needs the processor, so it runs in a thread."""
    ready = []
    for row in islice(rows, size):
        if row.error:
            ready.append(_Ready(row.number, None, quarantine=row.error))
            continue
        clean = clean_record(apply(items, row), schema.types)
        found: dict[str, list[Key]] = {Entity.person: [], Entity.company: []}
        for key in clean.keys:
            found[key.entity].append((key.kind, cipher.digest(key.kind, key.value)))
        name = clean.company.get("company_name")
        if name and not found[Entity.company]:
            # A company without a country or a domain. All such rows with one name are one company.
            value = f"{company_match_name(str(name))}|"
            kind = "company_name_country"
            found[Entity.company].append((kind, cipher.digest(kind, value)))
        ready.append(
            _Ready(
                row.number,
                clean,
                person_keys=list(dict.fromkeys(found[Entity.person])),
                company_keys=list(dict.fromkeys(found[Entity.company])),
            )
        )
    return ready


async def write_chunk(
    session: AsyncSession,
    cipher: ContactCipher,
    schema: _Schema,
    batch: Batch,
    rows: Sequence[_Ready],
) -> Counts:
    """Writes the rows in the transaction of the caller, which holds the lock."""
    counts = Counts(read=len(rows))
    good: list[tuple[_Ready, Clean]] = []
    refused = []
    for row in rows:
        if row.clean is None:
            counts.quarantined += 1
            refused.append((row.number, "quarantined", row.quarantine))
        elif row.clean.reject:
            counts.rejected += 1
            refused.append((row.number, "rejected", row.clean.reject))
        else:
            good.append((row, row.clean))
    if refused:
        await session.execute(
            text(
                "INSERT INTO core.import_rejects (batch_id, row_number, kind, reason)"
                " VALUES (:batch, :number, :kind, :reason) ON CONFLICT DO NOTHING"
            ),
            [
                {"batch": batch.id, "number": number, "kind": kind, "reason": reason}
                for number, kind, reason in refused
            ],
        )
    with_company = [(row, clean) for row, clean in good if row.company_keys]
    chosen = await _match(
        session, Entity.company, [_Item(row.company_keys) for row, _ in with_company]
    )
    await _save_decision(session, Entity.company, batch.id, chosen)
    companies = {
        row.number: company
        for (row, _), company in zip(with_company, chosen.records, strict=True)
    }
    await _save_values(
        session, cipher, schema, batch, Entity.company, chosen,
        [(row.company_keys, clean.company, None) for row, clean in with_company],
    )  # fmt: skip
    with_person = [(row, clean) for row, clean in good if clean.person]
    decided = await _match(
        session,
        Entity.person,
        [
            _Item(row.person_keys, _soft_key(cipher, clean, companies.get(row.number)))
            for row, clean in with_person
        ],
    )
    await _save_decision(session, Entity.person, batch.id, decided)
    await _save_values(
        session, cipher, schema, batch, Entity.person, decided,
        [(row.person_keys, clean.person, companies.get(row.number)) for row, clean in with_person],
    )  # fmt: skip
    # A row counts for its person. A row with only a company counts for the company.
    first = {row.number: new for (row, _), new in zip(with_company, chosen.first, strict=True)}
    first |= {row.number: new for (row, _), new in zip(with_person, decided.first, strict=True)}
    counts.created = sum(first.values())
    counts.merged = len(good) - counts.created
    return counts


def _soft_key(cipher: ContactCipher, clean: Clean, company: uuid.UUID | None) -> bytes | None:
    name = clean.person.get("full_name")
    if not name or company is None:
        return None
    return cipher.digest(_SOFT, f"{str(name).casefold()}|{company}")


async def _save_values(
    session: AsyncSession,
    cipher: ContactCipher,
    schema: _Schema,
    batch: Batch,
    entity: Entity,
    decision: _Decision,
    rows: Sequence[tuple[list[Key], dict[str, object], uuid.UUID | None]],
) -> None:
    sources: dict[uuid.UUID, _Source] = {}
    for record, (keys, values, company) in zip(decision.records, rows, strict=True):
        source = sources.setdefault(record, _Source(record, entity))
        plain = {name: _plain(value) for name, value in values.items() if value is not None}
        source.join(
            {name: value for name, value in plain.items() if name not in schema.contacts},
            {name: str(value) for name, value in plain.items() if name in schema.contacts},
        )
        source.keys.update(keys)
        source.company_id = source.company_id or company
    await _save_sources(session, cipher, batch, sources)
    losers = [loser for loser, _ in decision.merges]
    await _rebuild(session, cipher, schema, entity, [*sources, *losers])
    if entity == Entity.company and losers:
        await _rebuild_people_of(session, cipher, schema, losers)


async def _rebuild_people_of(
    session: AsyncSession, cipher: ContactCipher, schema: _Schema, companies: Sequence[uuid.UUID]
) -> None:
    people = await session.scalars(
        text(
            "SELECT DISTINCT record_id FROM core.record_sources"
            " WHERE company_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": list(companies)},
    )
    await _rebuild(session, cipher, schema, Entity.person, people)


# The jobs


async def _schema(session: AsyncSession) -> _Schema:
    query = select(FieldDef).where(FieldDef.status == FieldStatus.active)
    return _Schema((await session.scalars(query)).all())


class _DryRunEnd(Exception):
    """Rolls back the transaction of a dry run."""


@asynccontextmanager
async def _rolled_back(database: Database) -> AsyncIterator[AsyncSession]:
    try:
        async with database.session(WORKER) as session:
            yield session
            raise _DryRunEnd
    except _DryRunEnd:
        pass


async def run_batch(
    database: Database,
    storage: Storage,
    cipher: ContactCipher,
    batch_id: uuid.UUID,
    *,
    dry: bool,
    chunk: int = 1000,
) -> Counts:
    """Loads the batch from its checkpoint. A dry run reads fewer rows and writes no record."""
    async with database.session(WORKER) as session:
        batch = await session.get(Batch, batch_id)
        schema = await _schema(session)
    if batch is None:
        return Counts()
    if not dry and batch.status == Status.done:
        return Counts(**(batch.counts or {}))
    if dry and batch.status == Status.running:
        # The test of the count uses a batch that is ready to run.
        pass
    elif batch.status != (Status.dry_run if dry else Status.running):
        return Counts()
    items = [MapItem.model_validate(item) for item in batch.mapping]
    try:
        async with local_copy(storage, batch.upload_id, batch.size_bytes) as path:
            tables = await to_thread.run_sync(open_tables, path, batch.filename)
            table = next((t for t in tables if t.name == batch.table_name), tables[0])
            if dry:
                return await _dry_run(database, cipher, schema, batch, table.rows(), items, chunk)
            return await _load(database, cipher, schema, batch, table.rows(), items, chunk)
    except BadFile as error:
        await fail(database, batch_id, error.code)
        return Counts()


async def _load(
    database: Database,
    cipher: ContactCipher,
    schema: _Schema,
    batch: Batch,
    rows: Iterator[Row],
    items: Sequence[MapItem],
    chunk: int,
) -> Counts:
    counts = Counts(**(batch.counts or {}))
    position = batch.checkpoint
    await to_thread.run_sync(_skip, rows, position)
    while ready := await to_thread.run_sync(_prepare, rows, chunk, items, schema, cipher):
        async with database.session(WORKER) as session:
            await session.execute(_LOCK)
            part = await write_chunk(session, cipher, schema, batch, ready)
            total = Counts(**asdict(counts))
            total.add(part)
            moved = await session.scalar(
                text(
                    "UPDATE core.import_batches SET checkpoint = :next,"
                    " counts = CAST(:counts AS jsonb) WHERE id = :id AND checkpoint = :position"
                    " AND status = 'running' RETURNING id"
                ),
                {
                    "id": batch.id,
                    "position": position,
                    "next": position + len(ready),
                    "counts": json.dumps(asdict(total)),
                },
            )
            if moved is None:
                # A different worker has this batch now. The error rolls this chunk back.
                raise RuntimeError("the checkpoint moved")
        counts, position = total, position + len(ready)
    async with database.session(WORKER) as session:
        await session.execute(
            text(
                "UPDATE core.import_batches SET status = 'done', finished_at = now(),"
                " counts = CAST(:counts AS jsonb), version = version + 1"
                " WHERE id = :id AND status = 'running'"
            ),
            {"id": batch.id, "counts": json.dumps(asdict(counts))},
        )
    return counts


def _skip(rows: Iterator[Row], count: int) -> None:
    for _ in islice(rows, count):
        pass


async def _dry_run(
    database: Database,
    cipher: ContactCipher,
    schema: _Schema,
    batch: Batch,
    rows: Iterator[Row],
    items: Sequence[MapItem],
    chunk: int,
) -> Counts:
    counts = Counts()
    first = islice(rows, DRY_ROWS)
    # One transaction for all chunks, so a chunk finds the duplicates of an earlier one.
    async with _rolled_back(database) as session:
        while ready := await to_thread.run_sync(_prepare, first, chunk, items, schema, cipher):
            await session.execute(_LOCK)
            counts.add(await write_chunk(session, cipher, schema, batch, ready))
    async with database.session(WORKER) as session:
        await session.execute(
            text(
                "UPDATE core.import_batches SET status = 'ready', version = version + 1,"
                " dry_counts = CAST(:counts AS jsonb) WHERE id = :id AND status = :status"
            ),
            {"id": batch.id, "counts": json.dumps(asdict(counts)), "status": batch.status},
        )
    return counts


async def undo_batch(database: Database, cipher: ContactCipher, batch_id: uuid.UUID) -> int:
    """Removes all values of the batch. It returns the number of records that it changed.

    Each step is a transaction and leaves good records. So the job can stop and run again.
    """
    async with database.session(WORKER) as session:
        batch = await session.get(Batch, batch_id)
        schema = await _schema(session)
    if batch is None or batch.status != Status.undoing:
        return 0
    changed = 0
    while await _undo_merges(database, cipher, schema, batch_id):
        pass
    # People first, because a person has a link to the company.
    for entity in (Entity.person, Entity.company):
        while count := await _undo_sources(database, cipher, schema, batch_id, entity):
            changed += count
    async with database.session(WORKER) as session:
        for statement in (
            "DELETE FROM core.review_pairs WHERE batch_id = :id AND status = 'open'",
            "UPDATE core.import_batches SET status = 'undone', finished_at = now(),"
            " version = version + 1 WHERE id = :id",
        ):
            await session.execute(text(statement), {"id": batch_id})
    return changed


async def _undo_merges(
    database: Database, cipher: ContactCipher, schema: _Schema, batch_id: uuid.UUID
) -> int:
    async with database.session(WORKER) as session:
        await session.execute(_LOCK)
        rows = (
            await session.execute(
                text(
                    "DELETE FROM core.record_merges WHERE loser_id IN (SELECT loser_id"
                    " FROM core.record_merges WHERE batch_id = :batch LIMIT :limit)"
                    " RETURNING loser_id, winner_id, entity"
                ),
                {"batch": batch_id, "limit": UNDO_RECORDS},
            )
        ).all()
        for entity in Entity:
            mine = [row for row in rows if row.entity == entity]
            ids = [record for row in mine for record in (row.loser_id, row.winner_id)]
            await _rebuild(session, cipher, schema, entity, ids)
            if entity == Entity.company and mine:
                await _rebuild_people_of(session, cipher, schema, [row.loser_id for row in mine])
    return len(rows)


async def _undo_sources(
    database: Database,
    cipher: ContactCipher,
    schema: _Schema,
    batch_id: uuid.UUID,
    entity: Entity,
) -> int:
    async with database.session(WORKER) as session:
        await session.execute(_LOCK)
        values: dict[str, Any] = {"batch": batch_id, "entity": str(entity), "limit": UNDO_RECORDS}
        ids = (
            await session.scalars(
                text(
                    "DELETE FROM core.record_sources WHERE batch_id = :batch AND record_id IN"
                    " (SELECT record_id FROM core.record_sources WHERE batch_id = :batch"
                    " AND entity = :entity LIMIT :limit) RETURNING record_id"
                ),
                values,
            )
        ).all()
        if not ids:
            return 0
        await session.execute(
            text(
                "DELETE FROM core.record_keys WHERE batch_id = :batch"
                " AND record_id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"batch": batch_id, "ids": list(ids)},
        )
        await _restore_keys(session, ids)
        await _rebuild(session, cipher, schema, entity, ids)
    return len(ids)


async def _restore_keys(session: AsyncSession, ids: Sequence[uuid.UUID]) -> None:
    """A later batch can give the same key. It was not the first, so the key had no row."""
    roots = set((await _roots(session, ids)).values())
    members = [m for group in (await _members(session, roots)).values() for m in group]
    await session.execute(
        text(
            "INSERT INTO core.record_keys (kind, digest, entity, record_id, batch_id)"
            " SELECT k ->> 0, decode(k ->> 1, 'hex'), s.entity, s.record_id, s.batch_id"
            " FROM core.record_sources s, jsonb_array_elements(s.keys) AS k"
            " WHERE s.record_id = ANY(CAST(:ids AS uuid[]))"
            " ORDER BY s.batch_id ON CONFLICT DO NOTHING"
        ),
        {"ids": members},
    )
