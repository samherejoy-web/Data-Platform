"""Credit changes of staff. A large change needs a second person.

A change above LARGE waits. A superadmin who did not request it can approve it. The delay of 24
hours replaces the second person only if the web app says that there is one superadmin. It says so
with the claim `sole` in the signed token. Without the claim, no time is enough.
"""

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.credits import service
from prooflead.credits.models import ChangeIn, ChangeOut, Source
from prooflead.db import AccessContext, Database, StaffRole
from prooflead.errors import ApiError
from prooflead.jobs import WORKER

# The database has the same number in the check `second_person`.
LARGE = 10_000

_COLUMNS = (
    "id, account_id, credits, ends_at, reason, status, requested_by, created_at, apply_after,"
    " decided_by, decided_at"
)
_FIND_KEY = text(
    "SELECT id, request_hash FROM core.credit_changes WHERE account_id = :account AND key = :key"
)
_ADD = text(
    "INSERT INTO core.credit_changes"
    " (account_id, credits, ends_at, reason, key, request_hash, requested_by, apply_after)"
    " VALUES (:account, :credits, :ends_at, :reason, :key, :hash, :by,"
    " CASE WHEN :delay THEN now() + interval '24 hours' END) RETURNING id"
)
_READ = text(f"SELECT {_COLUMNS} FROM core.credit_changes WHERE id = :id")  # noqa: S608 - constant
_LIST = text(
    f"SELECT {_COLUMNS} FROM core.credit_changes"  # noqa: S608 - constant
    " ORDER BY (status = 'waiting') DESC, created_at DESC, id LIMIT 200"
)
_DECIDE = text(
    "UPDATE core.credit_changes SET status = :status, decided_by = :by,"
    " decided_at = clock_timestamp(), ledger_id = :ledger WHERE id = :id"
)
_DUE = text(
    "SELECT id FROM core.credit_changes WHERE status = 'waiting' AND apply_after <= now()"
    " ORDER BY apply_after, id"
)


async def _read(session: AsyncSession, change_id: uuid.UUID) -> ChangeOut:
    row = (await session.execute(_READ, {"id": change_id})).one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "This change does not exist.")
    return ChangeOut.model_validate(row)


async def _locked(session: AsyncSession, change_id: uuid.UUID) -> ChangeOut:
    """The change after the lock of its account. Each change of its status takes this lock."""
    await service.lock_account(session, (await _read(session, change_id)).account_id)
    change = await _read(session, change_id)
    if change.status != "waiting":
        raise ApiError(409, "already_decided", "Somebody decided about this change before.")
    return change


async def _decide(
    session: AsyncSession,
    ctx: AccessContext,
    change: ChangeOut,
    status: str,
    ledger: int | None = None,
    *,
    is_new: bool = False,
) -> ChangeOut:
    await session.execute(
        _DECIDE, {"id": change.id, "status": status, "by": ctx.user_id, "ledger": ledger}
    )
    after = await _read(session, change.id)
    action = {"applied": "apply", "cancelled": "cancel", "failed": "fail"}[status]
    await _audit(session, ctx, action, None if is_new else change, after)
    return after


async def _audit(
    session: AsyncSession,
    ctx: AccessContext,
    action: str,
    before: ChangeOut | None,
    after: ChangeOut,
) -> None:
    await record(
        session,
        ctx,
        f"credits.{action}",
        f"account:{after.account_id}",
        before.audit() if before else None,
        after.audit(),
        after.reason,
    )


async def _apply(session: AsyncSession, change: ChangeOut) -> int:
    key = f"staff:{change.id}"
    if change.credits < 0:
        return await service.take_away(session, change.account_id, -change.credits, key)
    return await service.grant(
        session, change.account_id, change.credits, Source.staff, key, change.ends_at
    )


async def request_change(
    session: AsyncSession, ctx: AccessContext, account: str, body: ChangeIn
) -> ChangeOut:
    """Applies a small change at once. A large one waits."""
    now = await service.lock_account(session, account)
    digest = service.request_hash(**body.model_dump(mode="json"), by=ctx.user_id)
    values: dict[str, Any] = {"account": account, "key": body.key}
    if old := (await session.execute(_FIND_KEY, values)).one_or_none():
        if old.request_hash != digest:
            raise service.key_reused()
        return await _read(session, old.id)
    if body.ends_at is not None and (body.credits < 0 or body.ends_at <= now):
        message = "Give a time after now, and only for new credits."
        raise ApiError(422, "invalid_request", "The request is not valid.", {"ends_at": message})
    large = abs(body.credits) > LARGE
    values |= {
        "credits": body.credits,
        "ends_at": body.ends_at,
        "reason": body.reason,
        "hash": digest,
        "by": ctx.user_id,
        "delay": large and ctx.sole and ctx.staff == StaffRole.superadmin,
    }
    change = await _read(session, (await session.execute(_ADD, values)).scalar_one())
    if large:
        await _audit(session, ctx, "request", None, change)
        return change
    return await _decide(
        session, ctx, change, "applied", await _apply(session, change), is_new=True
    )


async def approve_change(
    session: AsyncSession, ctx: AccessContext, change_id: uuid.UUID
) -> ChangeOut:
    change = await _locked(session, change_id)
    if change.requested_by == ctx.user_id:
        raise ApiError(403, "second_person", "A different person must approve this change.")
    return await _decide(session, ctx, change, "applied", await _apply(session, change))


async def cancel_change(
    session: AsyncSession, ctx: AccessContext, change_id: uuid.UUID
) -> ChangeOut:
    return await _decide(session, ctx, await _locked(session, change_id), "cancelled")


async def list_changes(session: AsyncSession) -> list[ChangeOut]:
    """The waiting changes, and then the newest ones."""
    return [ChangeOut.model_validate(row) for row in await session.execute(_LIST)]


async def apply_due(database: Database) -> int:
    """Applies the changes whose delay ended. Each one has its own transaction."""
    async with database.session(WORKER) as session:
        found = (await session.scalars(_DUE)).all()
    applied = 0
    for change_id in found:
        try:
            async with database.session(WORKER) as session:
                try:
                    change = await _locked(session, change_id)
                except ApiError:
                    continue  # A different worker or a person decided first.
                try:
                    ledger = await _apply(session, change)
                except ApiError:
                    # The credits are not there, or their end is in the past. Staff must see it.
                    await _decide(session, WORKER, change, "failed")
                    continue
                await _decide(session, WORKER, change, "applied", ledger)
                applied += 1
        except Exception as error:
            service.log.error("change not applied", extra={"error": type(error).__name__})
    return applied


async def run_due(database: Database, group: int = 500) -> int:
    """The regular work: end the lots, and apply the changes after their delay."""
    return await service.end_due_lots(database, group) + await apply_due(database)
