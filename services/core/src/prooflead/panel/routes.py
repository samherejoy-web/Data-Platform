"""The routes of the staff panel for customers, jobs and the overview."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_staff, session_for
from prooflead.control import suppression
from prooflead.credits import changes
from prooflead.db import AccessContext, StaffRole
from prooflead.errors import ApiError
from prooflead.fields.models import Entity
from prooflead.panel import customers, jobs, overview, view
from prooflead.plans.routes import AccountId
from prooflead.rates.models import Reason

router = APIRouter(prefix="/v1/admin")

_need_staff = require_staff()
Staff = Annotated[AccessContext, Depends(_need_staff)]
StaffSession = Annotated[AsyncSession, session_for(_need_staff)]
_need_reader = require_staff(StaffRole.superadmin, StaffRole.finance, StaffRole.support)
Reader = Annotated[AccessContext, Depends(_need_reader)]
ReaderSession = Annotated[AsyncSession, session_for(_need_reader)]
_need_support = require_staff(StaffRole.superadmin, StaffRole.support)
Support = Annotated[AccessContext, Depends(_need_support)]
SupportSession = Annotated[AsyncSession, session_for(_need_support)]
_need_operations = require_staff(StaffRole.superadmin, StaffRole.operations)
Operations = Annotated[AccessContext, Depends(_need_operations)]
OperationsSession = Annotated[AsyncSession, session_for(_need_operations)]

_Id = Annotated[int, Path(ge=1, le=2**63 - 1)]


class ReasonIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: Reason


class RebuildIn(ReasonIn):
    entity: Entity


@router.get("/overview")
async def read_overview(ctx: Staff, session: StaffSession) -> overview.Overview:
    # This is the first page of the staff area. A second superadmin ends the delays that replace
    # a second person, also if nobody opens the pages of the waiting changes.
    await suppression.stop_delays(session, ctx)
    await changes.stop_delays(session, ctx)
    return await overview.read(session, ctx)


@router.get("/accounts/{account_id}")
async def read_customer(
    account_id: AccountId, ctx: Reader, session: ReaderSession
) -> customers.CustomerOut:
    return await customers.read(session, account_id, payments=ctx.staff in overview.MONEY)


@router.get("/accounts/{account_id}/view")
async def read_view(
    account_id: AccountId, ctx: Support, session: SupportSession
) -> view.ViewOut | None:
    return await view.read(session, ctx, account_id)


@router.post("/accounts/{account_id}/view", status_code=201)
async def start_view(
    account_id: AccountId, body: ReasonIn, ctx: Support, session: SupportSession
) -> view.ViewOut:
    return await view.start(session, ctx, account_id, body.reason)


@router.delete("/accounts/{account_id}/view", status_code=204)
async def end_view(account_id: AccountId, ctx: Support, session: SupportSession) -> Response:
    await view.end(session, ctx, account_id)
    return Response(status_code=204)


@router.get("/jobs")
async def read_jobs(
    session: OperationsSession,
    status: jobs.JobStatus | None = None,
    before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> jobs.JobPage:
    return await jobs.page(session, status, before, limit)


@router.post("/jobs/{job_id}/restart", status_code=201)
async def restart_job(
    job_id: _Id, body: ReasonIn, ctx: Operations, session: OperationsSession
) -> jobs.JobStarted:
    return await jobs.restart(session, ctx, job_id, body.reason)


@router.post("/search/rebuild", status_code=201)
async def rebuild_index(
    body: RebuildIn, request: Request, ctx: Operations, session: OperationsSession
) -> jobs.JobStarted:
    if request.app.state.search is None:
        # The worker has no handler for this job, so it would wait forever.
        raise ApiError(503, "search_unavailable", "This server has no search.")
    return await jobs.rebuild(session, ctx, body.entity, body.reason)
