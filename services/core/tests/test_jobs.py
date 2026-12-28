import asyncio
from collections.abc import AsyncIterator

import pytest
from conftest import DatabaseUrls, run_as
from sqlalchemy import text

from prooflead.db import AccessContext, Database, Role
from prooflead.jobs import WORKER, Job, Queue, enqueue

MEMBER = AccessContext("user-1", "a", Role.member, None, False)


@pytest.fixture
async def jobs_database(database_urls: DatabaseUrls) -> AsyncIterator[Database]:
    await run_as(database_urls.superuser, "TRUNCATE core.jobs")
    one = Database(database_urls.app)
    yield one
    await one.dispose()


async def add(database: Database, kind: str = "test", **options: str) -> int:
    async with database.session(WORKER) as session:
        return await enqueue(session, kind, {"n": 1}, **options)


async def rows(database: Database) -> list[tuple[object, ...]]:
    async with database.session(WORKER) as session:
        found = await session.execute(
            text("SELECT status, attempt, error FROM core.jobs ORDER BY id")
        )
        return [tuple(row) for row in found]


async def expire(urls: DatabaseUrls) -> None:
    await run_as(urls.superuser, "UPDATE core.jobs SET lease_until = now() - interval '1 second'")


async def test_two_workers_run_each_job_one_time(jobs_database: Database) -> None:
    ids = [await add(jobs_database) for _ in range(50)]
    seen: list[int] = []

    async def handler(job: Job) -> None:
        seen.append(job.id)
        await asyncio.sleep(0)

    async def work() -> None:
        queue = Queue(jobs_database, {"test": handler})
        while await queue.run_one():
            pass

    await asyncio.gather(work(), work())

    assert sorted(seen) == ids
    assert await rows(jobs_database) == [("done", 1, None)] * 50


async def test_a_job_with_an_expired_lease_runs_again(
    jobs_database: Database, database_urls: DatabaseUrls
) -> None:
    await add(jobs_database)
    attempts: list[int] = []

    async def slow(job: Job) -> None:
        attempts.append(job.attempt)
        if job.attempt == 1:
            # A different worker takes the job while this one still runs.
            await expire(database_urls)
            assert await Queue(jobs_database, {"test": slow}).run_one()

    assert await Queue(jobs_database, {"test": slow}).run_one()

    assert attempts == [1, 2]
    assert await rows(jobs_database) == [("done", 2, None)]


async def test_a_heartbeat_keeps_a_long_job(jobs_database: Database) -> None:
    await add(jobs_database)

    async def long(job: Job) -> None:
        await asyncio.sleep(1.5)
        assert not await Queue(jobs_database, {"test": long}).run_one()

    assert await Queue(jobs_database, {"test": long}, lease_seconds=1).run_one()
    assert await rows(jobs_database) == [("done", 1, None)]


async def test_a_worker_that_lost_its_job_stops(
    jobs_database: Database, database_urls: DatabaseUrls
) -> None:
    await add(jobs_database)
    ended = False

    async def slow(job: Job) -> None:
        nonlocal ended
        await run_as(database_urls.superuser, "UPDATE core.jobs SET attempt = attempt + 1")
        await asyncio.sleep(5)
        ended = True

    assert await Queue(jobs_database, {"test": slow}, lease_seconds=1).run_one()
    assert not ended
    assert await rows(jobs_database) == [("running", 2, None)]


async def test_a_job_fails_after_the_last_attempt(jobs_database: Database) -> None:
    await add(jobs_database)

    async def bad(job: Job) -> None:
        raise RuntimeError("asha@company.example")

    queue = Queue(jobs_database, {"test": bad}, retry_seconds=0)
    for _ in range(5):
        assert await queue.run_one()

    assert not await queue.run_one()
    assert await rows(jobs_database) == [("failed", 5, "RuntimeError")]


