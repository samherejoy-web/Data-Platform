"""Copies active records from PostgreSQL to OpenSearch.

`copy_some` reads the queue. A row leaves the queue only after OpenSearch accepted the document.
`rebuild_index` makes a new index and moves the alias to it at the end.
"""

import json
import logging
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.companies import centres
from prooflead.control import gates
from prooflead.control.check import hidden_for
from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.fields.models import Entity, FieldDef, FieldStatus, Storage
from prooflead.jobs import WORKER
from prooflead.search.client import SearchClient, SearchDown, SearchRefused
from prooflead.search.mapping import ALIASES, FORMAT, document, index_body, indexed, properties

log = logging.getLogger("prooflead.search")

# The kind of the job that makes a new index.
REBUILD = "search_rebuild"
PEOPLE_OF_COMPANY = 5000
_FIRST = uuid.UUID(int=0)
_TABLES = {Entity.person: "people", Entity.company: "companies"}
# One copy at a time. The lock ends with the transaction.
_ONE_COPY = text("SELECT pg_try_advisory_xact_lock(7266008)")
_WAIT_FOR_COPY = text("SELECT pg_advisory_xact_lock(7266008)")
# The version comes from the time of the read. The ID of a queue row is not good for this, because
# a transaction with a low ID can commit after one with a high ID.
_VERSION = text("SELECT nextval('core.index_version')")
_ONE_REBUILD = text("SELECT pg_advisory_xact_lock(7266009, hashtext(:entity))")
_NEXT = "_next"


async def active_fields(session: AsyncSession) -> list[FieldDef]:
    query = select(FieldDef).where(FieldDef.status == FieldStatus.active).order_by(FieldDef.key)
    return list(await session.scalars(query))


def alias(client: SearchClient, entity: Entity) -> str:
    return client.prefix + ALIASES[entity]


async def _indexes(client: SearchClient, name: str) -> dict[str, dict[str, Any]]:
    """The indexes of an alias, with their `_meta`."""
    try:
        answer = await client.request("GET", f"/{name}/_mapping")
    except SearchRefused as error:
        if error.status == 404:
            return {}
        raise
    return {index: body["mappings"].get("_meta", {}) for index, body in answer.items()}


async def _targets(client: SearchClient, entity: Entity) -> dict[str, dict[str, Any]]:
    """The present index, and the new one if a rebuild runs."""
    name = alias(client, entity)
    return await _indexes(client, name) | await _indexes(client, name + _NEXT)


async def needs_rebuild(client: SearchClient, entity: Entity) -> bool:
    found = await _indexes(client, alias(client, entity))
    return not found or any(meta.get("format") != FORMAT for meta in found.values())


async def documents_of(
    session: AsyncSession,
    cipher: ContactCipher,
    fields: Sequence[FieldDef],
    entity: Entity,
    ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, dict[str, Any]]:
    """The documents of the active records that the global suppression list does not name.

    A record that is not in the result goes away from the index. `hidden_for` has the accounts
    whose own list names the record, so that the totals of these accounts are correct. A person
    also has the market, and the search compares it with the gates of that moment.
    """
    rows = (
        await session.execute(
            text(
                f"SELECT * FROM core.{_TABLES[entity]}"  # noqa: S608 - a fixed name
                " WHERE id = ANY(CAST(:ids AS uuid[])) AND status = 'active'"
            ),
            {"ids": list(ids)},
        )
    ).mappings()
    active: dict[uuid.UUID, Mapping[str, Any]] = {row["id"]: dict(row) for row in rows}
    hidden = await hidden_for(session, entity, active)
    records = {key: row for key, row in active.items() if None not in hidden[key]}
    companies: dict[uuid.UUID, Mapping[str, Any]] = {}
    if entity == Entity.company:
        companies = dict(records)
    elif wanted := {row["company_id"] for row in records.values() if row["company_id"]}:
        found = await session.execute(
            text("SELECT * FROM core.companies WHERE id = ANY(CAST(:ids AS uuid[]))"),
            {"ids": list(wanted)},
        )
        firms = {row["id"]: dict(row) for row in found.mappings()}
        # The search does not show such a company, so its people also do not have it here.
        closed = await hidden_for(session, Entity.company, firms)
        companies = {key: row for key, row in firms.items() if None not in closed[key]}
    trees: dict[uuid.UUID, set[str]] = defaultdict(set)
    marks: dict[uuid.UUID, str] = {}
    if companies:
        above = await session.execute(
            text(
                "SELECT descendant_id, ancestor_id FROM core.company_closure"
                " WHERE descendant_id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": list(companies)},
        )
        for below, top in above:
            trees[below].add(str(top))
        marks = await centres.marks(session, companies, trees)
    markets = {}
    if entity == Entity.person:
        markets = await gates.markets_of(session, cipher, records)
    result = {}
    for key, row in records.items():
        company = row if entity == Entity.company else companies.get(row["company_id"])
        contacts: set[str] = set()
        for source in {id(row): row, id(company): company}.values():
            if source is not None and source["contacts"] is not None:
                opened = json.loads(cipher.open(source["contacts"]))
                contacts |= {name for name, value in opened.items() if value}
        tree = sorted(trees[company["id"]] | {str(company["id"])}) if company else []
        used = [f for f in fields if f.entity == entity or entity == Entity.person]
        accounts = sorted(account for account in hidden[key] if account is not None)
        market = gates.codes(markets[key]) if key in markets else []
        result[key] = document(
            used,
            row,
            company,
            contacts,
            tree,
            accounts,
            market,
            marks.get(company["id"]) if company else None,
        )
    return result


