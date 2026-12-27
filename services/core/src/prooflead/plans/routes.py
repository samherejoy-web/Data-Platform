"""Plans. Each user reads the active plans. Staff change the versions and the accounts."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from pydantic import StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import current, require_staff, session_for
from prooflead.db import AccessContext, StaffRole
from prooflead.plans.models import (
    AccountOut,
    AccountPatch,
    Catalog,
    PlanVersionCreate,
    PlanVersionOut,
    PlanVersionPage,
)
from prooflead.plans.service import (
    active_catalog,
    change_account,
    create_version,
    delete_version,
    list_accounts,
    list_versions,
)

router = APIRouter(prefix="/v1")

_need_finance = require_staff(StaffRole.superadmin, StaffRole.finance)
Finance = Annotated[AccessContext, Depends(_need_finance)]
FinanceSession = Annotated[AsyncSession, session_for(_need_finance)]
_need_reader = require_staff(StaffRole.superadmin, StaffRole.finance, StaffRole.support)
ReaderSession = Annotated[AsyncSession, session_for(_need_reader)]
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
async def read_versions(
    session: FinanceSession,
    before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PlanVersionPage:
    rows = await list_versions(session, before, limit + 1)
    more = len(rows) > limit
    return PlanVersionPage(rows=rows[:limit], next_before=rows[limit - 1].id if more else None)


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


@router.get("/admin/accounts")
async def read_accounts(
    session: ReaderSession,
    account: Annotated[list[AccountId], Query(min_length=1, max_length=100)],
) -> list[AccountOut]:
    """The web app has the list of the accounts, and this service has their settings."""
    return await list_accounts(session, account)


@router.patch("/admin/accounts/{account_id}")
async def update_account(
    account_id: AccountId, body: AccountPatch, ctx: Superadmin, session: SuperadminSession
) -> AccountOut:
    return await change_account(session, ctx, account_id, body)
