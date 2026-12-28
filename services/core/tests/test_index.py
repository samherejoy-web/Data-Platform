"""The copy from PostgreSQL to a real OpenSearch."""

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
import test_load
from conftest import DatabaseUrls, run_as, search_url
from sqlalchemy import text
from test_load import ASHA, PROFILE, Kit

from prooflead.db import AccessContext, Database, Role
from prooflead.fields.models import Entity, FieldDef
from prooflead.jobs import WORKER
from prooflead.search import copy
from prooflead.search.client import SearchClient, SearchDown
from prooflead.search.copy import copy_some, needs_rebuild, rebuild_index

kit = test_load.kit  # The fixture.

RAVI = {
    "full_name": "Ravi Nair",
    "title": "CTO",
    "city": "Kochi",
    "country": "India",
    "primary_email": "ravi@beta.example",
    "mobile_phone": "+919812345678",
    "company_name": "Beta Ltd",
    "domain": "beta.example",
    "company_country": "India",
}


class Index:
    def __init__(self, kit: Kit, database: Database, client: SearchClient) -> None:
        self.kit, self.database, self.client = kit, database, client

    async def copy(self) -> int:
        total = 0
        while found := await copy_some(self.database, self.client, self.kit.cipher):
            total += found
        return total

    async def rebuild(self) -> None:
        for entity in Entity:
            await rebuild_index(self.database, self.client, self.kit.cipher, entity)

    async def all(self, name: str = "people") -> dict[str, dict[str, Any]]:
        """The documents by the name of the person or the company."""
        path = f"/{self.client.prefix}{name}"
        await self.client.request("POST", f"{path}/_refresh")
        found = await self.client.request("POST", f"{path}/_search", {"size": 1000})
        label = "full_name" if name == "people" else "company_name"
        return {hit["_source"][label]: hit["_source"] for hit in found["hits"]["hits"]}


@pytest.fixture
async def index(kit: Kit, database_urls: DatabaseUrls) -> AsyncIterator[Index]:
    await run_as(database_urls.superuser, "TRUNCATE core.index_queue")
    # A rebuild uses one connection for its lock and one for its pages.
    database = Database(database_urls.app)
    client = SearchClient(search_url(), prefix=f"test_{uuid.uuid4().hex[:12]}_")
    found = Index(kit, database, client)
    await found.rebuild()
    yield found
    for name in await client.request("GET", f"/{client.prefix}*/_alias"):
        await client.request("DELETE", f"/{name}")
    await client.close()
    await database.dispose()


async def test_a_load_makes_the_documents(index: Index) -> None:
    await index.kit.load(ASHA, RAVI)
    assert await index.copy() > 0
    people = await index.all()
    assert people.keys() == {"Asha Rao", "Ravi Nair"}
    ravi = people["Ravi Nair"]
    assert (ravi["city"], ravi["company_name"], ravi["domain"]) == (
        "Kochi",
        "Beta Ltd",
        "beta.example",
    )
    assert ravi["seniority_rank"] == 2
    assert {"primary_email", "mobile_phone", "title", "company_name"} <= set(ravi["known"])
    assert "mobile_phone" not in people["Asha Rao"]["known"]
    companies = await index.all("companies")
    assert companies.keys() == {"Acme Pvt Ltd", "Beta Ltd"}
    assert ravi["company_tree"] == [companies["Beta Ltd"]["id"]]
    assert await index.copy() == 0


async def _add_extension(index: Index) -> None:
    async with index.database.session(WORKER) as session:
        await session.execute(
            text(
                "UPDATE core.people SET attributes = attributes ||"
                """ '{"mobile_phone_extension": "7788"}' WHERE full_name = 'Ravi Nair'"""
            )
        )


async def test_no_document_has_a_contact_value(index: Index) -> None:
    await index.kit.load(ASHA, RAVI)
    await _add_extension(index)
    await index.copy()
    people = await index.all()
    everything = json.dumps([people, await index.all("companies")])
    for value in ("asha.rao", "ravi@", "9812345678", "98123 45678", "7788"):
        assert value not in everything
    # A customer can still ask for records that have an extension.
    assert "mobile_phone_extension" in people["Ravi Nair"]["known"]


async def test_a_second_load_changes_the_document(index: Index) -> None:
    await index.kit.load(ASHA, date="2026-01-01")
    await index.copy()
    await index.kit.load(ASHA | {"city": "Mumbai"}, date="2026-02-01")
    await index.copy()
    people = await index.all()
    assert [doc["city"] for doc in people.values()] == ["Mumbai"]


async def test_a_merge_leaves_one_document(index: Index) -> None:
    linked = {"full_name": "Asha Rao", "person_linkedin_url": f"{PROFILE}asha-rao"}
    await index.kit.load(ASHA)
    await index.kit.load(linked)
    await index.copy()
    path = f"/{index.client.prefix}people"
    await index.client.request("POST", f"{path}/_refresh")
    assert (await index.client.request("GET", f"{path}/_count"))["count"] == 2
    await index.kit.load(ASHA | linked)
    await index.copy()
    await index.client.request("POST", f"{path}/_refresh")
    assert (await index.client.request("GET", f"{path}/_count"))["count"] == 1


