"""The keys of the public API.

A key belongs to an account and works as the user `key:ID`. So the ledger, the exports and the
deliveries show what each key did. The limit of its credits is in `credits.service`, because each
path that spends credits must obey it.
"""

import asyncio
import hashlib
import ipaddress
import json
import logging
import secrets
import uuid
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated, Any, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import Request

from prooflead.audit import record
from prooflead.credits.service import KEY_USER
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database, Role
from prooflead.delivery.service import staff_rights
from prooflead.errors import ApiError
from prooflead.jobs import WORKER
from prooflead.rates.models import Count

log = logging.getLogger("prooflead.api")

START = "pl_"
KEY_LIMIT = 50
PER_MINUTE = 120
# The same search this many times in one hour is a program in a loop.
SAME_QUERY = 100
CALL_DAYS = 90


class ScopeName(StrEnum):
    search = "search"
    reveal = "reveal"
    export = "export"


class KeyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    scopes: set[ScopeName] = Field(min_length=1)
    # Only the owner can give it. Without it, the key cannot spend credits.
    daily_credits: Count | None = None
    daily_records: Annotated[int, Field(strict=True, ge=1, le=1_000_000)] = 10_000
    days: Annotated[int, Field(strict=True, ge=1, le=3650)] | None = None


class KeyLimitIn(BaseModel):
    """Null: the key cannot spend credits."""

    model_config = ConfigDict(extra="forbid")

    daily_credits: Count | None


class KeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    start: str
    scopes: list[ScopeName]
    daily_credits: int | None
    daily_records: int
    ends_at: datetime | None
    created_by: str
    # True for an assistant that signed in with OAuth. It has no key.
    connection: bool
    created_at: datetime
    suspended_at: datetime | None
    suspended_reason: str | None
    last_used_at: datetime | None
    # The last time that the key had an address that it did not use before.
    new_address_at: datetime | None


class NewKeyOut(KeyOut):
    # Only this answer has the key. We store its hash.
    token: str


class CallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    action: str
    at: datetime
    records: int
    credits: int
    status: int | None
    new_address: bool


@dataclass(frozen=True)
class ApiKey:
    id: uuid.UUID
    account: str
    scopes: frozenset[str]
    daily_records: int
    daily_credits: int | None
    # An assistant that signed in. Its servers change their addresses often.
    connection: bool = False

    @property
    def context(self) -> AccessContext:
        return AccessContext(f"{KEY_USER}{self.id}", self.account, Role.member, None, False)

    def need(self, scope: ScopeName) -> None:
        if scope not in self.scopes:
            raise ApiError(403, "scope_missing", f"This key does not have the scope {scope}.")


_COLUMNS = (
    "id, name, start, scopes, daily_credits, daily_records, ends_at, created_by, created_at,"
    " suspended_at, suspended_reason, client_id IS NOT NULL AS connection,"
    " (SELECT max(c.at) FROM core.api_calls c WHERE c.key_id = k.id) AS last_used_at,"
    " (SELECT max(c.at) FROM core.api_calls c WHERE c.key_id = k.id AND c.new_address)"
    " AS new_address_at"
)
_LIST = text(
    f"SELECT {_COLUMNS} FROM core.api_keys k"  # noqa: S608 - constants only
    " WHERE account_id = :account AND removed_at IS NULL ORDER BY created_at DESC, id"
)
_ONE = text(
    f"SELECT {_COLUMNS} FROM core.api_keys k"  # noqa: S608 - constants only
    " WHERE account_id = :account AND id = :id AND removed_at IS NULL"
)
_ADD = text(
    "INSERT INTO core.api_keys (account_id, name, start, digest, scopes, daily_credits,"
    " daily_records, ends_at, created_by, client_id) VALUES (:account, :name, :start, :digest,"
    " CAST(:scopes AS text[]), :daily_credits, :daily_records,"
    " now() + make_interval(days => CAST(:days AS integer)), :by, :client) RETURNING id"
)
_FIND = text(
    "SELECT id, account_id, scopes, daily_records, daily_credits, suspended_at FROM core.api_keys"
    " WHERE digest = :digest AND removed_at IS NULL AND (ends_at IS NULL OR ends_at > now())"
)
_LOCK_ACCOUNT = text("SELECT pg_advisory_xact_lock(hashtext('api_keys'), hashtext(:account))")
_LOCK_KEY = text("SELECT pg_advisory_xact_lock(hashtext('api_calls'), hashtext(:key))")
_USE = text(
    "SELECT count(*) FILTER (WHERE at > now() - interval '1 minute') AS minute,"
    " min(at) FILTER (WHERE at > now() - interval '1 minute') AS first,"
    " count(*) FILTER (WHERE query_hash = :hash AND at > now() - interval '1 hour') AS same,"
    " coalesce(sum(records) FILTER (WHERE at >= date_trunc('day', now(), 'UTC')), 0) AS records,"
    " now() AS now"
    " FROM core.api_calls WHERE key_id = :key"
    " AND at > least(now() - interval '1 hour', date_trunc('day', now(), 'UTC'))"
)
_CALL = text(
    "INSERT INTO core.api_calls (key_id, account_id, action, query_hash, records, address_digest,"
    " new_address) VALUES (:key, :account, :action, :hash, :records, :address, :new) RETURNING id"
)
# The first address of a key is not new. A call from before this check has no address.
_NEW_ADDRESS = text(
    "SELECT EXISTS (SELECT FROM core.api_calls WHERE key_id = :key AND address_digest IS NOT NULL)"
    " AND NOT EXISTS (SELECT FROM core.api_calls WHERE key_id = :key"
    " AND address_digest = :address)"
)
_END = text(
    "UPDATE core.api_calls SET records = :records, credits = :credits, status = :status"
    " WHERE id = :id"
)
_SUSPEND = text(
    "UPDATE core.api_keys SET suspended_at = now(), suspended_reason = :reason"
    " WHERE id = :key AND suspended_at IS NULL"
)
_CALLS = text(
    "SELECT id, action, at, records, credits, status, new_address FROM core.api_calls"
    " WHERE account_id = :account AND key_id = :key"
    " AND id < coalesce(CAST(:before AS bigint), 9223372036854775807) ORDER BY id DESC LIMIT :rows"
)


