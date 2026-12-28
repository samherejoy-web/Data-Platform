"""The credit ledger. Each function runs in the transaction of the caller.

The session of an account (the token of a customer) can call `balance`, `hold`, `charge`, `release`
and `set_limit`. `grant`, `give_back` and `take_away` need a staff session or the session of the
worker (`jobs.WORKER`). The database refuses them in the session of an account.

The order of the locks is: the account, the staff member, then the audit log. Do not change the
credits of two accounts in one transaction, because two such transactions can wait for each other.
Call these functions near the end of a transaction, because the account stays locked until its end.
A function that waits more than 5 seconds for the account raises `Busy`.

A lot holds the credits of one grant. A charge uses the lot with the earliest end first. An ended
lot still pays for the holds that are older than its end, and for nothing else. The triggers of the
ledger change the lots and the holds.
"""

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.credits.models import HoldOut, LimitOut, Source
from prooflead.db import AccessContext, Database
from prooflead.errors import ApiError
from prooflead.jobs import WORKER

log = logging.getLogger("prooflead.credits")

# Returned credits stay usable for this time, also if their lot ended.
RETURN_DAYS = 30
# An export does not need this time, so staff can close an older hold.
OLD_HOLD_HOURS = 24
# The user ID of a key of the public API starts with this.
KEY_USER = "key:"

_LOCK = text("SELECT core.wait_for_lock(:name, :key)")
_LOCK_TIMEOUT = "55P03"  # The PostgreSQL code of a lock that needs too much time.
_CLOCK = text("SELECT clock_timestamp()")
_HAS_FREE = text(
    "SELECT EXISTS (SELECT FROM core.credit_ledger"
    " WHERE account_id = :account AND kind = 'grant' AND key = 'free')"
)
_ADD = text(
    "INSERT INTO core.credit_ledger (account_id, kind, source, credits, key, request_hash,"
    " user_id, hold_id, charge_id, lot_id, ends_at, created_at)"
    " VALUES (:account, :kind, :source, :credits, :key, :hash,"
    " :user, :hold, :charge, :lot, :ends_at, :now) RETURNING id"
)
_ENDED = text(
    "SELECT id, remaining, ends_at FROM core.credit_lots"
    " WHERE account_id = :account AND remaining > 0 AND ends_at <= :now ORDER BY ends_at, id"
)
_OPEN_HOLDS = text(
    "SELECT created_at, credits - used AS credits FROM core.credit_holds"
    " WHERE account_id = :account AND released_at IS NULL"
)
_REPLAY = text(
    "SELECT id, request_hash FROM core.credit_ledger"
    " WHERE account_id = :account AND kind = :kind AND key = :key"
)
_TOTAL = text(
    "SELECT balance_after FROM core.credit_ledger WHERE account_id = :account"
    " ORDER BY id DESC LIMIT 1"
)
_HELD = text(
    "SELECT coalesce(sum(credits - used), 0) FROM core.credit_holds"
    " WHERE account_id = :account AND released_at IS NULL"
)
_NEXT_END = text(
    "SELECT min(ends_at) FROM core.credit_lots"
    " WHERE account_id = :account AND remaining > 0 AND ends_at > :now"
)
_LEFT = text(
    "SELECT coalesce(sum(remaining), 0) FROM core.credit_lots"
    " WHERE account_id = :account AND (ends_at IS NULL OR ends_at > :now)"
)
_REPLAY_HOLD = text(
    "SELECT id, request_hash FROM core.credit_holds WHERE account_id = :account AND key = :key"
)
_ADD_HOLD = text(
    "INSERT INTO core.credit_holds (account_id, user_id, credits, key, request_hash, created_at)"
    " VALUES (:account, :user, :credits, :key, :hash, :now) RETURNING id"
)
_FIND_HOLD = text(
    "SELECT account_id, user_id, credits - used AS credits, created_at, released_at"
    " FROM core.credit_holds WHERE id = :id"
)
_CLOSE_HOLD = text(
    "UPDATE core.credit_holds SET released_at = :now WHERE id = :id AND released_at IS NULL"
)
_FIND_CHARGE = text(
    "SELECT account_id, -credits AS credits, ends_at FROM core.credit_ledger"
    " WHERE id = :id AND kind = 'charge'"
)
_RETURNED = text(
    "SELECT coalesce(sum(credits), 0) FROM core.credit_ledger WHERE charge_id = :charge"
)
_LIMIT = text(
    "SELECT credits FROM core.credit_limits WHERE account_id = :account AND user_id = :user"
)
_KEY_LIMIT = text(
    "SELECT daily_credits FROM core.api_keys WHERE account_id = :account AND id::text = :key"
)
_LIMITS = text(
    "SELECT user_id, credits FROM core.credit_limits"
    " WHERE account_id = :account AND credits IS NOT NULL ORDER BY user_id"
)
_SET_LIMIT = text(
    "INSERT INTO core.credit_limits (account_id, user_id, credits, updated_by)"
    " VALUES (:account, :user, :credits, :by)"
    " ON CONFLICT (account_id, user_id) DO UPDATE"
    " SET credits = excluded.credits, updated_by = excluded.updated_by, updated_at = now()"
)
# The charges since a time without their returns, and the open holds.
_USED = text(
    "SELECT (SELECT coalesce(sum(-c.credits - (SELECT coalesce(sum(r.credits), 0)"
    "     FROM core.credit_ledger r WHERE r.charge_id = c.id)), 0)"
    "   FROM core.credit_ledger c WHERE c.account_id = :account AND c.user_id = :user"
    "   AND c.kind = 'charge' AND c.created_at >= :since)"
    " + (SELECT coalesce(sum(credits - used), 0) FROM core.credit_holds"
    "   WHERE account_id = :account AND user_id = :user AND released_at IS NULL)"
)
_OLD_HOLDS = text(
    "SELECT id, account_id, user_id, credits, used, created_at FROM core.credit_holds"
    " WHERE released_at IS NULL"
    " AND created_at <= clock_timestamp() - make_interval(hours => :hours)"
    " AND (CAST(:after AS uuid) IS NULL OR id > :after) ORDER BY id LIMIT :rows"
)
_ACCOUNTS_DUE = text(
    "SELECT DISTINCT account_id FROM core.credit_lots"
    " WHERE remaining > 0 AND ends_at <= :now AND account_id > :after"
    " ORDER BY account_id LIMIT :group"
)