async def test_an_undo_removes_the_documents(index: Index) -> None:
    batch = await index.kit.load(ASHA, RAVI)
    await index.copy()
    await index.kit.undo(batch)
    await index.copy()
    assert await index.all() == {}
    assert await index.all("companies") == {}


async def test_a_changed_company_changes_its_people(
    index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(copy, "PEOPLE_OF_COMPANY", 2)
    people = [
        ASHA | {"full_name": f"Person {name}", "primary_email": f"{name}@acme.example"}
        for name in ("one", "two", "three", "four", "five")
    ]
    await index.kit.load(*people)
    await index.copy()
    company = {k: ASHA[k] for k in ("company_name", "domain", "company_country")}
    await index.kit.load(company | {"employee_count": "250"})
    await index.copy()
    assert [doc["employee_count"] for doc in (await index.all()).values()] == [250] * 5


async def test_a_second_chunk_with_the_same_values_queues_nothing(index: Index) -> None:
    batch = await index.kit.add(ASHA, ASHA, ASHA)
    await index.kit.run(batch, chunk=1)
    async with index.database.session(WORKER) as session:
        rows = await session.execute(
            text("SELECT entity, count(*) FROM core.index_queue GROUP BY entity")
        )
        assert {row.entity: row.count for row in rows} == {"person": 1, "company": 1}


async def test_a_late_commit_is_not_lost(index: Index) -> None:
    await index.kit.load(ASHA)
    await index.copy()
    async with index.database.session(WORKER) as late:
        await late.execute(text("UPDATE core.people SET city = 'Mumbai'"))
        # A different transaction queues the same record later, and commits first.
        async with index.database.session(WORKER) as session:
            await session.execute(
                text(
                    "INSERT INTO core.index_queue (entity, record_id)"
                    " SELECT 'person', id FROM core.people"
                )
            )
        await index.copy()
        assert [doc["city"] for doc in (await index.all()).values()] == ["Pune"]
    await index.copy()
    assert [doc["city"] for doc in (await index.all()).values()] == ["Mumbai"]


async def test_no_copy_runs_while_the_alias_moves(
    index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    await index.kit.load(ASHA)
    request = index.client.request
    seen = []

    async def during(method: str, path: str, body: Any = None) -> dict[str, Any]:
        if path == "/_aliases" or method == "DELETE":
            seen.append(await copy_some(index.database, index.client, index.kit.cipher))
        return await request(method, path, body)

    with monkeypatch.context() as patch:
        patch.setattr(index.client, "request", during)
        await rebuild_index(index.database, index.client, index.kit.cipher, Entity.person)
    assert seen == [0]
    assert await index.copy() > 0


async def test_the_same_values_again_do_not_queue_a_record(index: Index) -> None:
    await index.kit.load(ASHA)
    await index.copy()
    async with index.database.session(WORKER) as session:
        await session.execute(text("UPDATE core.companies SET changed_at = now()"))
        await session.execute(text("UPDATE core.people SET changed_at = now()"))
    assert await index.copy() == 0


async def test_a_stop_before_the_commit_copies_again(
    index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    await index.kit.load(ASHA)
    write = copy._write

    async def stop(*args: Any) -> None:
        await write(*args)
        raise RuntimeError

    with monkeypatch.context() as patch:
        patch.setattr(copy, "_write", stop)
        with pytest.raises(RuntimeError):
            await copy_some(index.database, index.client, index.kit.cipher)
    assert await index.copy() > 0
    assert (await index.all()).keys() == {"Asha Rao"}


async def test_the_queue_waits_for_opensearch(index: Index) -> None:
    await index.kit.load(ASHA)
    closed = SearchClient("http://127.0.0.1:1", prefix=index.client.prefix)
    with pytest.raises(SearchDown):
        await copy_some(index.database, closed, index.kit.cipher)
    await closed.close()
    await index.copy()
    assert (await index.all()).keys() == {"Asha Rao"}


async def test_an_old_copy_does_not_replace_a_new_document(index: Index) -> None:
    await index.kit.load(ASHA)
    await index.copy()
    [document] = (await index.all()).values()
    targets = await copy._targets(index.client, Entity.person)
    record = uuid.UUID(document["id"])
    await copy._write(index.client, targets, {record: 0}, {record: document | {"city": "Old"}})
    assert [doc["city"] for doc in (await index.all()).values()] == ["Pune"]


async def _add_field(index: Index, **changes: Any) -> None:
    values: dict[str, Any] = {
        "key": "badge", "label": "Badge", "entity": "person", "type": "keyword",
        "group_name": "Person", "synonyms": [], "position": 900, "storage": "attributes",
        "filterable": True, "sortable": False, "visible": True, "exportable": True,
        "personal_data": False,
    }  # fmt: skip
    async with index.database.session(WORKER) as session:
        session.add(FieldDef(**values | changes))


async def test_a_new_field_needs_no_rebuild(index: Index) -> None:
    await index.kit.load(ASHA, RAVI)
    await index.copy()
    before = await copy._indexes(index.client, copy.alias(index.client, Entity.person))
    async with index.database.session(WORKER) as session:
        await session.execute(
            text(
                """UPDATE core.people SET attributes = attributes || '{"badge": "Gold"}'"""
                " WHERE full_name = 'Asha Rao'"
            )
        )
    await index.copy()
    assert "badge" not in (await index.all())["Asha Rao"]
    # The field comes after the value. Then only the records with a value go to the queue.
    await _add_field(index)
    assert await index.copy() == 1
    assert (await index.all())["Asha Rao"]["badge"] == "Gold"
    after = await copy._indexes(index.client, copy.alias(index.client, Entity.person))
    assert before.keys() == after.keys()
    found = await index.client.request(
        "POST", f"/{index.client.prefix}people/_search", {"query": {"term": {"badge": "gold"}}}
    )
    assert found["hits"]["total"]["value"] == 1


async def test_a_rebuild_keeps_the_old_index_until_its_end(
    index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    await index.kit.load(ASHA)
    await index.copy()
    documents = copy.documents_of
    seen = []

    async def during(*args: Any) -> Any:
        if not seen:
            seen.append((await index.all()).keys())
        return await documents(*args)

    with monkeypatch.context() as patch:
        patch.setattr(copy, "documents_of", during)
        new = await rebuild_index(index.database, index.client, index.kit.cipher, Entity.person)
    assert seen == [{"Asha Rao"}]
    assert list(await copy._targets(index.client, Entity.person)) == [new]
    assert (await index.all()).keys() == {"Asha Rao"}


async def test_a_change_during_a_rebuild_goes_to_both_indexes(
    index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    await index.kit.load(ASHA)
    await index.copy()
    documents = copy.documents_of
    done = []

    async def during(*args: Any) -> Any:
        old = await documents(*args)
        if not done:
            done.append(True)
            # The page is read, but not written. Then the record changes.
            await index.kit.load(ASHA | {"city": "Mumbai"}, date="2026-02-01")
            await index.copy()
        return old

    monkeypatch.setattr(copy, "documents_of", during)
    await rebuild_index(index.database, index.client, index.kit.cipher, Entity.person)
    assert [doc["city"] for doc in (await index.all()).values()] == ["Mumbai"]


async def test_a_stopped_rebuild_starts_again(
    index: Index, monkeypatch: pytest.MonkeyPatch
) -> None:
    await index.kit.load(ASHA)

    async def stop(*args: Any) -> None:
        raise RuntimeError

    with monkeypatch.context() as patch:
        patch.setattr(copy, "_write", stop)
        with pytest.raises(RuntimeError):
            await rebuild_index(index.database, index.client, index.kit.cipher, Entity.person)
    assert not await needs_rebuild(index.client, Entity.person)
    await index.rebuild()
    assert len(await copy._targets(index.client, Entity.person)) == 1
    assert (await index.all()).keys() == {"Asha Rao"}


async def test_the_tree_has_all_companies_above(index: Index) -> None:
    await index.kit.load(ASHA)
    [company] = await index.kit.companies()
    top = uuid.uuid4()
    async with index.database.session(WORKER) as session:
        await session.execute(
            text("INSERT INTO core.company_closure VALUES (:top, :id, 1)"),
            {"top": top, "id": company["id"]},
        )
    await index.copy()
    [person] = (await index.all()).values()
    assert set(person["company_tree"]) == {str(top), str(company["id"])}


async def test_an_account_does_not_see_the_queue(index: Index, database: Database) -> None:
    await index.kit.load(ASHA)
    async with database.session(AccessContext("u", "a", Role.owner, None, False)) as session:
        assert await session.scalar(text("SELECT count(*) FROM core.index_queue")) == 0


async def test_a_new_index_gets_the_shards_of_the_settings(index: Index) -> None:
    index.client.shards, index.client.replicas = 20, 1
    await index.rebuild()
    found = {}
    for name in ("people", "companies"):
        answer = await index.client.request("GET", f"/{index.client.prefix}{name}/_settings")
        [settings] = [one["settings"]["index"] for one in answer.values()]
        found[name] = (settings["number_of_shards"], settings["number_of_replicas"])
    assert found == {"people": ("20", "1"), "companies": ("2", "1")}


async def test_a_contact_field_from_the_archive_is_in_the_known_filter(
    index: Index, database_urls: DatabaseUrls
) -> None:
    status = "UPDATE core.field_defs SET status = '{}', archived_at = {} WHERE key = 'mobile_phone'"
    await index.kit.load(RAVI)  # An import ignores a field of the archive, so it comes first.
    await run_as(database_urls.superuser, status.format("archived", "now()"))
    try:
        await index.copy()
    finally:
        await run_as(database_urls.superuser, status.format("active", "NULL"))
    await index.copy()
    assert "mobile_phone" in (await index.all())["Ravi Nair"]["known"]