def _digest(token: str) -> bytes:
    # The key has 256 random bits, so a fast hash without salt is sufficient.
    return hashlib.sha256(token.encode()).digest()


# The work of the account


async def list_keys(session: AsyncSession, account: str) -> list[KeyOut]:
    rows = await session.execute(_LIST, {"account": account})
    return [KeyOut.model_validate(row) for row in rows]


async def _read(session: AsyncSession, account: str, one: uuid.UUID) -> KeyOut:
    row = (await session.execute(_ONE, {"account": account, "id": one})).one_or_none()
    if row is None:
        raise ApiError(404, "not_found", "This key does not exist.")
    return KeyOut.model_validate(row)


def _shown(key: KeyOut) -> dict[str, Any]:
    return key.model_dump(mode="json", include={"name", "scopes", "daily_credits", "ends_at"})


def _need_owner(ctx: AccessContext) -> None:
    if ctx.role != Role.owner:
        raise ApiError(403, "owner_only", "Only the owner can let a key spend credits.")


async def make(session: AsyncSession, ctx: AccessContext, body: KeyIn) -> NewKeyOut:
    token = START + secrets.token_urlsafe(32)
    key = await add(session, ctx, body, token)
    return NewKeyOut(**key.model_dump(), token=token)


async def add(
    session: AsyncSession, ctx: AccessContext, body: KeyIn, token: str, client: str | None = None
) -> KeyOut:
    """Adds a key, or the connection of a client."""
    if body.daily_credits:
        _need_owner(ctx)
    account = str(ctx.account_id)
    await session.execute(_LOCK_ACCOUNT, {"account": account})
    if len(await list_keys(session, account)) >= KEY_LIMIT:
        raise ApiError(422, "key_count", f"An account can have {KEY_LIMIT} keys.")
    values = body.model_dump(exclude={"scopes"}) | {
        "account": account,
        "start": token[:8],
        "digest": _digest(token),
        "scopes": sorted(body.scopes),
        "by": ctx.user_id,
        "client": client,
    }
    async with staff_rights(session):
        one = (await session.execute(_ADD, values)).scalar_one()
    key = await _read(session, account, one)
    action = "connection.allow" if client else "api_key.create"
    await record(session, ctx, action, f"api_key:{one}", None, _shown(key))
    return key


async def _change(
    session: AsyncSession, ctx: AccessContext, one: uuid.UUID, action: str, change: str, **more: Any
) -> None:
    before = await _read(session, str(ctx.account_id), one)
    async with staff_rights(session):
        await session.execute(
            text(f"UPDATE core.api_keys SET {change} WHERE id = :id AND account_id = :account"),  # noqa: S608 - a fixed text
            {"id": one, "account": ctx.account_id} | more,
        )
    after = None if action == "api_key.remove" else more
    await record(session, ctx, action, f"api_key:{one}", _shown(before), after)


async def remove(session: AsyncSession, ctx: AccessContext, one: uuid.UUID) -> None:
    await _change(session, ctx, one, "api_key.remove", "removed_at = now()")


async def set_limit(
    session: AsyncSession, ctx: AccessContext, one: uuid.UUID, credits: int | None
) -> KeyOut:
    if credits:
        _need_owner(ctx)
    change = "daily_credits = :daily_credits"
    await _change(session, ctx, one, "api_key.limit", change, daily_credits=credits)
    return await _read(session, str(ctx.account_id), one)


async def resume(session: AsyncSession, ctx: AccessContext, one: uuid.UUID) -> KeyOut:
    change = "suspended_at = NULL, suspended_reason = NULL"
    await _change(session, ctx, one, "api_key.resume", change)
    # The loop starts to count again, or the next call closes the key.
    async with staff_rights(session):
        await session.execute(
            text("UPDATE core.api_calls SET query_hash = NULL WHERE key_id = :key"), {"key": one}
        )
    return await _read(session, str(ctx.account_id), one)