class Balance(NamedTuple):
    total: int
    held: int
    available: int
    next_expiry: datetime | None


class NotEnough(ApiError):
    def __init__(self) -> None:
        super().__init__(402, "not_enough_credits", "There are not enough credits.")


class MemberLimit(ApiError):
    def __init__(self) -> None:
        super().__init__(403, "member_limit", "This is more than your monthly credit limit.")


class KeyLimit(ApiError):
    def __init__(self) -> None:
        super().__init__(403, "key_limit", "This is more than the daily credit limit of the key.")


class Busy(ApiError):
    def __init__(self) -> None:
        super().__init__(
            503, "credits_busy", "A different request uses these credits now. Try again."
        )


def _not_found(thing: str) -> ApiError:
    return ApiError(404, "not_found", f"This {thing} does not exist.")


async def clock(session: AsyncSession) -> datetime:
    """The time of the database. Read it after the lock, so that the times have an order."""
    now: datetime = (await session.execute(_CLOCK)).scalar_one()
    return now


def request_hash(**request: object) -> bytes:
    return hashlib.sha256(json.dumps(request, sort_keys=True, default=str).encode()).digest()


def key_reused() -> ApiError:
    return ApiError(409, "key_reused", "This key belongs to a different request.")


def _check_amount(credits: int) -> None:
    if credits < 1:
        raise ValueError("credits must be 1 or more")


