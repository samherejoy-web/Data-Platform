"""The suppression lists: add, find, reverse, and the removal from the search index.

An entry works from its commit, because `check.allowed` reads the lists each time. The worker then
finds the records of the entry, and the index removes them. Nobody can delete an entry. A reversal
is a new row, and a superadmin who did not request it must approve it. The delay of 24 hours
replaces this person only if the token says that there is one superadmin.
"""

import logging
import uuid
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.companies.tree import LOCK
from prooflead.control.entries import queue_records
from prooflead.control.keys import Hashed
from prooflead.control.models import AccountEntryOut, Added, EntryOut, ReversalOut, Source
from prooflead.db import AccessContext, Database, StaffRole
from prooflead.errors import ApiError
from prooflead.fields.models import Entity
from prooflead.imports.load import roots_of
from prooflead.jobs import WORKER

log = logging.getLogger("prooflead.suppression")

# A larger request waits for the worker, which finds the records in groups of this size.
GROUP = 1000

_ADD = text(
    "INSERT INTO core.suppressions (kind, digest, source, reason, created_by)"
    " SELECT kind, digest, :source, :reason, :by"
    " FROM unnest(CAST(:kinds AS text[]), CAST(:digests AS bytea[])) AS n (kind, digest)"
    " ON CONFLICT DO NOTHING RETURNING id, digest"
)
_ADD_OTHERS = text(
    "INSERT INTO core.suppressions (kind, digest, source, reason, created_by, main_id)"
    " SELECT 'phone', digest, :source, :reason, :by, main_id"
    " FROM unnest(CAST(:digests AS bytea[]), CAST(:mains AS bigint[])) AS n (digest, main_id)"
    " ON CONFLICT DO NOTHING"
)
_ADD_OWN = text(
    "INSERT INTO core.account_suppressions (account_id, kind, digest, created_by)"
    " SELECT :account, kind, digest, :by"
    " FROM unnest(CAST(:kinds AS text[]), CAST(:digests AS bytea[])) AS n (kind, digest)"
    " ON CONFLICT DO NOTHING RETURNING id, digest"
)
_ADD_OWN_OTHERS = text(
    "INSERT INTO core.account_suppressions (account_id, kind, digest, created_by, main_id)"
    " SELECT :account, 'phone', digest, :by, main_id"
    " FROM unnest(CAST(:digests AS bytea[]), CAST(:mains AS bigint[])) AS n (digest, main_id)"
    " ON CONFLICT DO NOTHING"
)
# One index search for each hash. The import writes this table with the sources of the records.
_RECORDS = text(
    "SELECT s.entity, s.record_id FROM unnest(CAST(:digests AS bytea[])) AS d (digest)"
    " JOIN core.record_hashes AS s USING (digest)"
)
_ENTRIES = (
    "SELECT id, kind, source, reason, created_by, created_at, reversal_id IS NOT NULL AS reversed"
    " FROM core.suppressions WHERE main_id IS NULL"
)
_LIST = text(
    f"{_ENTRIES} AND id < coalesce(CAST(:before AS bigint), 9223372036854775807)"
    " ORDER BY id DESC LIMIT :rows"
)
_FIND = text(f"{_ENTRIES} AND digest = :digest ORDER BY id DESC LIMIT 100")
_OWN = (
    "SELECT id, kind, created_by, created_at FROM core.account_suppressions"
    " WHERE account_id = :account AND main_id IS NULL AND removed_at IS NULL"
)
_LIST_OWN = text(
    f"{_OWN} AND id < coalesce(CAST(:before AS bigint), 9223372036854775807)"
    " ORDER BY id DESC LIMIT :rows"
)
_FIND_OWN = text(f"{_OWN} AND digest = :digest")
_REMOVE_OWN = text(
    "UPDATE core.account_suppressions SET removed_at = now(), removed_by = :by, matched_at = NULL"
    " WHERE account_id = :account AND removed_at IS NULL AND (id = :id AND main_id IS NULL"
    " OR main_id = :id) RETURNING id"
)
_COLUMNS = (
    "id, entry_id, reason, status, requested_by, created_at, apply_after, decided_by, decided_at"
)
_ENTRY = text("SELECT reversal_id FROM core.suppressions WHERE id = :id AND main_id IS NULL")
_REQUEST = text(
    "INSERT INTO core.suppression_reversals (entry_id, reason, requested_by, apply_after)"  # noqa: S608 - constant
    " VALUES (:entry, :reason, :by, CASE WHEN :delay THEN now() + interval '24 hours' END)"
    f" RETURNING {_COLUMNS}"
)
_LOCKED = text(f"SELECT {_COLUMNS} FROM core.suppression_reversals WHERE id = :id FOR UPDATE")  # noqa: S608 - constant
_DECIDE = text(
    "UPDATE core.suppression_reversals SET status = :status, decided_by = :by,"  # noqa: S608 - constant
    f" decided_at = clock_timestamp() WHERE id = :id RETURNING {_COLUMNS}"
)
_END_ENTRY = text(
    "UPDATE core.suppressions SET reversal_id = :reversal, matched_at = NULL"
    " WHERE id = :entry OR main_id = :entry"
)
_REVERSALS = text(
    f"SELECT {_COLUMNS} FROM core.suppression_reversals"  # noqa: S608 - constant
    " WHERE id < coalesce(CAST(:before AS bigint), 9223372036854775807)"
    " AND (NOT :waiting OR status = 'waiting') ORDER BY id DESC LIMIT :rows"
)
_DELAYED = text(
    f"SELECT {_COLUMNS} FROM core.suppression_reversals"  # noqa: S608 - constant
    " WHERE status = 'waiting' AND apply_after IS NOT NULL"
    " AND (NOT :sole OR requested_by <> :by) ORDER BY id FOR UPDATE"
)
_STOP_DELAY = text(
    f"UPDATE core.suppression_reversals SET apply_after = NULL WHERE id = :id"  # noqa: S608 - constant
    f" RETURNING {_COLUMNS}"
)
_DUE = text(
    "SELECT id FROM core.suppression_reversals WHERE status = 'waiting' AND apply_after <= now()"
    " ORDER BY id"
)
_IS_DUE = text(
    "SELECT coalesce(apply_after <= clock_timestamp(), false)"
    " FROM core.suppression_reversals WHERE id = :id"
)


