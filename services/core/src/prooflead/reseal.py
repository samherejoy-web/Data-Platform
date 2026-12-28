"""Changes the key of the stored values. The service continues during this work.

The settings get a new key with a higher number, and keep the old one. New values use the new key
at once. This job seals each old value again. It never writes a value that changed after its read.
After `python -m prooflead.keyring status` shows only the new key, staff can remove the old one.
"""

import logging
from collections import Counter
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NamedTuple

from sqlalchemy import text

from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.jobs import WORKER, enqueue

if TYPE_CHECKING:
    from prooflead.config import Settings

log = logging.getLogger("prooflead.reseal")

RESEAL = "keys.reseal"
_BATCH = 500


class Place(NamedTuple):
    table: str
    column: str
    # The columns of the primary key with their types.
    key: tuple[tuple[str, str], ...]


# A test compares this list with the columns of the database.
PLACES = (
    Place("people", "contacts", (("id", "uuid"),)),
    Place("companies", "contacts", (("id", "uuid"),)),
    Place("record_sources", "contacts", (("record_id", "uuid"), ("batch_id", "uuid"))),
    Place("import_batches", "examples", (("id", "uuid"),)),
    Place("exports", "filters", (("id", "uuid"),)),
    Place("export_rows", "content", (("export_id", "uuid"), ("position", "integer"))),
    Place("bounce_reports", "file", (("id", "uuid"),)),
    Place("list_audits", "file", (("id", "uuid"),)),
)


async def reseal(
    database: Database, cipher: ContactCipher, moved: Callable[[], None] = lambda: None
) -> int:
    """Seals all old values again. A second run finds only what the first run did not do."""
    total = 0
    for place in PLACES:
        count = await _one_place(database, cipher, place, moved)
        log.info("values sealed again", extra={"table": place.table, "count": count})
        total += count
    return total


async def _one_place(
    database: Database, cipher: ContactCipher, place: Place, moved: Callable[[], None]
) -> int:
    table, column, key = place
    names = ", ".join(name for name, _ in key)
    after = ", ".join(f"CAST(:after_{name} AS {kind})" for name, kind in key)
    same = " AND ".join(f"{name} = :{name}" for name, _ in key)
    # The names are fixed, so no value comes into the text of a query.
    find = (
        f"SELECT {names}, {column} AS old FROM core.{table} WHERE {column} IS NOT NULL"  # noqa: S608
        f" AND substring({column} FROM 2 FOR 2) <> :current"
    )
    order = f" ORDER BY {names} LIMIT {_BATCH}"
    save = text(f"UPDATE core.{table} SET {column} = :new WHERE {same} AND {column} = :old")  # noqa: S608
    last: dict[str, Any] = {}
    count = 0
    while True:
        async with database.session(WORKER) as session:
            # The words of a record do not change, so the search index needs no work.
            await session.execute(text("SELECT set_config('app.reseal', 'on', true)"))
            query = find + (f" AND ({names}) > ({after})" if last else "") + order
            rows = (
                (await session.execute(text(query), last | {"current": cipher.key_number}))
                .mappings()
                .all()
            )
            if rows:
                await session.execute(
                    save,
                    [dict(row) | {"new": cipher.seal(cipher.open(row["old"]))} for row in rows],
                )
        if not rows:
            return count
        count += len(rows)
        moved()
        last = {f"after_{name}": rows[-1][name] for name, _ in key}


async def queue_reseal(database: Database, cipher: ContactCipher) -> None:
    """Queues the job while the settings have an old key. Without an old value, it ends quickly."""
    if cipher.has_old_keys:
        async with database.session(WORKER) as session:
            await enqueue(session, RESEAL, {}, unique="all")


async def count_by_key(database: Database) -> Counter[int]:
    found: Counter[int] = Counter()
    for table, column, _ in PLACES:
        async with database.session(WORKER) as session:
            rows = await session.execute(
                text(
                    f"SELECT substring({column} FROM 2 FOR 2) AS key, count(*) AS count"  # noqa: S608
                    f" FROM core.{table} WHERE {column} IS NOT NULL GROUP BY 1"
                )
            )
            for row in rows.mappings():
                found[int.from_bytes(row["key"])] += row["count"]
    return found


async def status(settings: "Settings") -> Counter[int]:
    database = Database(settings.database_url, pool_size=1, max_overflow=0)
    try:
        return await count_by_key(database)
    finally:
        await database.dispose()
