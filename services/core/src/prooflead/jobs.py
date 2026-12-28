"""A queue of jobs in PostgreSQL. A job and its data commit together.

A worker takes a job for a short time (the lease) and makes it longer while it works. If the worker
stops, the lease ends, and a different worker takes the job. So a job can run more than one time,
and each handler must permit that.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.db import AccessContext, Database, StaffRole

log = logging.getLogger("prooflead.jobs")

# The rights of the worker process.
WORKER = AccessContext("system:worker", None, None, StaffRole.operations, True)


@dataclass
class Job:
    id: int
    kind: str
    payload: dict[str, Any]
    attempt: int
    counted_from: int = 0
    # The handler sets this when it saved a part of its work. The next fault is then the first one.
    moved: bool = False


Handler = Callable[[Job], Awaitable[None]]

_ADD = text(
    "INSERT INTO core.jobs (kind, payload, unique_key)"
    " VALUES (:kind, CAST(:payload AS jsonb), :key)"
    " ON CONFLICT (kind, unique_key) WHERE status IN ('queued', 'running') DO NOTHING RETURNING id"
)
_FIND = text(
    "SELECT id FROM core.jobs WHERE kind = :kind AND unique_key = :key"
    " AND status IN ('queued', 'running')"
)
_CLAIM = text(
    "UPDATE core.jobs SET status = 'running', attempt = attempt + 1,"
    " lease_until = now() + make_interval(secs => :lease)"
    " WHERE id = (SELECT id FROM core.jobs WHERE kind = ANY(:kinds)"
    "   AND (status = 'queued' AND run_at <= now() OR status = 'running' AND lease_until < now())"
    "   ORDER BY run_at, id LIMIT 1 FOR UPDATE SKIP LOCKED)"
    " RETURNING id, kind, payload, attempt, counted_from"
)
# Each later write names the attempt and the status. A worker that lost its job changes nothing.
_EXTEND = text(
    "UPDATE core.jobs SET lease_until = now() + make_interval(secs => :lease)"
    " WHERE id = :id AND attempt = :attempt AND status = 'running' RETURNING id"
)
_FINISH = text(
    "UPDATE core.jobs SET status = :status, error = :error, lease_until = NULL,"
    " run_at = now() + make_interval(secs => :wait), attempt = :new_attempt,"
    " counted_from = :counted_from,"
    " finished_at = CASE WHEN :status = 'queued' THEN NULL ELSE now() END"
    " WHERE id = :id AND attempt = :attempt AND status = 'running' RETURNING id"
)


async def enqueue(
    session: AsyncSession, kind: str, payload: Mapping[str, Any], *, unique: str | None = None
) -> int:
    """Adds a job in the transaction of the caller. Put only IDs in the payload, no contact values.

    If an open job has the same kind and `unique` text, this returns the ID of that job.
    """
    values = {"kind": kind, "payload": json.dumps(payload), "key": unique}
    while True:
        if (new := await session.scalar(_ADD, values)) is not None:
            return int(new)
        # The open job can end between the two queries. Then the next insert works.
        if (old := await session.scalar(_FIND, values)) is not None:
            return int(old)


class Queue:
    def __init__(
        self,
        database: Database,
        handlers: Mapping[str, Handler],
        lease_seconds: float = 60,
        max_attempts: int = 5,
        retry_seconds: float = 10,
        gave_up: Handler | None = None,
    ) -> None:
        """`gave_up` runs after the last attempt of a job. It can run again after a stop."""
        self._database = database
        self._handlers = handlers
        self._lease = lease_seconds
        self._max_attempts = max_attempts
        self._retry = retry_seconds
        self._gave_up = gave_up

    @property
    def kinds(self) -> frozenset[str]:
        return frozenset(self._handlers)

    async def run_one(self) -> bool:
        """Runs one job. False if there is no job for this worker."""
        async with self._database.session(WORKER) as session:
            values = {"kinds": list(self._handlers), "lease": self._lease}
            row = (await session.execute(_CLAIM, values)).one_or_none()
        if row is None:
            return False
        job = Job(*row)
        if job.attempt - job.counted_from > self._max_attempts:
            # The earlier attempts stopped their workers, for example because of memory.
            await self._give_up(job, "lease_expired", attempt=job.attempt - 1)
            return True
        work = asyncio.ensure_future(self._handlers[job.kind](job))
        heartbeat = asyncio.create_task(self._keep(job, work))
        try:
            await asyncio.wait([work])
            await self._settle(job, work)
        except asyncio.CancelledError:
            # The worker stops. This attempt does not count.
            work.cancel()
            await asyncio.wait([work])
            await asyncio.shield(self._finish(job, "queued", None, attempt=job.attempt - 1))
            raise
        finally:
            heartbeat.cancel()
            with suppress(asyncio.CancelledError):
                await heartbeat
        return True

    async def _settle(self, job: Job, work: "asyncio.Future[None]") -> None:
        if work.cancelled():
            log.warning("job lost", extra={"job": job.id, "kind": job.kind})
            return
        error = work.exception()
        if error is None:
            await self._finish(job, "done", None)
            return
        # The message of an error can hold data, so keep only its type.
        name = type(error).__name__
        log.error("job failed", extra={"job": job.id, "kind": job.kind}, exc_info=error)
        if job.moved:
            job.counted_from = job.attempt - 1
        count = job.attempt - job.counted_from
        if count >= self._max_attempts:
            await self._give_up(job, name)
        else:
            await self._finish(job, "queued", name, wait=self._retry * 2 ** (count - 1))

    async def _give_up(self, job: Job, error: str, attempt: int | None = None) -> None:
        # This is before the last write. If it fails, the lease ends and it runs again.
        if self._gave_up is not None:
            await self._gave_up(job)
        await self._finish(job, "failed", error, attempt=attempt)

    async def _keep(self, job: Job, work: "asyncio.Future[None]") -> None:
        values = {"id": job.id, "attempt": job.attempt, "lease": self._lease}
        while True:
            await asyncio.sleep(self._lease / 3)
            try:
                async with self._database.session(WORKER) as session:
                    mine = await session.scalar(_EXTEND, values)
            except Exception:
                # The database can come back before the lease ends.
                log.warning("lease not extended", extra={"job": job.id})
                continue
            if mine is None:
                work.cancel()
                return

    async def _finish(
        self,
        job: Job,
        status: str,
        error: str | None,
        wait: float = 0,
        attempt: int | None = None,
    ) -> None:
        new_attempt = job.attempt if attempt is None else attempt
        async with self._database.session(WORKER) as session:
            await session.execute(
                _FINISH,
                {
                    "id": job.id,
                    "attempt": job.attempt,
                    "status": status,
                    "error": error,
                    "wait": wait,
                    "new_attempt": new_attempt,
                    "counted_from": job.counted_from,
                },
            )
