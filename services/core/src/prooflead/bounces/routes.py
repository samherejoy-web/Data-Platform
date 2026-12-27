"""Bounce reports of an account, and the decisions of staff about them."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_account, require_staff, session_for
from prooflead.bounces import service
from prooflead.bounces.models import (
    DecisionIn,
    FileKind,
    ReportCreated,
    ReportOut,
    WaitingReport,
)
from prooflead.db import AccessContext, Database, Role, StaffRole
from prooflead.errors import ApiError

# The web proxy has the same limit.
MAX_FILE_BYTES = 2 * 1024 * 1024

router = APIRouter(prefix="/v1")

_need_member = require_account(Role.owner, Role.admin, Role.member)
Member = Annotated[AccessContext, Depends(_need_member)]
_need_account = require_account()
Reader = Annotated[AccessContext, Depends(_need_account)]
_need_finance = require_staff(StaffRole.superadmin, StaffRole.finance)
Finance = Annotated[AccessContext, Depends(_need_finance)]
FinanceSession = Annotated[AsyncSession, session_for(_need_finance)]


async def _session(request: Request, ctx: Reader) -> AsyncIterator[AsyncSession]:
    """Only the rights of the account, also for staff who are members of it."""
    database: Database = request.app.state.database
    async with database.session(replace(ctx, staff=None)) as session:
        yield session


ReaderSession = Annotated[AsyncSession, Depends(_session, scope="function")]


async def _body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_FILE_BYTES:
            raise ApiError(413, "too_large", "The file is larger than 2 MB. Send smaller files.")
    if not data:
        raise ApiError(422, "empty", "The file is empty.")
    return bytes(data)


@router.post("/bounces", status_code=202)
async def send_report(
    kind: Annotated[FileKind, Query(alias="type")],
    ctx: Member,
    request: Request,
    response: Response,
) -> ReportCreated:
    """The body is the file. The same file gives the same report with 200."""
    state = request.app.state
    if state.cipher is None:
        raise ApiError(503, "keys_missing", "The server has no keys for contact values.")
    data = await _body(request)
    report, new = await service.receive(state.database, state.cipher, ctx, kind, data)
    if not new:
        response.status_code = 200
    return ReportCreated(id=report)


@router.get("/bounces/{report_id}")
async def read_report(
    report_id: uuid.UUID,
    ctx: Reader,
    session: ReaderSession,
    after: Annotated[int, Query(ge=0, le=2**31 - 1)] = 0,
) -> ReportOut:
    return await service.read(session, str(ctx.account_id), report_id, after)


@router.get("/admin/bounces")
async def read_waiting(session: FinanceSession) -> list[WaitingReport]:
    return await service.list_waiting(session)


@router.post("/admin/bounces/{report_id}/decision", status_code=202)
async def decide(
    report_id: uuid.UUID, body: DecisionIn, ctx: Finance, session: FinanceSession
) -> ReportCreated:
    await service.decide(session, ctx, report_id, body)
    return ReportCreated(id=report_id)
