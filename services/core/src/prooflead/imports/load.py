"""Writes the clean rows of a batch, merges records, and undoes a batch.

record_sources keeps the values of each batch for each record. `_rebuild` makes the visible record
from these rows. So a load and an undo use the same rule for the value that wins.

A chunk of rows and its checkpoint are one transaction. After a stop, the next worker continues
at the checkpoint.
"""

import json
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator, Callable, Iterable, Iterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from decimal import Decimal
from itertools import islice
from typing import Any

from anyio import to_thread
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.bounces.evidence import UNDELIVERABLE, Lower, lower
from prooflead.companies.tree import LOCK, forget, link_parents
from prooflead.control.entries import find_entries, queue_records, source_hashes
from prooflead.control.gates import OTHER_COUNTRIES, UNKNOWN, codes, market_of
from prooflead.control.keys import MATCH_KINDS, record_hashes
from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.fields.models import CONTACT_TYPES, Entity, FieldDef, FieldStatus
from prooflead.fields.models import Storage as FieldStorage
from prooflead.imports.countries import country_code
from prooflead.imports.mapping import MapItem, apply
from prooflead.imports.models import Batch, Status
from prooflead.imports.normalise import Clean, clean_record, company_match_name
from prooflead.imports.readers import BadFile, Row, open_tables
from prooflead.imports.service import SYSTEM_KEYS, fail, local_copy
from prooflead.jobs import WORKER
from prooflead.signals.service import forget as forget_signals
from prooflead.signals.service import join, values_of
from prooflead.storage import Storage

DRY_ROWS = 10_000
UNDO_RECORDS = 500
PEOPLE_AT_ONCE = 500

