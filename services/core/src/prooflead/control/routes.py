"""The routes of the suppression lists and of the market gates."""

import re
import uuid
from typing import Annotated

from anyio import to_thread
from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_account, require_staff, session_for
from prooflead.control import gates, suppression
from prooflead.control.keys import (
    ACCOUNT_KINDS,
    GLOBAL_KINDS,
    Hashed,
    HashedKeys,
    Key,
    Kind,
    hash_keys,
)
from prooflead.control.models import (
    AccountEntryOut,
    AccountEntryPage,
    AccountKeys,
    Added,
    EntryOut,
    EntryPage,
    FileAdded,
    GatesIn,
    GateVersionOut,
    GateVersionPage,
    ReversalOut,
    ReversalPage,
    ReverseIn,
    SafeReason,
    SignalsOut,
    Source,
    SuppressIn,
)
from prooflead.crypto import ContactCipher
from prooflead.db import AccessContext, Database, Role, StaffRole
from prooflead.errors import ApiError

FILE_LINES = 100_000
FILE_BYTES = 16 * 1024 * 1024
_CELL_END = re.compile(r"[,;\t]")

router = APIRouter(prefix="/v1")

_need_staff = require_staff(StaffRole.superadmin, StaffRole.compliance, StaffRole.support)
Staff = Annotated[AccessContext, Depends(_need_staff)]
StaffSession = Annotated[AsyncSession, session_for(_need_staff)]
_need_compliance = require_staff(StaffRole.superadmin, StaffRole.compliance)
Compliance = Annotated[AccessContext, Depends(_need_compliance)]
ComplianceSession = Annotated[AsyncSession, session_for(_need_compliance)]
_need_superadmin = require_staff(StaffRole.superadmin)
Superadmin = Annotated[AccessContext, Depends(_need_superadmin)]
SuperadminSession = Annotated[AsyncSession, session_for(_need_superadmin)]
_need_account = require_account()
Member = Annotated[AccessContext, Depends(_need_account)]
MemberSession = Annotated[AsyncSession, session_for(_need_account)]
_need_admin = require_account(Role.owner, Role.admin)
Admin = Annotated[AccessContext, Depends(_need_admin)]
AdminSession = Annotated[AsyncSession, session_for(_need_admin)]

Before = Annotated[int | None, Query(ge=1, le=2**63 - 1)]
Limit = Annotated[int, Query(ge=1, le=100)]
Id = Annotated[int, Path(ge=1, le=2**63 - 1)]


def _cipher(request: Request) -> ContactCipher:
    cipher: ContactCipher | None = request.app.state.cipher
    if cipher is None:
        raise ApiError(503, "keys_missing", "The server has no keys for contact values.")
    return cipher


Cipher = Annotated[ContactCipher, Depends(_cipher)]


async def _all(cipher: ContactCipher, keys: list[Key], allowed: frozenset[Kind]) -> list[Hashed]:
    """The hashes, or 422 with the place of each incorrect value. The value is not in it."""
    found = await to_thread.run_sync(hash_keys, cipher, keys, allowed)
    if found.refused:
        message = "This value is not correct for this kind."
        faults = {f"keys.{number}": message for number in found.refused[:100]}
        raise ApiError(422, "invalid_request", "The request is not valid.", faults)
    return found.good


# The global list


@router.get("/admin/suppression")
async def read_entries(
    ctx: Staff, session: StaffSession, before: Before = None, limit: Limit = 50
) -> EntryPage:
    rows = await suppression.list_entries(session, before, limit + 1)
    more = len(rows) > limit
    return EntryPage(rows=rows[:limit], next_before=rows[limit - 1].id if more else None)


@router.post("/admin/suppression")
async def add_entries(body: SuppressIn, ctx: Staff, cipher: Cipher, session: StaffSession) -> Added:
    keys = await _all(cipher, body.keys, GLOBAL_KINDS)
    added = await suppression.suppress(session, ctx, keys, body.source, body.reason)
    return Added(added=added, already=len(keys) - added)


@router.post("/admin/suppression/find")
async def find_entries(
    body: Key, ctx: Staff, cipher: Cipher, session: StaffSession
) -> list[EntryOut]:
    """The entries for one value, because nobody can read a value from the list."""
    [key] = await _all(cipher, [body], GLOBAL_KINDS)
    return await suppression.find_value(session, key)


def _read_file(
    data: bytes, country: str | None, cipher: ContactCipher
) -> tuple[HashedKeys, list[int]]:
    """The hashes, and the line of each value that is not correct."""
    try:
        lines = data.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError:
        raise ApiError(422, "unreadable", "Save the file as UTF-8 text.") from None
    keys, places = [], []
    for number, line in enumerate(lines, start=1):
        value = _CELL_END.split(line, maxsplit=1)[0].strip().strip("\"'").strip()
        if not value:
            continue
        kind = Kind.phone
        if "linkedin.com/" in value.lower():
            kind = Kind.linkedin
        elif "@" in value:
            kind = Kind.email
        keys.append(Key(kind=kind, value=value[:500], country=country))
        places.append(number)
    if len(keys) > FILE_LINES:
        raise ApiError(422, "too_many_lines", f"A file can have {FILE_LINES:,} lines.")
    found = hash_keys(cipher, keys, GLOBAL_KINDS)
    return found, [places[number] for number in found.refused]