async def _add(
    session: AsyncSession, account: str, kind: str, credits: int, now: datetime, **values: Any
) -> int:
    names = ("source", "key", "hash", "user", "hold", "charge", "lot", "ends_at")
    row = {name: values.get(name) for name in names}
    row |= {"account": account, "kind": kind, "credits": credits, "now": now}
    return int((await session.execute(_ADD, row)).scalar_one())


async def _end_lots(session: AsyncSession, account: str, now: datetime) -> int:
    """Writes the expire rows. It keeps the credits that older holds need."""
    values = {"account": account, "now": now}
    lots = (await session.execute(_ENDED, values)).all()
    if not lots:
        return 0
    holds = (await session.execute(_OPEN_HOLDS, values)).all()
    kept = ended = 0
    for lot in lots:
        need = sum(hold.credits for hold in holds if hold.created_at < lot.ends_at) - kept
        keep = min(lot.remaining, max(need, 0))
        kept += keep
        if gone := lot.remaining - keep:
            await _add(session, account, "expire", -gone, now, lot=lot.id)
            ended += 1
    return ended


async def wait_for_lock(session: AsyncSession, name: str, key: str) -> None:
    """Takes a lock until the transaction ends."""
    try:
        await session.execute(_LOCK, {"name": name, "key": key})
    except DBAPIError as error:
        if getattr(error.orig, "sqlstate", None) != _LOCK_TIMEOUT:
            raise
        raise Busy from None


async def lock_account(session: AsyncSession, account: str) -> datetime:
    """Locks the credits of the account until the transaction ends, and brings them up to date."""
    await wait_for_lock(session, "credits", account)
    now = await clock(session)
    if not await session.scalar(_HAS_FREE, {"account": account}):
        # The database replaces the 0 with the free credits of the rate card.
        await _add(
            session, account, "grant", 0, now,
            source=Source.free, key="free", hash=request_hash(free=True),
        )  # fmt: skip
    await _end_lots(session, account, now)
    return now


async def _replay(
    session: AsyncSession, account: str, kind: str, key: str, digest: bytes
) -> int | None:
    """The ID of the row that an earlier request with this key made."""
    values = {"account": account, "kind": kind, "key": key}
    row = (await session.execute(_REPLAY, values)).one_or_none()
    if row is None:
        return None
    if row.request_hash != digest:
        raise key_reused()
    return int(row.id)


async def _available(session: AsyncSession, account: str) -> int:
    values = {"account": account}
    total = await session.scalar(_TOTAL, values) or 0
    return int(total - (await session.execute(_HELD, values)).scalar_one())


async def grant(
    session: AsyncSession,
    account: str,
    credits: int,
    source: Source,
    key: str,
    ends_at: datetime | None,
) -> int:
    """Adds a lot. It does not work in the session of an account.

    `ends_at` is a part of the request, so calculate it from a fixed time.
    """
    _check_amount(credits)
    now = await lock_account(session, account)
    digest = request_hash(
        credits=credits, source=source, ends_at=ends_at and ends_at.astimezone(UTC)
    )
    if old := await _replay(session, account, "grant", key, digest):
        return old
    if ends_at is not None and ends_at <= now:
        raise ApiError(422, "already_ended", "These credits ended before now.")
    return await _add(
        session, account, "grant", credits, now,
        ends_at=ends_at, source=source, key=key, hash=digest,
    )  # fmt: skip


async def take_away(session: AsyncSession, account: str, credits: int, key: str) -> int:
    """A correction by staff that removes available credits."""
    _check_amount(credits)
    now = await lock_account(session, account)
    digest = request_hash(credits=credits)
    if old := await _replay(session, account, "adjust", key, digest):
        return old
    if credits > await _available(session, account):
        raise NotEnough
    return await _add(
        session, account, "adjust", -credits, now, source=Source.staff, key=key, hash=digest
    )