async def _write(
    client: SearchClient,
    indexes: Iterable[str],
    versions: Mapping[uuid.UUID, int],
    documents: Mapping[uuid.UUID, dict[str, Any]],
) -> None:
    lines: list[dict[str, Any]] = []
    for index in indexes:
        for record, version in versions.items():
            action = {
                "_index": index,
                "_id": str(record),
                "version": version,
                "version_type": "external_gte",
            }
            if record in documents:
                lines += [{"index": action}, documents[record]]
            else:
                lines.append({"delete": action})
    if not lines:
        return
    refused = []
    for result in await client.bulk(lines):
        status = result["status"]
        # 403: the server is read-only, for example because its disk is full.
        if status in (403, 429) or status >= 500:
            raise SearchDown(str(status))
        # 404: there is nothing to delete. 409: the index has a newer document.
        if status >= 400 and status not in (404, 409):
            refused.append(result["_id"])
    if refused:
        # A second try gives the same result, so these records must not stop the queue.
        log.error("documents refused", extra={"count": len(refused), "records": refused[:20]})


async def _new_fields(
    session: AsyncSession, client: SearchClient, entity: Entity, fields: Sequence[FieldDef]
) -> dict[str, dict[str, Any]]:
    """Adds new fields to the mapping. It queues the records that have a value for them.

    The result has the `_meta` that each index needs after the commit.
    """
    used = {field.key: field for field in indexed(fields, entity)}
    changed: dict[str, dict[str, Any]] = {}
    queued: set[str] = set()
    for index, meta in (await _targets(client, entity)).items():
        have = set(meta.get("fields", []))
        if have == used.keys():
            continue
        new = [used[key] for key in sorted(used.keys() - have)]
        await client.request("PUT", f"/{index}/_mapping", {"properties": properties(new)})
        for field in new:
            if field.key in queued:
                continue
            queued.add(field.key)
            await _queue_values(session, field)
        changed[index] = {"format": meta.get("format"), "fields": sorted(used)}
    return changed


async def _queue_values(session: AsyncSession, field: FieldDef) -> None:
    """Queues each active record that has a value for the field."""
    has = "attributes ? :key"
    if field.storage == Storage.column:
        has = f"({has} OR to_jsonb(r) ->> :key IS NOT NULL)"
    people = ":first" if field.entity == Entity.company else "NULL"
    await session.execute(
        text(
            "INSERT INTO core.index_queue (entity, record_id, people_after)"  # noqa: S608 - fixed names
            f" SELECT '{Entity(field.entity)}', id, CAST({people} AS uuid)"
            f" FROM core.{_TABLES[Entity(field.entity)]} r WHERE status = 'active' AND {has}"
        ),
        {"key": field.key} | ({"first": _FIRST} if people == ":first" else {}),
    )


async def _spread(session: AsyncSession, company: uuid.UUID, after: uuid.UUID) -> None:
    """Queues the next people of a changed company, and then the company again for the rest."""
    people = list(
        await session.scalars(
            text(
                "SELECT id FROM core.people WHERE company_id = :company AND id > :after"
                " AND status = 'active' ORDER BY id LIMIT :limit"
            ),
            {"company": company, "after": after, "limit": PEOPLE_OF_COMPANY},
        )
    )
    if people:
        await session.execute(
            text(
                "INSERT INTO core.index_queue (entity, record_id)"
                " SELECT 'person', unnest(CAST(:ids AS uuid[]))"
            ),
            {"ids": people},
        )
    if len(people) == PEOPLE_OF_COMPANY:
        await session.execute(
            text(
                "INSERT INTO core.index_queue (entity, record_id, people_after)"
                " VALUES ('company', :company, :after)"
            ),
            {"company": company, "after": people[-1]},
        )


