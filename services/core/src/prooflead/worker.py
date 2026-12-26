"""The worker process: python -m prooflead.worker"""

import asyncio
import signal
import uuid
from collections.abc import Mapping

from prooflead.config import Settings
from prooflead.crypto import ContactCipher
from prooflead.db import Database
from prooflead.imports import service
from prooflead.imports.load import run_batch, undo_batch
from prooflead.jobs import Handler, Job, Queue
from prooflead.logging import configure_logging
from prooflead.storage import S3Storage, Storage

IDLE_SECONDS = 1


def _batch(job: Job) -> uuid.UUID:
    return uuid.UUID(job.payload["batch"])


def handlers(database: Database, storage: Storage, cipher: ContactCipher) -> Mapping[str, Handler]:
    async def profile(job: Job) -> None:
        await service.profile_upload(database, storage, cipher, _batch(job))

    async def dry_run(job: Job) -> None:
        await run_batch(database, storage, cipher, _batch(job), dry=True)

    async def run(job: Job) -> None:
        await run_batch(database, storage, cipher, _batch(job), dry=False)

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
        await service.fail(database, _batch(job), "internal_error")

    return Queue(database, handlers(database, storage, cipher), gave_up=gave_up)


async def work(queue: Queue) -> None:
    while True:
        if not await queue.run_one():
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
