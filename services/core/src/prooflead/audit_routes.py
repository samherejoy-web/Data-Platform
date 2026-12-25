"""The audit list for superadmin and compliance staff. A read makes no audit row."""

import base64
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    JsonValue,
)
from sqlalchemy import DateTime, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from prooflead.audit import ChainResult, verify_chain
from prooflead.auth import require_staff, session_for
from prooflead.db import Base, StaffRole
from prooflead.errors import ApiError

PAGE_SIZE = 50
# 100,000 rows need about 12 seconds, and the web app waits 8 seconds for an answer.
CHAIN_PART = 10_000
_MAX_ID = 2**63 - 1
# A check reads many rows, so only one part runs at a time. The lock ends with the transaction,
# so a different check can take it between two parts. Then the client sends the same part again.
_TRY_CHECK_LOCK = text("SELECT pg_try_advisory_xact_lock(7266003)")

router = APIRouter(prefix="/v1/admin/audit")

_need_staff = require_staff(StaffRole.superadmin, StaffRole.compliance)
StaffSession = Annotated[AsyncSession, session_for(_need_staff)]


class AuditEntry(Base):
    """The columns that staff can read. The hashes are not here. audit.record writes the rows."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_id: Mapped[str]
    staff_role: Mapped[str | None]
    action: Mapped[str]
    target: Mapped[str]
    before: Mapped[JsonValue] = mapped_column(JSONB)
    after: Mapped[JsonValue] = mapped_column(JSONB)
    reason: Mapped[str | None]


class AuditRow(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    actor_id: str
    staff_role: str | None
    action: str
    target: str
    before: JsonValue
    after: JsonValue
    reason: str | None


class AuditPage(BaseModel):
    rows: list[AuditRow]
    next_cursor: str | None  # None on the last page.


def _not_a_number(value: str) -> str:
    """Pydantic reads a bare number as seconds since 1970. "2026" is not a year there."""
    try:
        float(value)
    except ValueError:
        return value
    raise ValueError("a number is not a time")


def _in_utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError:
        # The offset moves the time before year 1 or after year 9999.
        raise ValueError("the time is out of range") from None


Time = Annotated[AwareDatetime, BeforeValidator(_not_a_number), AfterValidator(_in_utc)]
# Visible ASCII only, as in the token claims. PostgreSQL refuses some other characters.
Exact = Annotated[str, Query(pattern=r"^[!-~]{1,200}$")]


def _cursor(row_id: int) -> str:
    return base64.urlsafe_b64encode(str(row_id).encode()).decode()


def _read_cursor(cursor: str) -> int:
    """The ID in a cursor that this service made."""
    try:
        row_id = int(base64.urlsafe_b64decode(cursor))
    except ValueError:
        row_id = 0
    # The second test refuses other text that gives the same number.
    if not 0 < row_id <= _MAX_ID or _cursor(row_id) != cursor:
        message = "This value is not valid."
        raise ApiError(422, "invalid_request", "The request is not valid.", {"cursor": message})
    return row_id


@router.get("")
async def list_rows(
    session: StaffSession,
    actor: Exact | None = None,
    action: Exact | None = None,
    start: Annotated[Time | None, Query(alias="from")] = None,
    end: Annotated[Time | None, Query(alias="to")] = None,
    cursor: str | None = None,
) -> AuditPage:
    """The newest rows first. "from" is included, and "to" is not."""
    # One more row than a page shows that there is a next page.
    query = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(PAGE_SIZE + 1)
    if actor is not None:
        query = query.where(AuditEntry.actor_id == actor)
    if action is not None:
        query = query.where(AuditEntry.action == action)
    if start is not None:
        query = query.where(AuditEntry.at >= start)
    if end is not None:
        query = query.where(AuditEntry.at < end)
    if cursor is not None:
        query = query.where(AuditEntry.id < _read_cursor(cursor))
    entries = (await session.scalars(query)).all()
    rows = [AuditRow.model_validate(entry) for entry in entries[:PAGE_SIZE]]
    next_cursor = _cursor(rows[-1].id) if len(entries) > PAGE_SIZE else None
    return AuditPage(rows=rows, next_cursor=next_cursor)


@router.get("/actions")
async def list_actions(session: StaffSession) -> list[str]:
    """The actions that the log has, for the filter menu."""
    query = select(AuditEntry.action).distinct().order_by(AuditEntry.action)
    return list(await session.scalars(query))


@router.get("/chain")
async def check_chain(
    session: StaffSession, after: Annotated[int, Query(ge=0, le=_MAX_ID)] = 0
) -> ChainResult:
    """Checks one part of the log. The next request sends `next_after` as `after`."""
    if not await session.scalar(_TRY_CHECK_LOCK):
        raise ApiError(409, "check_running", "A check of the log is running. Try again later.")
    try:
        return await verify_chain(session, after, CHAIN_PART)
    except LookupError:
        # The rows after a good part are gone, or the client did not send `next_after`.
        message = "The log is shorter than before. Start the check again."
        raise ApiError(409, "log_changed", message) from None
