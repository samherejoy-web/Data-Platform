"""One customer for the staff: the settings, the credits, and the last exports and payments.

It has no contact value and no filter of a search.
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from prooflead.plans.models import AccountOut
from prooflead.plans.service import list_accounts

ROWS = 10

# These only read. The balance of the customer page can add the free credits.
_CREDITS = text(
    "SELECT (SELECT coalesce(sum(remaining), 0) FROM core.credit_lots WHERE account_id = :account"
    "   AND (ends_at IS NULL OR ends_at > now())) AS total,"
    " (SELECT coalesce(sum(credits - used), 0) FROM core.credit_holds"
    "   WHERE account_id = :account AND released_at IS NULL) AS held"
)
_USE = text(
    "SELECT coalesce(-sum(credits), 0) AS used, max(created_at) AS last"
    " FROM core.credit_ledger WHERE account_id = :account AND kind = 'charge'"
    " AND created_at > now() - interval '30 days'"
)
_EXPORTS = text(
    "SELECT id, user_id, entity, format, status, outcome, fault, total, created_at, finished_at"
    " FROM core.exports WHERE account_id = :account ORDER BY created_at DESC, id LIMIT :rows"
)
_PAYMENTS = text(
    "SELECT p.id, p.provider, o.item_name AS item, p.amount, p.reversed, p.currency, p.paid_at"
    " FROM core.payments p JOIN core.payment_orders o ON o.id = p.order_id"
    " WHERE p.account_id = :account ORDER BY p.paid_at DESC, p.id LIMIT :rows"
)


class CreditsOfCustomer(BaseModel):
    total: int
    held: int
    available: int


class ExportOfCustomer(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: str
    entity: str
    format: str
    status: str
    # Null while the export is open.
    outcome: str | None
    fault: str | None
    total: int
    created_at: datetime
    finished_at: datetime | None


class PaymentOfCustomer(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider: str
    item: str
    # The smallest unit: paisa and cents.
    amount: int
    reversed: int
    currency: str
    paid_at: datetime


class CustomerOut(BaseModel):
    account: AccountOut
    credits: CreditsOfCustomer
    used_30_days: int
    # The last use in these 30 days.
    last_use: datetime | None
    exports: list[ExportOfCustomer]
    # Null: this staff role does not see payments.
    payments: list[PaymentOfCustomer] | None


async def read(session: AsyncSession, account: str, payments: bool) -> CustomerOut:
    [settings] = await list_accounts(session, [account])
    values = {"account": account, "rows": ROWS}
    credits = (await session.execute(_CREDITS, values)).one()
    use = (await session.execute(_USE, values)).one()
    exports = await session.execute(_EXPORTS, values)
    paid = None
    if payments:
        rows = await session.execute(_PAYMENTS, values)
        paid = [PaymentOfCustomer.model_validate(row) for row in rows]
    return CustomerOut(
        account=settings,
        credits=CreditsOfCustomer(
            total=credits.total, held=credits.held, available=credits.total - credits.held
        ),
        used_30_days=use.used,
        last_use=use.last,
        exports=[ExportOfCustomer.model_validate(row) for row in exports],
        payments=paid,
    )
