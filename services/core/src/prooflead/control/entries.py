"""Finds the suppression entries for hashes. The import, the index and the check use this."""

import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from typing import NamedTuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.control.keys import Kind
from prooflead.fields.models import Entity

FIRST = uuid.UUID(int=0)


class Hit(NamedTuple):
    # None: the global list, so it is for everybody.
    account: str | None
    # None: the hashes of the record are not known yet.
    kind: Kind | None


UNKNOWN = Hit(None, None)

_FIND = text(
    "SELECT digest, kind, CAST(NULL AS text) AS account FROM core.suppressions"
    " WHERE digest = ANY(CAST(:digests AS bytea[])) AND reversal_id IS NULL"
    " UNION SELECT digest, kind, account_id FROM core.account_suppressions"
    " WHERE digest = ANY(CAST(:digests AS bytea[])) AND removed_at IS NULL"
    " AND (CAST(:account AS text) IS NULL OR account_id = :account)"
)
_HASHES = text(
    "SELECT record_id, hashes FROM core.record_sources WHERE record_id = ANY(CAST(:ids AS uuid[]))"
)
_QUEUE = text(
    "INSERT INTO core.index_queue (entity, record_id, people_after)"
    " SELECT :entity, unnest(CAST(:ids AS uuid[])), CAST(:after AS uuid)"
)


async def find_entries(
    session: AsyncSession, digests: Collection[bytes], account: str | None = None
) -> dict[bytes, set[Hit]]:
    """The open entries of the global list and of one account. None: of all accounts.

    The session needs staff rights.
    """
    found: dict[bytes, set[Hit]] = defaultdict(set)
    if digests:
        values = {"digests": list(digests), "account": account}
        for row in await session.execute(_FIND, values):
            found[row.digest].add(Hit(row.account, Kind(row.kind)))
    return found


async def source_hashes(
    session: AsyncSession, records: Iterable[uuid.UUID]
) -> dict[uuid.UUID, set[bytes] | None]:
    """The hashes of each record with a source. None: one source has no hashes yet."""
    found: dict[uuid.UUID, set[bytes] | None] = {}
    for row in await session.execute(_HASHES, {"ids": list(set(records))}):
        before = found.get(row.record_id, set())
        complete = before is not None and row.hashes is not None
        found[row.record_id] = before | set(row.hashes) if complete else None  # type: ignore[operator]
    return found


async def group_hits(
    session: AsyncSession, groups: Mapping[uuid.UUID, Collection[uuid.UUID]], account: str | None
) -> dict[uuid.UUID, set[Hit]]:
    """The entries for each group of merged records. One entry is for the full group.

    A group without a source, or with a source without hashes, gives UNKNOWN.
    """
    sources = await source_hashes(session, (one for group in groups.values() for one in group))
    everything = {digest for hashes in sources.values() for digest in hashes or ()}
    entries = await find_entries(session, everything, account)
    result: dict[uuid.UUID, set[Hit]] = {}
    for root, members in groups.items():
        mine = [sources[member] for member in members if member in sources]
        hits = {hit for hashes in mine for one in hashes or () for hit in entries.get(one, ())}
        if not mine or None in mine:
            hits.add(UNKNOWN)
        result[root] = hits
    return result


async def queue_records(session: AsyncSession, entity: Entity, ids: Iterable[uuid.UUID]) -> None:
    """The index reads these records again. The people of a company follow the company."""
    if wanted := sorted(set(ids)):
        after = FIRST if entity == Entity.company else None
        await session.execute(_QUEUE, {"entity": str(entity), "ids": wanted, "after": after})