# The match keys from strong to weak.
_ORDER = {
    Entity.person: ("linkedin", "email", "phone_name", "name_company_city", "same_row"),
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
# With different emails, the same name, company and city are also not sufficient.
_NAME_ONLY = "name_company_city"
# After an undo, these keys cannot prove alone that two records are one.
_NO_PROOF = frozenset((_SOFT, _NAME_ONLY, "same_row"))
# These values describe the title, so they always come from the same source as the title.
_TITLE_VALUES = frozenset(
    "normalised_title job_specialty sub_department department job_function seniority"
    " seniority_rank management_level board_member".split()
)
# The phone fields that have a do-not-call field.
_CALLED = ("mobile_phone", "work_phone")
_TABLES = {Entity.person: "people", Entity.company: "companies"}

Key = tuple[str, bytes]


@dataclass
class Counts:
    read: int = 0
    created: int = 0
    merged: int = 0
    rejected: int = 0
    quarantined: int = 0
    # Good rows with a person that no market gate can open. They are also created or merged.
    no_market: int = 0

    def add(self, other: "Counts") -> None:
        for name, value in asdict(other).items():
            setattr(self, name, getattr(self, name) + value)


class _Schema:
    """The parts of the field registry that a load needs."""

    def __init__(self, fields: Sequence[FieldDef]) -> None:
        self.types = {
            f.key: (f.entity, f.type)
            for f in fields
            if f.key not in SYSTEM_KEYS and f.status == FieldStatus.active
        }
        # An archived field keeps its place and its encryption, because old records have values.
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
class _Values:
    """The values of one row or one batch for a record. The contact values are in clear text."""

    values: dict[str, Any]
    company_id: uuid.UUID | None = None
    day: date | None = None
    priority: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def rank(self) -> tuple[date, int]:
        return self.day or date.min, self.priority


def _longer(new: Any, old: Any) -> bool:
    if isinstance(new, bool) and isinstance(old, bool):
        return new and not old
    return old is None or (len(str(new)), str(new)) > (len(str(old)), str(old))


def _fold(
    sources: Sequence[_Values], contacts: frozenset[str]
) -> tuple[dict[str, Any], uuid.UUID | None]:
    """The value that wins for each field, and the company.

    The newest source wins, then the priority, then the longest value. Lists join.
    """
    winners: dict[str, _Values] = {}
    result: dict[str, Any] = {}
    ordered = sorted(sources, key=lambda source: source.rank, reverse=True)
    for source in ordered:
        for name, value in source.values.items():
            old = result.get(name)
            if isinstance(value, list) and isinstance(old, list):
                result[name] = list(dict.fromkeys([*old, *value]))
            elif old is None or (winners[name].rank == source.rank and _longer(value, old)):
                result[name], winners[name] = value, source
    for name in list(result):
        leader = "title" if name in _TITLE_VALUES else _contact_of(name, contacts)
        if leader is None or leader not in winners:
            continue
        # This value describes the leader, so it comes only from a source with the same leader.
        same = [s for s in ordered if s.values.get(leader) == result[leader]]
        same.sort(key=lambda source: source is not winners[leader])
        if name == f"{leader}_catch_all":
            # A newer status without this value replaces it.
            status = f"{leader}_status"
            last = max((s.rank for s in same if s.values.get(status)), default=same[-1].rank)
            same = [s for s in same if s.rank >= last]
        found = [s.values[name] for s in same if s.values.get(name) is not None]
        if found:
            result[name] = found[0]
        else:
            del result[name]
    # The person asked for this, so it stays with the number in each source and each field.
    blocked = {
        s.values.get(phone) for s in ordered for phone in _CALLED if s.values.get(_dnc(phone))
    }
    for phone in _CALLED:
        if result.get(phone) in blocked - {None}:
            result[_dnc(phone)] = True
    return result, _company(ordered, winners.get("title"))


def _dnc(phone: str) -> str:
    return f"{phone}_do_not_call"


def _company(ordered: Sequence[_Values], titled: _Values | None) -> uuid.UUID | None:
    """The company of the newest source. With equal sources, it goes with the title."""
    found = [source for source in ordered if source.company_id]
    best = [source for source in found if source.rank == found[0].rank]
    if titled is not None and any(source is titled for source in best):
        return titled.company_id
    return best[0].company_id if best else None


def _contact_of(name: str, contacts: frozenset[str]) -> str | None:
    """The email or phone field that a field such as primary_email_status describes."""
    while "_" in name:
        name = name.rpartition("_")[0]
        if name in contacts:
            return name
    return None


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
class _Merge:
    """Two visible records become one, because a row has keys of a part of each record."""

    loser: uuid.UUID
    winner: uuid.UUID
    parts: tuple[uuid.UUID, uuid.UUID]
    # The batches that prove it: the one with both keys, and after an undo the one with the other
    # source of the key.
    batches: tuple[uuid.UUID, uuid.UUID | None]
    weak: bool = False  # Only a name proves it.


@dataclass
class _Decision:
    records: list[uuid.UUID]  # The visible record of each row.
    # The record that keeps the values of each row. It owns a key of the row, and it can be a part
    # of the visible record. So the undo of a merge moves these values too.
    members: list[uuid.UUID]
    created: set[uuid.UUID]
    first: list[bool]  # This row made its record.
    merges: list["_Merge"]
    pairs: set[tuple[uuid.UUID, uuid.UUID]]
    new_keys: dict[Key, uuid.UUID]


Singles = dict[str, set[bytes]]


class _Matcher:
    """Finds the record of each row. It works in memory, on the keys that one chunk needs."""

    def __init__(
        self,
        entity: Entity,
        known: dict[Key, uuid.UUID],
        singles: dict[uuid.UUID, Singles],
        moved: dict[uuid.UUID, uuid.UUID],
        batch_id: uuid.UUID,
    ) -> None:
        """`known` has the owner of each key, and `moved` the visible record of a part."""
        self._rank = {kind: number for number, kind in enumerate(_ORDER[entity])}
        self._single = _SINGLE[entity]
        self._known = known
        self._singles = singles
        self._moved = moved
        self._batch = batch_id
        self.result = _Decision([], [], set(), [], [], set(), {})

    def _root(self, record: uuid.UUID) -> uuid.UUID:
        while record in self._moved:
            record = self._moved[record]
        return record

    def _differ(self, one: Singles, record: uuid.UUID, linked_by: str) -> bool:
        other = self._singles.get(record, {})
        kinds = [k for k in self._single if self._rank[k] < self._rank[linked_by]]
        if linked_by == _NAME_ONLY:
            kinds.append("email")
        return any(one.get(k) and other.get(k) and not one[k] & other[k] for k in kinds)

    def _pair(self, one: uuid.UUID, other: uuid.UUID) -> None:
        if one != other:
            self.result.pairs.add((min(one, other), max(one, other)))

    def add(self, item: _Item) -> None:
        keys = sorted(item.keys, key=lambda key: self._rank[key[0]])
        own: Singles = defaultdict(set)
        for kind, digest in keys:
            own[kind].add(digest)
        # The strongest key of the row for each visible record, and the owner of that key.
        hits: dict[uuid.UUID, tuple[str, uuid.UUID]] = {}
        for key in keys:
            if key in self._known:
                owner = self._known[key]
                hits.setdefault(self._root(owner), (key[0], owner))
        target = next((r for r, (kind, _) in hits.items() if not self._differ(own, r, kind)), None)
        self.result.first.append(target is None)
        if target is None:
            target = member = uuid.uuid4()
            self.result.created.add(target)
        else:
            member = hits[target][1]
        for record, (kind, owner) in hits.items():
            if record == target:
                continue
            mine = self._singles.get(target, {})
            both = {k: own.get(k, set()) | mine.get(k, set()) for k in {*own, *mine}}
            if self._differ(both, record, kind):
                self._pair(record, target)
            else:
                weak = bool(_NO_PROOF & {kind, hits[target][0]})
                self._merge(_Merge(record, target, (owner, member), (self._batch, None), weak))
        self._learn(target, own)
        for key in keys:
            self._claim(key, member)
        if item.soft is not None:
            self._pair(self._root(self._claim((_SOFT, item.soft), member)), target)
        self.result.records.append(target)
        self.result.members.append(member)

    def _learn(self, record: uuid.UUID, singles: Singles) -> None:
        mine = self._singles.setdefault(record, {})
        for kind, digests in singles.items():
            mine.setdefault(kind, set()).update(digests)

    def _claim(self, key: Key, member: uuid.UUID) -> uuid.UUID:
        if key not in self._known:
            self._known[key] = self.result.new_keys[key] = member
        return self._known[key]

    def _merge(self, merge: _Merge) -> None:
        self._moved[merge.loser] = merge.winner
        self.result.merges.append(merge)
        self._learn(merge.winner, self._singles.get(merge.loser, {}))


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
# record_sources has its partitions by record, and record_keys does not. So this is the fast way.
_FIND_OWN_KEYS = text(
    "SELECT record_id, batch_id, keys FROM core.record_sources"
    " WHERE record_id = ANY(CAST(:ids AS uuid[]))"
)
_ADD_KEYS = text(
    "INSERT INTO core.record_keys (kind, digest, entity, record_id, batch_id)"
    " SELECT * FROM unnest(CAST(:kinds AS text[]), CAST(:digests AS bytea[]),"
    " CAST(:entities AS text[]), CAST(:records AS uuid[]), CAST(:batches AS uuid[]))"
    " ON CONFLICT DO NOTHING"
)


_ADD_MERGES = text(
    "INSERT INTO core.record_merges (loser_id, winner_id, entity, batch_id, other_batch_id,"
    " loser_part, winner_part, weak)"
    " VALUES (:loser, :winner, :entity, :batch, :other, :loser_part, :winner_part, :weak)"
)


async def _add_merges(session: AsyncSession, entity: Entity, merges: Sequence[_Merge]) -> None:
    if merges:
        values = [
            {
                "loser": merge.loser,
                "winner": merge.winner,
                "entity": str(entity),
                "batch": merge.batches[0],
                "other": merge.batches[1],
                "loser_part": merge.parts[0],
                "winner_part": merge.parts[1],
                "weak": merge.weak,
            }
            for merge in merges
        ]
        await session.execute(_ADD_MERGES, values)


async def roots_of(session: AsyncSession, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    rows = await session.execute(_FIND_ROOTS, {"ids": list(set(ids))})
    return {start: root for start, root in rows}


async def members_of(
    session: AsyncSession, roots: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[uuid.UUID]]:
    found: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    for root, member in await session.execute(_FIND_MEMBERS, {"ids": list(set(roots))}):
        found[root].append(member)
    return found


async def _match(
    session: AsyncSession, entity: Entity, batch_id: uuid.UUID, items: Sequence[_Item]
) -> _Decision:
    wanted = {key for item in items for key in item.keys}
    wanted |= {(_SOFT, item.soft) for item in items if item.soft is not None}
    values = {"kinds": [kind for kind, _ in wanted], "digests": [digest for _, digest in wanted]}
    rows = (await session.execute(_FIND_KEYS, values)).all()
    known = {(row.kind, row.digest): row.record_id for row in rows}
    roots = await roots_of(session, known.values())
    owner = {
        member: root
        for root, members in (await members_of(session, roots.values())).items()
        for member in members
    }
    singles: dict[uuid.UUID, Singles] = defaultdict(lambda: defaultdict(set))
    for row in await session.execute(_FIND_OWN_KEYS, {"ids": list(owner)}):
        for kind, digest in row.keys:
            singles[owner[row.record_id]][kind].add(bytes.fromhex(digest))
    moved = {member: root for member, root in owner.items() if member != root}
    matcher = _Matcher(entity, known, dict(singles), moved, batch_id)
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
    await _add_merges(session, entity, decision.merges)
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


@dataclass
class _Source:
    """The rows of one batch for one record."""

    rows: list[_Values] = field(default_factory=list)
    keys: set[Key] = field(default_factory=set)
    # All hashes that a suppression entry can name, also those of values that did not win.
    hashes: set[bytes] = field(default_factory=set)


async def _save_sources(
    session: AsyncSession,
    cipher: ContactCipher,
    schema: _Schema,
    batch: Batch,
    entity: Entity,
    sources: dict[uuid.UUID, _Source],
) -> None:
    """Adds the values. An earlier chunk of the same batch can have values of the same record."""
    if not sources:
        return
    rows = await session.execute(
        text(
            "SELECT record_id, fields, contacts, keys, hashes, company_id FROM core.record_sources"
            " WHERE batch_id = :batch AND record_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"batch": batch.id, "ids": list(sources)},
    )
    for row in rows:
        source = sources[row.record_id]
        source.rows.insert(0, _Values(row.fields | _open(cipher, row.contacts), row.company_id))
        source.keys |= {(kind, bytes.fromhex(digest)) for kind, digest in row.keys}
        source.hashes |= _stored_hashes(cipher, row)
    values = []
    for record, source in sources.items():
        fields, company = _fold(source.rows, schema.contacts)
        contacts = {name: fields.pop(name) for name in list(fields) if name in schema.contacts}
        values.append(
            {
                "record_id": str(record),
                "fields": fields,
                "contacts": _hex(_seal(cipher, contacts)),
                "keys": [[kind, digest.hex()] for kind, digest in sorted(source.keys)],
                "company_id": company and str(company),
                "hashes": [_hex(digest) for digest in sorted(source.hashes)],
            }
        )
    await session.execute(
        text(
            "INSERT INTO core.record_sources (record_id, batch_id, entity, source_date, priority,"
            " fields, contacts, keys, company_id, hashes)"
            " SELECT record_id, :batch, :entity, :date, :priority, fields, contacts, keys,"
            " company_id, hashes FROM jsonb_to_recordset(CAST(:rows AS jsonb))"
            " AS n (record_id uuid, fields jsonb, contacts bytea, keys jsonb, company_id uuid,"
            " hashes bytea[])"
            " ON CONFLICT (record_id, batch_id) DO UPDATE SET fields = excluded.fields,"
            " contacts = excluded.contacts, keys = excluded.keys, company_id = excluded.company_id,"
            " hashes = excluded.hashes"
        ),
        {
            "batch": batch.id,
            "entity": str(entity),
            "date": batch.source_date,
            "priority": batch.priority,
            "rows": json.dumps(values),
        },
    )
    await _add_hashes(
        session,
        entity,
        ((digest, record) for record, source in sources.items() for digest in source.hashes),
    )


async def _add_hashes(
    session: AsyncSession, entity: Entity, pairs: Iterable[tuple[bytes, uuid.UUID]]
) -> None:
    """The suppression lists find the records of a hash in this table."""
    if ordered := sorted(set(pairs)):  # The same order in each transaction, so no deadlock.
        await session.execute(
            text(
                "INSERT INTO core.record_hashes (digest, record_id, entity)"
                " SELECT digest, record_id, :entity"
                " FROM unnest(CAST(:digests AS bytea[]), CAST(:records AS uuid[]))"
                " AS n (digest, record_id) ON CONFLICT DO NOTHING"
            ),
            {
                "entity": str(entity),
                "digests": [digest for digest, _ in ordered],
                "records": [record for _, record in ordered],
            },
        )


async def _remove_hashes(session: AsyncSession, sources: Iterable[Any]) -> None:
    """Removes the hashes of sources that went away, if no other source of the record has them."""
    pairs = sorted({(one, row.record_id) for row in sources for one in row.hashes or ()})
    if pairs:
        await session.execute(
            text(
                "DELETE FROM core.record_hashes h"
                " USING unnest(CAST(:digests AS bytea[]), CAST(:records AS uuid[]))"
                " AS n (digest, record_id)"
                " WHERE h.digest = n.digest AND h.record_id = n.record_id"
                " AND NOT EXISTS (SELECT FROM core.record_sources s"
                "   WHERE s.record_id = n.record_id AND n.digest = ANY(s.hashes))"
            ),
            {"digests": [one for one, _ in pairs], "records": [record for _, record in pairs]},
        )


def _stored_hashes(cipher: ContactCipher, row: Any) -> set[bytes]:
    """The hashes of a source. A source from before the suppression lists has none stored."""
    if row.hashes is not None:
        return set(row.hashes)
    contacts = map(str, _open(cipher, row.contacts).values())
    keys = {bytes.fromhex(digest) for kind, digest in row.keys if kind in MATCH_KINDS}
    return keys | record_hashes(cipher, contacts)


async def fill_hashes(database: Database, cipher: ContactCipher, limit: int = 1000) -> int:
    """Calculates the hashes of sources from before the suppression lists."""
    async with database.session(WORKER) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT record_id, batch_id, entity, contacts, keys, hashes"
                    " FROM core.record_sources WHERE hashes IS NULL"
                    " LIMIT :limit FOR UPDATE SKIP LOCKED"
                ),
                {"limit": limit},
            )
        ).all()
        if not rows:
            return 0
        hashes = [_stored_hashes(cipher, row) for row in rows]
        await session.execute(
            text(
                "UPDATE core.record_sources SET hashes = CAST(:hashes AS bytea[])"
                " WHERE record_id = :record AND batch_id = :batch"
            ),
            [
                {"record": row.record_id, "batch": row.batch_id, "hashes": sorted(mine)}
                for row, mine in zip(rows, hashes, strict=True)
            ],
        )
        # The check refused these records until now, so the index does not have them.
        for entity in Entity:
            found = [pair for pair in zip(rows, hashes, strict=True) if pair[0].entity == entity]
            await _add_hashes(
                session, entity, ((one, row.record_id) for row, group in found for one in group)
            )
            mine = [row.record_id for row, _ in found]
            await queue_records(session, entity, (await roots_of(session, mine)).values())
    return len(rows)


