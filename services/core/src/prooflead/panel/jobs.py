"""The jobs of the worker for the staff. A failed job can start again one time."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.db import AccessContext
from prooflead.errors import ApiError
from prooflead.fields.models import Entity
from prooflead.jobs import enqueue
from prooflead.search.copy import REBUILD

# An import, an export and a bounce report have a state of their own, which the last fault changed.
# Their job would find nothing to do. So staff start an import again on its page.
CAN_RESTART = {REBUILD}
# The parts of a payload that name the thing of the job. They are IDs or fixed names.
_TARGETS = ("batch", "export", "report", "entity")

_COLUMNS = (
    "id, kind, payload, status, attempt, error, created_at, run_at, finished_at, restarted_as"
)
_LIST = text(
    f"SELECT {_COLUMNS} FROM core.jobs"  # noqa: S608 - fixed columns
    " WHERE id < coalesce(CAST(:before AS bigint), 9223372036854775807)"
    " AND (CAST(:status AS text) IS NULL OR status = :status)"
    " ORDER BY id DESC LIMIT :rows"
)
_LOCKED = text(f"SELECT {_COLUMNS} FROM core.jobs WHERE id = :id FOR UPDATE")  # noqa: S608
_RESTARTED = text("UPDATE core.jobs SET restarted_as = :new WHERE id = :id")


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"


class JobOut(BaseModel):
    id: int
    kind: str
    target: str | None
    status: JobStatus
    attempt: int
    # The type of the fault, and never its message.
    error: str | None
    created_at: datetime
    # The next start of a job that waits.
    run_at: datetime
    finished_at: datetime | None
    restarted_as: int | None
    can_restart: bool


class JobPage(BaseModel):
    rows: list[JobOut]
    next_before: int | None


class JobStarted(BaseModel):
    id: int


def _out(row: Any) -> JobOut:
    values = dict(row._mapping)
    payload = values.pop("payload")
    return JobOut(
        **values,
        target=next((str(payload[key]) for key in _TARGETS if key in payload), None),
        can_restart=row.status == "failed" and row.restarted_as is None and row.kind in CAN_RESTART,
    )


async def page(
    session: AsyncSession, status: JobStatus | None, before: int | None, limit: int
) -> JobPage:
    """The newest jobs first."""
    values = {"status": status and str(status), "before": before, "rows": limit + 1}
    rows = [_out(row) for row in await session.execute(_LIST, values)]
    more = len(rows) > limit
    return JobPage(rows=rows[:limit], next_before=rows[limit - 1].id if more else None)


async def restart(session: AsyncSession, ctx: AccessContext, job: int, reason: str) -> JobStarted:
    """Adds a new job with the same work. The failed job stays in the list."""
    # Two requests at the same time must see each other.
    row = (await session.execute(_LOCKED, {"id": job})).one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "This job does not exist.")
    if row.restarted_as is not None:
        raise ApiError(409, "already_restarted", "Somebody started this job again before.")
    if not _out(row).can_restart:
        raise ApiError(409, "cannot_restart", "This job cannot start again from here.")
    new = await enqueue(session, row.kind, row.payload, unique=row.payload["entity"])
    await session.execute(_RESTARTED, {"id": job, "new": new})
    await record(session, ctx, "job.restart", f"job:{job}", None, {"job": new}, reason)
    return JobStarted(id=new)


async def rebuild(
    session: AsyncSession, ctx: AccessContext, entity: Entity, reason: str
) -> JobStarted:
    """Makes a new index. If this work is open, it gives the ID of the open job."""
    new = await enqueue(session, REBUILD, {"entity": str(entity)}, unique=str(entity))
    await record(session, ctx, "search.rebuild", f"index:{entity}", None, {"job": new}, reason)
    return JobStarted(id=new)
