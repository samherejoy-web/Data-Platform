"""The view as a customer: staff look at the screens of one account for 30 minutes.

`auth.VIEW_READS` has the requests that work in a view. The database has the time limit.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.db import AccessContext

_LOCK = text("SELECT pg_advisory_xact_lock(hashtext('view_sessions'), hashtext(:user))")
_END = text(
    "UPDATE core.view_sessions SET ended_at = now() WHERE user_id = :user AND ended_at IS NULL"
    " AND (CAST(:account AS text) IS NULL OR account_id = :account) RETURNING id, account_id"
)
_START = text(
    "INSERT INTO core.view_sessions (user_id, account_id) VALUES (:user, :account)"
    " RETURNING id, account_id, ends_at"
)
_READ = text(
    "SELECT id, account_id, ends_at FROM core.view_sessions"
    " WHERE user_id = :user AND account_id = :account AND ended_at IS NULL AND ends_at > now()"
)


class ViewOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    account_id: str
    ends_at: datetime


async def start(session: AsyncSession, ctx: AccessContext, account: str, reason: str) -> ViewOut:
    """Starts a view, and ends the other view of this person."""
    values = {"user": ctx.user_id, "account": account}
    await session.execute(_LOCK, values)
    await _end(session, ctx, None)
    found = ViewOut.model_validate((await session.execute(_START, values)).one())
    after = {"view": str(found.id), "ends_at": found.ends_at.isoformat()}
    await record(session, ctx, "view.start", f"account:{account}", None, after, reason)
    return found


async def read(session: AsyncSession, ctx: AccessContext, account: str) -> ViewOut | None:
    row = (await session.execute(_READ, {"user": ctx.user_id, "account": account})).one_or_none()
    return None if row is None else ViewOut.model_validate(row)


async def end(session: AsyncSession, ctx: AccessContext, account: str) -> None:
    await _end(session, ctx, account)


async def _end(session: AsyncSession, ctx: AccessContext, account: str | None) -> None:
    """Ends the view of this account, or each view of this person."""
    for view in await session.execute(_END, {"user": ctx.user_id, "account": account}):
        before = {"view": str(view.id)}
        await record(session, ctx, "view.end", f"account:{view.account_id}", before, None)