async def _add(
    session: AsyncSession, first: Any, second: Any, keys: Sequence[Hashed], values: dict[str, Any]
) -> list[int]:
    """The IDs of the new entries. An entry that is there stays the same."""
    wanted = {key.digest: key for key in keys}
    lists = {"kinds": [str(key.kind) for key in wanted.values()], "digests": list(wanted)}
    rows = (await session.execute(first, values | lists)).all()
    others = [(other, row.id) for row in rows for other in wanted[row.digest].others]
    if others:
        digests, mains = zip(*others, strict=True)
        await session.execute(second, values | {"digests": list(digests), "mains": list(mains)})
    return [row.id for row in rows]


async def suppress(
    session: AsyncSession, ctx: AccessContext, keys: Sequence[Hashed], source: Source, reason: str
) -> int:
    """Adds the keys to the global list. The result is the number of new entries.

    The session needs staff rights. `keys` come from `keys.hash_keys`, so no contact value gets
    here. A second request with the same value and source changes nothing.
    """
    values = {"source": str(source), "reason": reason, "by": ctx.user_id}
    new = await _add(session, _ADD, _ADD_OTHERS, keys, values)
    if not new:
        return 0
    if len(new) <= GROUP:
        digests = {digest for key in keys for digest in (key.digest, *key.others)}
        await _queue(session, list(digests))
    after = {"source": str(source), "added": len(new), "first_id": min(new), "last_id": max(new)}
    await record(session, ctx, "suppression.add", "suppression", None, after, reason)
    log.info("suppressed", extra={"entries": len(new), "source": str(source)})
    return len(new)


