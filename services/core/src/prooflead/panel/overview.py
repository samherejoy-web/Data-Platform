"""The numbers of the last 30 days, and the state of the system. Each role sees only its parts."""

import time
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.db import AccessContext, StaffRole
from prooflead.search.routes import RECENT

MONEY = {StaffRole.superadmin, StaffRole.finance}
CUSTOMERS = {StaffRole.superadmin, StaffRole.finance, StaffRole.support}
SYSTEM = {StaffRole.superadmin, StaffRole.operations}
SEARCH_SECONDS = 3600

_REVENUE = text(
    "SELECT currency, sum(amount - reversed) AS amount, count(*) AS payments FROM core.payments"
    " WHERE paid_at > now() - interval '30 days' GROUP BY currency ORDER BY currency"
)
_USE = text(
    "SELECT count(DISTINCT account_id) AS active, coalesce(-sum(credits), 0) AS credits_used"
    " FROM core.credit_ledger WHERE kind = 'charge' AND created_at > now() - interval '30 days'"
)
_SUSPENDED = text("SELECT count(*) FROM core.account_settings WHERE status = 'suspended'")
_EXPORTS = text(
    "SELECT count(*) FILTER (WHERE status <> 'done') AS open,"
    " count(*) FILTER (WHERE status = 'done' AND outcome = 'complete') AS complete,"
    " count(*) FILTER (WHERE status = 'done' AND outcome = 'stopped') AS stopped"
    " FROM core.exports WHERE created_at > now() - interval '30 days'"
)
_JOBS = text(
    "SELECT (SELECT count(*) FROM core.jobs WHERE status IN ('queued', 'running')) AS waiting,"
    " (SELECT count(*) FROM core.jobs WHERE status = 'failed' AND restarted_as IS NULL"
    "   AND finished_at > now() - interval '30 days') AS failed,"
    " (SELECT extract(epoch FROM now() - min(run_at)) FROM core.jobs"
    "   WHERE status = 'queued' AND run_at <= now()) AS oldest"
)
# The queue can be very long after a large import, so the count stops.
_QUEUE = text("SELECT count(*) FROM (SELECT FROM core.index_queue LIMIT 100001) q")
_CHECKS = text(
    "SELECT CASE WHEN day = (now() AT TIME ZONE 'UTC')::date THEN used ELSE 0 END AS used,"
    " CASE WHEN open_until > now() THEN open_until END AS stopped_until FROM core.check_service"
)


class Revenue(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    currency: str
    # The smallest unit: paisa and cents. Without the money that went back.
    amount: int
    payments: int


class Money(BaseModel):
    revenue: list[Revenue]


class Customers(BaseModel):
    # The accounts that used credits.
    active: int
    credits_used: int
    suspended: int
    exports_open: int
    exports_complete: int
    exports_stopped: int


class Searches(BaseModel):
    """The searches of the last hour, in this process of the service."""

    count: int
    failed: int
    # 95 of 100 searches need less time than this. Null: no search worked.
    p95_ms: int | None


class System(BaseModel):
    jobs_waiting: int
    jobs_failed: int
    oldest_job_seconds: int
    # The records that wait for the search index. 100,001 means more than 100,000.
    index_queue: int
    email_checks_today: int
    # The email check stopped after some faults, and starts again at this time.
    email_checks_stopped_until: datetime | None
    searches: Searches


class Overview(BaseModel):
    # Null: this role does not see the part.
    money: Money | None = None
    customers: Customers | None = None
    system: System | None = None


def searches() -> Searches:
    start = time.time() - SEARCH_SECONDS
    found = [one for one in RECENT if one[0] > start]
    good = sorted(milliseconds for _, milliseconds, worked in found if worked)
    return Searches(
        count=len(found),
        failed=len(found) - len(good),
        p95_ms=good[max(0, -(-len(good) * 95 // 100) - 1)] if good else None,
    )


async def _customers(session: AsyncSession) -> Customers:
    use = (await session.execute(_USE)).one()
    exports = (await session.execute(_EXPORTS)).one()
    return Customers(
        active=use.active,
        credits_used=use.credits_used,
        suspended=await session.scalar(_SUSPENDED) or 0,
        exports_open=exports.open,
        exports_complete=exports.complete,
        exports_stopped=exports.stopped,
    )


async def _system(session: AsyncSession) -> System:
    jobs = (await session.execute(_JOBS)).one()
    checks = (await session.execute(_CHECKS)).one()
    return System(
        jobs_waiting=jobs.waiting,
        jobs_failed=jobs.failed,
        oldest_job_seconds=int(jobs.oldest or 0),
        index_queue=await session.scalar(_QUEUE) or 0,
        email_checks_today=checks.used,
        email_checks_stopped_until=checks.stopped_until,
        searches=searches(),
    )


async def read(session: AsyncSession, ctx: AccessContext) -> Overview:
    found = Overview()
    if ctx.staff in MONEY:
        rows = await session.execute(_REVENUE)
        found.money = Money(revenue=[Revenue.model_validate(row) for row in rows])
    if ctx.staff in CUSTOMERS:
        found.customers = await _customers(session)
    if ctx.staff in SYSTEM:
        found.system = await _system(session)
    return found
