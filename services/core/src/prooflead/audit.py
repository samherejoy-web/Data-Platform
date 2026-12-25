"""The audit log. Each row holds the hash of the row before it, so a change shows."""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.db import AccessContext

_FIRST_HASH = bytes(32)
_LOWEST_ID = -(2**63)
# Any fixed number. All writers of the log take the same lock.
_LOCK = text("SELECT pg_advisory_xact_lock(7266001)")
# Only a staff session can read the rows. This database function gives each session
# the two values that a new row needs.
_LAST = text("SELECT id, hash FROM core.audit_last()")
# The database supplies the time. jsonb can change the form of a value, for example of
# a large number, so we hash the values that the database returns.
_PREPARE = text(
    "SELECT clock_timestamp() AS at,"
    " CAST(:before AS jsonb) AS before, CAST(:after AS jsonb) AS after"
)
_INSERT = text(
    "INSERT INTO core.audit_log"
    " (id, at, actor_id, staff_role, action, target, before, after, reason, prev_hash, hash)"
    " VALUES (:id, :at, :actor_id, :staff_role, :action, :target,"
    " CAST(:before AS jsonb), CAST(:after AS jsonb), :reason, :prev_hash, :hash)"
)
_FROM = text(
    "SELECT id, at, actor_id, staff_role, action, target, before, after, reason,"
    " prev_hash, hash FROM core.audit_log WHERE id >= :start ORDER BY id LIMIT :limit"
)


@dataclass(frozen=True)
class ChainResult:
    ok: bool
    first_bad_id: int | None
    checked: int  # The number of rows that the check read.
    next_after: int | None = None  # The start of the next part. None if the check ended.


def _to_json(value: dict[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(value, allow_nan=False)


def _hash(previous: bytes, row: dict[str, Any]) -> bytes:
    at: datetime = row["at"]
    canonical = json.dumps(
        row | {"at": at.astimezone(UTC).isoformat()},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(previous + canonical.encode()).digest()


async def record(
    session: AsyncSession,
    ctx: AccessContext,
    action: str,
    target: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    reason: str | None = None,
) -> int:
    """Adds one row in the transaction of the caller, and returns its ID.

    The lock stays until that transaction ends. Call this near the end of it.
    """
    await session.execute(_LOCK)
    last = (await session.execute(_LAST)).one_or_none()
    stored = (
        await session.execute(_PREPARE, {"before": _to_json(before), "after": _to_json(after)})
    ).one()
    row: dict[str, Any] = {
        "id": last.id + 1 if last else 1,
        "at": stored.at,
        "actor_id": ctx.user_id,
        "staff_role": str(ctx.staff) if ctx.staff else None,
        "action": action,
        "target": target,
        "before": stored.before,
        "after": stored.after,
        "reason": reason,
    }
    previous = last.hash if last else _FIRST_HASH
    await session.execute(
        _INSERT,
        row
        | {
            "before": _to_json(stored.before),
            "after": _to_json(stored.after),
            "prev_hash": previous,
            "hash": _hash(previous, row),
        },
    )
    return int(row["id"])


async def verify_chain(
    session: AsyncSession, after: int = 0, limit: int | None = None
) -> ChainResult:
    """Checks the rows after the row `after`, and not more than `limit` rows.

    A check in parts starts at 0 and continues with `next_after`. The result of one part says
    nothing about the rows before it, so only the full series counts. It cannot find rows that are
    missing from the end. If somebody writes the log again between two parts, only a new check
    from 0 finds it.

    The session needs staff rights. It takes no lock that stops a writer. It raises
    PermissionError if the session cannot see all rows up to its end, and LookupError if `after`
    is above the last row.
    """
    # Read this before the stream starts, so that a row that arrives later is no error.
    last = (await session.execute(_LAST)).one_or_none()
    last_id = last.id if last else 0
    if after > last_id:
        raise LookupError("the log has no such row")
    previous, checked, reached = _FIRST_HASH, 0, after
    # The row `after` was good in the part before this one. It is read again, because it can
    # change between two parts.
    first = after > 0
    # The first part also reads rows with an ID below 1. Such a row is always false.
    start = after if first else _LOWEST_ID
    parameters = {"start": start, "limit": None if limit is None else limit + first}
    # A stream reads the rows in small groups, so the memory does not grow with the log.
    result = await session.stream(_FROM, parameters)
    async for stored in result.mappings():
        row = dict(stored)
        prev_hash, row_hash = row.pop("prev_hash"), row.pop("hash")
        if first:
            if row["id"] != after or row_hash != _hash(prev_hash, row):
                await result.close()
                return ChainResult(ok=False, first_bad_id=after, checked=checked)
            first, previous = False, row_hash
            continue
        checked += 1
        if row["id"] < 1 or prev_hash != previous or row_hash != _hash(previous, row):
            await result.close()
            return ChainResult(ok=False, first_bad_id=row["id"], checked=checked)
        previous, reached = row_hash, row["id"]
    if reached < last_id and checked == limit:
        return ChainResult(ok=True, first_bad_id=None, checked=checked, next_after=reached)
    # Row security can hide rows. A check that did not see them must not pass.
    if first or reached < last_id:
        raise PermissionError("the check of the audit chain cannot see all rows")
    return ChainResult(ok=True, first_bad_id=None, checked=checked)