async def _queue(session: AsyncSession, digests: Sequence[bytes]) -> int:
    """The index reads the records of these hashes again. The result is their number."""
    found: dict[Entity, set[uuid.UUID]] = defaultdict(set)
    for row in await session.execute(_RECORDS, {"digests": digests}):
        found[Entity(row.entity)].add(row.record_id)
    for entity, records in found.items():
        await queue_records(session, entity, (await roots_of(session, records)).values())
    return sum(map(len, found.values()))


async def match_new(database: Database, limit: int = GROUP) -> int:
    """Finds the records of the entries that began or ended. The result is the number of entries.

    This is after the commit of the entry. So it also finds a record that an import wrote at the
    same time.
    """
    total = 0
    for table in ("suppressions", "account_suppressions"):
        async with database.session(WORKER) as session:
            # An import that did not see the entry must end first. The next import sees it.
            await session.execute(LOCK)
            rows = (
                await session.execute(
                    text(
                        f"SELECT id, digest FROM core.{table} WHERE matched_at IS NULL"  # noqa: S608 - a fixed name
                        " ORDER BY id LIMIT :limit FOR UPDATE SKIP LOCKED"
                    ),
                    {"limit": limit},
                )
            ).all()
            if not rows:
                continue
            records = await _queue(session, list({row.digest for row in rows}))
            await session.execute(
                text(
                    f"UPDATE core.{table} SET matched_at = now()"  # noqa: S608 - a fixed name
                    " WHERE id = ANY(CAST(:ids AS bigint[]))"
                ),
                {"ids": [row.id for row in rows]},
            )
            total += len(rows)
            log.info("entries matched", extra={"entries": len(rows), "records": records})
    return total


async def list_entries(session: AsyncSession, before: int | None, rows: int) -> list[EntryOut]:
    """The newest entries first."""
    found = await session.execute(_LIST, {"before": before, "rows": rows})
    return [EntryOut.model_validate(row) for row in found]


async def find_value(session: AsyncSession, key: Hashed) -> list[EntryOut]:
    found = await session.execute(_FIND, {"digest": key.digest})
    return [EntryOut.model_validate(row) for row in found]


# The list of an account


async def suppress_own(
    session: AsyncSession, ctx: AccessContext, account: str, keys: Sequence[Hashed]
) -> Added:
    """Adds the keys to the list of the account. The worker then corrects its totals."""
    values = {"account": account, "by": ctx.user_id}
    new = await _add(session, _ADD_OWN, _ADD_OWN_OTHERS, keys, values)
    return Added(added=len(new), already=len(keys) - len(new))


async def list_own(
    session: AsyncSession, account: str, before: int | None, rows: int
) -> list[AccountEntryOut]:
    values = {"account": account, "before": before, "rows": rows}
    return [AccountEntryOut.model_validate(row) for row in await session.execute(_LIST_OWN, values)]


async def find_own(session: AsyncSession, account: str, key: Hashed) -> list[AccountEntryOut]:
    found = await session.execute(_FIND_OWN, {"account": account, "digest": key.digest})
    return [AccountEntryOut.model_validate(row) for row in found]


async def remove_own(session: AsyncSession, ctx: AccessContext, account: str, entry: int) -> None:
    """Ends an entry of the account. The row stays. The global list does not change."""
    values = {"account": account, "id": entry, "by": ctx.user_id}
    if not (await session.scalars(_REMOVE_OWN, values)).all():
        raise ApiError(404, "not_found", "This entry does not exist.")


# Reversals of global entries


def _audit(reversal: ReversalOut) -> dict[str, Any]:
    return reversal.model_dump(mode="json", include={"id", "entry_id", "status", "apply_after"})


async def _record(
    session: AsyncSession,
    ctx: AccessContext,
    action: str,
    before: ReversalOut | None,
    after: ReversalOut,
) -> None:
    await record(
        session,
        ctx,
        f"suppression.{action}",
        f"suppression:{after.entry_id}",
        _audit(before) if before else None,
        _audit(after),
        after.reason,
    )