def _hex(value: bytes | None) -> str | None:
    """The text form of bytea, because the rows go to the database as JSON."""
    return None if value is None else "\\x" + value.hex()


def _seal(cipher: ContactCipher, contacts: dict[str, Any]) -> bytes | None:
    return cipher.seal(json.dumps(contacts)) if contacts else None


def _open(cipher: ContactCipher, contacts: bytes | None) -> dict[str, Any]:
    values: dict[str, Any] = json.loads(cipher.open(contacts)) if contacts else {}
    return values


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
    roots = set((await roots_of(session, ids)).values())
    parts = await members_of(session, roots)
    members = [member for group in parts.values() for member in group]
    rows = await session.execute(
        text(
            "SELECT s.record_id, s.batch_id, s.source_date, s.priority, s.fields, s.contacts,"
            " s.company_id, b.source_name, b.source_class FROM core.record_sources s"
            " JOIN core.import_batches b ON b.id = s.batch_id"
            " WHERE s.record_id = ANY(CAST(:ids AS uuid[])) ORDER BY s.batch_id"
        ),
        {"ids": members},
    )
    prefix = "company_" if entity == Entity.company else ""
    found: dict[uuid.UUID, list[_Values]] = defaultdict(list)
    # What was encrypted stays encrypted, also if the registry does not know the field now.
    contacts = set(schema.contacts)
    for row in rows:
        opened = _open(cipher, row.contacts)
        contacts.update(opened)
        found[row.record_id].append(
            _Values(
                row.fields | opened,
                row.company_id,
                row.source_date,
                row.priority,
                {
                    f"{prefix}import_batch": str(row.batch_id),
                    f"{prefix}source_name": row.source_name,
                    f"{prefix}source_class": row.source_class,
                    f"{prefix}collected_date": row.source_date and row.source_date.isoformat(),
                },
            )
        )
    table = _TABLES[entity]
    present = await session.execute(
        text(f"SELECT id, contacts FROM core.{table} WHERE id = ANY(CAST(:ids AS uuid[]))"),  # noqa: S608 - a fixed name
        {"ids": members},
    )
    stored: dict[uuid.UUID, bytes | None] = {row.id: row.contacts for row in present}
    companies = await roots_of(
        session, {s.company_id for group in found.values() for s in group if s.company_id}
    )
    signals = await values_of(session, parts) if entity == Entity.company else {}
    worse: Lower = {}
    if entity == Entity.person:
        addresses = {
            value
            for group in found.values()
            for source in group
            for name, value in source.values.items()
            if name in contacts and "@" in value
        }
        worse = await lower(session, cipher, addresses)
    records, gone = [], []
    for root, group in parts.items():
        everything = [source for member in group for source in found[member]]
        if not everything:
            gone += group
            continue
        for member in group:
            sources = everything if member == root else found[member]
            # The sources of a suppressed person have only hashes. Such a person is never active.
            empty = entity == Entity.person and not any(s.values for s in everything)
            columns = schema.columns[entity]
            values, company = _fold(sources, frozenset(contacts))
            if member == root and member in signals:
                join(values, signals[member])
            if entity == Entity.person and member == root:
                # The most restrictive country wins, also if its source did not.
                shown = _codes([values.get("country")])
                if others := _codes(s.values.get("country") for s in everything) - shown:
                    values[OTHER_COUNTRIES] = sorted(others)
            hidden = {n: values.pop(n) for n in list(values) if n in contacts}
            for name, value in hidden.items():
                # A bounce report is newer than the status of a file, so it wins.
                status = f"{name}_status"
                if value in worse and values.get(status) != UNDELIVERABLE:
                    values[status] = worse[value]
            sealed = stored.get(member)
            if hidden != _open(cipher, sealed) or (sealed and not cipher.is_current(sealed)):
                # Equal values keep their bytes. New bytes would send the record to the index.
                sealed = _seal(cipher, hidden)
            record: dict[str, Any] = dict.fromkeys(columns)
            if sources:
                record |= max(sources, key=lambda source: source.rank).meta
            if entity == Entity.person:
                record["company_id"] = str(companies[company]) if company else None
            record |= {name: values.pop(name) for name in list(values) if name in record}
            records.append(
                record
                | {
                    "id": str(member),
                    "status": "merged" if member != root else "removed" if empty else "active",
                    "merged_into": None if member == root else str(root),
                    "attributes": values,
                    "contacts": _hex(sealed),
                }
            )
    await _write_records(session, schema, entity, records)
    if gone:
        await _delete_records(session, entity, gone)


