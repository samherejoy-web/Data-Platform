"""All reads and writes of the field registry.

Each write takes one lock first, so that the limits and the versions hold.
Each write makes one audit row in the same transaction.
"""

import uuid
from collections.abc import Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead import audit
from prooflead.db import AccessContext
from prooflead.errors import ApiError
from prooflead.fields.coerce import CoerceResult, coerce_value
from prooflead.fields.models import (
    CONTACT_TYPES,
    Entity,
    FieldCreate,
    FieldDef,
    FieldOut,
    FieldStatus,
    FieldType,
    FieldUpdate,
    Storage,
)
from prooflead.plans.service import active_catalog

FIELD_LIMIT = 500
FILTERABLE_LIMIT = 200
RESTORE_DAYS = 30
# Any fixed number. All writers of the registry take the same lock.
LOCK = text("SELECT pg_advisory_xact_lock(7266002)")


def _invalid(fields: dict[str, str]) -> ApiError:
    return ApiError(422, "invalid_request", "The request is not valid.", fields)


def _check_contact(field_type: str, filterable: bool, sortable: bool) -> None:
    if field_type not in CONTACT_TYPES:
        return
    switches = {"filterable": filterable, "sortable": sortable}
    message = "An email or phone field cannot use this."
    fields = {name: message for name, on in switches.items() if on}
    if fields:
        raise _invalid(fields)


async def _check_plan(session: AsyncSession, plan: str | None) -> None:
    # A field with an unknown plan would be hidden from all accounts.
    plans = (await active_catalog(session)).plans
    if plan is not None and plan not in [item.key for item in plans]:
        raise _invalid({"min_plan": "This plan does not exist."})


def _snapshot(field: FieldDef) -> dict[str, Any]:
    return FieldOut.model_validate(field).model_dump(mode="json")


