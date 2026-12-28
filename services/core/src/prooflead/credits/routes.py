"""Credits. A user reads the balance, the owner sets limits, and staff change the credits."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.auth import require_account, require_staff, session_for
from prooflead.credits import changes, service
from prooflead.credits.models import (
    ChangeIn,
    ChangeOut,
    ChangePage,
    CreditsOut,
    HoldPage,
    HoldRelease,
    LedgerPage,
    LedgerRow,
    LimitIn,
    LimitOut,
)
from prooflead.db import AccessContext, Role, StaffRole
from prooflead.plans.routes import AccountId

router = APIRouter(prefix="/v1")

_need_account = require_account()
Member = Annotated[AccessContext, Depends(_need_account)]
MemberSession = Annotated[AsyncSession, session_for(_need_account)]
_need_payer = require_account(Role.owner, Role.admin, Role.billing)
Payer = Annotated[AccessContext, Depends(_need_payer)]
PayerSession = Annotated[AsyncSession, session_for(_need_payer)]
_need_owner = require_account(Role.owner)
Owner = Annotated[AccessContext, Depends(_need_owner)]
OwnerSession = Annotated[AsyncSession, session_for(_need_owner)]
_need_finance = require_staff(StaffRole.superadmin, StaffRole.finance)
Finance = Annotated[AccessContext, Depends(_need_finance)]
FinanceSession = Annotated[AsyncSession, session_for(_need_finance)]
_need_superadmin = require_staff(StaffRole.superadmin)
Superadmin = Annotated[AccessContext, Depends(_need_superadmin)]
SuperadminSession = Annotated[AsyncSession, session_for(_need_superadmin)]

Before = Annotated[int | None, Query(ge=1, le=2**63 - 1)]
Limit = Annotated[int, Query(ge=1, le=100)]
ChangeId = Annotated[int, Path(ge=1, le=2**63 - 1)]

# Staff who are also a member of an account see all rows, so the account is in the query.
_PAGE = text(
    "SELECT id, kind, source, credits, balance_after, user_id, created_at,"
    " CASE WHEN kind IN ('grant', 'give_back') THEN ends_at END AS ends_at"
    " FROM core.credit_ledger WHERE account_id = :account"
    # A free grant of 0 is only a mark.
    " AND credits <> 0"
    " AND id < coalesce(CAST(:before AS bigint), 9223372036854775807)"
    " ORDER BY id DESC LIMIT :rows"
)


@router.get("/credits")
async def read_credits(ctx: Member, session: MemberSession) -> CreditsOut:
    account = str(ctx.account_id)
    # Staff in a view must not change the ledger of a customer.
    read = service.balance_without_writes if ctx.view else service.balance
    found = await read(session, account)
    limit, used = await service.member_use(
        session, account, ctx.user_id, await service.clock(session)
    )
    return CreditsOut(**found._asdict(), limit=limit, used=used)


@router.get("/credits/ledger")
async def read_ledger(
    ctx: Payer,
    session: PayerSession,
    before: Before = None,
    limit: Limit = 50,
) -> LedgerPage:
    """The newest rows first. `next_before` gives the next page."""
    values = {"account": ctx.account_id, "before": before, "rows": limit + 1}
    rows = [LedgerRow.model_validate(row) for row in await session.execute(_PAGE, values)]
    more = len(rows) > limit
    return LedgerPage(rows=rows[:limit], next_before=rows[limit - 1].id if more else None)


@router.get("/credits/limits")
async def read_limits(ctx: Owner, session: OwnerSession) -> list[LimitOut]:
    return await service.list_limits(session, str(ctx.account_id))


@router.put("/credits/limits/{user_id}")
async def put_limit(
    user_id: AccountId, body: LimitIn, ctx: Owner, session: OwnerSession
) -> LimitOut:
    return await service.set_limit(session, ctx, user_id, body.credits)


@router.post("/admin/accounts/{account_id}/credits", status_code=201)
async def add_change(
    account_id: AccountId, body: ChangeIn, ctx: Finance, session: FinanceSession
) -> ChangeOut:
    return await changes.request_change(session, ctx, account_id, body)


@router.get("/admin/credit-changes")
async def read_changes(
    ctx: Finance,
    session: FinanceSession,
    before: Before = None,
    waiting: bool = False,
    limit: Limit = 50,
) -> ChangePage:
    """The newest changes first. `next_before` gives the next page."""
    await changes.stop_delays(session, ctx)
    rows = await changes.list_changes(session, before, waiting, limit + 1)
    more = len(rows) > limit
    return ChangePage(rows=rows[:limit], next_before=rows[limit - 1].id if more else None)


@router.post("/admin/credit-changes/{change_id}/approve")
async def approve(change_id: ChangeId, ctx: Superadmin, session: SuperadminSession) -> ChangeOut:
    return await changes.approve_change(session, ctx, change_id)


@router.post("/admin/credit-changes/{change_id}/cancel")
async def cancel(change_id: ChangeId, ctx: Finance, session: FinanceSession) -> ChangeOut:
    return await changes.cancel_change(session, ctx, change_id)


@router.get("/admin/credit-holds")
async def read_old_holds(
    session: FinanceSession, after: uuid.UUID | None = None, limit: Limit = 50
) -> HoldPage:
    """The holds that are open for more than 24 hours. An export probably left them."""
    rows = await service.list_old_holds(session, after, limit + 1)
    more = len(rows) > limit
    return HoldPage(rows=rows[:limit], next_after=rows[limit - 1].id if more else None)


@router.post("/admin/credit-holds/{hold_id}/release", status_code=204)
async def release_hold(
    hold_id: uuid.UUID, body: HoldRelease, ctx: Finance, session: FinanceSession
) -> Response:
    await service.release_old_hold(session, ctx, hold_id, body.reason)
    return Response(status_code=204)