def _codes(countries: Iterable[Any]) -> set[str]:
    return {country_code(str(one)) or UNKNOWN for one in countries if one}


async def rebuild_people(
    session: AsyncSession, cipher: ContactCipher, people: Iterable[uuid.UUID]
) -> None:
    """Makes these people again, for example after a bounce report about their addresses."""
    await session.execute(LOCK)
    await _rebuild(session, cipher, await _schema(session), Entity.person, people)


async def rebuild_companies(
    session: AsyncSession, cipher: ContactCipher, companies: Iterable[uuid.UUID]
) -> None:
    """Makes these companies again, for example after a new signal."""
    await session.execute(LOCK)
    await _rebuild(session, cipher, await _schema(session), Entity.company, companies)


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
    old = ", ".join(f"{table}.{name}" for name in names[1:])
    new = ", ".join(f"excluded.{name}" for name in names[1:])
    updated = "company_updated_date" if entity == Entity.company else "updated_date"
    # The names are the keys of the registry that have a real column. Their form is fixed.
    await session.execute(
        text(
            f"INSERT INTO core.{table} ({columns})"  # noqa: S608
            f" SELECT {columns} FROM jsonb_populate_recordset(NULL::core.{table},"
            " CAST(:rows AS jsonb))"
            f" ON CONFLICT (id) DO UPDATE SET {changes}, {updated} = CURRENT_DATE,"
            # A large file names a company many times. An equal record needs no write.
            f" changed_at = now() WHERE ({old}) IS DISTINCT FROM ({new})"
        ),
        {"rows": json.dumps(records)},
    )