async def member_use(
    session: AsyncSession, account: str, user: str, now: datetime
) -> tuple[int | None, int]:
    """The monthly limit of the user, and the credits used and held of it.

    A key of the public API has a limit for each day. Without one, it cannot spend credits.
    """
    values = {"account": account, "user": user}
    since = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    if user.startswith(KEY_USER):
        key = {"account": account, "key": user.removeprefix(KEY_USER)}
        limit = await session.scalar(_KEY_LIMIT, key) or 0
    else:
        limit = await session.scalar(_LIMIT, values)
        since = since.replace(day=1)
    used = (await session.execute(_USED, values | {"since": since})).scalar_one()
    return limit, int(used)


async def _check_free_use(
    session: AsyncSession, account: str, credits: int, user: str, now: datetime
) -> None:
    limit, used = await member_use(session, account, user, now)
    if limit is not None and used + credits > limit:
        raise KeyLimit if user.startswith(KEY_USER) else MemberLimit
    if credits > await _available(session, account):
        raise NotEnough


async def hold(session: AsyncSession, account: str, credits: int, key: str, user: str) -> uuid.UUID:
    """Keeps credits for later charges of this user. Always release the hold at the end."""
    _check_amount(credits)
    now = await lock_account(session, account)
    digest = request_hash(credits=credits, user=user)
    values: dict[str, Any] = {"account": account, "key": key}
    if row := (await session.execute(_REPLAY_HOLD, values)).one_or_none():
        if row.request_hash != digest:
            raise key_reused()
        return uuid.UUID(str(row.id))
    await _check_free_use(session, account, credits, user, now)
    values |= {"user": user, "credits": credits, "hash": digest, "now": now}
    return uuid.UUID(str((await session.execute(_ADD_HOLD, values)).scalar_one()))


async def release(session: AsyncSession, hold: uuid.UUID) -> None:
    """Closes the hold. The credits that no charge used are available again."""
    row = (await session.execute(_FIND_HOLD, {"id": hold})).one_or_none()
    if row is None:
        raise _not_found("hold")
    now = await lock_account(session, row.account_id)
    await session.execute(_CLOSE_HOLD, {"id": hold, "now": now})
    await _end_lots(session, row.account_id, now)


async def charge(
    session: AsyncSession,
    account: str,
    credits: int,
    key: str,
    user: str,
    hold: uuid.UUID | None = None,
) -> int:
    """Takes credits, from the hold if there is one. Do not call it for a price of 0."""
    _check_amount(credits)
    now = await lock_account(session, account)
    digest = request_hash(credits=credits, user=user, hold=hold)
    if old := await _replay(session, account, "charge", key, digest):
        return old
    if hold is None:
        await _check_free_use(session, account, credits, user, now)
    else:
        row = (await session.execute(_FIND_HOLD, {"id": hold})).one_or_none()
        if row is None or (row.account_id, row.user_id) != (account, user):
            raise _not_found("hold")
        if row.released_at is not None:
            raise ApiError(409, "hold_closed", "This hold is closed.")
        if credits > row.credits:
            raise NotEnough
    return await _add(
        session, account, "charge", -credits, now,
        key=key, hash=digest, user=user, hold=hold,
    )  # fmt: skip


async def give_back(session: AsyncSession, charge_id: int, credits: int, key: str) -> int:
    """Returns credits of a charge as a new lot. All returns together are not above the charge.

    The lot has the first end of the lots that the charge used, but it stays for RETURN_DAYS.
    """
    _check_amount(credits)
    row = (await session.execute(_FIND_CHARGE, {"id": charge_id})).one_or_none()
    if row is None:
        raise _not_found("charge")
    now = await lock_account(session, row.account_id)
    digest = request_hash(charge=charge_id, credits=credits)
    if old := await _replay(session, row.account_id, "give_back", key, digest):
        return old
    returned = (await session.execute(_RETURNED, {"charge": charge_id})).scalar_one()
    if returned + credits > row.credits:
        raise ApiError(409, "return_too_large", "The return is more than the charge.")
    ends_at = row.ends_at and max(row.ends_at, now + timedelta(days=RETURN_DAYS))
    return await _add(
        session, row.account_id, "give_back", credits, now,
        ends_at=ends_at, key=key, hash=digest, charge=charge_id,
    )  # fmt: skip


