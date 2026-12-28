"""The nightly check of the search index (INV-8).

It takes documents by chance from the index, and compares them with the database. Each document must
belong to an active record that is not in the global suppression list. It must also have the correct
market and the correct hidden accounts, because the search uses them.
"""

import logging
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text

from prooflead.audit import record
from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.fields.models import Entity
from prooflead.jobs import WORKER, enqueue
from prooflead.search.client import SearchClient
from prooflead.search.copy import active_fields, alias, documents_of
from prooflead.search.filters import CENTRE
from prooflead.search.mapping import HIDDEN_FOR, MARKET

log = logging.getLogger("prooflead.search")

CHECK = "search_check"
SAMPLE = 5000
_NAMED = 20
_COMPARED = (HIDDEN_FOR, MARKET, CENTRE)

_WAITS = text(
    "SELECT record_id FROM core.index_queue WHERE entity = :entity"
    " AND record_id = ANY(CAST(:ids AS uuid[]))"
)
_QUEUE = text(
    "INSERT INTO core.index_queue (entity, record_id) SELECT :entity, unnest(CAST(:ids AS uuid[]))"
)
_CHECKED_TODAY = text(
    "SELECT EXISTS (SELECT FROM core.jobs WHERE kind = :kind"
    " AND created_at > now() - interval '23 hours')"
)

Found = dict[uuid.UUID, dict[str, Any]]


async def _in_index(client: SearchClient, entity: Entity, query: dict[str, Any]) -> Found:
    body = {"size": SAMPLE, "query": query, "_source": list(_COMPARED)}
    answer = await client.request("POST", f"/{alias(client, entity)}/_search", body)
    return {uuid.UUID(hit["_id"]): hit["_source"] for hit in answer["hits"]["hits"]}


async def _different(
    database: Database, cipher: ContactCipher, entity: Entity, found: Found
) -> list[uuid.UUID]:
    """The documents that are not correct, and that no change in the queue explains."""
    if not found:
        return []
    async with database.session(WORKER) as session:
        fields = await active_fields(session)
        right = await documents_of(session, cipher, fields, entity, found)
        values = {"entity": str(entity), "ids": list(found)}
        waits = set(await session.scalars(_WAITS, values))
    return [
        key
        for key, source in found.items()
        if key not in waits
        and (
            key not in right or any(source.get(name) != right[key].get(name) for name in _COMPARED)
        )
    ]


async def check_index(
    database: Database, client: SearchClient, cipher: ContactCipher, entity: Entity
) -> list[uuid.UUID]:
    """Finds the incorrect documents of a sample, reports them, and queues them for a new copy."""
    sample = await _in_index(client, entity, {"function_score": {"random_score": {}}})
    wrong: Sequence[uuid.UUID] = await _different(database, cipher, entity, sample)
    if wrong:
        # A copy can end between the two reads. So look at these documents one more time.
        await client.request("POST", f"/{alias(client, entity)}/_refresh")
        again = await _in_index(client, entity, {"ids": {"values": [str(one) for one in wrong]}})
        wrong = await _different(database, cipher, entity, again)
    if not wrong:
        return []
    log.error("index differs", extra={"entity": str(entity), "count": len(wrong)})
    report = {
        "checked": len(sample),
        "differences": len(wrong),
        "records": [str(one) for one in wrong[:_NAMED]],
    }
    async with database.session(WORKER) as session:
        await session.execute(_QUEUE, {"entity": str(entity), "ids": list(wrong)})
        await record(session, WORKER, "index.differs", f"index:{entity}", None, report)
    return list(wrong)


async def queue_check(database: Database) -> None:
    """Queues the check, if there was none in the last 23 hours."""
    async with database.session(WORKER) as session:
        if not await session.scalar(_CHECKED_TODAY, {"kind": CHECK}):
            await enqueue(session, CHECK, {}, unique="nightly")