async def _delete_records(session: AsyncSession, entity: Entity, ids: Sequence[uuid.UUID]) -> None:
    if entity == Entity.company:
        await forget(session, ids)
        await forget_signals(session, ids)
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
    # The hashes for the suppression lists.
    person_hashes: set[bytes] = field(default_factory=set)
    company_hashes: set[bytes] = field(default_factory=set)


def _hashes(
    cipher: ContactCipher, schema: _Schema, values: dict[str, object], keys: Iterable[Key]
) -> set[bytes]:
    contacts = [str(value) for name, value in values.items() if name in schema.contacts and value]
    return record_hashes(cipher, contacts) | {d for kind, d in keys if kind in MATCH_KINDS}


def _no_market(schema: _Schema, clean: Clean) -> bool:
    phones = [str(v) for k, v in clean.person.items() if k in schema.contacts and "@" not in str(v)]
    return UNKNOWN in codes(market_of(clean.person, clean.company, phones))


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
        name = str(clean.company.get("company_name") or clean.company.get("legal_name") or "")
        if name and not found[Entity.company]:
            # A company without a country or a domain. All such rows with one name are one company.
            value = f"{company_match_name(name) or name.casefold()}|"
            kind = "company_name_country"
            found[Entity.company].append((kind, cipher.digest(kind, value)))
        if clean.person and not found[Entity.person]:
            # Only an equal row finds this person again, for example in a second import of the file.
            company_keys = sorted(digest.hex() for _, digest in found[Entity.company])
            value = json.dumps([clean.person, company_keys], sort_keys=True, default=str)
            found[Entity.person].append(("same_row", cipher.digest("same_row", value)))
        if clean.person:
            clean.person |= clean.derived
        ready.append(
            _Ready(
                row.number,
                clean,
                person_keys=list(dict.fromkeys(found[Entity.person])),
                company_keys=list(dict.fromkeys(found[Entity.company])),
                person_hashes=_hashes(cipher, schema, clean.person, found[Entity.person]),
                company_hashes=_hashes(cipher, schema, clean.company, found[Entity.company]),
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
        session, Entity.company, batch.id, [_Item(row.company_keys) for row, _ in with_company]
    )
    await _save_decision(session, Entity.company, batch.id, chosen)
    companies = {
        row.number: ids
        for (row, _), ids in zip(
            with_company, zip(chosen.records, chosen.members, strict=True), strict=True
        )
    }
    no_company = (None, None)
    await _save_values(
        session, cipher, schema, batch, Entity.company, chosen,
        [(row.company_keys, row.company_hashes, clean.company, None)
         for row, clean in with_company],
    )  # fmt: skip
    with_person = [(row, clean) for row, clean in good if clean.person]
    people = [
        _Item(row.person_keys, _soft_key(cipher, clean, companies.get(row.number, no_company)[0]))
        for row, clean in with_person
    ]
    decided = await _match(session, Entity.person, batch.id, people)
    await _save_decision(session, Entity.person, batch.id, decided)
    await _save_values(
        session, cipher, schema, batch, Entity.person, decided,
        [
            ([*item.keys, (_SOFT, item.soft)] if item.soft else item.keys,
             row.person_hashes, clean.person, companies.get(row.number, no_company)[1])
            for item, (row, clean) in zip(people, with_person, strict=True)
        ],
    )  # fmt: skip
    # A row counts for its person. A row with only a company counts for the company.
    first = {row.number: new for (row, _), new in zip(with_company, chosen.first, strict=True)}
    first |= {row.number: new for (row, _), new in zip(with_person, decided.first, strict=True)}
    counts.created = sum(first.values())
    counts.merged = len(good) - counts.created
    counts.no_market = sum(_no_market(schema, clean) for _, clean in with_person)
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
    rows: Sequence[tuple[list[Key], set[bytes], dict[str, object], uuid.UUID | None]],
) -> None:
    sources: dict[uuid.UUID, _Source] = defaultdict(_Source)
    for member, (keys, hashes, values, company) in zip(decision.members, rows, strict=True):
        plain = {name: _plain(value) for name, value in values.items() if value is not None}
        plain |= {name: str(plain[name]) for name in schema.contacts & plain.keys()}
        sources[member].rows.append(_Values(plain, company))
        sources[member].keys.update(keys)
        sources[member].hashes.update(hashes)
    losers = [merge.loser for merge in decision.merges]
    listed = await _hide(session, entity, sources, losers)
    await _save_sources(session, cipher, schema, batch, entity, sources)
    await _rebuild(session, cipher, schema, entity, [*sources, *losers])
    if entity == Entity.company and losers:
        # The company of a person is always a visible one, so one statement is sufficient.
        roots = await roots_of(session, losers)
        await session.execute(
            text(
                "UPDATE core.people p SET company_id = m.winner, changed_at = now()"
                " FROM unnest(CAST(:losers AS uuid[]), CAST(:winners AS uuid[]))"
                " AS m (loser, winner) WHERE p.company_id = m.loser"
            ),
            {"losers": list(roots), "winners": list(roots.values())},
        )
    await queue_records(session, entity, listed)


