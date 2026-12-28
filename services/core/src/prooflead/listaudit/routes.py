"""The list audits of an account."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_account
from prooflead.db import AccessContext, Database, Role
from prooflead.errors import ApiError
from prooflead.listaudit import service
from prooflead.listaudit.models import AuditCreated, AuditItem, AuditOut, StartIn

# The web proxy has the same limit.
MAX_FILE_BYTES = 5 * 1024 * 1024

router = APIRouter(prefix="/v1/list-audits")

Member = Annotated[AccessContext, Depends(require_account(Role.owner, Role.admin, Role.member))]


async def _session(request: Request, ctx: Member) -> AsyncIterator[AsyncSession]:
    """Only the rights of the account, also for staff who are members of it."""
    database: Database = request.app.state.database
    async with database.session(replace(ctx, staff=None)) as session:
        yield session


Session = Annotated[AsyncSession, Depends(_session, scope="function")]


async def _body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_FILE_BYTES:
            raise ApiError(413, "too_large", "The file is larger than 5 MB. Send a smaller file.")
    if not data:
        raise ApiError(422, "empty", "The file is empty.")
    return bytes(data)


@router.post("", status_code=202)
async def send_list(
    name: Annotated[str, Query(max_length=255)], ctx: Member, request: Request
) -> AuditCreated:
    """The body is the file."""
    state = request.app.state
    if state.cipher is None:
        raise ApiError(503, "keys_missing", "The server has no keys for contact values.")
    data = await _body(request)
    found = await service.receive(state.database, state.cipher, ctx, name, data)
    return AuditCreated(id=found)


@router.get("")
async def read_audits(ctx: Member, session: Session) -> list[AuditItem]:
    return await service.newest(session, str(ctx.account_id))


@router.get("/{audit_id}")
async def read_audit(audit_id: uuid.UUID, ctx: Member, session: Session) -> AuditOut:
    return await service.read(session, str(ctx.account_id), audit_id)


@router.post("/{audit_id}/start", status_code=202)
async def start(audit_id: uuid.UUID, body: StartIn, ctx: Member, request: Request) -> AuditCreated:
    await service.start(request.app.state.database, ctx, audit_id, body)
    return AuditCreated(id=audit_id)


@router.delete("/{audit_id}", status_code=204)
async def delete(audit_id: uuid.UUID, ctx: Member, request: Request) -> Response:
    await service.delete(request.app.state.database, ctx, audit_id)
    return Response(status_code=204)
