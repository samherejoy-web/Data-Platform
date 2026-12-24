"""Rates. Each user reads the active card. Finance and superadmin staff change the versions."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import Current, require_staff
from prooflead.db import AccessContext, Database, StaffRole
from prooflead.rates.models import (
    PreviewIn,
    PreviewOut,
    RateCard,
    RateVersion,
    VersionCreate,
    VersionOut,
)
from prooflead.rates.service import active, create_version, delete_version, quote

router = APIRouter(prefix="/v1")

Staff = Annotated[AccessContext, Depends(require_staff(StaffRole.superadmin, StaffRole.finance))]


async def user_session(request: Request, ctx: Current) -> AsyncIterator[AsyncSession]:
    database: Database = request.app.state.database
    async with database.session(ctx) as session:
        yield session


async def staff_session(request: Request, ctx: Staff) -> AsyncIterator[AsyncSession]:
    database: Database = request.app.state.database
    async with database.session(ctx) as session:
        yield session


# "function" scope commits before the response goes out.
UserSession = Annotated[AsyncSession, Depends(user_session, scope="function")]
StaffSession = Annotated[AsyncSession, Depends(staff_session, scope="function")]


@router.get("/rates", response_model_exclude_none=True)
async def read_rates(session: UserSession) -> RateCard:
    return RateCard.model_validate((await active(session)).card)


@router.get("/admin/rates")
async def list_versions(session: StaffSession) -> list[VersionOut]:
    versions = await session.scalars(
        select(RateVersion).order_by(RateVersion.starts_at.desc(), RateVersion.id.desc())
    )
    return [VersionOut.model_validate(version) for version in versions]


@router.post("/admin/rates", status_code=201)
async def create_rates(body: VersionCreate, ctx: Staff, session: StaffSession) -> VersionOut:
    return VersionOut.model_validate(await create_version(session, ctx, body))


@router.post("/admin/rates/preview")
async def preview_rates(body: PreviewIn, session: StaffSession) -> PreviewOut:
    current_card = RateCard.model_validate((await active(session)).card)
    active_credits, new_credits = (
        quote(card, body.plan, body.emails, body.mobiles, body.other_phones, body.companies)
        for card in (current_card, body.card)
    )
    return PreviewOut(active_credits=active_credits, new_credits=new_credits)


@router.delete("/admin/rates/{version_id}", status_code=204)
async def delete_rates(
    version_id: Annotated[int, Path(ge=1, le=2**63 - 1)], ctx: Staff, session: StaffSession
) -> Response:
    await delete_version(session, ctx, version_id)
    return Response(status_code=204)