async def _hide(
    session: AsyncSession,
    entity: Entity,
    sources: dict[uuid.UUID, _Source],
    losers: Sequence[uuid.UUID],
) -> set[uuid.UUID]:
    """Removes the new values of each person that the global suppression list names.

    Only the hashes stay, so that a later file finds the same person. One entry is for the full
    merged person. The result is each record that a list names, also the list of an account. The
    index must read them again, because a hash can be new when no visible value changed.
    """
    roots = await roots_of(session, [*sources, *losers])
    groups = await members_of(session, roots.values())
    stored = await source_hashes(session, (one for group in groups.values() for one in group))
    hashes: dict[uuid.UUID, set[bytes]] = defaultdict(set)
    for root, members in groups.items():
        for member in members:
            hashes[root] |= stored.get(member) or set()
            if member in sources:
                hashes[root] |= sources[member].hashes
    entries = await find_entries(session, set().union(*hashes.values()))
    hits = {root: {hit for one in mine for hit in entries.get(one, ())}
            for root, mine in hashes.items()}  # fmt: skip
    if entity == Entity.person:
        for member, source in sources.items():
            if any(hit.account is None for hit in hits[roots[member]]):
                source.rows = [_Values({})]
    return {root for root, found in hits.items() if found}


async def _rebuild_people_of(
    session: AsyncSession, cipher: ContactCipher, schema: _Schema, companies: Sequence[uuid.UUID]
) -> None:
    """In small groups, because one company can have 300,000 people."""
    last = uuid.UUID(int=0)
    while people := (
        await session.scalars(
            text(
                "SELECT DISTINCT record_id FROM core.record_sources"
                " WHERE company_id = ANY(CAST(:ids AS uuid[])) AND record_id > :last"
                " ORDER BY record_id LIMIT :limit"
            ),
            {"ids": list(companies), "last": last, "limit": PEOPLE_AT_ONCE},
        )
    ).all():
        await _rebuild(session, cipher, schema, Entity.person, people)
        last = people[-1]


