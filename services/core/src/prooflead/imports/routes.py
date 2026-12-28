"""Import of files, for superadmin and operations staff."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_staff, session_for
from prooflead.db import AccessContext, Database, StaffRole
from prooflead.errors import ApiError
from prooflead.imports.models import (
    PART_BYTES,
    BatchCreate,
    BatchCreated,
    BatchDetail,
    BatchOut,
    BatchStep,
    BatchUndo,
    MappingSave,
    RejectOut,
)
from prooflead.imports.service import ImportService, part_key
from prooflead.storage import Storage

router = APIRouter(prefix="/v1/admin/imports")

_need_staff = require_staff(StaffRole.superadmin, StaffRole.operations)
Staff = Annotated[AccessContext, Depends(_need_staff)]


async def _service(
    request: Request, ctx: Staff, session: Annotated[AsyncSession, session_for(_need_staff)]
) -> ImportService:
    return ImportService(session, ctx, request.app.state.cipher)


Service = Annotated[ImportService, Depends(_service)]


@router.post("", status_code=201)
async def create_import(body: BatchCreate, service: Service) -> BatchCreated:
    return BatchCreated.model_validate(await service.create(body))


@router.get("")
async def list_imports(service: Service) -> list[BatchOut]:
    return [BatchOut.model_validate(batch) for batch in await service.newest()]


async def _body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > PART_BYTES:
            raise ApiError(413, "too_large", "This part is too large.")
    return bytes(data)


@router.put("/{batch_id}/parts/{number}", status_code=204)
async def upload_part(
    batch_id: uuid.UUID,
    number: Annotated[int, Path(ge=1, le=100_000)],
    request: Request,
    ctx: Staff,
) -> Response:
    data = await _body(request)
    database: Database = request.app.state.database
    storage: Storage = request.app.state.storage
    # The slow write to storage is between the two sessions, so it keeps no connection.
    async with database.session(ctx) as session:
        upload_id = await ImportService(session, ctx, None).upload_of(batch_id, number, len(data))
    await storage.put(part_key(upload_id, number), data)
    async with database.session(ctx) as session:
        await ImportService(session, ctx, None).add_part(batch_id, number, len(data))
    return Response(status_code=204)


@router.post("/{batch_id}/complete")
async def complete_upload(batch_id: uuid.UUID, service: Service) -> BatchOut:
    return BatchOut.model_validate(await service.complete(batch_id))


@router.get("/{batch_id}")
async def read_import(batch_id: uuid.UUID, service: Service, response: Response) -> BatchDetail:
    # The answer has example values from the file.
    response.headers["cache-control"] = "no-store"
    return await service.detail(batch_id)


@router.put("/{batch_id}/mapping")
async def save_mapping(
    batch_id: uuid.UUID, body: MappingSave, service: Service, response: Response
) -> BatchDetail:
    response.headers["cache-control"] = "no-store"
    await service.save_mapping(batch_id, body.version, body.mapping)
    return await service.detail(batch_id)


@router.post("/{batch_id}/dry-run")
async def dry_run(batch_id: uuid.UUID, body: BatchStep, service: Service) -> BatchOut:
    return BatchOut.model_validate(await service.dry_run(batch_id, body.version))


@router.post("/{batch_id}/start")
async def start_import(batch_id: uuid.UUID, body: BatchStep, service: Service) -> BatchOut:
    return BatchOut.model_validate(await service.start(batch_id, body.version))


@router.post("/{batch_id}/undo")
async def undo_import(batch_id: uuid.UUID, body: BatchUndo, service: Service) -> BatchOut:
    return BatchOut.model_validate(await service.undo(batch_id, body.version, body.reason))


@router.get("/{batch_id}/rejects")
async def read_rejects(
    batch_id: uuid.UUID, service: Service, after: Annotated[int, Query(ge=0, le=2**62)] = 0
) -> list[RejectOut]:
    return [RejectOut.model_validate(row) for row in await service.rejects(batch_id, after)]
