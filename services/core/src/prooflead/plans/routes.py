"""Plans. Each user reads the active plans. Staff change the versions and the accounts."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Response
from pydantic import StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import current, require_staff, session_for
from prooflead.db import AccessContext, StaffRole
from prooflead.plans.models import (
    AccountOut,
    AccountPatch,
    Catalog,
    PlanVersion,
    PlanVersionCreate,
    PlanVersionOut,
)
from prooflead.plans.service import (
    active_catalog,
    change_account,
    create_version,
    delete_version,
)

router = APIRouter(prefix="/v1")

_need_finance = require_staff(StaffRole.superadmin, StaffRole.finance)
Finance = Annotated[AccessContext, Depends(_need_finance)]
FinanceSession = Annotated[AsyncSession, session_for(_need_finance)]
_need_superadmin = require_staff(StaffRole.superadmin)
Superadmin = Annotated[AccessContext, Depends(_need_superadmin)]
SuperadminSession = Annotated[AsyncSession, session_for(_need_superadmin)]
UserSession = Annotated[AsyncSession, session_for(current)]
# The form of the account in a token.
AccountId = Annotated[str, StringConstraints(pattern=r"^[!-~]{1,200}$")]


@router.get("/plans")
async def read_plans(session: UserSession) -> Catalog:
    return await active_catalog(session)


@router.get("/admin/plans")
async def list_versions(session: FinanceSession) -> list[PlanVersionOut]:
    versions = await session.scalars(
        select(PlanVersion).order_by(PlanVersion.starts_at.desc(), PlanVersion.id.desc())
    )
    return [PlanVersionOut.model_validate(version) for version in versions]


@router.post("/admin/plans", status_code=201)
async def create_plans(
    body: PlanVersionCreate, ctx: Finance, session: FinanceSession
) -> PlanVersionOut:
    return PlanVersionOut.model_validate(await create_version(session, ctx, body))


@router.delete("/admin/plans/{version_id}", status_code=204)
async def delete_plans(
    version_id: Annotated[int, Path(ge=1, le=2**63 - 1)], ctx: Finance, session: FinanceSession
) -> Response:
    await delete_version(session, ctx, version_id)
    return Response(status_code=204)


@router.patch("/admin/accounts/{account_id}")
async def update_account(
    account_id: AccountId, body: AccountPatch, ctx: Superadmin, session: SuperadminSession
) -> AccountOut:
    return await change_account(session, ctx, account_id, body)
