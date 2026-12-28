"""The routes of the company tree, for customers and for staff."""

import uuid
from collections.abc import Mapping
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import Current, require_account, require_staff, session_for
from prooflead.brand.images import CONTENT_TYPES, MAX_BYTES
from prooflead.companies import logos, tree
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


_need_superadmin = require_staff(StaffRole.superadmin)
Superadmin = Annotated[AccessContext, Depends(_need_superadmin)]
SuperadminSession = Annotated[AsyncSession, session_for(_need_superadmin)]


class CompanyOut(BaseModel):
    id: uuid.UUID
    name: str | None
    city: str | None
    country: str | None
    relation: str | None
    """The relation to the company above. None for the top of the group."""


class StaffCompany(CompanyOut):
    domain: str
    parent: str | None
    logo: str | None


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


@router.get("/logos/{key}")
async def read_logo(key: str, request: Request, _: Current) -> Response:
    missing = ApiError(404, "not_found", "This file does not exist.")
    if not logos.KEY.fullmatch(key):
        raise missing
    state = request.app.state
    async with state.database.session(WORKER) as session:
        known = await logos.is_known(session, key)
    data = await state.storage.get(f"logos/{key}") if known else None
    if data is None:
        raise missing
    return Response(
        data,
        media_type=CONTENT_TYPES[key.rpartition(".")[2]],
        headers={
            # The key is the hash of the content, so the file never changes.
            "cache-control": "private, max-age=31536000, immutable",
            "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'",
            "x-content-type-options": "nosniff",
        },
    )


_FIND = text(
    "SELECT * FROM core.companies WHERE domain = :domain AND status = 'active' ORDER BY id LIMIT 1"
)


@router.get("/admin/companies")
async def find_company(
    domain: Annotated[str, Query(min_length=1, max_length=253)], session: StaffSession
) -> StaffCompany:
    row = (await session.execute(_FIND, {"domain": domain.strip().lower()})).mappings().first()
    if row is None:
        raise ApiError(404, "company_not_found", "There is no company with this domain.")
    parent = None
    if row["parent_id"]:
        parent = await session.scalar(
            text("SELECT company_name FROM core.companies WHERE id = :id"), {"id": row["parent_id"]}
        )
    logo = (await logos.keys_of(session, [row["domain"]])).get(row["domain"])
    return StaffCompany(
        **_out(dict(row)).model_dump(), domain=row["domain"], parent=parent, logo=logo
    )


@router.put("/admin/companies/{company}/logo")
async def upload_logo(company: uuid.UUID, request: Request, ctx: Superadmin) -> dict[str, str]:
    """The body is the image. Its bytes give the type."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise ApiError(413, "file_too_large", "An image can have 512 KB.")
    state = request.app.state
    return {"key": await logos.upload(state.database, state.storage, ctx, company, bytes(data))}


@router.delete("/admin/companies/{company}/logo", status_code=204)
async def remove_logo(company: uuid.UUID, session: SuperadminSession, ctx: Superadmin) -> None:
    await logos.remove(session, ctx, company)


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