# The jobs


async def _schema(session: AsyncSession) -> _Schema:
    return _Schema((await session.scalars(select(FieldDef))).all())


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
    on_progress: Callable[[], None] = lambda: None,
) -> Counts:
    """Loads the batch from its checkpoint. A dry run reads fewer rows and writes no record."""
    async with database.session(WORKER) as session:
        batch = await session.get(Batch, batch_id)
        schema = await _schema(session)
    if batch is None:
        return Counts()
    if not dry and batch.status == Status.done:
        return Counts(**(batch.counts or {}))
    if batch.status != (Status.dry_run if dry else Status.running):
        return Counts()
    items = [MapItem.model_validate(item) for item in batch.mapping]
    try:
        async with local_copy(storage, batch.upload_id, batch.size_bytes) as path:
            tables = await to_thread.run_sync(open_tables, path, batch.filename)
            name = batch.table_name
            table = next((t for t in tables if name is None or t.name == name), None)
            if table is None:
                raise BadFile("unreadable")
            if dry:
                return await _dry_run(database, cipher, schema, batch, table.rows(), items, chunk)
            rows = table.rows()
            return await _load(database, cipher, schema, batch, rows, items, chunk, on_progress)
    except BadFile as error:
        await fail(database, batch_id, error.code, Status(batch.status))
        return Counts()


