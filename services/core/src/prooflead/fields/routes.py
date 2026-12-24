"""The field list for all users, and the field controls for staff."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from prooflead.auth import Current, require_staff
from prooflead.db import AccessContext, Database, StaffRole
from prooflead.fields.models import (
    Entity,
    FieldArchive,
    FieldCreate,
    FieldOrder,
    FieldOut,
    FieldPatch,
    FieldRestore,
    FieldStatus,
)
from prooflead.fields.service import FieldService

router = APIRouter(prefix="/v1")

Staff = Annotated[AccessContext, Depends(require_staff(StaffRole.superadmin, StaffRole.operations))]


@asynccontextmanager
async def _service(request: Request, ctx: AccessContext) -> AsyncIterator[FieldService]:
    database: Database = request.app.state.database
    async with database.session(ctx) as session:
        yield FieldService(session, ctx)


# A context manager passes an error to the session, so the transaction rolls back.
async def user_service(request: Request, ctx: Current) -> AsyncIterator[FieldService]:
    async with _service(request, ctx) as service:
        yield service


async def staff_service(request: Request, ctx: Staff) -> AsyncIterator[FieldService]:
    async with _service(request, ctx) as service:
        yield service


# "function" scope commits before the response goes out.
UserService = Annotated[FieldService, Depends(user_service, scope="function")]
StaffService = Annotated[FieldService, Depends(staff_service, scope="function")]


@router.get("/fields")
async def list_fields(service: UserService, entity: Entity | None = None) -> list[FieldOut]:
    fields = await service.list(entity)
    return [FieldOut.model_validate(field) for field in fields if field.visible]


@router.get("/admin/fields")
async def list_all_fields(
    service: StaffService,
    entity: Entity | None = None,
    status: FieldStatus = FieldStatus.active,
) -> list[FieldOut]:
    return [FieldOut.model_validate(field) for field in await service.list(entity, status)]


@router.post("/admin/fields", status_code=201)
async def create_field(body: FieldCreate, service: StaffService) -> FieldOut:
    return FieldOut.model_validate(await service.create(body))


@router.put("/admin/fields/reorder")
async def reorder_fields(body: FieldOrder, service: StaffService) -> list[FieldOut]:
    fields = await service.reorder(body.entity, body.ids)
    return [FieldOut.model_validate(field) for field in fields]


@router.patch("/admin/fields/{field_id}")
async def update_field(field_id: uuid.UUID, body: FieldPatch, service: StaffService) -> FieldOut:
    return FieldOut.model_validate(await service.update(field_id, body, body.version))


@router.post("/admin/fields/{field_id}/archive")
async def archive_field(field_id: uuid.UUID, body: FieldArchive, service: StaffService) -> FieldOut:
    field = await service.archive(field_id, body.version, body.reason)
    return FieldOut.model_validate(field)


@router.post("/admin/fields/{field_id}/restore")
async def restore_field(field_id: uuid.UUID, body: FieldRestore, service: StaffService) -> FieldOut:
    return FieldOut.model_validate(await service.restore(field_id, body.version))