async def _locked(session: AsyncSession, reversal_id: int) -> ReversalOut:
    row = (await session.execute(_LOCKED, {"id": reversal_id})).one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "This reversal does not exist.")
    reversal = ReversalOut.model_validate(row)
    if reversal.status != "waiting":
        raise ApiError(409, "already_decided", "Somebody decided about this reversal before.")
    return reversal


async def _decide(
    session: AsyncSession, ctx: AccessContext, reversal: ReversalOut, status: str
) -> ReversalOut:
    values = {"id": reversal.id, "status": status, "by": ctx.user_id}
    after = ReversalOut.model_validate((await session.execute(_DECIDE, values)).one())
    if status == "applied":
        # The worker then puts the records back into the index.
        ended = {"reversal": reversal.id, "entry": reversal.entry_id}
        await session.execute(_END_ENTRY, ended)
    action = "reverse" if status == "applied" else "cancel_reversal"
    await _record(session, ctx, action, reversal, after)
    return after


async def reverse(
    session: AsyncSession, ctx: AccessContext, entry_id: int, reason: str
) -> ReversalOut:
    """Asks for the end of one entry. It works after the second person approved it.

    If a different source also has the value, that entry still works.
    """
    row = (await session.execute(_ENTRY, {"id": entry_id})).one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "This entry does not exist.")
    if row.reversal_id is not None:
        raise ApiError(409, "already_reversed", "This entry does not work now.")
    values = {
        "entry": entry_id,
        "reason": reason,
        "by": ctx.user_id,
        "delay": ctx.sole and ctx.staff == StaffRole.superadmin,
    }
    try:
        async with session.begin_nested():
            new = (await session.execute(_REQUEST, values)).one()
    except IntegrityError:
        raise ApiError(409, "already_waiting", "A reversal of this entry waits.") from None
    reversal = ReversalOut.model_validate(new)
    await _record(session, ctx, "request_reversal", None, reversal)
    return reversal


async def approve_reversal(
    session: AsyncSession, ctx: AccessContext, reversal_id: int
) -> ReversalOut:
    reversal = await _locked(session, reversal_id)
    if reversal.requested_by == ctx.user_id:
        raise ApiError(403, "second_person", "A different person must approve this reversal.")
    return await _decide(session, ctx, reversal, "applied")


async def cancel_reversal(
    session: AsyncSession, ctx: AccessContext, reversal_id: int
) -> ReversalOut:
    return await _decide(session, ctx, await _locked(session, reversal_id), "cancelled")


async def list_reversals(
    session: AsyncSession, before: int | None, waiting: bool, rows: int
) -> list[ReversalOut]:
    values = {"before": before, "waiting": waiting, "rows": rows}
    return [ReversalOut.model_validate(row) for row in await session.execute(_REVERSALS, values)]


async def stop_delays(session: AsyncSession, ctx: AccessContext) -> None:
    """Stops the delays that are not correct, because a second superadmin is here now."""
    if ctx.staff != StaffRole.superadmin:
        return
    rows = (await session.execute(_DELAYED, {"sole": ctx.sole, "by": ctx.user_id})).all()
    for before in map(ReversalOut.model_validate, rows):
        row = (await session.execute(_STOP_DELAY, {"id": before.id})).one()
        await _record(session, ctx, "stop_delay", before, ReversalOut.model_validate(row))


async def apply_due(database: Database) -> int:
    """Applies the reversals whose delay ended. Each one has its own transaction."""
    async with database.session(WORKER) as session:
        found = (await session.scalars(_DUE)).all()
    applied = 0
    for reversal_id in found:
        async with database.session(WORKER) as session:
            try:
                reversal = await _locked(session, reversal_id)
            except ApiError:
                continue  # A different worker or a person decided first.
            if not await session.scalar(_IS_DUE, {"id": reversal_id}):
                continue  # A second superadmin stopped the delay.
            await _decide(session, WORKER, reversal, "applied")
            applied += 1
    return applied