class FieldService:
    """One service works in one transaction, for one request."""

    def __init__(self, session: AsyncSession, ctx: AccessContext) -> None:
        self._session = session
        self._ctx = ctx

    async def list(
        self, entity: Entity | None = None, status: FieldStatus = FieldStatus.active
    ) -> Sequence[FieldDef]:
        query = select(FieldDef).where(FieldDef.status == status)
        if entity:
            query = query.where(FieldDef.entity == entity)
        order = (FieldDef.entity.desc(), FieldDef.position, FieldDef.key)
        return (await self._session.scalars(query.order_by(*order))).all()

    async def create(self, data: FieldCreate) -> FieldDef:
        _check_contact(data.type, data.filterable, data.sortable)
        await _check_plan(self._session, data.min_plan)
        await self._session.execute(LOCK)
        taken = await self._session.scalar(select(FieldDef.id).where(FieldDef.key == data.key))
        if taken:
            raise ApiError(
                422, "key_taken", "This key is in use.", {"key": "Choose a different key."}
            )
        if await self._count() >= FIELD_LIMIT:
            raise ApiError(422, "field_limit", f"There can be {FIELD_LIMIT} fields.")
        if data.filterable:
            await self._check_filterable_limit()
        last = await self._session.scalar(
            select(func.max(FieldDef.position)).where(FieldDef.entity == data.entity)
        )
        values = data.model_dump()
        values["personal_data"] = data.personal_data or data.type in CONTACT_TYPES
        field = FieldDef(**values, storage=Storage.attributes, position=(last or 0) + 1)
        self._session.add(field)
        await self._session.flush()
        await self._record("field.create", field, None)
        return field

    async def update(self, field_id: uuid.UUID, data: FieldUpdate, version: int) -> FieldDef:
        field = await self._load(field_id, version)
        changes = {
            name: value
            for name, value in data.model_dump(exclude_unset=True, exclude={"version"}).items()
            if value is not None or name == "min_plan"
        }
        _check_contact(
            field.type,
            changes.get("filterable", field.filterable),
            changes.get("sortable", field.sortable),
        )
        if field.type in CONTACT_TYPES:
            changes.pop("personal_data", None)
        changes = {name: value for name, value in changes.items() if value != getattr(field, name)}
        if not changes:
            return field
        await _check_plan(self._session, changes.get("min_plan"))
        before = _snapshot(field)
        if changes.get("filterable"):
            await self._check_filterable_limit()
        for name, value in changes.items():
            setattr(field, name, value)
        return await self._save("field.update", field, before)

    async def archive(self, field_id: uuid.UUID, version: int, reason: str) -> FieldDef:
        field = await self._load(field_id, version)
        if field.status != FieldStatus.active:
            raise ApiError(409, "field_archived", "This field is in the archive.")
        before = _snapshot(field)
        # Read the time first. A query after a change would write half of the change.
        now = await self._session.scalar(select(func.now()))
        field.status, field.archived_at = FieldStatus.archived, now
        return await self._save("field.archive", field, before, reason)

    async def restore(self, field_id: uuid.UUID, version: int) -> FieldDef:
        field = await self._load(field_id, version)
        if field.status == FieldStatus.active:
            raise ApiError(409, "field_active", "This field is not in the archive.")
        # The database clock decides.
        recent = await self._session.scalar(
            select(FieldDef.archived_at >= func.now() - timedelta(days=RESTORE_DAYS)).where(
                FieldDef.id == field_id
            )
        )
        if field.status == FieldStatus.purged or not recent:
            message = f"A field can be restored for {RESTORE_DAYS} days."
            raise ApiError(409, "restore_expired", message)
        before = _snapshot(field)
        field.status = FieldStatus.active
        field.archived_at = None
        return await self._save("field.restore", field, before)

    async def reorder(self, entity: Entity, ids: Sequence[uuid.UUID]) -> Sequence[FieldDef]:
        await self._session.execute(LOCK)
        fields = {field.id: field for field in await self.list(entity)}
        if len(ids) != len(fields) or set(ids) != set(fields):
            raise _invalid({"ids": "Send each active field one time."})
        before = [str(field_id) for field_id in fields]
        # The version does not change: an update never writes the position.
        for position, field_id in enumerate(ids, start=1):
            fields[field_id].position = position
        await self._session.flush()
        await audit.record(
            self._session,
            self._ctx,
            "field.reorder",
            f"fields:{entity}",
            {"ids": before},
            {"ids": [str(field_id) for field_id in ids]},
        )
        return [fields[field_id] for field_id in ids]

    @staticmethod
    def coerce(field: FieldDef, raw: object) -> CoerceResult:
        return coerce_value(FieldType(field.type), raw)

    async def _count(self, *conditions: Any) -> int:
        # Archived fields count: their index mapping still exists.
        query = select(func.count(FieldDef.id)).where(
            FieldDef.status != FieldStatus.purged, *conditions
        )
        return await self._session.scalar(query) or 0

    async def _check_filterable_limit(self) -> None:
        if await self._count(FieldDef.filterable) >= FILTERABLE_LIMIT:
            message = f"There can be {FILTERABLE_LIMIT} filterable fields."
            raise ApiError(422, "field_limit", message)

    async def _load(self, field_id: uuid.UUID, version: int) -> FieldDef:
        """Takes the lock, then reads the field and checks its version."""
        await self._session.execute(LOCK)
        field = await self._session.get(FieldDef, field_id)
        if field is None:
            raise ApiError(404, "not_found", "This field does not exist.")
        if field.version != version:
            raise ApiError(409, "version_conflict", "The field changed. Load it again.")
        return field

    async def _save(
        self, action: str, field: FieldDef, before: dict[str, Any], reason: str | None = None
    ) -> FieldDef:
        field.version += 1
        await self._session.flush()
        await self._record(action, field, before, reason)
        return field

    async def _record(
        self,
        action: str,
        field: FieldDef,
        before: dict[str, Any] | None,
        reason: str | None = None,
    ) -> None:
        # The audit lock is global, so this is the last step of each write.
        await audit.record(
            self._session,
            self._ctx,
            action,
            f"field:{field.key}",
            before,
            _snapshot(field),
            reason,
        )