async def balance(session: AsyncSession, account: str) -> Balance:
    """The credits now. It can add the free credits and the expire rows, so it takes the lock."""
    now = await lock_account(session, account)
    values = {"account": account, "now": now}
    total = int(await session.scalar(_TOTAL, values) or 0)
    held = int((await session.execute(_HELD, values)).scalar_one())
    return Balance(total, held, total - held, await session.scalar(_NEXT_END, values))


async def balance_without_writes(session: AsyncSession, account: str) -> Balance:
    """The same numbers, but a new account does not have its free credits yet."""
    values = {"account": account, "now": await clock(session)}
    total = int((await session.execute(_LEFT, values)).scalar_one())
    held = int((await session.execute(_HELD, values)).scalar_one())
    return Balance(total, held, total - held, await session.scalar(_NEXT_END, values))


async def list_old_holds(
    session: AsyncSession, after: uuid.UUID | None, rows: int
) -> list[HoldOut]:
    """The open holds of more than OLD_HOLD_HOURS, by their ID."""
    values = {"after": after, "rows": rows, "hours": OLD_HOLD_HOURS}
    return [HoldOut.model_validate(row) for row in await session.execute(_OLD_HOLDS, values)]


async def release_old_hold(
    session: AsyncSession, ctx: AccessContext, hold: uuid.UUID, reason: str
) -> None:
    """Staff close a hold that its export left open."""
    row = (await session.execute(_FIND_HOLD, {"id": hold})).one_or_none()
    if row is None:
        raise _not_found("hold")
    now = await lock_account(session, row.account_id)
    row = (await session.execute(_FIND_HOLD, {"id": hold})).one()
    if row.released_at is not None:
        raise ApiError(409, "hold_closed", "This hold is closed.")
    if row.created_at > now - timedelta(hours=OLD_HOLD_HOURS):
        raise ApiError(409, "hold_in_use", f"This hold is less than {OLD_HOLD_HOURS} hours old.")
    await release(session, hold)
    await record(
        session, ctx, "credits.release_hold", f"account:{row.account_id}",
        {"hold": str(hold), "credits": row.credits}, None, reason,
    )  # fmt: skip


async def list_limits(session: AsyncSession, account: str) -> list[LimitOut]:
    """The users that have a monthly limit."""
    rows = await session.execute(_LIMITS, {"account": account})
    return [LimitOut.model_validate(row) for row in rows]


async def set_limit(
    session: AsyncSession, ctx: AccessContext, user: str, credits: int | None
) -> LimitOut:
    """Sets the monthly limit of a user in the account of `ctx`. None removes it."""
    values = {"account": ctx.account_id, "user": user, "credits": credits, "by": ctx.user_id}
    await session.execute(_SET_LIMIT, values)
    return LimitOut(user_id=user, credits=credits)


async def end_due_lots(database: Database, group: int) -> int:
    """Ends the lots of all accounts. Each account has its own transaction."""
    after, ended = "", 0
    while True:
        async with database.session(WORKER) as session:
            values = {"now": await clock(session), "after": after, "group": group}
            accounts = (await session.scalars(_ACCOUNTS_DUE, values)).all()
        for account in accounts:
            try:
                async with database.session(WORKER) as session:
                    await wait_for_lock(session, "credits", account)
                    ended += await _end_lots(session, account, await clock(session))
            except Exception as error:
                # One bad account must not stop the others.
                log.error("lots not ended", extra={"error": type(error).__name__})
        if len(accounts) < group:
            return ended
        after = accounts[-1]
