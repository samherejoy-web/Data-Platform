"""The routes of the company tree, for customers and for staff."""

import uuid
from collections.abc import Mapping
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_account, require_staff, session_for
from prooflead.companies import tree
from prooflead.companies.tree import Relation
from prooflead.control.check import allowed
from prooflead.control.models import SafeReason
from prooflead.db import AccessContext, StaffRole
from prooflead.errors import ApiError
from prooflead.fields.models import Entity
from prooflead.jobs import WORKER

PAGE = 100
_FIRST = uuid.UUID(int=0)

router = APIRouter(prefix="/v1")

_need_account = require_account()
Account = Annotated[AccessContext, Depends(_need_account)]
_need_staff = require_staff(StaffRole.superadmin, StaffRole.operations)
Staff = Annotated[AccessContext, Depends(_need_staff)]
StaffSession = Annotated[AsyncSession, session_for(_need_staff)]


class CompanyOut(BaseModel):
    id: uuid.UUID
    name: str | None
    city: str | None
    country: str | None
    relation: str | None
    """The relation to the company above. None for the top of the group."""


class TreeOut(BaseModel):
    company: CompanyOut
    above: list[CompanyOut]
    """From the nearest company to the top of the group."""
    below: list[CompanyOut]
    next_after: uuid.UUID | None


class ParentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    parent: uuid.UUID | None
    relation: Relation | None = None
    reason: SafeReason


class UndoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: SafeReason


class ReviewOut(BaseModel):
    id: uuid.UUID
    name: str | None
    parent_company: str | None
    parent_domain: str | None
    candidate_id: uuid.UUID
    candidate: str | None
    candidate_domain: str | None


def _out(row: Mapping[str, Any]) -> CompanyOut:
    return CompanyOut(
        id=row["id"],
        name=row["company_name"],
        city=row["company_city"],
        country=row["company_country"],
        relation=row["relation_type"],
    )


@router.get("/companies/{company}/tree")
async def read_tree(
    company: uuid.UUID, request: Request, ctx: Account, after: uuid.UUID = _FIRST
) -> TreeOut:
    """The companies above this one, and the companies directly below it.

    A company that this account cannot get is not in the answer.
    """
    state = request.app.state
    if state.cipher is None:
        raise ApiError(503, "records_unavailable", "The records do not answer. Try again.")
    async with state.database.session(WORKER) as session:
        above = list(
            await session.scalars(
                text(
                    "SELECT ancestor_id FROM core.company_closure"
                    " WHERE descendant_id = :id ORDER BY depth"
                ),
                {"id": company},
            )
        )
        below = list(
            await session.scalars(
                text(
                    "SELECT id FROM core.companies WHERE parent_id = :id AND id > :after"
                    " AND status = 'active' ORDER BY id LIMIT :limit"
                ),
                {"id": company, "after": after, "limit": PAGE},
            )
        )
        account = str(ctx.account_id)
        ids = [company, *above, *below]
        found = await allowed(session, state.cipher, account, Entity.company, ids)
    if company not in found:
        raise ApiError(404, "company_not_found", "There is no company with this ID.")
    return TreeOut(
        company=_out(found[company]),
        above=[_out(found[one]) for one in above if one in found],
        below=[_out(found[one]) for one in below if one in found],
        next_after=below[-1] if len(below) == PAGE else None,
    )


@router.put("/admin/companies/{company}/parent", status_code=204)
async def move(company: uuid.UUID, body: ParentIn, session: StaffSession, ctx: Staff) -> None:
    await tree.set_parent(session, ctx, company, body.parent, body.relation, body.reason)


@router.post("/admin/companies/{company}/parent/undo", status_code=204)
async def undo(company: uuid.UUID, body: UndoIn, session: StaffSession, ctx: Staff) -> None:
    await tree.undo_move(session, ctx, company, body.reason)


@router.get("/admin/company-reviews")
async def list_reviews(
    session: StaffSession,
    after: uuid.UUID = _FIRST,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ReviewOut]:
    return [ReviewOut(**row) for row in await tree.reviews(session, after, limit)]