@router.post("/admin/suppression/file")
async def add_file(
    request: Request,
    ctx: Staff,
    cipher: Cipher,
    source: Source,
    reason: Annotated[SafeReason, Query()],
    country: Annotated[str | None, Query(max_length=100)] = None,
) -> FileAdded:
    """A text file with one email, phone number or LinkedIn address in the first cell of a line.

    We do not store the file. `country` is for the phone numbers without a country code.
    """
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > FILE_BYTES:
            raise ApiError(413, "too_large", "This file is too large.")
    # This can need some seconds, so no transaction is open.
    found, refused = await to_thread.run_sync(_read_file, bytes(data), country, cipher)
    database: Database = request.app.state.database
    async with database.session(ctx) as session:
        added = await suppression.suppress(session, ctx, found.good, source, reason)
    return FileAdded(
        added=added,
        already=len(found.good) - added,
        refused=len(refused),
        refused_lines=refused[:100],
    )


@router.get("/admin/suppression/reversals")
async def read_reversals(
    ctx: Compliance,
    session: ComplianceSession,
    before: Before = None,
    waiting: bool = False,
    limit: Limit = 50,
) -> ReversalPage:
    await suppression.stop_delays(session, ctx)
    rows = await suppression.list_reversals(session, before, waiting, limit + 1)
    more = len(rows) > limit
    return ReversalPage(rows=rows[:limit], next_before=rows[limit - 1].id if more else None)


@router.post("/admin/suppression/{entry_id}/reverse", status_code=201)
async def ask_reversal(
    entry_id: Id, body: ReverseIn, ctx: Compliance, session: ComplianceSession
) -> ReversalOut:
    return await suppression.reverse(session, ctx, entry_id, body.reason)


@router.post("/admin/suppression/reversals/{reversal_id}/approve")
async def approve(reversal_id: Id, ctx: Superadmin, session: SuperadminSession) -> ReversalOut:
    return await suppression.approve_reversal(session, ctx, reversal_id)


@router.post("/admin/suppression/reversals/{reversal_id}/cancel")
async def cancel(reversal_id: Id, ctx: Compliance, session: ComplianceSession) -> ReversalOut:
    return await suppression.cancel_reversal(session, ctx, reversal_id)


# The list of an account


@router.get("/suppression")
async def read_own(
    ctx: Member, session: MemberSession, before: Before = None, limit: Limit = 50
) -> AccountEntryPage:
    rows = await suppression.list_own(session, str(ctx.account_id), before, limit + 1)
    more = len(rows) > limit
    return AccountEntryPage(rows=rows[:limit], next_before=rows[limit - 1].id if more else None)


@router.post("/suppression")
async def add_own(body: AccountKeys, ctx: Admin, cipher: Cipher, session: AdminSession) -> Added:
    keys = await _all(cipher, body.keys, ACCOUNT_KINDS)
    return await suppression.suppress_own(session, ctx, str(ctx.account_id), keys)


@router.post("/suppression/find")
async def find_own(
    body: Key, ctx: Member, cipher: Cipher, session: MemberSession
) -> list[AccountEntryOut]:
    [key] = await _all(cipher, [body], ACCOUNT_KINDS)
    return await suppression.find_own(session, str(ctx.account_id), key)


@router.delete("/suppression/{entry_id}", status_code=204)
async def remove_own(entry_id: Id, ctx: Admin, session: AdminSession) -> Response:
    await suppression.remove_own(session, ctx, str(ctx.account_id), entry_id)
    return Response(status_code=204)


# The market gates


@router.get("/admin/gates")
async def read_gates(
    ctx: Staff, session: StaffSession, before: Before = None, limit: Limit = 50
) -> GateVersionPage:
    rows = await gates.list_versions(session, before, limit + 1)
    more = len(rows) > limit
    return GateVersionPage(
        rows=[GateVersionOut.model_validate(row) for row in rows[:limit]],
        next_before=rows[limit - 1].id if more else None,
    )


@router.post("/admin/gates", status_code=201)
async def change_gates(
    body: GatesIn, ctx: Compliance, session: ComplianceSession
) -> GateVersionOut:
    return GateVersionOut.model_validate(await gates.change(session, ctx, body))


@router.get("/admin/gates/people/{person_id}")
async def read_signals(
    person_id: uuid.UUID, ctx: Staff, cipher: Cipher, session: StaffSession
) -> SignalsOut:
    found, plans = await gates.signals_for_staff(session, cipher, person_id)
    return SignalsOut(**found.model_dump(), open_plans=plans)