async def test_a_job_that_stops_each_worker_ends(
    jobs_database: Database, database_urls: DatabaseUrls
) -> None:
    await add(jobs_database)
    await run_as(
        database_urls.superuser,
        "UPDATE core.jobs SET status = 'running', attempt = 5,"
        " lease_until = now() - interval '1 second'",
    )

    async def never(job: Job) -> None:
        raise AssertionError

    assert await Queue(jobs_database, {"test": never}).run_one()
    assert await rows(jobs_database) == [("failed", 5, "lease_expired")]


async def test_the_last_failure_tells_the_owner_of_the_job(
    jobs_database: Database, database_urls: DatabaseUrls
) -> None:
    told: list[int] = []

    async def bad(job: Job) -> None:
        raise RuntimeError

    async def gave_up(job: Job) -> None:
        told.append(job.id)

    first = await add(jobs_database)
    queue = Queue(jobs_database, {"test": bad}, max_attempts=2, retry_seconds=0, gave_up=gave_up)
    await queue.run_one()
    assert told == []
    await queue.run_one()
    assert told == [first]

    # A job that stops each worker also tells its owner.
    second = await add(jobs_database)
    await run_as(
        database_urls.superuser,
        "UPDATE core.jobs SET status = 'running', attempt = 2,"
        " lease_until = now() - interval '1 second' WHERE status = 'queued'",
    )
    await queue.run_one()
    assert told == [first, second]


async def test_a_retry_waits(jobs_database: Database) -> None:
    await add(jobs_database)

    async def bad(job: Job) -> None:
        raise RuntimeError

    queue = Queue(jobs_database, {"test": bad})

    assert await queue.run_one()
    assert not await queue.run_one()
    assert await rows(jobs_database) == [("queued", 1, "RuntimeError")]


async def test_a_stop_gives_the_job_back(jobs_database: Database) -> None:
    await add(jobs_database)
    started = asyncio.Event()

    async def long(job: Job) -> None:
        started.set()
        await asyncio.sleep(60)

    task = asyncio.create_task(Queue(jobs_database, {"test": long}).run_one())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert await rows(jobs_database) == [("queued", 0, None)]


async def test_a_job_without_a_handler_waits_for_a_worker_that_has_one(
    jobs_database: Database,
) -> None:
    await add(jobs_database, "new-kind")

    assert not await Queue(jobs_database, {}).run_one()
    assert await rows(jobs_database) == [("queued", 0, None)]


async def test_a_job_goes_away_with_its_transaction(jobs_database: Database) -> None:
    with pytest.raises(RuntimeError):
        async with jobs_database.session(WORKER) as session:
            await enqueue(session, "test", {})
            raise RuntimeError

    assert await rows(jobs_database) == []


async def test_a_unique_job_is_in_the_queue_one_time(jobs_database: Database) -> None:
    async def good(job: Job) -> None:
        pass

    first = await add(jobs_database, unique="batch-1")

    assert await add(jobs_database, unique="batch-1") == first
    assert await add(jobs_database, unique="batch-2") != first
    queue = Queue(jobs_database, {"test": good})
    while await queue.run_one():
        pass
    # The first job ended, so the same work can run again.
    assert await add(jobs_database, unique="batch-1") > first


async def test_a_customer_sees_no_jobs(jobs_database: Database) -> None:
    await add(jobs_database)

    async with jobs_database.session(MEMBER) as session:
        assert await session.scalar(text("SELECT count(*) FROM core.jobs")) == 0


async def test_progress_gives_all_attempts_back(jobs_database: Database) -> None:
    await add(jobs_database)

    async def moves(job: Job) -> None:
        job.moved = True
        raise RuntimeError

    queue = Queue(jobs_database, {"test": moves}, max_attempts=2, retry_seconds=0)
    for _ in range(4):
        await queue.run_one()

    assert await rows(jobs_database) == [("queued", 4, "RuntimeError")]

    # The number of the attempt is also the lock, so it never goes back. Only the count does.
    async def bad(job: Job) -> None:
        raise RuntimeError

    queue = Queue(jobs_database, {"test": bad}, max_attempts=2, retry_seconds=0)
    await queue.run_one()
    assert (await rows(jobs_database))[0][0] == "failed"
