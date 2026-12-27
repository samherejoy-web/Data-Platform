"""The routes of the signals, for customers and for staff."""

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.audit import record
from prooflead.auth import require_account, require_staff, session_for
from prooflead.control.check import allowed
from prooflead.control.models import SafeReason
from prooflead.db import AccessContext, StaffRole
from prooflead.errors import ApiError
from prooflead.fields.models import Entity
from prooflead.imports.load import members_of, rebuild_companies
from prooflead.jobs import WORKER

router = APIRouter(prefix="/v1")

_need_account = require_account()
Account = Annotated[AccessContext, Depends(_need_account)]
_need_staff = require_staff(StaffRole.superadmin, StaffRole.operations)
Staff = Annotated[AccessContext, Depends(_need_staff)]
StaffSession = Annotated[AsyncSession, session_for(_need_staff)]


class SignalOut(BaseModel):
    kind: str
    on: date
    detail: dict[str, Any]


class SourceOut(BaseModel):
    key: str
    enabled: bool
    daily_budget: int
    used: int
    used_on: date | None
    read_until: date | None
    last_run_at: datetime | None
    last_fault: str | None


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    daily_budget: Annotated[int, Field(ge=0, le=1_000_000)]
    reason: SafeReason


class RemoveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: SafeReason


class StaffSignal(SignalOut):
    id: int
    source: str


_SOURCES = "SELECT * FROM core.signal_sources"


@router.get("/companies/{company}/signals")
async def read_signals(company: uuid.UUID, request: Request, ctx: Account) -> list[SignalOut]:
    state = request.app.state
    if state.cipher is None:
        raise ApiError(503, "records_unavailable", "The records do not answer. Try again.")
    async with state.database.session(WORKER) as session:
        account = str(ctx.account_id)
        if not await allowed(session, state.cipher, account, Entity.company, [company]):
            raise ApiError(404, "company_not_found", "There is no company with this ID.")
        members = (await members_of(session, [company]))[company]
        rows = await session.execute(
            text(
                'SELECT DISTINCT kind, happened_on AS "on", detail FROM core.company_signals'
                " WHERE company_id = ANY(CAST(:ids AS uuid[])) AND removed_at IS NULL"
                " ORDER BY happened_on DESC, kind LIMIT 100"
            ),
            {"ids": list(members)},
        )
        return [SignalOut(**row) for row in rows.mappings()]


@router.get("/admin/companies/{company}/signals")
async def list_signals(company: uuid.UUID, session: StaffSession) -> list[StaffSignal]:
    rows = await session.execute(
        text(
            'SELECT id, kind, happened_on AS "on", source, detail FROM core.company_signals'
            " WHERE company_id = :id AND removed_at IS NULL ORDER BY happened_on DESC LIMIT 500"
        ),
        {"id": company},
    )
    return [StaffSignal(**row) for row in rows.mappings()]


@router.post("/admin/signals/{signal}/remove", status_code=204)
async def remove(
    signal: int, body: RemoveIn, request: Request, session: StaffSession, ctx: Staff
) -> None:
    company = await session.scalar(
        text(
            "UPDATE core.company_signals SET removed_at = now(), removed_by = :by"
            " WHERE id = :id AND removed_at IS NULL RETURNING company_id"
        ),
        {"id": signal, "by": ctx.user_id},
    )
    if company is None:
        raise ApiError(404, "signal_not_found", "There is no signal with this ID.")
    await rebuild_companies(session, request.app.state.cipher, [company])
    await record(
        session, ctx, "signal.remove", f"company:{company}", {"signal": signal}, None, body.reason
    )


@router.get("/admin/signal-sources")
async def list_sources(session: StaffSession) -> list[SourceOut]:
    rows = await session.execute(text(f"{_SOURCES} ORDER BY key"))
    return [SourceOut(**row) for row in rows.mappings()]


@router.put("/admin/signal-sources/{key}", status_code=204)
async def set_source(key: str, body: SourceIn, session: StaffSession, ctx: Staff) -> None:
    """Stops or starts a source. A read that runs now stops after its present part."""
    row = (
        await session.execute(text(f"{_SOURCES} WHERE key = :key FOR UPDATE"), {"key": key})
    ).one_or_none()
    if row is None:
        raise ApiError(404, "source_not_found", "There is no source with this name.")
    after = {"enabled": body.enabled, "daily_budget": body.daily_budget}
    await session.execute(
        text(
            "UPDATE core.signal_sources SET enabled = :enabled, daily_budget = :daily_budget"
            " WHERE key = :key"
        ),
        after | {"key": key},
    )
    before = {"enabled": row.enabled, "daily_budget": row.daily_budget}
    await record(session, ctx, "signals.source", f"source:{key}", before, after, body.reason)