async def calls(
    session: AsyncSession, account: str, one: uuid.UUID, before: int | None, rows: int
) -> list[CallOut]:
    await _read(session, account, one)
    values = {"account": account, "key": one, "before": before, "rows": rows}
    return [CallOut.model_validate(row) for row in await session.execute(_CALLS, values)]


# The calls


async def find(database: Database, token: str) -> ApiKey | None:
    """The key of a token, or None. A suspended key gives an error that says so."""
    if not token.startswith(START) or len(token) > 200:
        return None
    async with database.session(WORKER) as session:
        row = (await session.execute(_FIND, {"digest": _digest(token)})).one_or_none()
    return None if row is None else from_row(row)


def from_row(row: Any, connection: bool = False) -> ApiKey:
    if row.suspended_at is not None:
        raise _suspended()
    return ApiKey(
        row.id, row.account_id, frozenset(row.scopes), row.daily_records, row.daily_credits,
        connection,
    )  # fmt: skip


def network(request: Request) -> str | None:
    """The address of the visitor, or None. Our proxy writes the last value of the header."""
    client = request.client.host if request.client else ""
    last = request.headers.get("x-forwarded-for", client).split(",")[-1].strip()
    try:
        address = ipaddress.ip_address(last)
    except ValueError:
        return None
    # One person can use all addresses of an IPv6 /64 network.
    if address.version == 6:
        return str(ipaddress.ip_network((address, 64), strict=False))
    return str(address)


def _suspended() -> ApiError:
    return ApiError(
        403,
        "key_suspended",
        "This key sent the same search too many times. An owner or admin can open it again.",
    )


class _Use(NamedTuple):
    minute: int
    first: datetime | None
    same: int
    records: int
    now: datetime


async def admit(
    database: Database,
    cipher: ContactCipher,
    key: ApiKey,
    action: str,
    records: int = 0,
    query: Any = None,
    address: str | None = None,
) -> int:
    """Counts a call before its work, and refuses it above a limit.

    `records` is the most that the call can give, so parallel calls cannot go above the limit.
    """
    digest = None
    if query is not None:
        digest = cipher.digest("api_query", json.dumps(query, sort_keys=True, default=str))
    place = None
    if address is not None and not key.connection:
        place = cipher.digest("api_address", address)
    fault: ApiError | None = None
    call = 0
    async with database.session(WORKER) as session:
        # Parallel calls of one key wait here.
        await session.execute(_LOCK_KEY, {"key": str(key.id)})
        row = (await session.execute(_USE, {"key": key.id, "hash": digest})).one()
        use = _Use(*row)
        if use.minute >= PER_MINUTE:
            wait = timedelta(minutes=1) - (use.now - (use.first or use.now))
            fault = ApiError(429, "too_many_calls", "Too many calls. Try again later.")
            fault.headers["Retry-After"] = str(max(1, int(wait.total_seconds()) + 1))
        elif digest is not None and use.same >= SAME_QUERY:
            await session.execute(_SUSPEND, {"key": key.id, "reason": "same_query"})
            log.error("api key suspended", extra={"key_id": str(key.id), "reason": "same_query"})
            fault = _suspended()
        elif records and use.records + records > key.daily_records:
            fault = ApiError(
                429, "record_limit", "This is more than the daily limit of records of this key."
            )
        else:
            values = {
                "key": key.id,
                "account": key.account,
                "action": action,
                "hash": digest,
                "records": records,
                "address": place,
                "new": False,
            }
            if place is not None:
                values["new"] = await session.scalar(_NEW_ADDRESS, values)
            call = (await session.execute(_CALL, values)).scalar_one()
            if values["new"]:
                log.warning("new address of a key", extra={"key_id": str(key.id)})
                ctx = replace(WORKER, account_id=key.account)
                await record(session, ctx, "api_key.new_address", f"api_key:{key.id}", None, None)
    # The error comes after the commit, so that a suspended key stays suspended.
    if fault is not None:
        raise fault
    return call


async def finish(database: Database, call: int, records: int, credits: int, status: int) -> None:
    values = {"id": call, "records": records, "credits": credits, "status": status}
    async with database.session(WORKER) as session:
        await session.execute(_END, values)


async def tidy(database: Database, seconds: float = 3600) -> None:
    """Removes the old calls, again and again."""
    while True:
        try:
            await remove_old(database)
        except Exception as error:
            log.error("old calls stay", extra={"error": type(error).__name__})
        await asyncio.sleep(seconds)


async def remove_old(database: Database) -> None:
    """The calls stay for some months. The ledger keeps the credits."""
    async with database.session(WORKER) as session:
        await session.execute(
            text("DELETE FROM core.api_calls WHERE at < now() - make_interval(days => :days)"),
            {"days": CALL_DAYS},
        )
