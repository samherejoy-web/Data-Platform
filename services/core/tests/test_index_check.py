"""INV-8: the nightly check finds a document that the index must not have, and corrects it."""

import uuid

import pytest
import test_index
import test_load
from conftest import run_as
from sqlalchemy import text
from test_index import RAVI, Index
from test_load import ASHA
from test_suppression import suppress

from prooflead.fields.models import Entity
from prooflead.jobs import WORKER, Queue
from prooflead.search import compare
from prooflead.search.compare import CHECK, check_index, queue_check
from prooflead.worker import handlers

kit = test_load.kit
index = test_index.index


async def differences(index: Index, entity: Entity = Entity.person) -> list[uuid.UUID]:
    await index.all()
    return await check_index(index.database, index.client, index.kit.cipher, entity)


async def forget_the_queue(index: Index) -> None:
    """As a fault that loses a change of the index."""
    await run_as(index.kit.urls.superuser, "TRUNCATE core.index_queue")


async def reports(index: Index) -> list[dict[str, object]]:
    return [
        dict(row)
        for row in await index.kit.all(
            "SELECT action, target, after FROM core.audit_log WHERE action = 'index.differs'"
        )
    ]


async def test_a_correct_index_has_no_differences(index: Index) -> None:
    await index.kit.load(ASHA, RAVI)
    await index.copy()
    assert await differences(index) == []
    assert await differences(index, Entity.company) == []
    assert await reports(index) == []


async def test_a_suppressed_person_in_the_index_is_found(index: Index) -> None:
    await index.kit.load(ASHA, RAVI)
    await index.copy()
    await suppress(index.kit, ASHA["primary_email"])
    # The change waits in the queue, so this is no fault.
    assert await differences(index) == []
    await forget_the_queue(index)
    [asha] = [p["id"] for p in await index.kit.people() if p["full_name"] == "Asha Rao"]
    assert await differences(index) == [asha]
    [report] = await reports(index)
    assert (report["target"], report["after"]) == (
        "index:person",
        {"checked": 2, "differences": 1, "records": [str(asha)]},
    )
    # The record is in the queue again, so the next copy corrects the index.
    await index.copy()
    assert list(await index.all()) == ["Ravi Nair"]
    assert await differences(index) == []


async def test_an_old_market_and_a_removed_record_are_found(index: Index) -> None:
    await index.kit.load(ASHA, RAVI)
    await index.copy()
    people = {p["full_name"]: p["id"] for p in await index.kit.people()}
    await run_as(
        index.kit.urls.superuser,
        "UPDATE core.people SET country = 'Germany' WHERE full_name = 'Asha Rao'",
        "UPDATE core.people SET status = 'archived' WHERE full_name = 'Ravi Nair'",
    )
    await forget_the_queue(index)
    assert set(await differences(index)) == set(people.values())


async def test_the_check_runs_one_time_each_night(index: Index) -> None:
    await run_as(index.kit.urls.superuser, "TRUNCATE core.jobs CASCADE")
    await queue_check(index.database)
    await queue_check(index.database)
    work = handlers(index.database, index.kit.storage, index.kit.cipher, index.client)
    queue = Queue(index.database, {CHECK: work[CHECK]})
    assert await queue.run_one()
    assert not await queue.run_one()
    await queue_check(index.database)
    async with index.database.session(WORKER) as session:
        jobs = (await session.execute(text("SELECT kind, status FROM core.jobs"))).all()
        assert [tuple(job) for job in jobs] == [(CHECK, "done")]
    await run_as(
        index.kit.urls.superuser, "UPDATE core.jobs SET created_at = now() - interval '1 day'"
    )
    await queue_check(index.database)
    assert await queue.run_one()


async def test_the_sample_has_a_limit(index: Index, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(compare, "SAMPLE", 1)
    await index.kit.load(ASHA, RAVI)
    await index.copy()
    await suppress(index.kit, ASHA["primary_email"], RAVI["primary_email"])
    await forget_the_queue(index)
    assert len(await differences(index)) == 1
