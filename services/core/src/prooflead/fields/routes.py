"""The field list for all users, and the field controls for staff."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import Current, current, require_staff, session_for
from prooflead.db import AccessContext, StaffRole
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

_need_staff = require_staff(StaffRole.superadmin, StaffRole.operations)


async def user_service(
    ctx: Current, session: Annotated[AsyncSession, session_for(current)]
) -> FieldService:
    return FieldService(session, ctx)


async def staff_service(
    ctx: Annotated[AccessContext, Depends(_need_staff)],
    session: Annotated[AsyncSession, session_for(_need_staff)],
) -> FieldService:
    return FieldService(session, ctx)


UserService = Annotated[FieldService, Depends(user_service)]
StaffService = Annotated[FieldService, Depends(staff_service)]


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