async def copy_some(
    database: Database, client: SearchClient, cipher: ContactCipher, limit: int = 1000
) -> int:
    """Copies the next records of the queue. The result is the number of queue rows."""
    metas: dict[str, dict[str, Any]] = {}
    async with database.session(WORKER) as session:
        if not await session.scalar(_ONE_COPY):
            return 0
        version = int(await session.scalar(_VERSION) or 0)
        fields = await active_fields(session)
        for entity in Entity:
            metas |= await _new_fields(session, client, entity, fields)
        rows = (
            await session.execute(
                text(
                    "SELECT id, entity, record_id, people_after FROM core.index_queue"
                    " ORDER BY id LIMIT :limit"
                ),
                {"limit": limit},
            )
        ).all()
        for entity in Entity:
            mine = [row for row in rows if row.entity == entity]
            if not mine:
                continue
            versions = dict.fromkeys((row.record_id for row in mine), version)
            # The order is important. A rebuild that starts after this line sees the new records.
            targets = await _targets(client, entity)
            documents = await documents_of(session, cipher, fields, entity, versions)
            await _write(client, targets, versions, documents)
            spread: dict[uuid.UUID, uuid.UUID] = {}
            for row in mine:
                if row.people_after is not None:
                    spread[row.record_id] = min(
                        row.people_after, spread.get(row.record_id, row.people_after)
                    )
            for company, after in spread.items():
                await _spread(session, company, after)
        if rows:
            await session.execute(
                text("DELETE FROM core.index_queue WHERE id = ANY(CAST(:ids AS bigint[]))"),
                {"ids": [row.id for row in rows]},
            )
    for index, meta in metas.items():
        # This is after the commit. After a stop before this line, the next copy does it again.
        await client.request("PUT", f"/{index}/_mapping", {"_meta": meta})
    return len(rows)


async def rebuild_index(
    database: Database,
    client: SearchClient,
    cipher: ContactCipher,
    entity: Entity,
    page: int = 1000,
) -> str:
    """Makes a full new index. The old one answers until the end. The result is the new name."""
    name = alias(client, entity)
    async with database.session(WORKER) as lock:
        await lock.execute(_ONE_REBUILD, {"entity": str(entity)})
        async with database.session(WORKER) as session:
            # A copy that runs now can still write to this index. OpenSearch would make it again.
            await session.execute(_WAIT_FOR_COPY)
            for left in await _indexes(client, name + _NEXT):
                # An earlier rebuild stopped before its end.
                await client.request("DELETE", f"/{left}")
        async with database.session(WORKER) as session:
            fields = await active_fields(session)
        new = f"{name}_v{FORMAT}_{datetime.now(UTC):%Y%m%d%H%M%S%f}"
        # There are about ten people for each company, and their documents are larger.
        shards = client.shards if entity == Entity.person else max(1, client.shards // 10)
        body = index_body(fields, entity, shards=shards, replicas=client.replicas)
        body |= {"aliases": {name + _NEXT: {}}}
        await client.request("PUT", f"/{new}", body)
        after = _FIRST
        while True:
            async with database.session(WORKER) as session:
                ids = list(
                    await session.scalars(
                        text(
                            f"SELECT id FROM core.{_TABLES[entity]}"  # noqa: S608 - fixed
                            " WHERE id > :after AND status = 'active' ORDER BY id LIMIT :limit"
                        ),
                        {"after": after, "limit": page},
                    )
                )
                if not ids:
                    break
                documents = await documents_of(session, cipher, fields, entity, ids)
                # The version 0 never replaces a document from the queue.
                await _write(client, [new], dict.fromkeys(documents, 0), documents)
            after = ids[-1]
        await client.request("POST", f"/{new}/_refresh")
        # From here to the end, no copy can write to the old index and miss the new one.
        await lock.execute(_WAIT_FOR_COPY)
        old = await _indexes(client, name)
        actions: list[dict[str, Any]] = [
            {"remove": {"index": new, "alias": name + _NEXT}},
            {"add": {"index": new, "alias": name}},
            *({"remove_index": {"index": index}} for index in old),
        ]
        await client.request("POST", "/_aliases", {"actions": actions})
    log.info("index ready", extra={"index": new})
    return new