async def _load(
    database: Database,
    cipher: ContactCipher,
    schema: _Schema,
    batch: Batch,
    rows: Iterator[Row],
    items: Sequence[MapItem],
    chunk: int,
    on_progress: Callable[[], None],
) -> Counts:
    counts = Counts(**(batch.counts or {}))
    position = batch.checkpoint
    await to_thread.run_sync(_skip, rows, position)
    while ready := await to_thread.run_sync(_prepare, rows, chunk, items, schema, cipher):
        async with database.session(WORKER) as session:
            await session.execute(LOCK)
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
        on_progress()
    async with database.session(WORKER) as session:
        await link_parents(session)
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
            await session.execute(LOCK)
            counts.add(await write_chunk(session, cipher, schema, batch, ready))
    async with database.session(WORKER) as session:
        await session.execute(
            text(
                "UPDATE core.import_batches SET status = 'ready', version = version + 1,"
                " dry_counts = CAST(:counts AS jsonb)"
                " WHERE id = :id AND status = 'dry_run' AND mapping_version = :version"
            ),
            {
                "id": batch.id,
                "counts": json.dumps(asdict(counts)),
                "version": batch.mapping_version,
            },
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
        await link_parents(session)
        # A review pair goes away with its records. A pair of two records that stay can also come
        # from a different batch, so it stays too.
        await session.execute(
            text(
                "UPDATE core.import_batches SET status = 'undone', finished_at = now(),"
                " version = version + 1 WHERE id = :id AND status = 'undoing'"
            ),
            {"id": batch_id},
        )
    return changed


async def _undo_merges(
    database: Database, cipher: ContactCipher, schema: _Schema, batch_id: uuid.UUID
) -> int:
    async with database.session(WORKER) as session:
        await session.execute(LOCK)
        rows = (
            await session.execute(
                text(
                    "SELECT loser_id, entity FROM core.record_merges"
                    " WHERE batch_id = :batch OR other_batch_id = :batch"
                    " ORDER BY loser_id LIMIT :limit"
                ),
                {"batch": batch_id, "limit": UNDO_RECORDS},
            )
        ).all()
        for entity in Entity:
            mine = [row.loser_id for row in rows if row.entity == entity]
            if not mine:
                continue
            tops = set((await roots_of(session, mine)).values())
            before = {
                member: root
                for root, members in (await members_of(session, tops)).items()
                for member in members
            }
            after = await _group_again(session, entity, batch_id, before)
            await _rebuild(session, cipher, schema, entity, before)
            stored = await source_hashes(session, before)
            listed = set().union(*(mine or () for mine in stored.values()))
            await _queue_listed(session, entity, dict.fromkeys(set(after.values()), listed))
            if entity == Entity.company:
                moved = [member for member, root in before.items() if after[member] != root]
                await _rebuild_people_of(session, cipher, schema, moved)
    return len(rows)


async def _group_again(
    session: AsyncSession, entity: Entity, batch_id: uuid.UUID, before: dict[uuid.UUID, uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Makes the merges of these records again from the proofs that remain without the batch.

    `before` has the visible record of each part, and the result has the new one. A group never
    becomes larger, because two records can have the same key and still be different.
    """
    values = {"ids": list(before)}
    old = await session.execute(
        text(
            "DELETE FROM core.record_merges WHERE loser_id = ANY(CAST(:ids AS uuid[]))"
            " RETURNING loser_part, winner_part, batch_id, other_batch_id, weak"
        ),
        values,
    )
    # A name does not prove a merge later. So a merge by a name stays until its batch goes away.
    proofs = [
        _Merge(row.loser_part, row.winner_part, (row.loser_part, row.winner_part),
               (row.batch_id, row.other_batch_id), weak=True)
        for row in old
        if row.weak and batch_id not in (row.batch_id, row.other_batch_id)
    ]  # fmt: skip
    first: dict[tuple[uuid.UUID, str, str], Any] = {}
    for row in await session.execute(_FIND_OWN_KEYS, values):
        if row.batch_id == batch_id:
            continue
        for kind, digest in row.keys:
            if kind in _NO_PROOF:
                continue
            holder = first.setdefault((before[row.record_id], kind, digest), row)
            if holder.record_id != row.record_id:
                parts = (row.record_id, holder.record_id)
                proofs.append(_Merge(*parts, parts, (row.batch_id, holder.batch_id)))

    top = {member: member for member in before}

    def root(record: uuid.UUID) -> uuid.UUID:
        while top[record] != record:
            record = top[record]
        return record

    merges = []
    for proof in proofs:
        one, other = (root(part) for part in proof.parts)
        if one == other:
            continue
        winner = before[one] if before[one] in (one, other) else min(one, other)
        loser = other if winner == one else one
        top[loser] = winner
        merges.append(replace(proof, loser=loser, winner=winner))
    await _add_merges(session, entity, merges)
    return {member: root(member) for member in before}


async def _queue_listed(
    session: AsyncSession, entity: Entity, hashes: dict[uuid.UUID, set[bytes]]
) -> None:
    """After an undo, a list can name fewer records, and no visible value changed."""
    entries = await find_entries(session, set().union(*hashes.values()))
    listed = [record for record, mine in hashes.items() if mine & entries.keys()]
    if listed:
        await queue_records(session, entity, (await roots_of(session, listed)).values())


async def _undo_sources(
    database: Database,
    cipher: ContactCipher,
    schema: _Schema,
    batch_id: uuid.UUID,
    entity: Entity,
) -> int:
    async with database.session(WORKER) as session:
        await session.execute(LOCK)
        values: dict[str, Any] = {"batch": batch_id, "entity": str(entity), "limit": UNDO_RECORDS}
        gone = (
            await session.execute(
                text(
                    "DELETE FROM core.record_sources WHERE batch_id = :batch AND record_id IN"
                    " (SELECT record_id FROM core.record_sources WHERE batch_id = :batch"
                    " AND entity = :entity LIMIT :limit) RETURNING record_id, hashes"
                ),
                values,
            )
        ).all()
        ids = [row.record_id for row in gone]
        await _remove_hashes(session, gone)
        if not ids:
            return 0
        await session.execute(
            text(
                "DELETE FROM core.record_keys WHERE batch_id = :batch"
                " AND record_id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"batch": batch_id, "ids": ids},
        )
        await _restore_keys(session, ids)
        await _rebuild(session, cipher, schema, entity, ids)
        hashes = {row.record_id: set(row.hashes or ()) for row in gone}
        await _queue_listed(session, entity, hashes)
    return len(ids)


async def _restore_keys(session: AsyncSession, ids: Sequence[uuid.UUID]) -> None:
    """Gives each key without an owner to a record that also has it.

    That is a later batch of the same record, or a record of a review pair. When a record does not
    get a key because a different record owns it, a review pair always connects the two.
    """

    async def parts(records: Iterable[uuid.UUID]) -> list[uuid.UUID]:
        roots = set((await roots_of(session, records)).values())
        return [m for group in (await members_of(session, roots)).values() for m in group]

    async def restore(records: Sequence[uuid.UUID]) -> None:
        await session.execute(
            text(
                "INSERT INTO core.record_keys (kind, digest, entity, record_id, batch_id)"
                " SELECT k ->> 0, decode(k ->> 1, 'hex'), s.entity, s.record_id, s.batch_id"
                " FROM core.record_sources s, jsonb_array_elements(s.keys) AS k"
                " WHERE s.record_id = ANY(CAST(:ids AS uuid[]))"
                " ORDER BY s.record_id, s.batch_id ON CONFLICT DO NOTHING"
            ),
            {"ids": list(records)},
        )

    own = await parts(ids)
    await restore(own)
    pairs = await session.execute(
        text(
            "SELECT left_id, right_id FROM core.review_pairs"
            " WHERE left_id = ANY(CAST(:ids AS uuid[])) OR right_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": own},
    )
    others = {record for pair in pairs for record in pair}
    if others:
        await restore(await parts(others))
