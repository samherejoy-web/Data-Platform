"""The worker process: python -m prooflead.worker"""

import asyncio
import signal

from prooflead.config import Settings
from prooflead.db import Database
from prooflead.jobs import Handler, Queue
from prooflead.logging import configure_logging

IDLE_SECONDS = 1


def handlers(settings: Settings, database: Database) -> dict[str, Handler]:
    return {}


async def work(queue: Queue) -> None:
    while True:
        if not await queue.run_one():
            await asyncio.sleep(IDLE_SECONDS)


async def main() -> None:
    configure_logging()
    settings = Settings()
    database = Database(settings.database_url)
    task = asyncio.create_task(work(Queue(database, handlers(settings, database))))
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
