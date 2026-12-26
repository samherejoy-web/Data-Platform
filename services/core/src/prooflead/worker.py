"""The worker process: python -m prooflead.worker"""

import asyncio
import logging
import signal
import uuid
from collections.abc import Mapping

from prooflead.config import Settings
from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.imports import service
from prooflead.imports.load import run_batch, undo_batch
from prooflead.imports.models import Status
from prooflead.jobs import Handler, Job, Queue
from prooflead.logging import configure_logging
from prooflead.storage import S3Storage, Storage

log = logging.getLogger("prooflead.worker")

IDLE_SECONDS = 1
FAULT_SECONDS = 5
# The status of a batch while its job runs.
STEPS = {
    service.PROFILE: Status.profiling,
    service.DRY_RUN: Status.dry_run,
    service.RUN: Status.running,
    service.UNDO: Status.undoing,
}


def _batch(job: Job) -> uuid.UUID:
    return uuid.UUID(job.payload["batch"])


def handlers(database: Database, storage: Storage, cipher: ContactCipher) -> Mapping[str, Handler]:
    async def profile(job: Job) -> None:
        await service.profile_upload(database, storage, cipher, _batch(job))

    async def dry_run(job: Job) -> None:
        await run_batch(database, storage, cipher, _batch(job), dry=True)

    async def run(job: Job) -> None:
        def moved() -> None:
            job.moved = True

        await run_batch(database, storage, cipher, _batch(job), dry=False, on_progress=moved)

    async def undo(job: Job) -> None:
        await undo_batch(database, cipher, _batch(job))

    return {
        service.PROFILE: profile,
        service.DRY_RUN: dry_run,
        service.RUN: run,
        service.UNDO: undo,
    }


def make_queue(database: Database, storage: Storage, cipher: ContactCipher) -> Queue:
    async def gave_up(job: Job) -> None:
        # Without this, the page shows a step that never ends.
        await service.fail(database, _batch(job), "internal_error", STEPS[job.kind])

    return Queue(database, handlers(database, storage, cipher), gave_up=gave_up)


async def work(queue: Queue) -> None:
    while True:
        try:
            found = await queue.run_one()
        except Exception as error:
            # The database does not answer. The message can hold data, so log only the type.
            log.error("queue failed", extra={"error": type(error).__name__})
            await asyncio.sleep(FAULT_SECONDS)
            continue
        if not found:
            await asyncio.sleep(IDLE_SECONDS)


async def main() -> None:
    configure_logging()
    settings = Settings()
    cipher = settings.cipher()
    if cipher is None:
        raise SystemExit("Set PL_DATA_KEYS and PL_HASH_KEY. Run: make secrets")
    database = Database(settings.database_url)
    task = asyncio.create_task(work(make_queue(database, S3Storage(settings), cipher)))
    for name in (signal.SIGTERM, signal.SIGINT):
        # The queue gives the open job back, so a different worker can take it at once.
        asyncio.get_running_loop().add_signal_handler(name, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
